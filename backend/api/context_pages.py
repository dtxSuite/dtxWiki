"""Canonical Context page route family (P9.1).

Replaces three prior surfaces:

* ``/api/v1/pages*`` (``backend/api/pages.py``, deleted) -- the P8
  state-machine implementation (``PageService``), which this router now
  fronts directly under a workspace-scoped URL.
* the intermediate ``/api/v1/workspaces/{workspace_id}/context-pages*``
  collection/detail/draft/publish routes (``backend/api/read.py``, deleted)
  -- these called the pre-P8 ``ContextWriteService.write_draft``/
  ``update_draft``/``publish_draft`` title-upsert path, which MCP's
  ``write_draft``/``update_draft`` tools still use (P8.6, out of scope here)
  but which never had P8's editing/discarded state machine, editing_revision
  CAS, or idempotency ledger. Browser REST now always uses the P8 commands.
* ``ContextPageDetail`` (``backend/schemas/read.py``), which stays exactly as
  it was for MCP's ``read``/``read_target`` tool -- this router uses the new,
  richer ``backend.schemas.page.ContextPageDetail`` instead (a superset of
  ``PagePayload``), so MCP's existing output contract is untouched.

Every route here is workspace_id-first: ``page_id`` (and ``asset_id`` where
relevant) is independently verified to belong to the URL's ``workspace_id``
via ``backend.services.workspace_directory`` before anything else runs, and a
mismatch reads as a plain 404 -- the same "existence before role" contract
``backend.services.context_media_access.ContextMediaAccessPolicy`` already
documents. This check is NOT optional: unlike the old ``/pages/{page_id}``
routes (where ``workspace_id`` was only ever derived FROM ``page_id``, never
an independent caller input), a caller here supplies both, so nothing else in
``PageService`` guards against a caller naming a workspace they belong to
alongside a ``page_id`` that actually belongs to a different workspace.
"""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Path, Query, Request
from fastapi.responses import JSONResponse, Response

from backend.api.deps import RestActorDep, read_service_error_response
from backend.app.errors import build_rest_error_response
from backend.app.state import get_container_from_app
from backend.policy.auth import ActorContext
from backend.policy.rbac import (
    GrantReplicaMissingError,
    WorkspacePlaneUnavailableError,
    rebind_actor_to_workspace_access,
    require_workspace_role,
)
from backend.schemas.common import (
    EnvelopeWarning,
    RESTConflictErrorBody,
    RESTErrorBody,
    RESTResultEnvelope,
)
from backend.schemas.context_write import (
    CiteRequest,
    CiteResponse,
    ReferenceCommandRequest,
)
from backend.schemas.page import (
    PAGE_LIST_CURSOR_MAX_LENGTH,
    PAGE_LIST_CURSOR_PATTERN,
    PAGE_LIST_LIMIT_MAX,
    PAGE_SLUG_PATTERN,
    BeginContextEditRequest,
    BringInContextVersionRequest,
    ContextDraftListResponse,
    ContextMergeConflictBody,
    ContextMergePreviewRequest,
    ContextMergePreviewResponse,
    ContextPageCreateRequest,
    ContextPageDetail,
    ContextPageDetailResponse,
    ContextPageInspectorResponse,
    ContextPageWriteDetail,
    ContextPageWriteResponse,
    DiscardContextEditRequest,
    PageAutosaveRequest,
    PageBacklinkListResponse,
    PageInlineCommentCreateRequest,
    PageInlineCommentListResponse,
    PageInlineCommentResponse,
    PagePayload,
    PageRestoreRequest,
    PageTagListResponse,
    PageUpdateRequest,
    PageVersionDiffResponse,
    PageVersionListResponse,
    PublishPageRequest,
    PublishPageVersionRequest,
    SubmitContextEditRequest,
)
from backend.schemas.read import ContextPageListResponse
from backend.services.context_drafts import (
    count_drafts_in_review,
)
from backend.services.context_drafts import (
    list_context_drafts as list_saved_context_drafts,
)
from backend.services.lint import LintRegistry, LintStage
from backend.services.page_service import (
    PageConflictError,
    PageContextMediaError,
    PageNotFoundError,
    PagePublicExposureForbiddenError,
    PagePublicVersionConflictError,
    PageService,
    PageServiceError,
    PageValidationError,
    WorkspacePublicSharingDisabledError,
)
from backend.services.read_errors import ReadServiceError, RejectedByPolicyError
from backend.utils.request_markdown_memo import with_request_markdown_memo
from backend.utils.uuid import parse_uuid_or_none

router = APIRouter(
    prefix="/workspaces/{workspace_id}/context/pages", tags=["context-pages"]
)

REST_ERROR_RESPONSES = {
    401: {"model": RESTErrorBody},
    403: {"model": RESTErrorBody},
    404: {"model": RESTErrorBody},
    422: {"model": RESTErrorBody},
}
REST_WRITE_ERROR_RESPONSES = {
    **REST_ERROR_RESPONSES,
    409: {"model": RESTConflictErrorBody},
}


@router.get("", response_model=ContextPageListResponse, responses=REST_ERROR_RESPONSES)
def list_context_pages(
    request: Request,
    workspace_id: UUID,
    actor: RestActorDep,
    page_type: str | None = None,
    status: str | None = None,
    has_draft: bool | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: str | None = None,
):
    actor = _require_workspace_access(
        request, actor, workspace_id, required_role="viewer"
    )
    services = get_container_from_app(request).get_services()
    session_factory = get_container_from_app(request).db.session_for(workspace_id)
    try:
        with session_factory() as session:
            page = services.domain_read.list_context_pages(
                session=session,
                workspace_id=workspace_id,
                page_type=page_type,
                status=status,
                has_draft=has_draft,
                limit=limit,
                cursor=cursor,
                actor=actor,
            )
            return {
                "data": page.items,
                "next_cursor": page.next_cursor,
                "total": page.total,
                "has_more": page.has_more,
            }
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.get("/tags", response_model=PageTagListResponse, responses=REST_ERROR_RESPONSES)
def list_page_tags(
    request: Request,
    workspace_id: UUID,
    actor: RestActorDep,
    q: Annotated[str | None, Query(max_length=48)] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
):
    try:
        actor, page_service = _workspace_page_service(
            request, actor, workspace_id, required_role="viewer"
        )
        tags = page_service.list_tags(workspace_id, query=q, limit=limit, actor=actor)
        page_types = page_service.list_page_types(workspace_id, actor=actor)
    except PageServiceError as exc:
        return service_error_response(exc)
    return {"data": tags, "page_types": page_types}


@router.get(
    "/by-slug/{slug}",
    response_model=ContextPageDetailResponse,
    responses=REST_ERROR_RESPONSES,
)
def read_page_by_slug(
    request: Request,
    workspace_id: UUID,
    slug: Annotated[str, Path(min_length=1, max_length=64, pattern=PAGE_SLUG_PATTERN)],
    actor: RestActorDep,
):
    actor = _require_workspace_access(
        request, actor, workspace_id, required_role="viewer"
    )
    services = get_container_from_app(request).get_services()
    session_factory = get_container_from_app(request).db.session_for(workspace_id)
    page_service = PageService(
        session_factory,
        context_version_writer=services.context_version_writer,
        actor_context=actor,
        job_queue=services.job_queue,
        body_preparer=services.body_preparer,
        lint_registry=services.lint_registry,
        context_media_repository_factory=services.context_media_repository_factory,
        include_draft_destination=True,
    )
    try:
        with session_factory() as session:
            workspace_slug = services.workspace_directory.slug_by_workspace_id(
                session, workspace_id
            )
            if workspace_slug is None:
                raise PageNotFoundError("page not found")
            page, version, payload = page_service.resolve_page_for_detail(
                session, workspace_slug=workspace_slug, slug=slug, actor=actor
            )
            enrichment = services.domain_read.context_page_read_enrichment(
                session,
                workspace_id,
                page,
                version,
                actor,
                include_warnings=False,
                include_pending_review=True,
                include_inspector_counts=False,
            )
            summary = services.domain_read._context_page_summary(
                page, actor=actor, visible_version_id=payload.visible_version_id
            )
            detail = ContextPageDetail(
                **{
                    **payload.model_dump(),
                    "can_submit_for_review": payload._can_submit_for_review,
                    "draft_destination_node_id": _draft_destination(payload),
                    "latest_draft_version_id": summary.latest_draft_version_id,
                    "open_review_count": count_drafts_in_review(session, page, actor),
                    **enrichment,
                }
            )
    except PageServiceError as exc:
        return service_error_response(exc)
    return page_write_response(
        detail,
        write_operation=False,
        lint_registry=page_service.lint_registry,
    )


@router.post(
    "",
    status_code=201,
    response_model=ContextPageWriteResponse,
    responses=REST_WRITE_ERROR_RESPONSES,
)
def create_context_page(
    request: Request,
    workspace_id: UUID,
    request_body: ContextPageCreateRequest,
    actor: RestActorDep,
):
    services = get_container_from_app(request).get_services()
    try:
        actor, page_service = _workspace_page_service(
            request, actor, workspace_id, required_role="editor"
        )
        with page_service.session_factory() as session:
            workspace_slug = services.workspace_directory.slug_by_workspace_id(
                session, workspace_id
            )
            if workspace_slug is None:
                raise PageNotFoundError("workspace not found")
        page = page_service.create_page_first(
            workspace_slug=workspace_slug,
            title=request_body.title,
            body_md=request_body.body_md,
            page_type=request_body.page_type,
            tags=request_body.tags,
            aliases=request_body.aliases,
            actor_kind=actor.actor_kind,
            actor_id=actor.actor_id,
            actor_provenance=actor.provenance,
            placement_parent_node_id=request_body.placement_parent_node_id,
        )
    except PageServiceError as exc:
        return service_error_response(exc)
    except ReadServiceError as exc:
        return read_service_error_response(exc)
    return page_write_response(
        _to_detail(page), lint_registry=page_service.lint_registry
    )


@router.post(
    "/{page_id}/references",
    response_model=CiteResponse,
    responses=REST_WRITE_ERROR_RESPONSES,
)
def update_context_references(
    request: Request,
    workspace_id: UUID,
    page_id: UUID,
    request_body: ReferenceCommandRequest,
    actor: RestActorDep,
):
    services = get_container_from_app(request).get_services()
    try:
        actor, page_service = _workspace_page_service(
            request, actor, workspace_id, required_role="editor"
        )
        with page_service.session_factory.begin() as session:
            data = services.citation.cite(
                session=session,
                workspace_id=workspace_id,
                request=CiteRequest(page_id=page_id, **request_body.model_dump()),
                actor=actor,
                page_service=page_service,
                include_references=True,
            )
    except PageServiceError as exc:
        return service_error_response(exc)
    except ReadServiceError as exc:
        return read_service_error_response(exc)
    return {"data": data}


@router.get(
    "/{page_id}",
    response_model=ContextPageDetailResponse,
    responses=REST_ERROR_RESPONSES,
)
@with_request_markdown_memo
def get_context_page(
    request: Request,
    workspace_id: UUID,
    page_id: UUID,
    actor: RestActorDep,
    version_id: UUID | None = None,
    for_edit: Annotated[
        bool,
        Query(
            description=(
                "Read the shared draft in the current published version's "
                "slot, or the published version when the slot is empty."
            )
        ),
    ] = False,
    start_from: Annotated[
        UUID | None,
        Query(description="With for_edit, select the slot of this commit instead."),
    ] = None,
):
    services = get_container_from_app(request).get_services()
    try:
        actor, page_service = _workspace_page_service(
            request, actor, workspace_id, required_role="viewer"
        )
        with page_service.session_factory() as session:
            page, version, payload = page_service.resolve_page_for_detail(
                session,
                page_id=page_id,
                version_id=version_id,
                actor=actor,
                for_edit=for_edit,
                start_from=start_from,
            )
            enrichment = services.domain_read.context_page_read_enrichment(
                session,
                workspace_id,
                page,
                version,
                actor,
                include_warnings=False,
                include_pending_review=True,
                include_inspector_counts=False,
                include_references=False,
            )
            latest_draft_version_id = services.domain_read._context_page_summary(
                page, actor=actor, visible_version_id=payload.visible_version_id
            ).latest_draft_version_id
            open_review_count = count_drafts_in_review(session, page, actor)
    except PageServiceError as exc:
        return service_error_response(exc)
    detail = ContextPageDetail(
        **{
            **payload.model_dump(),
            "can_submit_for_review": payload._can_submit_for_review,
            "draft_destination_node_id": _draft_destination(payload),
            "latest_draft_version_id": latest_draft_version_id,
            "open_review_count": open_review_count,
            **enrichment,
        }
    )
    return page_write_response(
        detail, write_operation=False, lint_registry=page_service.lint_registry
    )


@router.get(
    "/{page_id}/inspector",
    response_model=ContextPageInspectorResponse,
    responses=REST_ERROR_RESPONSES,
)
@with_request_markdown_memo
def get_context_page_inspector(
    request: Request,
    workspace_id: UUID,
    page_id: UUID,
    actor: RestActorDep,
    section: Literal["summary", "backlinks"],
    version_id: UUID | None = None,
):
    services = get_container_from_app(request).get_services()
    try:
        actor, page_service = _workspace_page_service(
            request, actor, workspace_id, required_role="viewer"
        )
        with page_service.session_factory() as session:
            page, version = page_service.resolve_page_version_for_read(
                session, page_id=page_id, version_id=version_id, actor=actor
            )
            data = services.domain_read.context_page_inspector(
                session, workspace_id, page, version, actor, section=section
            )
    except PageServiceError as exc:
        return service_error_response(exc)
    return {"data": data}


@router.get(
    "/{page_id}/backlinks",
    response_model=PageBacklinkListResponse,
    responses=REST_ERROR_RESPONSES,
)
def list_page_backlinks(
    request: Request,
    workspace_id: UUID,
    page_id: UUID,
    actor: RestActorDep,
    limit: Annotated[int, Query(ge=1, le=PAGE_LIST_LIMIT_MAX)] = 50,
):
    try:
        actor, page_service = _workspace_page_service(
            request, actor, workspace_id, required_role="viewer"
        )
        backlinks = page_service.list_backlinks(
            page_id=page_id, actor=actor, limit=limit
        )
    except PageServiceError as exc:
        return service_error_response(exc)
    return {"data": backlinks}


@router.get(
    "/{page_id}/drafts",
    response_model=ContextDraftListResponse,
    responses=REST_ERROR_RESPONSES,
)
def list_context_drafts(
    request: Request,
    workspace_id: UUID,
    page_id: UUID,
    actor: RestActorDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 5,
    cursor: Annotated[str | None, Query(max_length=2048)] = None,
):
    try:
        actor, page_service = _workspace_page_service(
            request, actor, workspace_id, required_role="viewer"
        )
        with page_service.session_factory() as session:
            data = list_saved_context_drafts(
                session,
                workspace_id=workspace_id,
                page_id=page_id,
                actor=actor,
                limit=limit,
                cursor=cursor,
            )
    except PageServiceError as exc:
        return service_error_response(exc)
    except ReadServiceError as exc:
        return read_service_error_response(exc)
    return {"data": data}


@router.get(
    "/{page_id}/versions",
    response_model=PageVersionListResponse,
    responses=REST_ERROR_RESPONSES,
)
def list_page_versions(
    request: Request,
    workspace_id: UUID,
    page_id: UUID,
    actor: RestActorDep,
    limit: Annotated[int, Query(ge=1, le=PAGE_LIST_LIMIT_MAX)] = 50,
    cursor: Annotated[
        str | None,
        Query(
            min_length=1,
            max_length=PAGE_LIST_CURSOR_MAX_LENGTH,
            pattern=PAGE_LIST_CURSOR_PATTERN,
        ),
    ] = None,
):
    try:
        actor, page_service = _workspace_page_service(
            request, actor, workspace_id, required_role="viewer"
        )
        result = page_service.list_versions(
            page_id=page_id, limit=limit, cursor=cursor, actor=actor
        )
    except PageServiceError as exc:
        return service_error_response(exc)
    return {"data": result.versions, "next_cursor": result.next_cursor}


@router.post(
    "/{page_id}/versions/{version_id}/publish",
    response_model=ContextPageWriteResponse,
    responses=REST_WRITE_ERROR_RESPONSES,
)
def publish_page_version(
    request: Request,
    workspace_id: UUID,
    page_id: UUID,
    version_id: UUID,
    request_body: PublishPageVersionRequest,
    actor: RestActorDep,
):
    try:
        actor, page_service = _workspace_page_service(
            request, actor, workspace_id, required_role="editor"
        )
        result = page_service.publish_draft(
            workspace_id=workspace_id,
            page_id=page_id,
            version_id=version_id,
            reason=request_body.reason,
            publish_despite_findings=request_body.publish_despite_findings,
            actor_kind=actor.actor_kind,
            actor_id=actor.actor_id,
            actor_provenance=actor.provenance,
            expected_content_hash=request_body.expected_content_hash,
            expected_references_hash=request_body.expected_references_hash,
            expected_editing_revision=request_body.expected_editing_revision,
            expected_published_version_id=request_body.expected_published_version_id,
            result_hash=request_body.result_hash,
            result_body_md=request_body.result_body_md,
            result_page_metadata=(
                request_body.result_page_metadata.model_dump(
                    mode="json", exclude_unset=True
                )
                if request_body.result_page_metadata is not None
                else None
            ),
            on_conflict=request_body.on_conflict,
            idempotency_key=request_body.idempotency_key,
            # An explicit null is a claim too: the caller showed no review.
            expected_review=(
                (request_body.expected_review_item_id,)
                if "expected_review_item_id" in request_body.model_fields_set
                else None
            ),
        )
    except PageServiceError as exc:
        return service_error_response(exc)
    except ReadServiceError as exc:
        return read_service_error_response(exc)
    return page_write_response(
        _to_detail(result.page),
        published_findings=result.findings,
        lint_registry=page_service.lint_registry,
    )


@router.get(
    "/{page_id}/diff",
    response_model=PageVersionDiffResponse,
    responses=REST_ERROR_RESPONSES,
)
def diff_page_versions(
    request: Request,
    workspace_id: UUID,
    page_id: UUID,
    to_version_id: UUID,
    actor: RestActorDep,
    from_version_id: UUID | None = None,
    baseline: Literal["empty", "publish_result"] | None = None,
):
    try:
        actor, page_service = _workspace_page_service(
            request, actor, workspace_id, required_role="viewer"
        )
        diff = page_service.diff_versions(
            page_id=page_id,
            from_version_id=from_version_id,
            to_version_id=to_version_id,
            baseline=baseline,
            actor=actor,
        )
    except PageServiceError as exc:
        return service_error_response(exc)
    return {"data": diff}


@router.get(
    "/{page_id}/comments",
    response_model=PageInlineCommentListResponse,
    responses=REST_ERROR_RESPONSES,
)
def list_page_inline_comments(
    request: Request,
    workspace_id: UUID,
    page_id: UUID,
    actor: RestActorDep,
    limit: Annotated[int, Query(ge=1, le=PAGE_LIST_LIMIT_MAX)] = 50,
):
    try:
        actor, page_service = _workspace_page_service(
            request, actor, workspace_id, required_role="viewer"
        )
        comments = page_service.list_inline_comments(
            page_id=page_id, limit=limit, actor=actor
        )
    except PageServiceError as exc:
        return service_error_response(exc)
    return {"data": comments}


@router.post(
    "/{page_id}/comments",
    status_code=201,
    response_model=PageInlineCommentResponse,
    responses=REST_WRITE_ERROR_RESPONSES,
)
def create_page_inline_comment(
    request: Request,
    workspace_id: UUID,
    page_id: UUID,
    request_body: PageInlineCommentCreateRequest,
    actor: RestActorDep,
):
    try:
        actor, page_service = _workspace_page_service(
            request, actor, workspace_id, required_role="editor"
        )
        comment = page_service.create_inline_comment(
            page_id=page_id,
            note=request_body.note,
            anchor=request_body.anchor,
            actor_kind=actor.actor_kind,
            actor_id=actor.actor_id,
            actor_provenance=actor.provenance,
        )
    except PageServiceError as exc:
        return service_error_response(exc)
    return {"data": comment}


@router.post(
    "/{page_id}/begin-edit",
    response_model=ContextPageWriteResponse,
    responses=REST_WRITE_ERROR_RESPONSES,
)
def begin_context_edit(
    request: Request,
    workspace_id: UUID,
    page_id: UUID,
    request_body: BeginContextEditRequest,
    actor: RestActorDep,
):
    """Return an editing basis. The first actual write creates a draft if needed."""

    try:
        actor, page_service = _workspace_page_service(
            request, actor, workspace_id, required_role="editor"
        )
        page = page_service.begin_context_edit(
            page_id=page_id,
            workspace_id=workspace_id,
            actor_kind=actor.actor_kind,
            actor_id=actor.actor_id,
            actor_provenance=actor.provenance,
            idempotency_key=request_body.idempotency_key,
            from_version_id=request_body.from_version_id,
            on_conflict=request_body.on_conflict,
            base_version_id=request_body.base_version_id,
            base_content_hash=request_body.base_content_hash,
            retry_only=request_body.retry_only,
        )
    except PageServiceError as exc:
        return service_error_response(exc)
    except ReadServiceError as exc:
        return read_service_error_response(exc)
    return page_write_response(
        _to_detail(page), lint_registry=page_service.lint_registry
    )


@router.post(
    "/{page_id}/submit-for-review",
    response_model=ContextPageWriteResponse,
    responses=REST_WRITE_ERROR_RESPONSES,
)
def submit_context_edit_for_review(
    request: Request,
    workspace_id: UUID,
    page_id: UUID,
    request_body: SubmitContextEditRequest,
    actor: RestActorDep,
):
    """Submit a draft for review."""

    try:
        actor, page_service = _workspace_page_service(
            request, actor, workspace_id, required_role="editor"
        )
        page = page_service.submit_context_edit_for_review(
            page_id=page_id,
            version_id=request_body.version_id,
            workspace_id=workspace_id,
            actor_kind=actor.actor_kind,
            actor_id=actor.actor_id,
            actor_provenance=actor.provenance,
            expected_editing_revision=request_body.expected_editing_revision,
            idempotency_key=request_body.idempotency_key,
            reason=request_body.reason,
            retry_only=request_body.retry_only,
            feedback_id=request_body.feedback_id,
        )
    except PageServiceError as exc:
        return service_error_response(exc)
    except ReadServiceError as exc:
        return read_service_error_response(exc)
    return page_write_response(
        _to_detail(page), lint_registry=page_service.lint_registry
    )


@router.post(
    "/{page_id}/discard-edit",
    status_code=204,
    responses=REST_WRITE_ERROR_RESPONSES,
)
def discard_context_edit(
    request: Request,
    workspace_id: UUID,
    page_id: UUID,
    request_body: DiscardContextEditRequest,
    actor: RestActorDep,
):
    """Discard an open draft (terminal, not a hard-delete)."""

    try:
        actor, page_service = _workspace_page_service(
            request, actor, workspace_id, required_role="editor"
        )
        page_service.discard_context_edit(
            page_id=page_id,
            version_id=request_body.version_id,
            workspace_id=workspace_id,
            actor_kind=actor.actor_kind,
            actor_id=actor.actor_id,
            idempotency_key=request_body.idempotency_key,
            retry_only=request_body.retry_only,
        )
    except PageServiceError as exc:
        return service_error_response(exc)
    except ReadServiceError as exc:
        return read_service_error_response(exc)
    # No body: a 204 that carries `null` fails at the HTTP server after the
    # discard has committed.
    return Response(status_code=204)


@router.post(
    "/{page_id}/restore",
    response_model=ContextPageWriteResponse,
    responses=REST_WRITE_ERROR_RESPONSES,
)
def restore_page_version(
    request: Request,
    workspace_id: UUID,
    page_id: UUID,
    request_body: PageRestoreRequest,
    actor: RestActorDep,
):
    try:
        actor, page_service = _workspace_page_service(
            request, actor, workspace_id, required_role="editor"
        )
        # Restoring FROM a version this actor cannot otherwise see (a draft
        # without draft access) must not be a back door to it -- reuse
        # read_page's own explicit-version visibility gate rather than letting
        # restore_version's bare page-scoped id lookup skip it.
        page_service.read_page(
            page_id=page_id, version_id=request_body.version_id, actor=actor
        )
        page = page_service.restore_version(
            page_id=page_id,
            version_id=request_body.version_id,
            actor_kind=actor.actor_kind,
            actor_id=actor.actor_id,
            actor_provenance=actor.provenance,
        )
    except PageServiceError as exc:
        return service_error_response(exc)
    return page_write_response(
        _to_detail(page), lint_registry=page_service.lint_registry
    )


@router.post(
    "/{page_id}/publish",
    response_model=ContextPageWriteResponse,
    responses=REST_WRITE_ERROR_RESPONSES,
)
def set_page_public(
    request: Request,
    workspace_id: UUID,
    page_id: UUID,
    request_body: PublishPageRequest,
    actor: RestActorDep,
):
    # Editor+ is the route floor. The service strengthens non-public Workspace
    # exposure to Owner + browser provenance + exact-version acknowledgement.
    try:
        actor, page_service = _workspace_page_service(
            request, actor, workspace_id, required_role="editor"
        )
        page = page_service.set_page_public(
            page_id=page_id,
            is_public=request_body.is_public,
            actor_kind=actor.actor_kind,
            actor_id=actor.actor_id,
            actor_role=actor.workspace_role,
            actor_provenance=actor.provenance,
            acknowledge_public_exposure=request_body.acknowledge_public_exposure,
            expected_published_version_id=request_body.expected_published_version_id,
        )
    except PageServiceError as exc:
        return service_error_response(exc)
    return page_write_response(
        _to_detail(page), lint_registry=page_service.lint_registry
    )


@router.patch(
    "/{page_id}",
    response_model=ContextPageWriteResponse,
    responses=REST_WRITE_ERROR_RESPONSES,
    description=(
        "PATCH, update_context_edit and patch_context_edit only save to a draft. "
        "To publish, explicitly request review, or preview the merge and then publish. "
        "PATCH requires expected_editing_revision when the base is an open draft."
    ),
)
def update_page(
    request: Request,
    workspace_id: UUID,
    page_id: UUID,
    request_body: PageUpdateRequest,
    actor: RestActorDep,
):
    try:
        actor, page_service = _workspace_page_service(
            request, actor, workspace_id, required_role="editor"
        )
        page = page_service.update_page(
            page_id=page_id,
            title=request_body.title,
            body_md=request_body.body_md,
            page_type=request_body.page_type,
            tags=request_body.tags,
            aliases=request_body.aliases,
            actor_kind=actor.actor_kind,
            actor_id=actor.actor_id,
            actor_provenance=actor.provenance,
            base_version_id=request_body.base_version_id,
            base_content_hash=request_body.base_content_hash,
            expected_editing_revision=request_body.expected_editing_revision,
            destination_node_id=request_body.destination_node_id,
            start_from_version_id=request_body.start_from_version_id,
        )
    except PageServiceError as exc:
        return service_error_response(exc)
    except ReadServiceError as exc:
        return read_service_error_response(exc)
    return page_write_response(
        _to_detail(page), lint_registry=page_service.lint_registry
    )


@router.post(
    "/{page_id}/autosave",
    response_model=ContextPageWriteResponse,
    responses={
        **REST_WRITE_ERROR_RESPONSES,
        409: {"model": RESTConflictErrorBody | ContextMergeConflictBody},
    },
)
def autosave_page(
    request: Request,
    workspace_id: UUID,
    page_id: UUID,
    request_body: PageAutosaveRequest,
    actor: RestActorDep,
):
    try:
        actor, page_service = _workspace_page_service(
            request, actor, workspace_id, required_role="editor"
        )
        page = page_service.autosave_page(
            page_id=page_id,
            version_id=request_body.version_id,
            base_snapshot=request_body.base_snapshot.model_dump()
            if request_body.base_snapshot
            else None,
            on_conflict=request_body.on_conflict,
            workspace_id=workspace_id,
            title=request_body.title,
            body_md=request_body.body_md,
            page_type=request_body.page_type,
            tags=request_body.tags,
            aliases=request_body.aliases,
            actor_kind=actor.actor_kind,
            actor_id=actor.actor_id,
            base_version_id=request_body.base_version_id,
            base_content_hash=request_body.base_content_hash,
            actor_provenance=actor.provenance,
            idempotency_key=request_body.idempotency_key,
            expected_editing_revision=request_body.expected_editing_revision,
            session_version_id=request_body.session_version_id,
            on_stale=request_body.on_stale,
            destination_node_id=request_body.destination_node_id,
            retry_only=request_body.retry_only,
            start_from_version_id=request_body.start_from_version_id,
        )
    except PageServiceError as exc:
        return service_error_response(exc)
    except ReadServiceError as exc:
        return read_service_error_response(exc)
    return page_write_response(
        _to_detail(page), lint_registry=page_service.lint_registry
    )


def _draft_destination(page: PagePayload) -> UUID | None:
    if not page._has_draft_destination:
        return None
    return parse_uuid_or_none(page.page_metadata.get("placement_parent_node_id"))


def _to_detail(page: PagePayload) -> ContextPageWriteDetail:
    """Wrap a write command's ``PagePayload`` without draft discovery metadata.

    Deliberately does not run ``context_page_read_enrichment`` (tree
    placement, backlinks, reconciliation availability, pending review): that
    projection needs its own page/version read and is only computed for the
    dedicated detail routes. The draft destination is computed from the
    response version's metadata and publication baseline for both reads and writes.
    """

    return ContextPageWriteDetail(
        **page.model_dump(),
        can_submit_for_review=page._can_submit_for_review,
        draft_destination_node_id=_draft_destination(page),
    )


def page_write_response(
    page: ContextPageWriteDetail,
    *,
    published_findings=None,
    write_operation: bool = True,
    lint_registry: LintRegistry | None = None,
) -> dict:
    """Wrap a page with operation-accurate warnings for unpublished content."""
    warnings = []
    registry = lint_registry if lint_registry is not None else LintRegistry.builtin()
    for reason in page.publish_blocked_reasons:
        rule = registry.rule(reason.code)
        if rule is not None and LintStage.PUBLISH_FLOOR in rule.stages:
            message = (
                f"Saved as a draft, not published. {reason.message}"
                if write_operation
                else f"This draft is not published. {reason.message}"
            )
            warnings.append(
                EnvelopeWarning(code="lint_publish_blocked", message=message)
            )
        else:
            warnings.append(
                EnvelopeWarning(code="draft_unpublished", message=reason.message)
            )
    warnings.extend(
        EnvelopeWarning(
            code="published_with_findings",
            message=f"Published despite a format finding. {finding.message}",
        )
        for finding in published_findings or []
    )
    if not warnings:
        return {"data": page}
    return {
        "envelope": RESTResultEnvelope(
            result_status="partial" if write_operation else "succeeded",
            warnings=warnings,
        ),
        "data": page,
    }


def _require_workspace_access(
    request: Request,
    actor: ActorContext,
    workspace_id: UUID,
    *,
    required_role: str,
) -> ActorContext:
    container = get_container_from_app(request)
    control_factory = container.db.control_session_factory()
    try:
        with control_factory() as session:
            access = require_workspace_role(
                session=session,
                actor=actor,
                workspace_id=workspace_id,
                required_role=required_role,
                workspace_session_factory=container.db.session_for(workspace_id),
            )
    except (WorkspacePlaneUnavailableError, GrantReplicaMissingError) as exc:
        # D-01v3-e/D-01v3-b: previously uncaught here (neither is a
        # RejectedByPolicyError, deliberately -- see rbac.py) and would have
        # fallen through to a generic 500 identical to a real bug.
        raise HTTPException(
            status_code=503,
            detail={
                "error_code": exc.error_code,
                "message": str(exc),
            },
        ) from exc
    except RejectedByPolicyError as exc:
        raise HTTPException(
            status_code=403,
            detail={
                "error_code": exc.error_code,
                "message": str(exc) or "workspace access denied",
            },
        ) from exc
    return rebind_actor_to_workspace_access(actor, access)


def _workspace_page_service(
    request: Request,
    actor: ActorContext,
    workspace_id: UUID,
    *,
    required_role: str,
    page_id: UUID | None = None,
) -> tuple[ActorContext, PageService]:
    """Verify ``page_id`` truly belongs to ``workspace_id`` (not merely that
    the actor has ``required_role`` on *some* workspace named in the URL),
    then build a ``PageService`` bound to that workspace's session.

    ``page_id`` is read from the route's own path parameters when omitted
    (every route below names its path param ``page_id``); passing it
    explicitly is only needed where FastAPI cannot infer it.
    """

    container = get_container_from_app(request)
    services = container.get_services()
    control_factory = container.db.control_session_factory()
    resolved_page_id = (
        page_id if page_id is not None else request.path_params.get("page_id")
    )
    try:
        with control_factory() as session:
            if resolved_page_id is not None:
                true_workspace_id = (
                    services.workspace_directory.workspace_id_by_context_page(
                        session, UUID(str(resolved_page_id))
                    )
                )
                if true_workspace_id is None or true_workspace_id != workspace_id:
                    raise PageNotFoundError("page not found")
            access = require_workspace_role(
                session=session,
                actor=actor,
                workspace_id=workspace_id,
                required_role=required_role,
                workspace_session_factory=container.db.session_for(workspace_id),
            )
    except (WorkspacePlaneUnavailableError, GrantReplicaMissingError) as exc:
        # D-01v3-e/D-01v3-b: previously uncaught here (neither is a
        # RejectedByPolicyError, deliberately -- see rbac.py) and would have
        # fallen through to a generic 500 identical to a real bug.
        raise HTTPException(
            status_code=503,
            detail={
                "error_code": exc.error_code,
                "message": str(exc),
            },
        ) from exc
    except RejectedByPolicyError as exc:
        raise_page_policy_error(exc)
    scoped_actor = rebind_actor_to_workspace_access(actor, access)
    return (
        scoped_actor,
        PageService(
            container.db.session_for(workspace_id),
            context_version_writer=services.context_version_writer,
            actor_context=scoped_actor,
            job_queue=services.job_queue,
            body_preparer=services.body_preparer,
            lint_registry=services.lint_registry,
            context_media_repository_factory=services.context_media_repository_factory,
            include_draft_destination=True,
        ),
    )


def raise_page_policy_error(exc: ReadServiceError) -> None:
    if not isinstance(exc, RejectedByPolicyError):
        raise exc
    if exc.error_code in {
        "workspace_membership_missing",
        "token_workspace_denied",
        "mcp_client_workspace_denied",
    }:
        raise PageNotFoundError("page not found") from exc
    raise HTTPException(
        status_code=403,
        detail={
            "error_code": exc.error_code,
            "message": str(exc) or "workspace access denied",
        },
    ) from exc


def service_error_response(exc: PageServiceError) -> JSONResponse:
    status_code = status_code_for_error(exc)
    body_model = None
    extra = None
    if isinstance(exc, PageConflictError):
        extra = {
            "server_version_id": exc.server_version_id,
            "server_content_hash": exc.server_content_hash,
            "server_editing_revision": exc.server_editing_revision,
        }
        if exc.error_code == "context_draft_closed":
            extra["closed_reason"] = exc.closed_reason
        if exc.combined_into_version_id is not None:
            extra["combined_into_version_id"] = exc.combined_into_version_id
        if exc.merge_preview is not None:
            body_model = ContextMergeConflictBody
            extra.update(
                server_snapshot=exc.server_snapshot,
                merge_preview=exc.merge_preview,
            )
    if isinstance(exc, PagePublicVersionConflictError):
        extra = {
            "server_version_id": (
                str(exc.current_published_version_id)
                if exc.current_published_version_id is not None
                else None
            )
        }
    if isinstance(exc, PageContextMediaError) and exc.page_id is not None:
        extra = {"page_id": str(exc.page_id)}
    return build_rest_error_response(
        error_code=exc.error_code,
        message=str(exc) or exc.error_code,
        status_code=status_code,
        extra=extra,
        body_model=body_model,
    )


def status_code_for_error(exc: PageServiceError) -> int:
    if exc.error_code in {"context_repository_unavailable", "context_repository_busy"}:
        return 503
    if exc.error_code == "context_format_unsupported":
        return 422
    if isinstance(exc, PageNotFoundError):
        return 404
    if isinstance(exc, PageConflictError):
        return 409
    if isinstance(exc, PagePublicVersionConflictError):
        return 409
    if isinstance(exc, PageContextMediaError) and exc.error_code in {
        "legacy_media_cutover_conflict",
        "media_editing_not_open",
    }:
        return 409
    if isinstance(exc, PagePublicExposureForbiddenError):
        return 403
    if isinstance(exc, WorkspacePublicSharingDisabledError):
        return 409
    if isinstance(exc, PageValidationError):
        return 422
    return 500


@router.post(
    "/{page_id}/merge-preview",
    response_model=ContextMergePreviewResponse,
    responses=REST_WRITE_ERROR_RESPONSES,
)
def preview_context_merge(
    request: Request,
    workspace_id: UUID,
    page_id: UUID,
    request_body: ContextMergePreviewRequest,
    actor: RestActorDep,
):
    try:
        actor, service = _workspace_page_service(
            request, actor, workspace_id, required_role="editor"
        )
        return {
            "data": service.preview_context_merge(
                page_id=page_id,
                version_id=request_body.version_id,
                workspace_id=workspace_id,
                on_conflict=request_body.on_conflict,
                body_md=request_body.body_md,
                page_metadata=request_body.page_metadata,
                commit_version_id=request_body.commit_version_id,
                purpose=request_body.purpose,
                for_bring_in=request_body.for_bring_in,
                start_from_version_id=request_body.start_from_version_id,
                combine_diff=request_body.combine_diff,
                actor_kind=actor.actor_kind,
                actor_id=actor.actor_id,
                actor_provenance=actor.provenance,
                rest=True,
            )
        }
    except PageServiceError as exc:
        return service_error_response(exc)
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.post(
    "/{page_id}/bring-in",
    response_model=ContextPageWriteResponse,
    responses=REST_WRITE_ERROR_RESPONSES,
)
def bring_in_context_version(
    request: Request,
    workspace_id: UUID,
    page_id: UUID,
    request_body: BringInContextVersionRequest,
    actor: RestActorDep,
):
    try:
        actor, service = _workspace_page_service(
            request, actor, workspace_id, required_role="editor"
        )
        page = service.bring_in_context_version(
            page_id=page_id,
            version_id=request_body.version_id,
            workspace_id=workspace_id,
            commit_version_id=request_body.commit_version_id,
            start_from_version_id=request_body.start_from_version_id,
            expected_editing_revision=request_body.expected_editing_revision,
            idempotency_key=request_body.idempotency_key,
            on_conflict=request_body.on_conflict,
            result_hash=request_body.result_hash,
            confirmation_hash=request_body.confirmation_hash,
            result_body_md=request_body.result_body_md,
            result_page_metadata=(
                request_body.result_page_metadata.model_dump(exclude_unset=True)
                if request_body.result_page_metadata is not None
                else None
            ),
            actor_kind=actor.actor_kind,
            actor_id=actor.actor_id,
            actor_provenance=actor.provenance,
            retry_only=request_body.retry_only,
        )
        return page_write_response(
            _to_detail(page), lint_registry=service.lint_registry
        )
    except PageServiceError as exc:
        return service_error_response(exc)
    except ReadServiceError as exc:
        return read_service_error_response(exc)
