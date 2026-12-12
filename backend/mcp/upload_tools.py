from __future__ import annotations

from fastapi import Request
from mcp.server.lowlevel.server import request_ctx
from pydantic import ValidationError

from backend.app.container import ToolCallContext
from backend.context_media.domain.models import ActorIdentity
from backend.context_media.domain.policy import CONTEXT_MEDIA_POLICY_REVISION
from backend.mcp.context_tools import _stale_base_envelope
from backend.mcp.envelope import error_envelope, ok_envelope, validation_error_envelope
from backend.schemas.mcp.upload_tools import (
    UploadImageInput,
    UploadImageResult,
    UploadImageTicket,
    UploadImageTicketResult,
    UploadImageToolOutput,
    decode_image_base64,
)
from backend.services.auth.request_actor import public_base_url_from_request
from backend.services.context_image_ingest import (
    ContextImageIngestCommand,
    ContextImageIngestError,
)
from backend.services.context_media_access import (
    ContextMediaAccessError,
    ContextMediaAccessPolicy,
)
from backend.services.context_media_ticket import (
    ContextMediaUploadBinding,
    InvalidContextMediaTicket,
)
from backend.services.page_service import PageConflictError, PageValidationError


def upload_image(payload: dict, ctx: ToolCallContext) -> UploadImageToolOutput:
    actor = ctx.actor
    try:
        # The runner consumes the transport field before dispatch. Reinsert the
        # already-validated conversation token so the public schema can keep it
        # required without handing transport state to the domain service.
        request = UploadImageInput.model_validate(
            {**payload, "conversation_token": ctx.conversation_token}
        )
        # Context media is workspace-owned data, so the write must go to the plane
        # this call was AUTHORIZED for -- ctx.workspace_id, which
        # backend.mcp.router binds from resolve_target_actor's
        # require_workspace_role check, not request.workspace_id, which is
        # merely what the caller asked for. ctx.session_factory
        # (backend/spi/context.py) already resolves to
        # ctx.db.session_for(ctx.workspace_id) once router.py binds it for
        # the 'editor' role this tool requires, so use it directly instead of
        # re-deriving from the request. The router authorizes workspace_id;
        # the scoped preflight below checks page ownership and archived state
        # before ingest can write into that workspace plane.
        session_factory = ctx.session_factory
        ContextMediaAccessPolicy(
            ctx.db, ctx.services.workspace_directory
        ).assert_page_not_archived(
            request.page_id, expected_workspace_id=ctx.workspace_id
        )
        if request.sha256 is not None:
            return _issue_upload(request, ctx)
        assert request.content_base64 is not None
        result = ctx.services.context_image_ingest.ingest(
            session_factory=session_factory,
            command=ContextImageIngestCommand(
                workspace_id=ctx.workspace_id,
                marker_uuid=request.marker_uuid,
                filename=request.filename,
                declared_media_type=request.mime_type,
                content=decode_image_base64(request.content_base64),
                page_id=request.page_id,
                editing_version_id=request.version_id,
                actor_kind=actor.actor_kind,
                actor_id=actor.actor_id,
                policy_revision=CONTEXT_MEDIA_POLICY_REVISION,
                start_from_version_id=request.start_from_version_id,
            ),
        )
    except ValidationError as exc:
        return UploadImageToolOutput(
            envelope=validation_error_envelope(
                actor,
                exc,
                allowed_fields=UploadImageInput.model_fields,
            )
        )
    except ContextMediaAccessError as exc:
        return UploadImageToolOutput(
            envelope=error_envelope(
                actor,
                exc.error_code,
                message=str(exc),
            )
        )
    except InvalidContextMediaTicket as exc:
        return UploadImageToolOutput(
            envelope=error_envelope(actor, "scope_denied", message=str(exc))
        )
    except ContextImageIngestError as exc:
        return UploadImageToolOutput(
            envelope=error_envelope(
                actor,
                exc.error_code,
                message=str(exc),
            )
        )
    except PageConflictError as exc:
        return UploadImageToolOutput(envelope=_stale_base_envelope(actor, exc))
    except (PageValidationError, ValueError) as exc:
        return UploadImageToolOutput(
            envelope=error_envelope(
                actor,
                "validation_failed",
                message=str(exc),
                retryable=False,
            )
        )

    return UploadImageToolOutput(
        envelope=ok_envelope(actor),
        data=UploadImageResult(
            asset_id=result.asset_id,
            page_id=result.page_id,
            version_id=result.version_id,
            editing_revision=result.editing_revision,
            logical_ref=result.logical_ref,
            content_url=result.content_url,
            markdown=(f"![{_escape_alt_text(request.alt_text)}]({result.logical_ref})"),
            mime_type=result.canonical_media_type,
            bytes=result.byte_size,
            sha256=result.sha256,
            marker_uuid=request.marker_uuid,
            reused=result.reused,
        ),
    )


def _issue_upload(
    request: UploadImageInput, ctx: ToolCallContext
) -> UploadImageToolOutput:
    base_url = _public_base_url(ctx)
    if base_url is None:
        raise InvalidContextMediaTicket("The server's public base URL is unavailable")
    ctx.services.context_image_ingest.assert_open_draft(
        session_factory=ctx.session_factory,
        workspace_id=ctx.workspace_id,
        page_id=request.page_id,
        editing_version_id=request.version_id,
    )
    with ctx.session_factory() as session:
        existing = ctx.services.context_media_repository_factory(session).get_asset(
            ctx.workspace_id, request.marker_uuid
        )
    if existing is not None and (
        existing.page_id != request.page_id
        or existing.created_for_version_id != request.version_id
        or existing.created_by
        != ActorIdentity(ctx.actor.actor_kind, ctx.actor.actor_id)
    ):
        raise ContextImageIngestError(
            "media_state_changed",
            "The upload marker conflicts with existing media state.",
        )
    envelope = ok_envelope(ctx.actor)
    binding = ContextMediaUploadBinding(
        workspace_id=ctx.workspace_id,
        page_id=request.page_id,
        editing_version_id=request.version_id,
        marker_uuid=request.marker_uuid,
        sha256=request.sha256,
        mime_type=request.mime_type,
        filename=request.filename,
        mcp_request_id=envelope.request_id,
    )
    token, expires_at = ctx.services.context_media_ticket.issue(
        actor=ctx.actor,
        binding=binding,
    )
    url = (
        f"{base_url}/api/v1/workspaces/{binding.workspace_id}"
        f"/context/pages/{binding.page_id}/media"
    )
    return UploadImageToolOutput(
        envelope=envelope,
        data=UploadImageTicketResult(
            asset_id=binding.marker_uuid,
            upload=UploadImageTicket(
                url=url,
                authorization=f"Bearer {token}",
                expires_at=expires_at,
                exact_draft_upload=True,
            ),
        ),
    )


def _public_base_url(ctx: ToolCallContext) -> str | None:
    """The origin this MCP request reached, the same one OAuth advertises."""

    try:
        request = request_ctx.get().request
    except LookupError:
        request = None
    if isinstance(request, Request):
        return public_base_url_from_request(request)
    settings = getattr(ctx.services, "settings", None)
    configured = getattr(settings, "public_base_url", None)
    return configured.rstrip("/") if configured else None


def _escape_alt_text(value: str | None) -> str:
    if value is None:
        return ""
    return (
        value.replace("\\", "\\\\")
        .replace("[", "\\[")
        .replace("]", "\\]")
        .replace("\r", " ")
        .replace("\n", " ")
    )
