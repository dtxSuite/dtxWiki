from typing import Annotated
from uuid import UUID

from fastapi import Query, Response

from backend.api.deps import (
    RestActorDep,
    ServicesDep,
    WorkspaceAgentAccessDep,
    WorkspaceSessionFactoryDep,
    read_service_error_response,
)
from backend.api.rest_responses import REST_ERROR_RESPONSES, upsert_rest_responses
from backend.api.workspace_routes.common import create_workspace_router
from backend.policy.auth import ActorContext
from backend.policy.rbac import (
    WorkspaceAccess,
    rebind_actor_to_workspace_access,
    role_allows,
)
from backend.policy.trust_boundaries import check_actor_scope
from backend.schemas.agent import (
    AgentPageActivateRequest,
    AgentPageDraftRequest,
    AgentPageDraftResultResponse,
    AgentPageRestoreRequest,
)
from backend.schemas.page import PageVersionDiffResponse
from backend.schemas.read import (
    AgentCategoryListResponse,
    AgentPageDetailResponse,
    AgentPageListResponse,
    AgentPageRestDetail,
)
from backend.services.context_link_targets import markdown_link_targets
from backend.services.read_errors import ReadServiceError, RejectedByPolicyError

router = create_workspace_router()


def _gate_sensitive_agent_page_body(
    svc,
    session,
    actor: ActorContext,
    access: WorkspaceAccess,
    workspace_id: UUID,
    agent_page_id: UUID,
) -> None:
    """Owner-gate the body of a sensitive AgentPage (agent_guide/memory),
    mirroring the MCP read_agent_page gate. No-op for non-sensitive pages;
    raises a role-insufficient ReadServiceError (mapped to 403) otherwise."""
    requires_sensitive_access = svc.domain_read.agent_page_requires_sensitive_access(
        session=session,
        workspace_id=workspace_id,
        agent_page_id=agent_page_id,
    )
    if requires_sensitive_access:
        _require_sensitive_agent_page_access(
            actor, access, resource_workspace_id=workspace_id
        )


def _require_sensitive_agent_page_access(
    actor: ActorContext,
    access: WorkspaceAccess,
    *,
    resource_workspace_id: UUID | None = None,
) -> None:
    """Owner role plus the admin scope THIS workspace grants.

    A REST actor is never rebound to the path workspace the way an MCP actor
    is by ``resolve_target_actor``: for a PAT/OAuth actor ``actor.workspace_id``
    is unresolved (D-01v2: the credential names a SET of allowed workspaces,
    not one) until ``actor_with_target_workspace_scope`` narrows it, and for
    a session actor it is the user's default, frequently not the workspace in
    the request path. So the path workspace is passed explicitly and a
    multi-workspace credential cannot answer this gate with a different
    workspace's broader grant.
    """

    if not role_allows(access.role, "owner"):
        raise RejectedByPolicyError(
            "workspace owner role is required",
            error_code="workspace_role_insufficient",
        )
    try:
        check_actor_scope(actor, "admin", resource_workspace_id=resource_workspace_id)
    except PermissionError as exc:
        raise RejectedByPolicyError(
            "workspace owner role and write scope are required",
            error_code="workspace_role_insufficient",
        ) from exc


@router.get(
    "/{workspace_id}/agent/categories",
    response_model=AgentCategoryListResponse,
    responses=REST_ERROR_RESPONSES,
)
def list_agent_categories(
    svc: ServicesDep,
    workspace_id: UUID,
    _actor: RestActorDep,
    _access: WorkspaceAgentAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
):
    try:
        with session_factory() as session:
            return {
                "data": svc.domain_read.list_agent_categories(
                    session=session,
                    workspace_id=workspace_id,
                )
            }
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.get(
    "/{workspace_id}/agent/pages",
    response_model=AgentPageListResponse,
    responses=REST_ERROR_RESPONSES,
)
def list_agent_pages(
    svc: ServicesDep,
    workspace_id: UUID,
    actor: RestActorDep,
    _access: WorkspaceAgentAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
    category: str | None = None,
    lifecycle_status: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: str | None = None,
):
    with session_factory() as session:
        page = svc.domain_read.list_agent_pages(
            session=session,
            workspace_id=workspace_id,
            category=category,
            lifecycle_status=lifecycle_status,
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


@router.post(
    "/{workspace_id}/agent/pages",
    response_model=AgentPageDraftResultResponse,
    status_code=201,
    responses=upsert_rest_responses(
        AgentPageDraftResultResponse,
        "Draft added to the existing AgentPage with the same slug.",
    ),
)
def create_agent_page_draft(
    svc: ServicesDep,
    workspace_id: UUID,
    request_body: AgentPageDraftRequest,
    actor: RestActorDep,
    access: WorkspaceAgentAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
    response: Response,
):
    try:
        with session_factory.begin() as session:
            # The service reuses an existing AgentPage matched by slug, so
            # probe before the write to report 201 only for real creation.
            page_existed = svc.agent_page.page_exists(
                session, workspace_id, request_body.slug
            )
            result = svc.agent_page.write_draft(
                session=session,
                workspace_id=workspace_id,
                request=request_body,
                actor=rebind_actor_to_workspace_access(actor, access),
                actor_kind=actor.actor_kind,
                actor_id=actor.actor_id,
                actor_provenance=actor.provenance,
            )
            if page_existed:
                response.status_code = 200
            return {"data": result}
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.get(
    "/{workspace_id}/agent/pages/{agent_page_id}",
    response_model=AgentPageDetailResponse,
    responses=REST_ERROR_RESPONSES,
)
def get_agent_page(
    svc: ServicesDep,
    workspace_id: UUID,
    agent_page_id: UUID,
    actor: RestActorDep,
    access: WorkspaceAgentAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
    version: str = "active",
):
    try:
        with session_factory() as session:
            reader_actor = rebind_actor_to_workspace_access(actor, access)
            if svc.domain_read.agent_page_requires_sensitive_access(
                session=session,
                workspace_id=workspace_id,
                agent_page_id=agent_page_id,
            ):
                _require_sensitive_agent_page_access(
                    actor, access, resource_workspace_id=workspace_id
                )
            return {
                "data": _agent_page_rest_detail(
                    svc,
                    session,
                    workspace_id=workspace_id,
                    agent_page_id=agent_page_id,
                    version_selector=version,
                    actor=reader_actor,
                )
            }
    except ReadServiceError as exc:
        return read_service_error_response(exc)


def _agent_page_rest_detail(
    svc,
    session,
    *,
    workspace_id: UUID,
    agent_page_id: UUID,
    version_selector: str,
    actor: ActorContext,
) -> AgentPageRestDetail:
    """Add browser link targets at the REST boundary; MCP reads the base detail."""
    data = svc.domain_read.read_agent_page(
        session=session,
        workspace_id=workspace_id,
        agent_page_id=agent_page_id,
        version_selector=version_selector,
        actor=actor,
    )
    return AgentPageRestDetail(
        **data.model_dump(),
        link_targets=markdown_link_targets(
            session,
            body=data.body_markdown or "",
            workspace_id=workspace_id,
            actor=actor,
            self_origins=svc.domain_read.context_link_origins,
        ),
    )


@router.get(
    "/{workspace_id}/agent/pages/{agent_page_id}/diff",
    response_model=PageVersionDiffResponse,
    responses=REST_ERROR_RESPONSES,
)
def diff_agent_page_versions(
    svc: ServicesDep,
    workspace_id: UUID,
    agent_page_id: UUID,
    from_version_id: UUID,
    to_version_id: UUID,
    actor: RestActorDep,
    access: WorkspaceAgentAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
):
    try:
        with session_factory() as session:
            # A diff exposes body content, so use the same body-only owner gate as the
            # detail read for sensitive AgentPage categories.
            _gate_sensitive_agent_page_body(
                svc, session, actor, access, workspace_id, agent_page_id
            )
            return {
                "data": svc.agent_page.diff_versions(
                    session=session,
                    workspace_id=workspace_id,
                    agent_page_id=agent_page_id,
                    from_version_id=from_version_id,
                    to_version_id=to_version_id,
                    actor=actor,
                )
            }
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.post(
    "/{workspace_id}/agent/pages/{agent_page_id}/draft",
    response_model=AgentPageDraftResultResponse,
    responses=REST_ERROR_RESPONSES,
)
def update_agent_page_draft(
    svc: ServicesDep,
    workspace_id: UUID,
    agent_page_id: UUID,
    request_body: AgentPageDraftRequest,
    actor: RestActorDep,
    access: WorkspaceAgentAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
):
    try:
        with session_factory.begin() as session:
            return {
                "data": svc.agent_page.write_draft(
                    session=session,
                    workspace_id=workspace_id,
                    request=request_body,
                    actor=rebind_actor_to_workspace_access(actor, access),
                    actor_kind=actor.actor_kind,
                    actor_id=actor.actor_id,
                    actor_provenance=actor.provenance,
                    agent_page_id=agent_page_id,
                )
            }
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.post(
    "/{workspace_id}/agent/pages/{agent_page_id}/restore",
    response_model=AgentPageDraftResultResponse,
    responses=REST_ERROR_RESPONSES,
)
def restore_agent_page_version(
    svc: ServicesDep,
    workspace_id: UUID,
    agent_page_id: UUID,
    request_body: AgentPageRestoreRequest,
    actor: RestActorDep,
    _access: WorkspaceAgentAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
):
    try:
        with session_factory.begin() as session:
            return {
                "data": svc.agent_page.restore_version(
                    session=session,
                    workspace_id=workspace_id,
                    agent_page_id=agent_page_id,
                    version_id=request_body.version_id,
                    actor_kind=actor.actor_kind,
                    actor_id=actor.actor_id,
                    actor_provenance=actor.provenance,
                )
            }
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.post(
    "/{workspace_id}/agent/pages/{agent_page_id}/activate",
    response_model=AgentPageDetailResponse,
    responses=REST_ERROR_RESPONSES,
)
def activate_agent_page(
    svc: ServicesDep,
    workspace_id: UUID,
    agent_page_id: UUID,
    request_body: AgentPageActivateRequest,
    actor: RestActorDep,
    access: WorkspaceAgentAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
):
    try:
        with session_factory.begin() as session:
            activation = svc.agent_page.activate(
                session=session,
                workspace_id=workspace_id,
                agent_page_id=agent_page_id,
                version_id=request_body.version_id,
                reason=request_body.reason,
                actor_kind=actor.actor_kind,
                actor_id=actor.actor_id,
                actor_role=access.role,
            )
            return {
                "data": _agent_page_rest_detail(
                    svc,
                    session,
                    workspace_id=workspace_id,
                    agent_page_id=activation.agent_page_id,
                    version_selector="active",
                    actor=rebind_actor_to_workspace_access(actor, access),
                )
            }
    except ReadServiceError as exc:
        return read_service_error_response(exc)
