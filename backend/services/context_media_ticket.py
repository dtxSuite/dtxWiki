"""Signed authorization for an exact Context image upload."""

import hmac
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID

import jwt
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from backend.app.settings import Settings
from backend.context_media.domain.image_formats import ContextImageMediaType
from backend.models.base import utc_now
from backend.models.oauth import OAuthAccessTokenJti, OAuthConsent, OAuthRefreshToken
from backend.models.user import User
from backend.services.api_token_service import ApiTokenService, InvalidApiTokenError
from backend.services.auth.request_actor import _actor_from_user
from backend.services.credential_hashing import CredentialHasher
from backend.services.oauth_service import to_aware_utc
from backend.services.session_service import authenticated_user
from backend.spi.types import ActorContext

TICKET_PREFIX = "dtximg_"
_TYPE = "context-media-upload"
_AUDIENCE = "dtxwiki:context-media-upload"
_ALGORITHM = "HS256"
_TTL = timedelta(seconds=600)


class InvalidContextMediaTicket(ValueError):
    pass


class ContextMediaUploadBinding(BaseModel):
    workspace_id: UUID
    page_id: UUID
    editing_version_id: UUID
    marker_uuid: UUID
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    mime_type: ContextImageMediaType
    filename: str = Field(min_length=1, max_length=255)
    # Receipts can skip attribution when redeeming a ticket issued before this field.
    mcp_request_id: UUID | None = None

    model_config = ConfigDict(extra="forbid")


class _TicketClaims(ContextMediaUploadBinding):
    sub: UUID
    iat: int
    exp: int
    aud: Literal[_AUDIENCE]


class _PatTicketClaims(_TicketClaims):
    token_kind: Literal["api_token"]
    token_id: UUID


class _OAuthTicketClaims(_TicketClaims):
    token_kind: Literal["oauth_jwt"]
    jti: str = Field(min_length=1)
    client_id: str = Field(min_length=1)
    scopes: tuple[str, ...]


_CLAIMS = TypeAdapter(
    Annotated[_PatTicketClaims | _OAuthTicketClaims, Field(discriminator="token_kind")]
)


class ContextMediaTicketService:
    def __init__(self, settings: Settings, session_factory: sessionmaker[Session]):
        self._settings = settings
        self._session_factory = session_factory

    def issue(
        self,
        *,
        actor: ActorContext,
        binding: ContextMediaUploadBinding,
    ) -> tuple[str, datetime]:
        user_id = actor.user_id
        if user_id is None:
            raise InvalidContextMediaTicket("An active bearer credential is required")
        if actor.token_kind == "api_token" and actor.token_id is not None:
            issuer, credential_expiry = _authenticate_pat(
                self._session_factory, user_id=user_id, token_id=actor.token_id
            )
            credential_claims = {"token_kind": "api_token", "token_id": actor.token_id}
        elif actor.token_kind == "oauth_jwt" and actor.token_jti and actor.client_id:
            issuer, credential_expiry = _authenticate_oauth(
                self._session_factory,
                user_id=user_id,
                jti=actor.token_jti,
                client_id=actor.client_id,
                scopes=actor.scopes,
            )
            credential_claims = {
                "token_kind": "oauth_jwt",
                "jti": actor.token_jti,
                "client_id": actor.client_id,
                "scopes": actor.scopes,
            }
        else:
            raise InvalidContextMediaTicket("An active bearer credential is required")
        if binding.workspace_id not in issuer.token_workspace_ids:
            raise InvalidContextMediaTicket(
                "The credential does not allow this Workspace"
            )

        now = utc_now()
        expiry = now + _TTL
        if credential_expiry is not None:
            expiry = min(expiry, credential_expiry)
        exp = int(expiry.timestamp())
        if exp <= now.timestamp():
            raise InvalidContextMediaTicket("The issuing credential has expired")
        claims = _CLAIMS.validate_python(
            {
                **binding.model_dump(),
                **credential_claims,
                "aud": _AUDIENCE,
                "sub": user_id,
                "iat": int(now.timestamp()),
                "exp": exp,
            }
        )
        token = jwt.encode(
            claims.model_dump(mode="json"),
            self._signing_key(),
            algorithm=_ALGORITHM,
            headers={"typ": _TYPE},
        )
        return TICKET_PREFIX + token, datetime.fromtimestamp(exp, tz=UTC)

    def authenticate(
        self,
        token: str,
    ) -> tuple[ActorContext, ContextMediaUploadBinding]:
        if not token.startswith(TICKET_PREFIX):
            raise InvalidContextMediaTicket("Context image upload ticket is invalid")
        try:
            decoded = jwt.decode_complete(
                token.removeprefix(TICKET_PREFIX),
                self._signing_key(),
                algorithms=[_ALGORITHM],
                audience=_AUDIENCE,
                # iat is issuance metadata; a backward clock step must not
                # reject a fresh ticket (same rule as verify_access_token).
                options={"strict_aud": True, "verify_iat": False},
            )
            if decoded["header"].get("typ") != _TYPE:
                raise InvalidContextMediaTicket(
                    "Context image upload ticket is invalid"
                )
            claims = _CLAIMS.validate_python(decoded["payload"])
        except (jwt.PyJWTError, ValidationError) as exc:
            raise InvalidContextMediaTicket(
                "Context image upload ticket is invalid"
            ) from exc
        if isinstance(claims, _PatTicketClaims):
            actor, _ = _authenticate_pat(
                self._session_factory, user_id=claims.sub, token_id=claims.token_id
            )
        else:
            actor, _ = _authenticate_oauth(
                self._session_factory,
                user_id=claims.sub,
                jti=claims.jti,
                client_id=claims.client_id,
                scopes=claims.scopes,
            )
        return actor, claims

    def _signing_key(self) -> bytes:
        return hmac.digest(
            self._settings.effective_session_secret.encode(), _TYPE.encode(), "sha256"
        )


def _authenticate_pat(
    session_factory: sessionmaker[Session], *, user_id: UUID, token_id: UUID
) -> tuple[ActorContext, datetime | None]:
    try:
        primary = ApiTokenService(
            session_factory=session_factory,
            credential_hasher=CredentialHasher(),
        ).authenticate_token_by_id(token_id=token_id, user_id=user_id)
    except InvalidApiTokenError as exc:
        raise InvalidContextMediaTicket(str(exc)) from exc
    return (
        _actor_from_user(
            user=primary.user,
            workspace_id=None,
            role=None,
            token_kind="api_token",
            token_id=primary.token_id,
            scopes=primary.scopes,
            token_workspace_ids=primary.workspace_ids,
        ),
        primary.expires_at,
    )


def _authenticate_oauth(
    session_factory: sessionmaker[Session],
    *,
    user_id: UUID,
    jti: str,
    client_id: str,
    scopes: tuple[str, ...],
) -> tuple[ActorContext, datetime]:
    with session_factory() as session:
        row = session.get(OAuthAccessTokenJti, jti)
        if row is None or row.user_id != user_id or row.client_id != client_id:
            raise InvalidContextMediaTicket("Access token is invalid")
        if row.revoked_at is not None:
            raise InvalidContextMediaTicket("Access token is revoked")
        expires_at = to_aware_utc(row.expires_at)
        if expires_at <= utc_now():
            raise InvalidContextMediaTicket("Access token is expired")
        user = session.get(User, user_id)
        if user is None or user.status != "active":
            raise InvalidContextMediaTicket("Access token user is invalid")
        grant_id = session.scalar(
            select(OAuthRefreshToken.grant_id).where(
                OAuthRefreshToken.id == row.refresh_token_id
            )
        )
        workspace_ids = tuple(
            session.scalars(
                select(OAuthConsent.workspace_id)
                .where(
                    OAuthConsent.user_id == user_id,
                    OAuthConsent.client_id == client_id,
                    OAuthConsent.removed_at.is_(None),
                )
                .order_by(OAuthConsent.workspace_id)
            ).all()
        )
        return (
            _actor_from_user(
                user=authenticated_user(user),
                workspace_id=None,
                role=None,
                token_kind="oauth_jwt",
                token_id=grant_id,
                token_jti=jti,
                client_id=client_id,
                scopes=scopes,
                token_workspace_ids=workspace_ids,
            ),
            expires_at,
        )
