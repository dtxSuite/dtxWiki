from typing import Annotated
from uuid import UUID

from fastapi import Query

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
from backend.schemas.context_write import (
    FeedbackListResponse,
    SubmitFeedbackRequest,
    SubmitFeedbackResponse,
)
from backend.services.read_errors import ReadServiceError

router = create_workspace_router()


@router.post(
    "/{workspace_id}/feedback",
    response_model=SubmitFeedbackResponse,
    responses=REST_ERROR_RESPONSES,
)
def submit_feedback(
    svc: ServicesDep,
    workspace_id: UUID,
    request_body: SubmitFeedbackRequest,
    actor: RestActorDep,
    _access: WorkspaceEditorAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
):
    try:
        with session_factory.begin() as session:
            return {
                "data": svc.feedback.submit_feedback(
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
    "/{workspace_id}/feedback",
    response_model=FeedbackListResponse,
    responses=REST_ERROR_RESPONSES,
)
def list_feedback(
    svc: ServicesDep,
    workspace_id: UUID,
    actor: RestActorDep,
    _access: WorkspaceViewerAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
    status: str | None = None,
    target_type: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
):
    with session_factory() as session:
        return {
            "data": svc.feedback.list_feedback(
                session=session,
                workspace_id=workspace_id,
                actor=actor,
                status=status,
                target_type=target_type,
                limit=limit,
            )
        }
