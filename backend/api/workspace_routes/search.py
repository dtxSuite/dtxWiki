from uuid import UUID

from backend.api.deps import (
    RestActorDep,
    SearchServiceDep,
    SessionFactoryDep,
    WorkspaceSessionFactoryDep,
    WorkspaceViewerAccessDep,
    read_service_error_response,
    require_workspace_labs_feature,
    workspace_labs_feature_enabled,
)
from backend.api.rest_responses import REST_ERROR_RESPONSES
from backend.api.workspace_routes.common import create_workspace_router
from backend.mcp.envelope import advisory_warnings
from backend.schemas.read import (
    SearchCapabilitiesResponse,
    SearchRequest,
    SearchResponse,
)
from backend.services.coverage_service import record_coverage_gap, resolve_coverage_gap
from backend.services.read_errors import ReadServiceError
from backend.services.search_service import KEYWORD_LANE_UNAVAILABLE_WARNING

router = create_workspace_router()


@router.post(
    "/{workspace_id}/search",
    response_model=SearchResponse,
    responses=REST_ERROR_RESPONSES,
)
def search(
    workspace_id: UUID,
    request_body: SearchRequest,
    actor: RestActorDep,
    access: WorkspaceViewerAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
    control_session_factory: SessionFactoryDep,
    search_service: SearchServiceDep,
):
    try:
        if request_body.scope == "agent_page":
            require_workspace_labs_feature(
                workspace_id, access, control_session_factory, "agent"
            )
        filters = request_body.filters
        if filters.include_agents and not workspace_labs_feature_enabled(
            workspace_id, access, control_session_factory, "agent"
        ):
            filters = filters.model_copy(update={"include_agents": False})
        with session_factory.begin() as session:
            payload = search_service.search(
                session=session,
                workspace_id=workspace_id,
                query=request_body.query,
                scope=request_body.scope,
                filters=filters,
                retrieval_mode=request_body.retrieval_mode,
                limit=request_body.limit,
                cursor=request_body.cursor,
                actor=actor,
            )
            if (
                request_body.cursor is None
                and payload.total_count == 0
                and KEYWORD_LANE_UNAVAILABLE_WARNING not in payload.warnings
            ):
                gap = record_coverage_gap(
                    session,
                    workspace_id=workspace_id,
                    query=request_body.query,
                    surface="search_rest",
                    tried_lanes=payload.tried_lanes,
                    nearest_candidates=payload.nearest_candidates,
                )
                if gap is not None and "coverage_gap_recorded" not in payload.warnings:
                    payload.warnings.append("coverage_gap_recorded")
            elif request_body.cursor is None and payload.total_count > 0:
                resolve_coverage_gap(
                    session,
                    workspace_id=workspace_id,
                    query=request_body.query,
                )
            return {
                "data": payload,
                "envelope": {"warnings": advisory_warnings(payload.warnings)},
            }
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.get(
    "/{workspace_id}/search/capabilities",
    response_model=SearchCapabilitiesResponse,
    responses=REST_ERROR_RESPONSES,
)
def search_capabilities(
    workspace_id: UUID,
    _access: WorkspaceViewerAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
    search_service: SearchServiceDep,
):
    with session_factory() as session:
        runtime_warnings = getattr(search_service, "runtime_warnings", None)
        warning_codes = runtime_warnings(session) if callable(runtime_warnings) else []
    return {
        "data": {
            "supported_retrieval_modes": search_service.supported_modes(),
        },
        "envelope": {"warnings": advisory_warnings(warning_codes)},
    }
