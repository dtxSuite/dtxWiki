from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import Query, Request

from backend.api.deps import (
    RestActorDep,
    ServicesDep,
    SessionFactoryDep,
    WorkspaceOwnerAccessDep,
    WorkspaceSessionFactoryDep,
    WorkspaceViewerAccessDep,
    read_service_error_response,
)
from backend.api.rest_responses import REST_ERROR_RESPONSES
from backend.api.workspace_routes.common import create_workspace_router, logger
from backend.app.errors import build_rest_error_response
from backend.schemas.settings import (
    SettingsMcpClientDeleteResponse,
    SettingsMcpClientListResponse,
    SettingsMcpClientUpdateRequest,
    SettingsPoliciesResponse,
    SettingsPolicyBatchUpdateRequest,
    SettingsPolicyUpdateRequest,
)
from backend.services.read_errors import ReadServiceError
from backend.services.settings_service import (
    RETIRED_LIBRARY_SOURCE_RULE_KEYS,
    LibraryPolicyBatchUpdateRequired,
    SettingsMcpClientCursorInvalid,
    SettingsMcpClientDeleteRejected,
    SettingsPolicyRevisionConflict,
    SettingsPolicyUpdateRejected,
)

router = create_workspace_router()


@router.get(
    "/{workspace_id}/settings/policies",
    response_model=SettingsPoliciesResponse,
    responses=REST_ERROR_RESPONSES,
)
def get_settings_policies(
    svc: ServicesDep,
    workspace_id: UUID,
    _actor: RestActorDep,
    _access: WorkspaceViewerAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
    control_session_factory: SessionFactoryDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: str | None = None,
):
    # Policy cards are Workspace columns (control plane); the MCP connection
    # list under them is MCPClient (workspace plane). Read-only on both. Kept
    # as a comment, not a docstring: FastAPI publishes a route docstring as the
    # OpenAPI `description`, and this change is deliberately contract-neutral.
    try:
        with (
            control_session_factory() as control_session,
            session_factory() as session,
        ):
            return {
                "data": svc.settings_svc.get_policies(
                    control_session=control_session,
                    workspace_session=session,
                    workspace_id=workspace_id,
                    mcp_client_limit=limit,
                    mcp_client_cursor=cursor,
                )
            }
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.get(
    "/{workspace_id}/settings/mcp-clients",
    response_model=SettingsMcpClientListResponse,
    responses=REST_ERROR_RESPONSES,
)
def list_settings_mcp_clients(
    svc: ServicesDep,
    workspace_id: UUID,
    actor: RestActorDep,
    _access: WorkspaceViewerAccessDep,
    request: Request,
    session_factory: WorkspaceSessionFactoryDep,
    control_session_factory: SessionFactoryDep,
    status_filter: Annotated[
        Literal["active", "disabled", "all"],
        Query(alias="status"),
    ] = "active",
    q: Annotated[str | None, Query(max_length=100)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: str | None = None,
):
    # The listing is MCPClient (workspace plane) filtered and faceted by OAuth
    # connection health (control plane). Read-only on both; see
    # SettingsService.list_mcp_clients for how the two are correlated without a
    # cross-database join.
    try:
        with (
            control_session_factory() as control_session,
            session_factory() as session,
        ):
            page = svc.settings_svc.list_mcp_clients(
                control_session=control_session,
                workspace_session=session,
                workspace_id=workspace_id,
                actor=actor,
                status=status_filter,
                query=q,
                limit=limit,
                cursor=cursor,
                cursor_secret=request.app.state.settings.effective_session_secret,
            )
            return {
                "data": page.data,
                "next_cursor": page.next_cursor,
                "total_count": page.total_count,
                "filtered_count": page.filtered_count,
                "status_counts": page.status_counts,
            }
    except SettingsMcpClientCursorInvalid as exc:
        return build_rest_error_response(
            error_code=exc.error_code,
            message=str(exc) or exc.error_code,
            status_code=422,
        )
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.patch(
    "/{workspace_id}/settings/policies/batch",
    response_model=SettingsPoliciesResponse,
    responses=REST_ERROR_RESPONSES,
)
def update_settings_policy_batch(
    svc: ServicesDep,
    workspace_id: UUID,
    request_body: SettingsPolicyBatchUpdateRequest,
    actor: RestActorDep,
    _access: WorkspaceOwnerAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
    control_session_factory: SessionFactoryDep,
):
    # Every policy column is on Workspace, so the WRITE transaction is the
    # control one; the workspace session is read-only and only feeds the MCP
    # connection list back into the refreshed cards. One plane written, so no
    # distributed transaction.
    try:
        with (
            session_factory() as session,
            control_session_factory.begin() as control_session,
        ):
            policies = svc.settings_svc.update_policy_batch(
                control_session=control_session,
                workspace_session=session,
                workspace_id=workspace_id,
                actor=actor,
                group=request_body.group,
                changes=request_body.changes,
                expected_revision=request_body.expected_revision,
            )
        if (
            request_body.group in {"graph", "labs"}
            and "usage_relation_signals_enabled" in request_body.changes
        ):
            _request_trail_tick(
                svc, session_factory, workspace_id, policies.graph.revision
            )
        return {"data": policies}
    except SettingsPolicyRevisionConflict as exc:
        return build_rest_error_response(
            error_code=exc.error_code,
            message=str(exc),
            status_code=409,
        )
    except SettingsPolicyUpdateRejected as exc:
        return build_rest_error_response(
            error_code=exc.error_code,
            message=str(exc) or exc.error_code,
            status_code=422,
        )
    except ReadServiceError as exc:
        return read_service_error_response(exc)


def _request_trail_tick(svc, session_factory, workspace_id, revision) -> None:
    """Ask for a prompt trail tick after the usage-signal switch changed.

    The co_access projection is read by the MCP neighbour tools, ranking and
    the Local Graph; waiting for the scheduled tick (a day by default) would
    leave a switched-off signal in use that long. This runs after the control
    commit, on the workspace plane, and is best effort: the switch is already
    saved, and the scheduled tick applies it if this enqueue fails.
    """

    try:
        with session_factory.begin() as session:
            svc.job_queue.enqueue(
                session,
                workspace_id,
                "trail_tick",
                "settings",
                # The revision hashes policy content, so off/on/off returns
                # to the same revision. A completed tick for the first off
                # must not suppress cleanup for the next committed save.
                idempotency_key=f"usage-signals:{revision}:{uuid4()}",
            )
    except Exception:
        logger.exception(
            "Could not queue a trail tick after the usage-signal switch changed",
            extra={"workspace_id": str(workspace_id)},
        )


@router.patch(
    "/{workspace_id}/settings/policies",
    response_model=SettingsPoliciesResponse,
    responses=REST_ERROR_RESPONSES,
)
def update_settings_policy(
    svc: ServicesDep,
    workspace_id: UUID,
    request_body: SettingsPolicyUpdateRequest,
    actor: RestActorDep,
    _access: WorkspaceOwnerAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
    control_session_factory: SessionFactoryDep,
):
    # Same split as the batch route above: control writes, workspace reads.
    if (
        request_body.group == "library"
        and request_body.key not in RETIRED_LIBRARY_SOURCE_RULE_KEYS
    ):
        exc = LibraryPolicyBatchUpdateRequired(
            "Library policy changes require an atomic revision-guarded batch."
        )
        return build_rest_error_response(
            error_code=exc.error_code,
            message=str(exc),
            status_code=422,
        )
    try:
        with (
            session_factory() as session,
            control_session_factory.begin() as control_session,
        ):
            policies = svc.settings_svc.update_policy(
                control_session=control_session,
                workspace_session=session,
                workspace_id=workspace_id,
                actor=actor,
                group=request_body.group,
                key=request_body.key,
                value=request_body.value,
            )
        if (
            request_body.group == "graph"
            and request_body.key == "usage_relation_signals_enabled"
        ):
            _request_trail_tick(
                svc, session_factory, workspace_id, policies.graph.revision
            )
        return {"data": policies}
    except SettingsPolicyUpdateRejected as exc:
        return build_rest_error_response(
            error_code=exc.error_code,
            message=str(exc) or exc.error_code,
            status_code=422,
        )
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.patch(
    "/{workspace_id}/settings/mcp-clients/{client_id}",
    response_model=SettingsPoliciesResponse,
    responses=REST_ERROR_RESPONSES,
)
def update_settings_mcp_client(
    svc: ServicesDep,
    workspace_id: UUID,
    client_id: UUID,
    request_body: SettingsMcpClientUpdateRequest,
    actor: RestActorDep,
    _access: WorkspaceOwnerAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
    control_session_factory: SessionFactoryDep,
):
    # MCPClient is workspace-plane, so the WRITE transaction is the workspace
    # one and the control session stays read-only (existence gate + the policy
    # cards in the response). One plane written.
    try:
        with (
            control_session_factory() as control_session,
            session_factory.begin() as session,
        ):
            return {
                "data": svc.settings_svc.update_mcp_client_status(
                    control_session=control_session,
                    workspace_session=session,
                    workspace_id=workspace_id,
                    actor=actor,
                    client_id=client_id,
                    status=request_body.status,
                )
            }
    except SettingsPolicyUpdateRejected as exc:
        return build_rest_error_response(
            error_code=exc.error_code,
            message=str(exc) or exc.error_code,
            status_code=422,
        )
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.delete(
    "/{workspace_id}/settings/mcp-clients/{client_id}",
    response_model=SettingsMcpClientDeleteResponse,
    responses=REST_ERROR_RESPONSES,
)
def delete_settings_mcp_client(
    svc: ServicesDep,
    workspace_id: UUID,
    client_id: UUID,
    actor: RestActorDep,
    _access: WorkspaceOwnerAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
    control_session_factory: SessionFactoryDep,
):
    # Same split as the status route above: the tombstone is workspace-plane,
    # so the workspace session owns the write.
    if actor.token_kind != "session":
        return build_rest_error_response(
            error_code="human_session_required",
            message="MCP client deletion requires a browser session",
            status_code=401,
        )
    try:
        with (
            control_session_factory() as control_session,
            session_factory.begin() as session,
        ):
            return {
                "data": svc.settings_svc.delete_mcp_client(
                    control_session=control_session,
                    workspace_session=session,
                    workspace_id=workspace_id,
                    actor=actor,
                    client_id=client_id,
                )
            }
    except SettingsMcpClientDeleteRejected as exc:
        return build_rest_error_response(
            error_code=exc.error_code,
            message=str(exc) or exc.error_code,
            status_code=409,
        )
    except ReadServiceError as exc:
        return read_service_error_response(exc)
