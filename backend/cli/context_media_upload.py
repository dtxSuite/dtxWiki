"""Send local files to one exact Context draft, with resumable markers."""

from __future__ import annotations

import json
import os
import stat
import sys
import warnings
from getpass import GetPassWarning, getpass
from hashlib import sha256
from pathlib import Path
from tempfile import SpooledTemporaryFile
from typing import Annotated, BinaryIO, Literal
from uuid import UUID, uuid4

import httpx
import typer
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from backend.catalog.mcp_apps.security import is_safe_secret_env_name
from backend.cli.integrations._common import OWNER_ONLY_FILE_MODE, atomic_write_text
from backend.context_media.domain.image_formats import (
    CONTEXT_IMAGE_FORMATS,
    ContextImageMediaType,
)
from backend.context_media.domain.policy import MAX_CONTEXT_IMAGE_UPLOAD_BYTES
from backend.domain.credential_input import (
    AUTHORIZATION_HEADER_MAX_BYTES,
    ascii_token_is_valid,
)
from backend.schemas.context_media import ContextMediaUploadResponse
from backend.schemas.mcp.upload_tools import UploadImageTicket
from backend.services.context_media_ticket import TICKET_PREFIX
from backend.utils.file_lock import RuntimeLockHeldError, acquire_path
from backend.utils.mcp_url import normalize_mcp_endpoint_url

_TICKET_INPUT_MAX_BYTES = 1024 * 1024
_MIME_BY_SUFFIX = {
    suffix: image_format.media_type
    for image_format in CONTEXT_IMAGE_FORMATS.values()
    for suffix in image_format.extensions
}
_TICKETS = TypeAdapter(dict[UUID, UploadImageTicket])
_TARGET_HEADER = "X-DTX-Context-Upload-Target"
_UPLOAD_ERROR_CODES = frozenset(
    {
        "context_draft_closed",
        "editing_revision_conflict",
        "media_content_mismatch",
        "media_editing_not_open",
        "media_install_in_progress",
        "media_policy_changed",
        "not_found",
        "scope_denied",
        "stale_base_version",
        "unauthorized",
        "upload_ticket_expired",
    }
)


class _UploadProblem(ValueError):
    def __init__(self, code: str, *, http_status: int | None = None):
        super().__init__(code)
        self.http_status = http_status


class _ManifestModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Target(_ManifestModel):
    url: str
    workspace_id: UUID
    page_id: UUID
    version_id: UUID

    @property
    def api_url(self) -> str:
        return f"{self.url}/api/v1/workspaces/{self.workspace_id}/context"

    @property
    def upload_url(self) -> str:
        return f"{self.api_url}/pages/{self.page_id}/media"


class _Registration(_ManifestModel):
    logical_ref: str
    editing_revision: int = Field(ge=1)


class _Image(_ManifestModel):
    path: Path
    filename: str = Field(min_length=1, max_length=255)
    mime_type: ContextImageMediaType
    marker_uuid: UUID
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    bytes: int = Field(ge=1, le=MAX_CONTEXT_IMAGE_UPLOAD_BYTES)
    registration: _Registration | None = None


class _Manifest(_ManifestModel):
    schema_version: Literal[1] = 1
    target: _Target
    images: list[_Image]


def upload_images(
    url: Annotated[str, typer.Option("--url", help="Wiki base URL or MCP endpoint.")],
    workspace: Annotated[UUID, typer.Option("--workspace")],
    page: Annotated[UUID, typer.Option("--page")],
    version: Annotated[UUID, typer.Option("--version", help="Open draft version ID.")],
    manifest: Annotated[
        Path, typer.Option("--manifest", help="Local marker and result JSON file.")
    ],
    files: Annotated[
        list[Path] | None,
        typer.Argument(help="Local images. Omit to resume all files in the manifest."),
    ] = None,
    token_env: Annotated[
        str | None, typer.Option("--token-env", help="Environment name for a bearer.")
    ] = None,
    token_stdin: Annotated[
        bool, typer.Option("--token-stdin", help="Read a bearer from standard input.")
    ] = False,
    tickets_stdin: Annotated[
        bool,
        typer.Option(
            "--tickets-stdin", help="Read a marker-to-upload-ticket JSON map."
        ),
    ] = False,
    prepare: Annotated[
        bool, typer.Option("--prepare", help="Output ticket inputs without uploading.")
    ] = False,
    allow_insecure_local: Annotated[
        bool,
        typer.Option("--allow-insecure-local", help="Allow HTTP on local networks."),
    ] = False,
) -> None:
    """Upload local images to an open draft and print JSON results."""
    if sum((prepare, token_env is not None, token_stdin, tickets_stdin)) != 1:
        typer.echo(
            "Choose one of --prepare, --token-env, --token-stdin or --tickets-stdin.",
            err=True,
        )
        raise typer.Exit(2)
    try:
        target = _Target(
            url=_base_url(url, allow_insecure_local=allow_insecure_local),
            workspace_id=workspace,
            page_id=page,
            version_id=version,
        )
        manifest_path = manifest.expanduser().resolve()
        lock_path = manifest_path.with_name(f".{manifest_path.name}.lock")
        if lock_path.is_symlink():
            raise _UploadProblem("manifest_lock_is_symlink")
        with acquire_path(lock_path, "exclusive"):
            state = _load_manifest(manifest_path, target)
            selected = _select_images(state, files or [])
            _save_manifest(manifest_path, state)
            errors: dict[UUID, _UploadProblem] = {}
            if not prepare and any(image.registration is None for image in selected):
                errors = _send_images(
                    manifest_path,
                    state,
                    selected,
                    authorization=_read_bearer(token_env)
                    if not tickets_stdin
                    else None,
                    tickets=_read_tickets() if tickets_stdin else {},
                )
    except RuntimeLockHeldError:
        typer.echo("upload-images: manifest is in use", err=True)
        raise typer.Exit(2) from None
    except (ValueError, OSError) as exc:
        # Filesystem paths and parser exceptions can contain credential input.
        code = str(exc) if isinstance(exc, _UploadProblem) else "invalid_local_input"
        if isinstance(exc, _UploadProblem) and exc.http_status is not None:
            code = f"{code} (HTTP {exc.http_status})"
        typer.echo(f"upload-images: {code}", err=True)
        raise typer.Exit(2) from None

    output = {
        **target.model_dump(mode="json", exclude={"url"}),
        "files": [
            _image_status(image, errors.get(image.marker_uuid)) for image in selected
        ],
    }
    typer.echo(json.dumps(output, separators=(",", ":")))
    if errors:
        raise typer.Exit(1)


def _base_url(url: str, *, allow_insecure_local: bool) -> str:
    base = url.strip().rstrip("/")
    endpoint = base if base.endswith("/mcp") else f"{base}/mcp"
    try:
        normalized = normalize_mcp_endpoint_url(
            endpoint,
            allow_http_loopback=allow_insecure_local,
            allow_http_private_network=allow_insecure_local,
        )
    except ValueError:
        raise _UploadProblem("invalid_server_url") from None
    return normalized.removesuffix("/mcp")


def _load_manifest(path: Path, target: _Target) -> _Manifest:
    try:
        source = path.read_bytes()
    except FileNotFoundError:
        return _Manifest(target=target, images=[])
    try:
        state = _Manifest.model_validate_json(source)
    except ValidationError:
        raise _UploadProblem("invalid_manifest") from None
    if state.target != target:
        raise _UploadProblem("manifest_targets_a_different_draft")
    if (
        len({image.path for image in state.images}) != len(state.images)
        or len({image.marker_uuid for image in state.images}) != len(state.images)
        or any(
            image.registration is not None
            and image.registration.logical_ref
            != f"dtx-media://asset/{image.marker_uuid}"
            for image in state.images
        )
    ):
        raise _UploadProblem("invalid_manifest")
    return state


def _save_manifest(path: Path, state: _Manifest) -> None:
    atomic_write_text(
        path, state.model_dump_json(indent=2) + "\n", mode=OWNER_ONLY_FILE_MODE
    )


def _select_images(state: _Manifest, arguments: list[Path]) -> list[_Image]:
    if not arguments:
        if not state.images:
            raise _UploadProblem("local_images_required")
        return state.images

    existing = {image.path: image for image in state.images}
    selected: dict[Path, _Image] = {}
    for argument in arguments:
        path = argument.expanduser().resolve()
        image = existing.get(path)
        if path in selected:
            continue
        if image is None:
            mime_type = _MIME_BY_SUFFIX.get(path.suffix.lower())
            if mime_type is None:
                raise _UploadProblem("unsupported_image_filename")
            if (
                not 0 < len(path.name) <= 255
                or path.name != path.name.strip()
                or any(value in path.name for value in ("\\", "\r", "\n"))
            ):
                raise _UploadProblem("invalid_image_filename")
            digest, byte_count = _read_image(path)
            image = _Image(
                path=path,
                filename=path.name,
                mime_type=mime_type,
                marker_uuid=uuid4(),
                sha256=digest,
                bytes=byte_count,
            )
            state.images.append(image)
        elif _read_image(path) != (image.sha256, image.bytes):
            raise _UploadProblem("image_changed_since_preparation")
        selected[path] = image
    return list(selected.values())


def _read_image(path: Path, *, snapshot: BinaryIO | None = None) -> tuple[str, int]:
    if not path.is_file():
        raise _UploadProblem("image_file_unavailable")
    digest = sha256()
    byte_count = 0
    with path.open("rb") as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise _UploadProblem("image_file_unavailable")
        if info.st_size > MAX_CONTEXT_IMAGE_UPLOAD_BYTES:
            raise _UploadProblem("image_too_large")
        while chunk := source.read(64 * 1024):
            byte_count += len(chunk)
            if byte_count > MAX_CONTEXT_IMAGE_UPLOAD_BYTES:
                raise _UploadProblem("image_too_large")
            digest.update(chunk)
            if snapshot is not None:
                snapshot.write(chunk)
    if byte_count == 0:
        raise _UploadProblem("empty_image_file")
    return digest.hexdigest(), byte_count


def _read_bearer(token_env: str | None) -> str:
    if token_env is None:
        if sys.stdin.isatty():
            with warnings.catch_warnings():
                warnings.simplefilter("error", GetPassWarning)
                try:
                    credential = getpass("Bearer token: ")
                except (EOFError, GetPassWarning):
                    raise _UploadProblem("bearer_input_unavailable") from None
        else:
            credential = sys.stdin.read(AUTHORIZATION_HEADER_MAX_BYTES + 1)
    else:
        if not is_safe_secret_env_name(token_env):
            raise _UploadProblem("invalid_bearer_environment_name")
        credential = os.environ.get(token_env, "")
    return _bearer_header(credential.strip())


def _bearer_header(value: str) -> str:
    token = value.removeprefix("Bearer ")
    if not ascii_token_is_valid(token, AUTHORIZATION_HEADER_MAX_BYTES - len("Bearer ")):
        raise _UploadProblem("invalid_bearer_token")
    return f"Bearer {token}"


def _read_tickets() -> dict[UUID, UploadImageTicket]:
    if sys.stdin.isatty():
        raise _UploadProblem("ticket_input_requires_pipe")
    encoded = sys.stdin.read(_TICKET_INPUT_MAX_BYTES + 1)
    if len(encoded.encode("utf-8")) > _TICKET_INPUT_MAX_BYTES:
        raise _UploadProblem("invalid_ticket_input")
    try:
        return _TICKETS.validate_json(encoded)
    except ValidationError:
        raise _UploadProblem("invalid_ticket_input") from None


def _send_images(
    manifest_path: Path,
    state: _Manifest,
    selected: list[_Image],
    *,
    authorization: str | None,
    tickets: dict[UUID, UploadImageTicket],
) -> dict[UUID, _UploadProblem]:
    errors: dict[UUID, _UploadProblem] = {}
    pending = [image for image in selected if image.registration is None]
    with httpx.Client(timeout=60, follow_redirects=False) as client:
        if authorization is not None:
            _require_exact_draft_capability(client, state.target, authorization)
        for index, image in enumerate(pending, start=1):
            filename = json.dumps(image.filename, ensure_ascii=False)
            progress = f"[{index}/{len(pending)}] {filename}"
            typer.echo(f"{progress} uploading", err=True)
            try:
                header = authorization
                if header is None:
                    header = _ticket_header(
                        state.target, tickets.get(image.marker_uuid)
                    )
                registered = _send_image(client, state.target, image, header)
            except _UploadProblem as exc:
                typer.echo(f"{progress} failed ({exc})", err=True)
                errors[image.marker_uuid] = exc
                if str(exc) == "context_draft_closed":
                    break
                continue
            except OSError:
                typer.echo(f"{progress} failed (image_file_unavailable)", err=True)
                errors[image.marker_uuid] = _UploadProblem("image_file_unavailable")
                continue
            image.registration = registered
            _save_manifest(manifest_path, state)
            typer.echo(f"{progress} uploaded", err=True)
    return errors


def _require_exact_draft_capability(
    client: httpx.Client, target: _Target, authorization: str
) -> None:
    try:
        response = client.get(
            f"{target.api_url}/media/capabilities",
            headers={"Authorization": authorization},
        )
    except httpx.RequestError:
        raise _UploadProblem("capability_request_failed") from None
    if not response.is_success:
        raise _UploadProblem(
            "capability_request_failed", http_status=response.status_code
        )
    try:
        supported = response.json()["data"]["exact_draft_upload"] is True
    except (KeyError, TypeError, ValueError):
        supported = False
    if not supported:
        raise _UploadProblem("server_does_not_support_exact_draft_upload")


def _ticket_header(target: _Target, ticket: UploadImageTicket | None) -> str:
    if ticket is None:
        raise _UploadProblem("upload_ticket_missing")
    if ticket.exact_draft_upload is not True:
        raise _UploadProblem("ticket_does_not_support_exact_draft_upload")
    if ticket.url != target.upload_url:
        raise _UploadProblem("upload_ticket_targets_a_different_draft")
    authorization = _bearer_header(ticket.authorization)
    if not authorization.startswith(f"Bearer {TICKET_PREFIX}"):
        raise _UploadProblem("invalid_upload_ticket")
    return authorization


def _send_image(
    client: httpx.Client, target: _Target, image: _Image, authorization: str
) -> _Registration:
    # The file may change after it was prepared. Stream a private snapshot of
    # the checked bytes so a direct bearer cannot commit different contents.
    with SpooledTemporaryFile(max_size=1024 * 1024) as snapshot:
        digest, byte_count = _read_image(image.path, snapshot=snapshot)
        if digest != image.sha256 or byte_count != image.bytes:
            raise _UploadProblem("image_changed_since_preparation")
        snapshot.seek(0)
        try:
            response = client.post(
                target.upload_url,
                headers={"Authorization": authorization, _TARGET_HEADER: "exact-draft"},
                data={
                    "marker_uuid": str(image.marker_uuid),
                    "editing_version_id": str(target.version_id),
                },
                files={"file": (image.filename, snapshot, image.mime_type)},
            )
        except httpx.RequestError:
            raise _UploadProblem("upload_outcome_unknown") from None
    if not response.is_success:
        raise _upload_response_problem(response)
    try:
        registered = ContextMediaUploadResponse.model_validate_json(
            response.content
        ).data
    except ValidationError:
        raise _UploadProblem("invalid_upload_response") from None
    if (
        registered.page_id != target.page_id
        or registered.version_id != target.version_id
        or registered.asset_id != image.marker_uuid
        or registered.logical_ref != f"dtx-media://asset/{image.marker_uuid}"
        or registered.sha256 != digest
        or registered.bytes != byte_count
        or registered.mime != image.mime_type
    ):
        raise _UploadProblem("unexpected_upload_response")
    return _Registration(
        logical_ref=registered.logical_ref,
        editing_revision=registered.editing_revision,
    )


def _upload_response_problem(response: httpx.Response) -> _UploadProblem:
    try:
        body = response.json()
    except ValueError:
        body = None
    code = body.get("error_code") if isinstance(body, dict) else None
    if not isinstance(code, str) or code not in _UPLOAD_ERROR_CODES:
        code = "upload_rejected"
    return _UploadProblem(code, http_status=response.status_code)


def _image_status(image: _Image, error: _UploadProblem | None) -> dict:
    if image.registration is not None:
        return {
            "path": str(image.path),
            "marker_uuid": str(image.marker_uuid),
            "status": "uploaded",
            **image.registration.model_dump(mode="json"),
        }
    if error is not None:
        result = {
            "path": str(image.path),
            "marker_uuid": str(image.marker_uuid),
            "status": "failed",
            "error": str(error),
        }
        if error.http_status is not None:
            result["http_status"] = error.http_status
        return result
    return {
        **image.model_dump(mode="json", exclude={"registration"}),
        "status": "pending",
    }
