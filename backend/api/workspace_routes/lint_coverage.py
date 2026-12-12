from typing import Annotated
from uuid import UUID

from fastapi import HTTPException, Query

from backend.api.deps import (
    RestActorDep,
    ServicesDep,
    WorkspaceEditorAccessDep,
    WorkspaceSessionFactoryDep,
    WorkspaceViewerAccessDep,
    read_service_error_response,
)
from backend.api.rest_responses import REST_ERROR_RESPONSES
from backend.api.workspace_routes.common import create_workspace_router
from backend.policy.rbac import rebind_actor_to_workspace_access
from backend.schemas.coverage import CoverageGapListResponse
from backend.schemas.lint import (
    LintFindingBatchDecisionRequest,
    LintFindingBatchDecisionResponse,
    LintFindingDecisionRequest,
    LintFindingListResponse,
    LintFindingResponse,
    LintFormatRequest,
    LintFormatResponse,
    LintRuleListResponse,
    LintRunCreateRequest,
    LintRunResponse,
)
from backend.services.coverage_service import list_coverage_gaps
from backend.services.read_errors import ReadServiceError

router = create_workspace_router()


@router.get(
    "/{workspace_id}/lint/findings",
    response_model=LintFindingListResponse,
    responses=REST_ERROR_RESPONSES,
)
def list_lint_findings(
    svc: ServicesDep,
    workspace_id: UUID,
    actor: RestActorDep,
    _access: WorkspaceViewerAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
    severity: str | None = None,
    rule: str | None = None,
    status: str | None = None,
    layer: str | None = None,
    finding_id: UUID | None = None,
    limit: Annotated[int | None, Query(ge=1, le=100)] = None,
    cursor: str | None = None,
    page: Annotated[int | None, Query(ge=1)] = None,
    page_size: Annotated[int | None, Query(ge=1, le=100)] = None,
):
    numeric_pagination = page is not None or page_size is not None
    if numeric_pagination and (limit is not None or cursor is not None):
        raise HTTPException(
            status_code=422,
            detail={
                "error_code": "validation_failed",
                "message": "page/page_size cannot be combined with limit/cursor",
            },
        )
    with session_factory() as session:
        return {
            "data": svc.lint.list_findings(
                session=session,
                workspace_id=workspace_id,
                severity=severity,
                rule=rule,
                status=status,
                layer=layer,
                finding_id=finding_id,
                limit=limit,
                cursor=cursor,
                page=page,
                page_size=page_size,
                actor=actor,
            )
        }


@router.get(
    "/{workspace_id}/coverage-gaps",
    response_model=CoverageGapListResponse,
    responses=REST_ERROR_RESPONSES,
)
def list_workspace_coverage_gaps(
    workspace_id: UUID,
    actor: RestActorDep,
    _access: WorkspaceViewerAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
    status: str | None = "open",
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
):
    with session_factory() as session:
        return {
            "data": list_coverage_gaps(
                session,
                workspace_id=workspace_id,
                status=status,
                limit=limit,
                actor=actor,
            )
        }


@router.get(
    "/{workspace_id}/lint/rules",
    response_model=LintRuleListResponse,
    responses=REST_ERROR_RESPONSES,
)
def list_lint_rules(
    svc: ServicesDep,
    workspace_id: UUID,
    _actor: RestActorDep,
    _access: WorkspaceViewerAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
):
    with session_factory() as session:
        return {"data": svc.lint.list_rules(session, workspace_id)}


@router.post(
    "/{workspace_id}/lint/format",
    response_model=LintFormatResponse,
    responses=REST_ERROR_RESPONSES,
)
def format_markdown(
    workspace_id: UUID,
    request_body: LintFormatRequest,
    svc: ServicesDep,
    _actor: RestActorDep,
    _access: WorkspaceViewerAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
):
    with session_factory() as session:
        prepared = svc.context_write.preview_body(
            session,
            workspace_id=workspace_id,
            markdown=request_body.markdown,
            actor_kind=_actor.actor_kind,
            actor_id=_actor.actor_id,
            actor_provenance=_actor.provenance,
            actor=rebind_actor_to_workspace_access(_actor, _access),
        )
    return {"data": {"markdown": prepared.body}}


@router.post(
    "/{workspace_id}/lint/runs",
    response_model=LintRunResponse,
    responses=REST_ERROR_RESPONSES,
    status_code=202,
)
def create_lint_run(
    svc: ServicesDep,
    workspace_id: UUID,
    request_body: LintRunCreateRequest,
    actor: RestActorDep,
    _access: WorkspaceEditorAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
):
    try:
        with session_factory.begin() as session:
            return {
                "data": svc.lint.enqueue_run(
                    session=session,
                    workspace_id=workspace_id,
                    request=request_body,
                    actor_kind=actor.actor_kind,
                    actor_id=actor.actor_id,
                )
            }
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.get(
    "/{workspace_id}/lint/runs/{run_id}",
    response_model=LintRunResponse,
    responses=REST_ERROR_RESPONSES,
)
def get_lint_run(
    svc: ServicesDep,
    workspace_id: UUID,
    run_id: UUID,
    actor: RestActorDep,
    _access: WorkspaceViewerAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
):
    try:
        with session_factory() as session:
            return {
                "data": svc.lint.get_run(session, workspace_id, run_id, actor=actor)
            }
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.post(
    "/{workspace_id}/lint/findings/batch/decision",
    response_model=LintFindingBatchDecisionResponse,
    responses=REST_ERROR_RESPONSES,
)
def batch_decide_lint_findings(
    svc: ServicesDep,
    workspace_id: UUID,
    request_body: LintFindingBatchDecisionRequest,
    actor: RestActorDep,
    session_factory: WorkspaceSessionFactoryDep,
    _access: WorkspaceEditorAccessDep,
):
    try:
        with session_factory.begin() as session:
            return {
                "data": svc.lint.batch_decide_findings(
                    session=session,
                    workspace_id=workspace_id,
                    request=request_body,
                    actor_kind=actor.actor_kind,
                    actor_id=actor.actor_id,
                    actor=actor,
                )
            }
    except ReadServiceError as exc:
        return read_service_error_response(exc)


# Keep the static batch route above this dynamic UUID route. Starlette matches
# routes in declaration order; otherwise the literal "batch" is consumed as a
# finding_id and rejected as an invalid UUID before the batch handler can run.
@router.post(
    "/{workspace_id}/lint/findings/{finding_id}/decision",
    response_model=LintFindingResponse,
    responses=REST_ERROR_RESPONSES,
)
def decide_lint_finding(
    svc: ServicesDep,
    workspace_id: UUID,
    finding_id: UUID,
    request_body: LintFindingDecisionRequest,
    actor: RestActorDep,
    session_factory: WorkspaceSessionFactoryDep,
    _access: WorkspaceEditorAccessDep,
):
    try:
        with session_factory.begin() as session:
            return {
                "data": svc.lint.decide_finding(
                    session=session,
                    workspace_id=workspace_id,
                    finding_id=finding_id,
                    request=request_body,
                    actor_kind=actor.actor_kind,
                    actor_id=actor.actor_id,
                    actor=actor,
                )
            }
    except ReadServiceError as exc:
        return read_service_error_response(exc)
