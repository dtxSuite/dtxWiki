from typing import Annotated
from uuid import UUID

from fastapi import Query, Request

from backend.api.deps import (
    AskServiceDep,
    RestActorDep,
    ServicesDep,
    WorkspaceAskAccessDep,
    WorkspaceEditorAccessDep,
    WorkspaceSessionFactoryDep,
    read_service_error_response,
)
from backend.api.rest_responses import REST_ERROR_RESPONSES
from backend.api.workspace_routes.common import create_workspace_router
from backend.app.errors import build_rest_error_response
from backend.app.state import get_container_from_app
from backend.mcp.envelope import advisory_warnings
from backend.schemas.ask import (
    AskSessionCreate,
    AskSessionDetailResponse,
    AskSessionListResponse,
    AskTurnCreate,
    AskTurnDetailResponse,
)
from backend.schemas.common import RESTErrorBody
from backend.schemas.context_ingress import (
    AskTurnPromoteRequest,
    ContextIngressProposalResponse,
)
from backend.services.ask_types import InvalidUserMessageError
from backend.services.db_read_snapshot import acquire_consistent_read_snapshot
from backend.services.read_errors import ReadServiceError

router = create_workspace_router()


@router.get(
    "/{workspace_id}/ask/sessions",
    response_model=AskSessionListResponse,
    responses=REST_ERROR_RESPONSES,
)
def list_ask_sessions(
    workspace_id: UUID,
    actor: RestActorDep,
    _access: WorkspaceAskAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
    ask_service: AskServiceDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: str | None = None,
):
    with session_factory() as session:
        acquire_consistent_read_snapshot(session)
        return {
            "data": ask_service.sessions.list_sessions(
                session=session,
                workspace_id=workspace_id,
                limit=limit,
                cursor=cursor,
                actor=actor,
            )
        }


@router.post(
    "/{workspace_id}/ask/sessions",
    response_model=AskSessionDetailResponse,
    responses=REST_ERROR_RESPONSES,
    status_code=201,
)
def create_ask_session(
    workspace_id: UUID,
    request_body: AskSessionCreate,
    actor: RestActorDep,
    _access: WorkspaceAskAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
    ask_service: AskServiceDep,
):
    try:
        with session_factory.begin() as session:
            return {
                "data": ask_service.sessions.create_session(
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


@router.get(
    "/{workspace_id}/ask/sessions/{ask_session_id}",
    response_model=AskSessionDetailResponse,
    responses=REST_ERROR_RESPONSES,
)
def get_ask_session(
    workspace_id: UUID,
    ask_session_id: UUID,
    actor: RestActorDep,
    _access: WorkspaceAskAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
    ask_service: AskServiceDep,
):
    try:
        with session_factory() as session:
            return {
                "data": ask_service.reader.get_session(
                    session=session,
                    workspace_id=workspace_id,
                    ask_session_id=ask_session_id,
                    actor=actor,
                )
            }
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.post(
    "/{workspace_id}/ask/sessions/{ask_session_id}/turns",
    response_model=AskTurnDetailResponse,
    responses={
        **REST_ERROR_RESPONSES,
        500: {
            "model": RESTErrorBody,
            "description": (
                "The question may have been stored before the failure; read "
                "the session to see whether it was, as a `failed` turn."
            ),
        },
    },
)
async def create_ask_turn(
    request: Request,
    workspace_id: UUID,
    ask_session_id: UUID,
    request_body: AskTurnCreate,
    actor: RestActorDep,
    _access: WorkspaceAskAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
):
    """Answer a question. The question is stored first: if answering fails
    after that, the turn stays in the session as ``failed``."""
    try:
        detail = await get_container_from_app(request).ask_runtime.answer(
            session_factory,
            workspace_id,
            ask_session_id,
            request_body,
            actor,
        )
        return {
            "data": detail,
            "envelope": {"warnings": advisory_warnings(detail.warning_codes)},
        }
    except InvalidUserMessageError as exc:
        return build_rest_error_response(
            error_code="invalid_user_message",
            message=str(exc),
            status_code=422,
        )
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.post(
    "/{workspace_id}/ask/turns/{ask_turn_id}/promote",
    response_model=ContextIngressProposalResponse,
    responses=REST_ERROR_RESPONSES,
    status_code=201,
)
def promote_ask_turn(
    svc: ServicesDep,
    workspace_id: UUID,
    ask_turn_id: UUID,
    request_body: AskTurnPromoteRequest,
    actor: RestActorDep,
    _access: WorkspaceAskAccessDep,
    _editor_access: WorkspaceEditorAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
):
    try:
        with session_factory.begin() as session:
            return {
                "data": svc.context_ingress.promote_ask_turn(
                    session=session,
                    workspace_id=workspace_id,
                    ask_turn_id=ask_turn_id,
                    request=request_body,
                    actor_kind=actor.actor_kind,
                    actor_id=actor.actor_id,
                    actor=actor,
                )
            }
    except ReadServiceError as exc:
        return read_service_error_response(exc)
