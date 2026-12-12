from typing import Annotated, Literal
from urllib.parse import quote
from uuid import UUID

from fastapi import File, Form, Header, Query, Request, Response, UploadFile
from fastapi.responses import StreamingResponse

from backend.api.deps import (
    RestActorDep,
    ServicesDep,
    SessionFactoryDep,
    WorkspaceEditorAccessDep,
    WorkspaceSessionFactoryDep,
    WorkspaceViewerAccessDep,
    read_service_error_response,
)
from backend.api.middleware.request_body_limit import request_body_limit
from backend.api.middleware.security_headers import CSP_SANDBOXED_DOCUMENT_STATE_KEY
from backend.api.rest_responses import REST_ERROR_RESPONSES
from backend.api.workspace_routes.common import create_workspace_router
from backend.api.workspace_routes.library_upload import (
    _LIBRARY_UPLOAD_ERROR_RESPONSES,
    LIBRARY_UPLOAD_OPERATION_HEADER,
    _register_library_upload,
    library_upload_body_limit,
)
from backend.app.errors import build_rest_error_response
from backend.media.application import if_none_match_matches
from backend.policy.auth import ActorContext
from backend.schemas.common import RESTErrorBody
from backend.schemas.read import (
    LibraryArtifactResponse,
    LibraryCapabilitiesResponse,
    LibraryItemDetailResponse,
    LibraryItemListResponse,
    LibraryItemReferenceListResponse,
    LibraryItemTombstoneListResponse,
    LibraryItemVersionListResponse,
    LibraryItemVersionResponse,
)
from backend.services.conversion_orchestrator import (
    LibraryConversionRetryNotAvailableError,
    LibraryConversionRetryNotFoundError,
)
from backend.services.library_content_service import LibraryByteRangeError
from backend.services.read_errors import ReadServiceError, RejectedByPolicyError
from backend.services.restricted_library_policy import is_restricted_library_target
from backend.services.search_service import (
    RESTRICTED_LIBRARY_TRUST_LEVELS,
    can_read_restricted_library_items,
)

router = create_workspace_router()


@router.get(
    "/{workspace_id}/library/items",
    response_model=LibraryItemListResponse,
    responses=REST_ERROR_RESPONSES,
)
def list_library_items(
    svc: ServicesDep,
    workspace_id: UUID,
    actor: RestActorDep,
    _access: WorkspaceViewerAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
    connector: str | None = None,
    trust: str | None = None,
    lifecycle: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: str | None = None,
):
    with session_factory() as session:
        # Restricted actors must not learn hidden-item counts: exclude the
        # restricted trust levels in-query so `total`/`has_more`/the page all
        # reflect only the items the actor may see.
        exclude_trust_levels = (
            None
            if can_read_restricted_library_items(actor)
            else RESTRICTED_LIBRARY_TRUST_LEVELS
        )
        page = svc.domain_read.list_library_items(
            session=session,
            workspace_id=workspace_id,
            connector=connector,
            trust=trust,
            lifecycle=lifecycle,
            limit=limit,
            cursor=cursor,
            exclude_trust_levels=exclude_trust_levels,
        )
        return {
            "data": page.items,
            "next_cursor": page.next_cursor,
            "total": page.total,
            "has_more": page.has_more,
        }


def check_rest_restricted_library_access(
    actor: ActorContext,
    *,
    restricted: bool,
) -> None:
    if restricted and not can_read_restricted_library_items(actor):
        raise RejectedByPolicyError(
            "restricted Library item access denied",
            error_code="restricted_library_denied",
        )


@router.get(
    "/{workspace_id}/library/capabilities",
    response_model=LibraryCapabilitiesResponse,
    responses=REST_ERROR_RESPONSES,
)
def get_library_capabilities(
    svc: ServicesDep,
    workspace_id: UUID,
    _actor: RestActorDep,
    _access: WorkspaceViewerAccessDep,
    control_session_factory: SessionFactoryDep,
):
    # `library_policy` is a `workspace` column, so it comes off CONTROL here
    # for the same reason `get_settings_policies` reads it there: one policy
    # value, one plane. Projecting it is pure computation over the loaded row.
    try:
        with control_session_factory() as session:
            workspace = svc.workspace_read.get_workspace(session, workspace_id)
            return {"data": svc.library_capabilities.project(workspace.library_policy)}
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.post(
    "/{workspace_id}/library/items",
    response_model=LibraryItemDetailResponse,
    status_code=201,
    responses=_LIBRARY_UPLOAD_ERROR_RESPONSES,
)
@request_body_limit(library_upload_body_limit)
async def create_library_item(
    svc: ServicesDep,
    workspace_id: UUID,
    actor: RestActorDep,
    _access: WorkspaceEditorAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
    file: Annotated[UploadFile, File()],
    response: Response,
    request: Request,
    parent_node_id: Annotated[UUID | None, Form()] = None,
    upload_operation_id: Annotated[
        UUID | None,
        Header(alias=LIBRARY_UPLOAD_OPERATION_HEADER),
    ] = None,
):
    """P4.2: always a brand-new item -- no filename-derived upsert. Two
    uploads sharing a filename become two separate items; replaying the same
    ``upload_operation_id`` returns the same item instead of a duplicate."""

    return await _register_library_upload(
        svc=svc,
        workspace_id=workspace_id,
        actor=actor,
        session_factory=session_factory,
        file=file,
        response=response,
        request=request,
        upload_operation_id=upload_operation_id,
        existing_item_id=None,
        parent_node_id=parent_node_id,
    )


@router.post(
    "/{workspace_id}/library/items/{item_id}/versions",
    response_model=LibraryItemDetailResponse,
    status_code=201,
    responses=_LIBRARY_UPLOAD_ERROR_RESPONSES
    | {
        404: {
            "model": RESTErrorBody,
            "description": "Library item not found in this workspace.",
        },
    },
)
@request_body_limit(library_upload_body_limit)
async def add_library_item_version(
    svc: ServicesDep,
    workspace_id: UUID,
    item_id: UUID,
    actor: RestActorDep,
    _access: WorkspaceEditorAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
    file: Annotated[UploadFile, File()],
    response: Response,
    request: Request,
    upload_operation_id: Annotated[
        UUID | None,
        Header(alias=LIBRARY_UPLOAD_OPERATION_HEADER),
    ] = None,
):
    """P4.2: explicitly adds a version to ``item_id`` -- never a filename
    lookup. Identical bytes already on this item are reused (200); new bytes
    become a new version (201)."""

    return await _register_library_upload(
        svc=svc,
        workspace_id=workspace_id,
        actor=actor,
        session_factory=session_factory,
        file=file,
        response=response,
        request=request,
        upload_operation_id=upload_operation_id,
        existing_item_id=item_id,
        parent_node_id=None,
    )


@router.get(
    "/{workspace_id}/library/items/{item_id}/versions",
    response_model=LibraryItemVersionListResponse,
    responses=REST_ERROR_RESPONSES,
)
def list_library_item_versions(
    svc: ServicesDep,
    workspace_id: UUID,
    item_id: UUID,
    actor: RestActorDep,
    _access: WorkspaceViewerAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
):
    try:
        with session_factory() as session:
            # require_visible_library_item (inside list_library_item_versions)
            # already denies a restricted-trust item to an actor without
            # elevated access -- see LibraryContentService's equivalent gate.
            payload = svc.domain_read.list_library_item_versions(
                session=session,
                workspace_id=workspace_id,
                library_item_id=item_id,
                actor=actor,
            )
            return {"data": payload}
    except ReadServiceError as exc:
        return read_service_error_response(exc)


# Registered before the "/{library_item_id}" route so "tombstones" is not parsed
# as a UUID path parameter.
@router.get(
    "/{workspace_id}/library/tombstones",
    response_model=LibraryItemTombstoneListResponse,
    responses=REST_ERROR_RESPONSES,
)
def list_library_tombstones(
    svc: ServicesDep,
    workspace_id: UUID,
    actor: RestActorDep,
    _access: WorkspaceViewerAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
):
    try:
        with session_factory() as session:
            return {
                "data": svc.library.list_tombstones(
                    session=session,
                    workspace_id=workspace_id,
                    actor=actor,
                )
            }
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.get(
    "/{workspace_id}/library/items/{library_item_id}",
    response_model=LibraryItemDetailResponse,
    responses=REST_ERROR_RESPONSES,
)
def get_library_item(
    svc: ServicesDep,
    workspace_id: UUID,
    library_item_id: UUID,
    actor: RestActorDep,
    _access: WorkspaceViewerAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
):
    try:
        with session_factory() as session:
            payload = svc.domain_read.get_library_item(
                session=session,
                workspace_id=workspace_id,
                library_item_id=library_item_id,
                actor=actor,
            )
            check_rest_restricted_library_access(
                actor,
                restricted=payload.trust_level in RESTRICTED_LIBRARY_TRUST_LEVELS,
            )
            return {"data": payload}
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.post(
    "/{workspace_id}/library/versions/{version_id}/conversion/retry",
    response_model=LibraryItemDetailResponse,
    responses=REST_ERROR_RESPONSES,
)
def retry_library_conversion(
    svc: ServicesDep,
    workspace_id: UUID,
    version_id: UUID,
    actor: RestActorDep,
    _access: WorkspaceEditorAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
):
    """Retry the current item's conversion without exposing its queue Job."""

    try:
        with session_factory.begin() as session:
            version = svc.domain_read.get_library_item_version(
                session=session,
                workspace_id=workspace_id,
                version_id=version_id,
                actor=actor,
            )
            library_item_id = version.library_item_id
            current = svc.domain_read.require_visible_library_item(
                session=session,
                workspace_id=workspace_id,
                library_item_id=library_item_id,
                actor=actor,
            )
            check_rest_restricted_library_access(
                actor,
                restricted=(current.trust_level in RESTRICTED_LIBRARY_TRUST_LEVELS),
            )
            svc.library_conversion.retry_failed_conversion(
                session=session,
                workspace_id=workspace_id,
                library_item_id=library_item_id,
                version_id=version_id,
                actor_kind=actor.actor_kind,
                actor_id=str(actor.actor_id),
            )
            return {
                "data": svc.domain_read.get_library_item(
                    session=session,
                    workspace_id=workspace_id,
                    library_item_id=library_item_id,
                    actor=actor,
                )
            }
    except LibraryConversionRetryNotFoundError:
        return build_rest_error_response(
            error_code="not_found",
            message="Library item version was not found",
            status_code=404,
        )
    except LibraryConversionRetryNotAvailableError:
        return build_rest_error_response(
            error_code="library_conversion_retry_not_available",
            message="This Library conversion is not available for retry",
            status_code=409,
        )
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.get(
    "/{workspace_id}/library/items/{library_item_id}/references",
    response_model=LibraryItemReferenceListResponse,
    responses=REST_ERROR_RESPONSES,
)
def list_library_item_references(
    svc: ServicesDep,
    workspace_id: UUID,
    library_item_id: UUID,
    actor: RestActorDep,
    _access: WorkspaceViewerAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
):
    try:
        with session_factory() as session:
            return {
                "data": svc.library.list_item_references(
                    session=session,
                    workspace_id=workspace_id,
                    library_item_id=library_item_id,
                    actor=actor,
                )
            }
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.delete(
    "/{workspace_id}/library/items/{library_item_id}",
    responses=REST_ERROR_RESPONSES,
)
def delete_library_item(
    svc: ServicesDep,
    workspace_id: UUID,
    library_item_id: UUID,
    actor: RestActorDep,
    _access: WorkspaceEditorAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
):
    try:
        with session_factory.begin() as session:
            svc.library.delete_library_item(
                session=session,
                workspace_id=workspace_id,
                library_item_id=library_item_id,
                actor_kind=actor.actor_kind,
                actor_id=actor.actor_id,
                actor=actor,
            )
            return {"data": {"id": str(library_item_id), "deleted": True}}
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.get(
    "/{workspace_id}/library/versions/{version_id}",
    response_model=LibraryItemVersionResponse,
    responses=REST_ERROR_RESPONSES,
)
def get_library_item_version(
    svc: ServicesDep,
    workspace_id: UUID,
    version_id: UUID,
    actor: RestActorDep,
    _access: WorkspaceViewerAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
):
    try:
        with session_factory() as session:
            payload = svc.domain_read.get_library_item_version(
                session=session,
                workspace_id=workspace_id,
                version_id=version_id,
                actor=actor,
            )
            restricted = is_restricted_library_target(
                session=session,
                workspace_id=workspace_id,
                target_type="library_item_version",
                target_id=version_id,
            )
            check_rest_restricted_library_access(
                actor,
                restricted=bool(restricted),
            )
            return {"data": payload}
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.head(
    "/{workspace_id}/library/versions/{version_id}/content",
    include_in_schema=False,
)
@router.get(
    "/{workspace_id}/library/versions/{version_id}/content",
    responses={
        **REST_ERROR_RESPONSES,
        206: {"description": "A single authorized byte range."},
        304: {"description": "The original content is unchanged."},
        416: {"model": RESTErrorBody},
    },
)
def download_library_original(
    svc: ServicesDep,
    workspace_id: UUID,
    version_id: UUID,
    actor: RestActorDep,
    _access: WorkspaceViewerAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
    request: Request,
):
    try:
        with session_factory.begin() as session:
            # Flat lookup (P9.2): the item is workspace-scoped-derived from the
            # version rather than carried in the URL.
            version_payload = svc.domain_read.get_library_item_version(
                session=session,
                workspace_id=workspace_id,
                version_id=version_id,
                actor=actor,
            )
            library_item_id = version_payload.library_item_id
            content = svc.library_content.resolve_original(
                session=session,
                workspace_id=workspace_id,
                library_item_id=library_item_id,
                version_id=version_id,
                actor=actor,
                range_header=request.headers.get("range"),
                if_range_header=request.headers.get("if-range"),
            )
            not_modified = content.byte_range is None and if_none_match_matches(
                request.headers.get("if-none-match"), content.etag
            )
            if not not_modified:
                svc.library.audit_service.emit(
                    session=session,
                    workspace_id=workspace_id,
                    actor_kind=actor.actor_kind,
                    actor_id=actor.actor_id,
                    action="library.original.downloaded",
                    target_kind="library_item_version",
                    target_id=version_id,
                    payload={
                        "library_item_id": str(library_item_id),
                        "source_sha256": content.sha256,
                        "range": content.content_range,
                    },
                )
    except LibraryByteRangeError as exc:
        response = build_rest_error_response(
            error_code=exc.error_code,
            message=str(exc),
            status_code=416,
        )
        response.headers["Content-Range"] = f"bytes */{exc.complete_length}"
        response.headers["Accept-Ranges"] = "bytes"
        return response
    except ReadServiceError as exc:
        return read_service_error_response(exc)

    headers = {
        "Accept-Ranges": "bytes",
        "Cache-Control": "private, no-store",
        "Content-Disposition": _library_content_disposition(content.filename),
        "ETag": content.etag,
        "X-Content-Type-Options": "nosniff",
    }
    if not_modified:
        return Response(status_code=304, headers=headers)
    if content.content_range is not None:
        headers["Content-Range"] = content.content_range
    headers["Content-Length"] = str(content.content_length)
    status_code = 206 if content.byte_range is not None else 200
    if request.method == "HEAD":
        return Response(
            status_code=status_code,
            media_type=content.media_type,
            headers=headers,
        )
    return StreamingResponse(
        _stream_library_original(content),
        status_code=status_code,
        media_type=content.media_type,
        headers=headers,
    )


def _stream_library_original(content):
    with content.blob.open_binary() as source:
        remaining = content.content_length
        if content.byte_range is not None:
            source.seek(content.byte_range.start)
        while remaining > 0:
            chunk = source.read(min(1024 * 1024, remaining))
            if not chunk:
                raise RuntimeError("Stored Library content ended unexpectedly")
            remaining -= len(chunk)
            yield chunk


def _library_content_disposition(
    filename: str,
    *,
    disposition: Literal["attachment", "inline"] = "attachment",
) -> str:
    fallback = filename.encode("ascii", errors="ignore").decode("ascii")
    fallback = fallback.replace('"', "_").replace("\\", "_") or "library.bin"
    return (
        f'{disposition}; filename="{fallback}"; '
        f"filename*=UTF-8''{quote(filename, safe='')}"
    )


@router.get(
    "/{workspace_id}/library/artifacts/{artifact_id}",
    response_model=LibraryArtifactResponse,
    responses=REST_ERROR_RESPONSES,
)
def get_artifact(
    svc: ServicesDep,
    workspace_id: UUID,
    artifact_id: UUID,
    actor: RestActorDep,
    _access: WorkspaceViewerAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
):
    try:
        with session_factory() as session:
            payload = svc.domain_read.get_library_artifact(
                session=session,
                workspace_id=workspace_id,
                artifact_id=artifact_id,
                actor=actor,
            )
            restricted = is_restricted_library_target(
                session=session,
                workspace_id=workspace_id,
                target_type="library_artifact",
                target_id=artifact_id,
            )
            check_rest_restricted_library_access(
                actor,
                restricted=bool(restricted),
            )
            return {"data": payload}
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.head(
    "/{workspace_id}/library/artifacts/{artifact_id}/content",
    include_in_schema=False,
)
@router.get(
    "/{workspace_id}/library/artifacts/{artifact_id}/content",
    responses={
        **REST_ERROR_RESPONSES,
        206: {"description": "A single authorized artifact byte range."},
        304: {"description": "The artifact content is unchanged."},
        416: {"model": RESTErrorBody},
    },
)
def read_library_artifact_content(
    svc: ServicesDep,
    workspace_id: UUID,
    artifact_id: UUID,
    actor: RestActorDep,
    _access: WorkspaceViewerAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
    request: Request,
):
    # P9.2: this transport now also carries what the retired
    # ``preview/attempts/.../artifacts`` and ``preview/semantic-artifacts``
    # routes served -- both applied the isolated Preview sandbox, so every
    # response through this flat family keeps it rather than the app-shell CSP.
    setattr(request.state, CSP_SANDBOXED_DOCUMENT_STATE_KEY, True)
    try:
        with session_factory.begin() as session:
            content = svc.library_content.resolve_artifact(
                session=session,
                workspace_id=workspace_id,
                artifact_id=artifact_id,
                actor=actor,
                range_header=request.headers.get("range"),
                if_range_header=request.headers.get("if-range"),
            )
            not_modified = content.byte_range is None and if_none_match_matches(
                request.headers.get("if-none-match"), content.etag
            )
            if not not_modified:
                svc.library.audit_service.emit(
                    session=session,
                    workspace_id=workspace_id,
                    actor_kind=actor.actor_kind,
                    actor_id=actor.actor_id,
                    action="library.artifact.read",
                    target_kind="library_artifact",
                    target_id=artifact_id,
                    payload={
                        "library_item_id": str(content.library_item_id),
                        "library_item_version_id": str(content.version_id),
                        "content_sha256": content.sha256,
                        "range": content.content_range,
                    },
                )
    except LibraryByteRangeError as exc:
        response = build_rest_error_response(
            error_code=exc.error_code,
            message=str(exc),
            status_code=416,
        )
        response.headers["Content-Range"] = f"bytes */{exc.complete_length}"
        response.headers["Accept-Ranges"] = "bytes"
        return response
    except ReadServiceError as exc:
        return read_service_error_response(exc)

    disposition = (
        "attachment" if content.media_type == "application/octet-stream" else "inline"
    )
    headers = {
        "Accept-Ranges": "bytes",
        "Cache-Control": "private, no-store",
        "Content-Disposition": _library_content_disposition(
            content.filename,
            disposition=disposition,
        ),
        "Cross-Origin-Resource-Policy": "same-origin",
        "ETag": content.etag,
        "X-Content-Type-Options": "nosniff",
    }
    if not_modified:
        return Response(status_code=304, headers=headers)
    if content.content_range is not None:
        headers["Content-Range"] = content.content_range
    headers["Content-Length"] = str(content.content_length)
    status_code = 206 if content.byte_range is not None else 200
    if request.method == "HEAD":
        return Response(
            status_code=status_code,
            media_type=content.media_type,
            headers=headers,
        )
    return StreamingResponse(
        _stream_library_original(content),
        status_code=status_code,
        media_type=content.media_type,
        headers=headers,
    )
