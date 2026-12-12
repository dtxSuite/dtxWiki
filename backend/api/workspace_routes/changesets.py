from typing import Annotated
from uuid import UUID

from fastapi import Query

from backend.api.deps import (
    RestActorDep,
    ServicesDep,
    WorkspaceSessionFactoryDep,
    WorkspaceViewerAccessDep,
    read_service_error_response,
)
from backend.api.rest_responses import REST_ERROR_RESPONSES
from backend.api.workspace_routes.common import create_workspace_router
from backend.schemas.read import ListChangesResponse
from backend.services.read_errors import ReadServiceError

router = create_workspace_router()


@router.get(
    "/{workspace_id}/changesets",
    response_model=ListChangesResponse,
    responses=REST_ERROR_RESPONSES,
)
def list_changes(
    svc: ServicesDep,
    workspace_id: UUID,
    target_type: str,
    target_id: UUID,
    actor: RestActorDep,
    _access: WorkspaceViewerAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
    include_diff: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: str | None = None,
):
    try:
        with session_factory() as session:
            return {
                "data": svc.domain_read.list_changes(
                    session=session,
                    workspace_id=workspace_id,
                    target_type=target_type,
                    target_id=target_id,
                    include_diff=include_diff,
                    limit=limit,
                    cursor=cursor,
                    actor=actor,
                    order_context_by_save_time=True,
                )
            }
    except ReadServiceError as exc:
        return read_service_error_response(exc)
