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
from backend.policy.rbac import rebind_actor_to_workspace_access
from backend.schemas.context_ingress import (
    ContextIngressAcceptRequest,
    ContextIngressAcceptResponse,
    ContextIngressProposalListResponse,
    ContextIngressProposalResponse,
    ContextIngressRejectRequest,
)
from backend.services.read_errors import ReadServiceError

router = create_workspace_router()


@router.get(
    "/{workspace_id}/context/ingress-proposals",
    response_model=ContextIngressProposalListResponse,
    responses=REST_ERROR_RESPONSES,
)
def list_context_ingress_proposals(
    svc: ServicesDep,
    workspace_id: UUID,
    actor: RestActorDep,
    _access: WorkspaceViewerAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
    status: str | None = None,
    source_kind: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
):
    with session_factory() as session:
        return {
            "data": svc.context_ingress.list_proposals(
                session=session,
                workspace_id=workspace_id,
                status=status,
                source_kind=source_kind,
                limit=limit,
                actor=actor,
            )
        }


@router.get(
    "/{workspace_id}/context/ingress-proposals/{proposal_id}",
    response_model=ContextIngressProposalResponse,
    responses=REST_ERROR_RESPONSES,
)
def get_context_ingress_proposal(
    svc: ServicesDep,
    workspace_id: UUID,
    proposal_id: UUID,
    actor: RestActorDep,
    _access: WorkspaceViewerAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
):
    try:
        with session_factory() as session:
            return {
                "data": svc.context_ingress.get_proposal(
                    session=session,
                    workspace_id=workspace_id,
                    proposal_id=proposal_id,
                    actor=actor,
                )
            }
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.post(
    "/{workspace_id}/context/ingress-proposals/{proposal_id}/accept",
    response_model=ContextIngressAcceptResponse,
    responses=REST_ERROR_RESPONSES,
)
def accept_context_ingress_proposal(
    svc: ServicesDep,
    workspace_id: UUID,
    proposal_id: UUID,
    request_body: ContextIngressAcceptRequest,
    actor: RestActorDep,
    _access: WorkspaceEditorAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
):
    try:
        with session_factory.begin() as session:
            return {
                "data": svc.context_ingress.accept_proposal(
                    session=session,
                    workspace_id=workspace_id,
                    proposal_id=proposal_id,
                    request=request_body,
                    actor_kind=actor.actor_kind,
                    actor_id=actor.actor_id,
                    actor=rebind_actor_to_workspace_access(actor, _access),
                )
            }
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.post(
    "/{workspace_id}/context/ingress-proposals/{proposal_id}/reject",
    response_model=ContextIngressProposalResponse,
    responses=REST_ERROR_RESPONSES,
)
def reject_context_ingress_proposal(
    svc: ServicesDep,
    workspace_id: UUID,
    proposal_id: UUID,
    request_body: ContextIngressRejectRequest,
    actor: RestActorDep,
    _access: WorkspaceEditorAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
):
    try:
        with session_factory.begin() as session:
            return {
                "data": svc.context_ingress.reject_proposal(
                    session=session,
                    workspace_id=workspace_id,
                    proposal_id=proposal_id,
                    request=request_body,
                    actor_kind=actor.actor_kind,
                    actor_id=actor.actor_id,
                    actor=rebind_actor_to_workspace_access(actor, _access),
                )
            }
    except ReadServiceError as exc:
        return read_service_error_response(exc)
