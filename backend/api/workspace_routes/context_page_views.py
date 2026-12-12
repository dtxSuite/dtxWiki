from typing import Annotated, Literal
from uuid import UUID

from fastapi import Query

from backend.api.deps import (
    RestActorDep,
    ServicesDep,
    SessionFactoryDep,
    WorkspaceSessionFactoryDep,
    WorkspaceViewerAccessDep,
    read_service_error_response,
)
from backend.api.rest_responses import REST_ERROR_RESPONSES
from backend.api.workspace_routes.common import create_workspace_router
from backend.schemas.activity import ActivityListResponse
from backend.schemas.read import GraphNeighborsResponse
from backend.services.actor_display import DeferredIdentityLabels
from backend.services.actor_visible_read import context_page_id_visible
from backend.services.read_errors import ReadNotFoundError, ReadServiceError

router = create_workspace_router()


@router.get(
    "/{workspace_id}/context/pages/{page_id}/activity",
    response_model=ActivityListResponse,
    responses=REST_ERROR_RESPONSES,
)
def list_context_page_activity(
    svc: ServicesDep,
    workspace_id: UUID,
    page_id: UUID,
    actor: RestActorDep,
    access: WorkspaceViewerAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
    control_session_factory: SessionFactoryDep,
    period: str = "all",
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: str | None = None,
):
    # As in activity.py's list_activity, the page's history comes from the
    # workspace plane and the human names come from control-plane `users`.
    deferred_identity = DeferredIdentityLabels()
    with session_factory() as session:
        if not context_page_id_visible(
            session, page_id, actor, workspace_id=workspace_id
        ):
            return read_service_error_response(
                ReadNotFoundError("context page not found")
            )
        try:
            data = svc.activity.list_activity(
                session=session,
                workspace_id=workspace_id,
                period=period,
                lane="history",
                limit=limit,
                cursor=cursor,
                audience_for=actor.user_id,
                actor_role=access.role,
                actor=actor,
                page_id=page_id,
                deferred_identity=deferred_identity,
            )
        except ReadServiceError as exc:
            return read_service_error_response(exc)
    with control_session_factory() as identity_session:
        deferred_identity.apply(identity_session)
    return {"data": data}


@router.get(
    "/{workspace_id}/context/pages/{page_id}/neighbors",
    response_model=GraphNeighborsResponse,
    responses=REST_ERROR_RESPONSES,
)
def get_context_page_neighbors(
    svc: ServicesDep,
    workspace_id: UUID,
    page_id: UUID,
    actor: RestActorDep,
    _access: WorkspaceViewerAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
    format: Literal["json", "mermaid"] = "json",
):
    try:
        with session_factory() as session:
            return {
                "data": svc.graph_service.context_page_neighbors_panel(
                    session,
                    workspace_id,
                    page_id=page_id,
                    actor=actor,
                    include_mermaid=format == "mermaid",
                )
            }
    except ReadServiceError as exc:
        return read_service_error_response(exc)
