from dataclasses import replace
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Query, Request

from backend.api.deps import (
    RestActorDep,
    ServicesDep,
    SessionFactoryDep,
    WorkspaceSessionFactoryDep,
    WorkspaceViewerAccessDep,
)
from backend.api.rest_responses import REST_ERROR_RESPONSES
from backend.api.workspace_routes.common import create_workspace_router
from backend.app.errors import build_rest_error_response
from backend.schemas.activity import (
    ActivityFeedResponse,
    ActivityListResponse,
    ActivityReadGroupResponse,
)
from backend.services.activity_feed_service import (
    ActivityFeedService,
    InvalidActivityTokenError,
)
from backend.services.actor_display import DeferredIdentityLabels

router = create_workspace_router()


@router.get(
    "/{workspace_id}/activity",
    response_model=ActivityListResponse,
    responses=REST_ERROR_RESPONSES,
)
def list_activity(
    svc: ServicesDep,
    workspace_id: UUID,
    actor: RestActorDep,
    access: WorkspaceViewerAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
    control_session_factory: SessionFactoryDep,
    period: str = "today",
    lane: str | None = None,
    sub_tab: str | None = None,
    # Constrained so a typo (e.g. kind=workspce) is a 422, not a silent
    # fall-through to unfiltered "all"; also surfaces the allowed values in the
    # generated client. "mcp" is expressed via sub_tab, not kind.
    kind: Literal["all", "workspace", "system", "review_decision"] = "all",
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: str | None = None,
):
    # Two planes, resolved in order, never nested -- the same split (and the
    # same ordering, for the same reason: two SQLite IMMEDIATE transactions on
    # one file in the single-database profile) as the orphan listing in
    # context_media.py and backend/api/deps.py's workspace_access. Every row of
    # the feed is workspace-plane; the display name behind a human actor id is
    # `users`, which is identity plane (plan §2), so the workspace session
    # deliberately does not read it: it records which labels it could not
    # produce, and they are filled in afterwards on the control session.
    deferred_identity = DeferredIdentityLabels()
    with session_factory() as session:
        data = svc.activity.list_activity(
            session=session,
            workspace_id=workspace_id,
            period=period,
            lane=lane,
            sub_tab=sub_tab,
            kind=kind,
            limit=limit,
            cursor=cursor,
            audience_for=actor.user_id,
            actor_role=access.role,
            actor=actor,
            deferred_identity=deferred_identity,
        )
    with control_session_factory() as identity_session:
        deferred_identity.apply(identity_session)
    return {"data": data}


@router.get(
    "/{workspace_id}/activity/feed",
    response_model=ActivityFeedResponse,
    responses=REST_ERROR_RESPONSES,
)
def list_activity_feed(
    request: Request,
    svc: ServicesDep,
    workspace_id: UUID,
    actor: RestActorDep,
    access: WorkspaceViewerAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
    control_session_factory: SessionFactoryDep,
    period: Literal["today", "yesterday", "week", "month", "all"] = "today",
    kind: Literal["all", "workspace", "mcp", "system", "review_decision"] = "all",
    subtype: str = "all",
    lane: Literal["pending", "advisory", "history"] | None = None,
    group_reads: bool = True,
    limit: Annotated[int, Query(ge=1, le=50)] = 50,
    cursor: str | None = None,
):
    actor = replace(
        actor,
        workspace_id=workspace_id,
        workspace_role=access.role,
        role=access.role,
        scopes=access.granted_scopes
        if access.granted_scopes is not None
        else actor.scopes,
    )
    deferred_identity = DeferredIdentityLabels()
    service = ActivityFeedService(
        svc.activity, cursor_secret=request.app.state.settings.effective_session_secret
    )
    try:
        with session_factory() as session:
            data = service.list_feed(
                session,
                workspace_id,
                actor=actor,
                actor_role=access.role,
                period=period,
                kind=kind,
                subtype=subtype,
                lane=lane,
                group_reads=group_reads,
                limit=limit,
                cursor=cursor,
                deferred_identity=deferred_identity,
            )
        # Never nest workspace and identity sessions. Projected actor models
        # retain the deferred label targets through event/group serialization.
        with control_session_factory() as identity_session:
            deferred_identity.apply(identity_session)
        return {"data": data}
    except InvalidActivityTokenError as exc:
        return build_rest_error_response(
            "invalid_activity_token",
            str(exc),
            status_code=400,
        )


@router.get(
    "/{workspace_id}/activity/read-group",
    response_model=ActivityReadGroupResponse,
    responses=REST_ERROR_RESPONSES,
)
def get_activity_read_group(
    request: Request,
    svc: ServicesDep,
    workspace_id: UUID,
    actor: RestActorDep,
    access: WorkspaceViewerAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
    control_session_factory: SessionFactoryDep,
    token: Annotated[str, Query(min_length=1, max_length=16000)],
):
    actor = replace(
        actor,
        workspace_id=workspace_id,
        workspace_role=access.role,
        role=access.role,
        scopes=access.granted_scopes
        if access.granted_scopes is not None
        else actor.scopes,
    )
    deferred_identity = DeferredIdentityLabels()
    service = ActivityFeedService(
        svc.activity, cursor_secret=request.app.state.settings.effective_session_secret
    )
    try:
        with session_factory() as session:
            data = service.read_group(
                session,
                workspace_id,
                actor=actor,
                actor_role=access.role,
                token=token,
                deferred_identity=deferred_identity,
            )
        with control_session_factory() as identity_session:
            deferred_identity.apply(identity_session)
        return {"data": data}
    except InvalidActivityTokenError as exc:
        return build_rest_error_response(
            "invalid_activity_token",
            str(exc),
            status_code=400,
        )
