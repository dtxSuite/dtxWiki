from uuid import UUID

from backend.api.deps import (
    RestActorDep,
    ServicesDep,
    WorkspaceAgentAccessDep,
    WorkspaceSessionFactoryDep,
    read_service_error_response,
)
from backend.api.rest_responses import REST_ERROR_RESPONSES
from backend.api.workspace_routes.common import create_workspace_router
from backend.schemas.agent import BuildBundleRequest, BuildBundleResponse
from backend.services.read_errors import ReadServiceError

router = create_workspace_router()


@router.post(
    "/{workspace_id}/agent/bundles/preview",
    response_model=BuildBundleResponse,
    responses=REST_ERROR_RESPONSES,
)
def build_bundle_preview(
    svc: ServicesDep,
    workspace_id: UUID,
    request_body: BuildBundleRequest,
    actor: RestActorDep,
    _access: WorkspaceAgentAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
):
    try:
        with session_factory.begin() as session:
            return {
                "data": svc.bundle.build(
                    session=session,
                    workspace_id=workspace_id,
                    request=request_body,
                    actor=actor,
                    actor_kind=actor.actor_kind,
                    actor_id=actor.actor_id,
                )
            }
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.get(
    "/{workspace_id}/agent/bundles/{bundle_id}",
    response_model=BuildBundleResponse,
    responses=REST_ERROR_RESPONSES,
)
def get_bundle(
    svc: ServicesDep,
    workspace_id: UUID,
    bundle_id: UUID,
    actor: RestActorDep,
    _access: WorkspaceAgentAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
):
    try:
        with session_factory() as session:
            return {
                "data": svc.bundle.get_bundle(
                    session=session,
                    workspace_id=workspace_id,
                    bundle_id=bundle_id,
                    actor=actor,
                )
            }
    except ReadServiceError as exc:
        return read_service_error_response(exc)
