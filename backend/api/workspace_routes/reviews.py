import json
from dataclasses import replace
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Query, Request
from fastapi.responses import JSONResponse

from backend.api.deps import (
    RestActorDep,
    ServicesDep,
    WorkspaceAdminAccessDep,
    WorkspaceEditorAccessDep,
    WorkspaceSessionFactoryDep,
    WorkspaceViewerAccessDep,
    read_service_error_response,
)
from backend.api.rest_responses import REST_ERROR_RESPONSES
from backend.api.workspace_routes.common import create_workspace_router
from backend.app.errors import build_rest_error_response
from backend.app.state import get_container_from_app
from backend.policy.rbac import role_allows
from backend.schemas.common import RESTErrorBody
from backend.schemas.context_write import (
    ReviewAutoApprovalSweepResponse,
    ReviewBulkDecisionRequest,
    ReviewBulkDecisionResponse,
    ReviewCountsResponse,
    ReviewDecisionRecentListResponse,
    ReviewDecisionRequest,
    ReviewItemListResponse,
    ReviewItemResponse,
    ReviewSelectionLimitErrorBody,
    ReviewSelectionRequest,
    ReviewSelectionResponse,
)
from backend.services.read_errors import ReadServiceError, ReadValidationError
from backend.services.review_selection_service import (
    ReviewSelectionError,
    ReviewSelectionLimitError,
    ReviewSelectionService,
    order_newest_candidates_first,
)

router = create_workspace_router()


@router.get(
    "/{workspace_id}/reviews",
    response_model=ReviewItemListResponse,
    responses=REST_ERROR_RESPONSES,
)
def list_reviews(
    svc: ServicesDep,
    workspace_id: UUID,
    actor: RestActorDep,
    access: WorkspaceViewerAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
    status: str | None = None,
    risk_level: str | None = None,
    scope: Literal["to_me", "from_me", "all"] = "all",
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: str | None = None,
    target_page_id: UUID | None = None,
    include_deferred_reconciliations: bool = False,
):
    try:
        with session_factory.begin() as session:
            # Sub-editor roles only ever see their personal queue, never the
            # workspace-wide review state — a client-supplied scope="all" is
            # clamped to to_me for viewers (Codex #6).
            effective_scope = scope
            if scope == "all" and not role_allows(access.role, "editor"):
                effective_scope = "to_me"
            return {
                "data": svc.review.list_reviews(
                    session=session,
                    workspace_id=workspace_id,
                    status=status,
                    risk_level=risk_level,
                    limit=limit,
                    cursor=cursor,
                    target_page_id=target_page_id,
                    include_deferred_reconciliations=(include_deferred_reconciliations),
                    # Principal is server-derived from the authenticated actor,
                    # never client-supplied (Risk 2 / F1). to_me/from_me need a
                    # concrete user; non-user actors (mcp_client/system) have
                    # user_id None, so the scope predicate is simply inert.
                    audience_for=actor.user_id,
                    scope=effective_scope,
                    actor_role=access.role,
                    actor=actor,
                )
            }
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.get(
    "/{workspace_id}/reviews/counts",
    response_model=ReviewCountsResponse,
    responses=REST_ERROR_RESPONSES,
)
def count_reviews(
    svc: ServicesDep,
    workspace_id: UUID,
    actor: RestActorDep,
    access: WorkspaceViewerAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
    risk_level: str | None = None,
):
    try:
        with session_factory.begin() as session:
            return {
                "data": svc.review.count_reviews(
                    session=session,
                    workspace_id=workspace_id,
                    risk_level=risk_level,
                    audience_for=actor.user_id,
                    actor_role=access.role,
                )
            }
    except ReadServiceError as exc:
        return read_service_error_response(exc)


def _review_selection_error_response(exc: ReviewSelectionError) -> JSONResponse:
    response = build_rest_error_response(
        error_code=exc.error_code,
        message=str(exc),
        status_code=exc.status_code,
    )
    payload = json.loads(response.body)
    if exc.status_code == 409:
        payload["envelope"]["result_status"] = "conflict"
        return JSONResponse(status_code=409, content=payload)
    if isinstance(exc, ReviewSelectionLimitError):
        payload["details"] = {"total": exc.total, "limit": exc.limit}
        return JSONResponse(
            status_code=exc.status_code,
            content=ReviewSelectionLimitErrorBody.model_validate(payload).model_dump(
                mode="json"
            ),
        )
    return response


@router.post(
    "/{workspace_id}/reviews/selection",
    response_model=ReviewSelectionResponse,
    responses={
        **REST_ERROR_RESPONSES,
        422: {"model": ReviewSelectionLimitErrorBody | RESTErrorBody},
    },
)
def create_review_selection(
    http_request: Request,
    svc: ServicesDep,
    workspace_id: UUID,
    request_body: ReviewSelectionRequest,
    actor: RestActorDep,
    access: WorkspaceEditorAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
):
    selection = ReviewSelectionService(
        svc.review,
        get_container_from_app(http_request).settings.effective_session_secret,
    )
    try:
        with session_factory() as session:
            return {
                "data": selection.create(
                    session,
                    workspace_id,
                    request_body,
                    actor=actor,
                    actor_role=access.role,
                )
            }
    except ReviewSelectionError as exc:
        return _review_selection_error_response(exc)
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.post(
    "/{workspace_id}/reviews/decide-bulk",
    response_model=ReviewBulkDecisionResponse,
    responses={
        **REST_ERROR_RESPONSES,
        422: {"model": ReviewSelectionLimitErrorBody | RESTErrorBody},
    },
)
def decide_reviews_bulk(
    http_request: Request,
    svc: ServicesDep,
    workspace_id: UUID,
    request_body: ReviewBulkDecisionRequest,
    actor: RestActorDep,
    access: WorkspaceEditorAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
):
    if request_body.selection_token is not None:
        selection = ReviewSelectionService(
            svc.review,
            get_container_from_app(http_request).settings.effective_session_secret,
        )
        try:
            return {
                "data": selection.execute(
                    session_factory,
                    workspace_id,
                    request_body.selection_token,
                    actor=actor,
                    actor_role=access.role,
                    batch_limit=request_body.batch_limit,
                    dry_run=request_body.dry_run,
                )
            }
        except ReviewSelectionError as exc:
            return _review_selection_error_response(exc)
        except ReadServiceError as exc:
            return read_service_error_response(exc)
    try:
        with session_factory() as session:
            if request_body.review_item_ids is not None:
                target_ids = request_body.review_item_ids
            else:
                filters = request_body.filters
                if filters is not None and filters.target_page_id is not None:
                    selection = ReviewSelectionService(
                        svc.review,
                        get_container_from_app(
                            http_request
                        ).settings.effective_session_secret,
                    )
                    target_ids = selection.target_ids(
                        session,
                        workspace_id,
                        ReviewSelectionRequest(filters=filters),
                        actor,
                        access.role,
                    )
                else:
                    target_ids = svc.review.bulk_review_ids(
                        session=session,
                        workspace_id=workspace_id,
                        status=filters.status if filters else None,
                        risk_level=filters.risk_level if filters else None,
                        audience_for=actor.user_id,
                        scope=filters.scope if filters else "all",
                        actor_user_id=actor.user_id,
                        actor_role=access.role,
                    )
            # A page's newest selected draft is approved first; its earlier
            # drafts are then settled with it instead of published in turn.
            target_ids = order_newest_candidates_first(
                session, workspace_id, list(target_ids)
            )
    except ReviewSelectionError as exc:
        return _review_selection_error_response(exc)
    except ReadServiceError as exc:
        return read_service_error_response(exc)

    if not request_body.dry_run:
        with session_factory() as session:
            if svc.review.has_context_update_reviews(session, workspace_id, target_ids):
                return read_service_error_response(
                    ReadValidationError(
                        "Context bulk approval requires its reviewed selection token"
                    )
                )

    approved: list[UUID] = []
    skipped: list[dict[str, object]] = []
    seen: set[UUID] = set()
    auto_settled: set[UUID] = set()
    internal_settled: set[UUID] = set()
    outcomes: list[dict[str, object]] = []

    if request_body.dry_run:
        # Preview uses the same approval-specific domain checks as execution;
        # common decision permission alone also allows reject/request_changes
        # and cannot establish that a candidate is publishable.
        with session_factory() as session:
            for review_item_id in target_ids:
                if review_item_id in seen:
                    continue
                seen.add(review_item_id)
                try:
                    preflight = svc.review.approval_preflight(
                        session,
                        workspace_id,
                        review_item_id,
                        actor=actor,
                        actor_role=access.role,
                    )
                    if preflight.eligible:
                        approved.append(review_item_id)
                        auto_settled.update(preflight.visible_superseded_review_ids)
                    else:
                        skipped.append(
                            {
                                "id": review_item_id,
                                "reason": (
                                    preflight.reason or "not eligible for approval"
                                ),
                                "reason_code": preflight.reason_code,
                            }
                        )
                except ReadServiceError as exc:
                    skipped.append(
                        {
                            "id": review_item_id,
                            "reason": str(exc) or getattr(exc, "error_code", "skipped"),
                        }
                    )
        return {
            "data": {
                "approved": approved,
                "skipped": skipped,
                "auto_settled_review_item_ids": sorted(auto_settled, key=str),
                "processed_count": len(seen),
                "total": len(seen),
            }
        }

    for review_item_id in target_ids:
        if review_item_id in seen:
            continue
        seen.add(review_item_id)
        if review_item_id in internal_settled:
            continue
        # Each real decision runs in its own write transaction so one failure
        # does not roll back the others.
        try:
            with session_factory.begin() as session:
                # Locked preflight takes SQLite's write intent before reading.
                preflight = svc.review.approval_preflight(
                    session,
                    workspace_id,
                    review_item_id,
                    actor=actor,
                    actor_role=access.role,
                    lock=True,
                    publication_checks=False,
                )
                if not preflight.eligible:
                    skipped.append(
                        {
                            "id": review_item_id,
                            "reason": preflight.reason or "not eligible for approval",
                            "reason_code": preflight.reason_code,
                        }
                    )
                    outcomes.append(
                        {
                            "id": review_item_id,
                            "outcome": "excluded",
                            "reason": preflight.reason,
                            "reason_code": preflight.reason_code,
                            "target_title": preflight.target_title,
                            "target_version_no": preflight.target_version_no,
                        }
                    )
                    continue
                svc.review.apply_decision(
                    session=session,
                    workspace_id=workspace_id,
                    review_item_id=review_item_id,
                    request=ReviewDecisionRequest(decision_type="approve"),
                    actor_kind=actor.actor_kind,
                    actor_id=actor.actor_id,
                    actor_user_id=actor.user_id,
                    actor_role=access.role,
                    actor_provenance=actor.provenance,
                    actor=actor,
                )
            approved.append(review_item_id)
            outcomes.append(
                {
                    "id": review_item_id,
                    "outcome": "approved",
                    "target_title": preflight.target_title,
                    "target_version_no": preflight.target_version_no,
                }
            )
            internal_settled.update(preflight.superseded_review_ids)
            for sibling_id in preflight.visible_superseded_review_ids:
                if sibling_id not in auto_settled:
                    auto_settled.add(sibling_id)
                    outcomes.append(
                        {
                            "id": sibling_id,
                            "outcome": "auto_settled",
                            "reason_code": "superseded_by_approved_publish",
                            "target_title": preflight.target_title,
                            "target_version_no": preflight.target_version_no,
                        }
                    )
        except ReadServiceError as exc:
            skipped.append(
                {
                    "id": review_item_id,
                    "reason": str(exc) or getattr(exc, "error_code", "skipped"),
                    "reason_code": exc.error_code,
                }
            )
            outcomes.append(
                {
                    "id": review_item_id,
                    "outcome": "failed",
                    "reason": str(exc) or exc.error_code,
                    "reason_code": exc.error_code,
                }
            )
    return {
        "data": {
            "approved": approved,
            "skipped": [item for item in skipped if item["id"] not in auto_settled],
            "outcomes": list({item["id"]: item for item in outcomes}.values()),
            "auto_settled_review_item_ids": sorted(auto_settled, key=str),
            "processed_count": len(seen),
            "total": len(seen),
        }
    }


@router.get(
    "/{workspace_id}/reviews/decisions/recent",
    response_model=ReviewDecisionRecentListResponse,
    responses=REST_ERROR_RESPONSES,
)
def list_recent_review_decisions(
    svc: ServicesDep,
    workspace_id: UUID,
    actor: RestActorDep,
    access: WorkspaceViewerAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
    limit: Annotated[int, Query(ge=1, le=50)] = 10,
):
    try:
        with session_factory.begin() as session:
            scoped_actor = replace(
                actor,
                workspace_id=workspace_id,
                workspace_role=access.role,
                role=access.role,
            )
            return {
                "data": svc.review.list_recent_decisions(
                    session=session,
                    workspace_id=workspace_id,
                    limit=limit,
                    audience_for=actor.user_id,
                    actor_role=access.role,
                    actor=scoped_actor,
                )
            }
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.get(
    "/{workspace_id}/reviews/{review_item_id}",
    response_model=ReviewItemResponse,
    responses=REST_ERROR_RESPONSES,
)
def get_review(
    svc: ServicesDep,
    workspace_id: UUID,
    review_item_id: UUID,
    actor: RestActorDep,
    access: WorkspaceViewerAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
):
    try:
        with session_factory.begin() as session:
            scoped_actor = replace(
                actor,
                workspace_id=workspace_id,
                workspace_role=access.role,
                role=access.role,
            )
            return {
                "data": svc.review.get_review(
                    session=session,
                    workspace_id=workspace_id,
                    review_item_id=review_item_id,
                    actor_user_id=actor.user_id,
                    actor_role=access.role,
                    actor=scoped_actor,
                )
            }
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.post(
    "/{workspace_id}/reviews/sweep-auto-approvals",
    response_model=ReviewAutoApprovalSweepResponse,
    responses=REST_ERROR_RESPONSES,
)
def sweep_review_auto_approvals(
    svc: ServicesDep,
    workspace_id: UUID,
    actor: RestActorDep,
    _access: WorkspaceAdminAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
):
    try:
        with session_factory.begin() as session:
            approved = svc.review.sweep_auto_approve_reviews(
                session=session,
                workspace_id=workspace_id,
            )
            return {"data": {"approved": approved}}
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.post(
    "/{workspace_id}/reviews/{review_item_id}/decision",
    response_model=ReviewItemResponse,
    responses=REST_ERROR_RESPONSES,
)
def decide_review(
    svc: ServicesDep,
    workspace_id: UUID,
    review_item_id: UUID,
    request_body: ReviewDecisionRequest,
    actor: RestActorDep,
    access: WorkspaceEditorAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
):
    try:
        with session_factory.begin() as session:
            if (
                request_body.decision_type == "approve"
                and (
                    request_body.expected_editing_revision is None
                    or request_body.result_hash is None
                    or "expected_published_version_id"
                    not in request_body.model_fields_set
                )
                and svc.review.has_context_update_reviews(
                    session, workspace_id, [review_item_id]
                )
            ):
                raise ReadValidationError(
                    "Context approval requires the draft revision, published version "
                    "and result hash from its merge preview"
                )
            scoped_actor = replace(
                actor,
                workspace_id=workspace_id,
                workspace_role=access.role,
                role=access.role,
            )
            return {
                "data": svc.review.apply_decision(
                    session=session,
                    workspace_id=workspace_id,
                    review_item_id=review_item_id,
                    request=request_body,
                    actor_kind=actor.actor_kind,
                    actor_id=actor.actor_id,
                    actor_user_id=actor.user_id,
                    actor_role=access.role,
                    actor_provenance=actor.provenance,
                    actor=scoped_actor,
                )
            }
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.post(
    "/{workspace_id}/reviews/{review_item_id}/decisions/{decision_id}/undo",
    response_model=ReviewItemResponse,
    responses=REST_ERROR_RESPONSES,
)
def undo_review_decision(
    svc: ServicesDep,
    workspace_id: UUID,
    review_item_id: UUID,
    decision_id: UUID,
    actor: RestActorDep,
    access: WorkspaceEditorAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
):
    try:
        with session_factory.begin() as session:
            scoped_actor = replace(
                actor,
                workspace_id=workspace_id,
                workspace_role=access.role,
                role=access.role,
            )
            return {
                "data": svc.review.undo_decision(
                    session=session,
                    workspace_id=workspace_id,
                    review_item_id=review_item_id,
                    decision_id=decision_id,
                    actor_kind=actor.actor_kind,
                    actor_id=actor.actor_id,
                    actor_user_id=actor.user_id,
                    actor_role=access.role,
                    actor_provenance=actor.provenance,
                    actor=scoped_actor,
                )
            }
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.post(
    "/{workspace_id}/reviews/{review_item_id}/claim",
    response_model=ReviewItemResponse,
    responses=REST_ERROR_RESPONSES,
)
def claim_review(
    svc: ServicesDep,
    workspace_id: UUID,
    review_item_id: UUID,
    actor: RestActorDep,
    access: WorkspaceEditorAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
):
    try:
        with session_factory.begin() as session:
            scoped_actor = replace(
                actor,
                workspace_id=workspace_id,
                workspace_role=access.role,
                role=access.role,
            )
            return {
                "data": svc.review.claim_review(
                    session=session,
                    workspace_id=workspace_id,
                    review_item_id=review_item_id,
                    actor_kind=actor.actor_kind,
                    actor_id=actor.actor_id,
                    actor_role=access.role,
                    actor=scoped_actor,
                )
            }
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.post(
    "/{workspace_id}/reviews/{review_item_id}/release",
    response_model=ReviewItemResponse,
    responses=REST_ERROR_RESPONSES,
)
def release_review(
    svc: ServicesDep,
    workspace_id: UUID,
    review_item_id: UUID,
    actor: RestActorDep,
    access: WorkspaceEditorAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
):
    try:
        with session_factory.begin() as session:
            scoped_actor = replace(
                actor,
                workspace_id=workspace_id,
                workspace_role=access.role,
                role=access.role,
            )
            return {
                "data": svc.review.release_review(
                    session=session,
                    workspace_id=workspace_id,
                    review_item_id=review_item_id,
                    actor_kind=actor.actor_kind,
                    actor_id=actor.actor_id,
                    actor=scoped_actor,
                    actor_role=access.role,
                )
            }
    except ReadServiceError as exc:
        return read_service_error_response(exc)
