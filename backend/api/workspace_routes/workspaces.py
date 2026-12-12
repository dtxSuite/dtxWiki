from contextlib import ExitStack
from dataclasses import replace
from typing import Annotated
from uuid import UUID

from fastapi import Header, Query, Request

from backend.api.deps import (
    RestActorDep,
    ServicesDep,
    SessionFactoryDep,
    WorkspaceOwnerAccessDep,
    WorkspaceSessionFactoryDep,
    WorkspaceViewerAccessDep,
    read_service_error_response,
    require_workspace_labs_feature,
)
from backend.api.rest_responses import REST_ERROR_RESPONSES
from backend.api.workspace_routes.common import create_workspace_router, logger
from backend.app.errors import build_rest_error_response
from backend.app.state import get_container_from_app
from backend.schemas.common import RESTConflictErrorBody, RESTErrorBody
from backend.schemas.read import (
    WorkspaceCreateRequest,
    WorkspaceCreateResponse,
    WorkspaceDeleteResponse,
    WorkspaceDetailResponse,
    WorkspaceListResponse,
)
from backend.schemas.tree import (
    FavoriteResponse,
    FavoriteTargetKind,
    FavoriteUpdateRequest,
)
from backend.services.favorite_service import set_favorite
from backend.services.read_errors import ReadServiceError, RejectedByPolicyError
from backend.services.workspace_content_storage import WorkspaceContentStorageError
from backend.services.workspace_purge_grant import (
    consume_purge_grant,
    issue_purge_grant,
)
from backend.services.workspace_write import (
    WorkspaceCreateConflictError,
    WorkspaceDeleteRejectedError,
)

router = create_workspace_router()


@router.get("", response_model=WorkspaceListResponse, responses=REST_ERROR_RESPONSES)
def list_workspaces(
    svc: ServicesDep,
    actor: RestActorDep,
    session_factory: SessionFactoryDep,
):
    with session_factory.begin() as session:
        return {
            "data": svc.workspace_read.list_workspaces(
                session=session,
                actor=actor,
            ),
        }


@router.put(
    "/{workspace_id}/favorites/{target_kind}/{target_id}",
    response_model=FavoriteResponse,
    responses=REST_ERROR_RESPONSES,
)
def update_favorite(
    workspace_id: UUID,
    target_kind: FavoriteTargetKind,
    target_id: UUID,
    request_body: FavoriteUpdateRequest,
    actor: RestActorDep,
    _access: WorkspaceViewerAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
    control_session_factory: SessionFactoryDep,
):
    try:
        if target_kind == "agent_page":
            require_workspace_labs_feature(
                workspace_id, _access, control_session_factory, "agent"
            )
        with session_factory.begin() as session:
            return {
                "data": set_favorite(
                    session,
                    workspace_id=workspace_id,
                    actor=actor,
                    target_kind=target_kind,
                    target_id=target_id,
                    is_favorite=request_body.is_favorite,
                )
            }
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.post(
    "",
    status_code=201,
    response_model=WorkspaceCreateResponse,
    responses=REST_ERROR_RESPONSES,
)
def create_workspace(
    svc: ServicesDep,
    request_body: WorkspaceCreateRequest,
    actor: RestActorDep,
    session_factory: SessionFactoryDep,
):
    try:
        with session_factory.begin() as session:
            return {
                "data": svc.workspace_write.create_workspace(
                    session=session,
                    request=request_body,
                    actor=actor,
                )
            }
    except RejectedByPolicyError as exc:
        return read_service_error_response(exc)
    except WorkspaceCreateConflictError as exc:
        return build_rest_error_response(
            error_code=exc.error_code,
            message=str(exc) or exc.error_code,
            status_code=409,
        )


@router.get(
    "/{workspace_id}",
    response_model=WorkspaceDetailResponse,
    responses=REST_ERROR_RESPONSES,
)
def get_workspace(
    svc: ServicesDep,
    workspace_id: UUID,
    _actor: RestActorDep,
    _access: WorkspaceViewerAccessDep,
    control_session_factory: SessionFactoryDep,
):
    # Every field of WorkspaceDetail is a `workspace` column, and `workspace`
    # is control-plane -- a shard does not carry the table at all. This is the
    # same read `get_settings_policies` serves the policy cards from, so the
    # two routes have to answer off the same plane or `library_policy` means
    # two different things depending on which one you ask.
    try:
        with control_session_factory() as session:
            detail = svc.workspace_read.get_workspace(
                session=session,
                workspace_id=workspace_id,
            )
            return {"data": detail.model_copy(update={"role": _access.role})}
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.delete(
    "/{workspace_id}",
    response_model=WorkspaceDeleteResponse,
    responses={
        **REST_ERROR_RESPONSES,
        409: {"model": RESTConflictErrorBody},
        503: {"model": RESTErrorBody},
    },
)
def delete_workspace(
    svc: ServicesDep,
    workspace_id: UUID,
    actor: RestActorDep,
    _access: WorkspaceOwnerAccessDep,
    request: Request,
    session_factory: WorkspaceSessionFactoryDep,
    purge_contents: Annotated[
        bool,
        Query(
            alias="purge",
            description=(
                "Delete the workspace's content and operational rows as part "
                "of the deletion. Defaults to false, which refuses with a 409 "
                "listing what is retained; the client re-sends with purge=true "
                "once the owner has confirmed that second, destructive step."
            ),
        ),
    ] = False,
    # PURGE_AUTHZ_PLAN S-7: a header, never a query parameter -- a query
    # string lands in access logs and Referer headers, which a 5-minute
    # destructive credential must not.
    x_purge_grant: Annotated[str | None, Header(alias="X-Purge-Grant")] = None,
):
    from backend.domain.credential_input import (
        PURGE_GRANT_MAX_BYTES,
        ascii_token_is_valid,
    )
    from backend.services.credential_hashing import PURGE_GRANT_PREFIX

    if (
        purge_contents
        and x_purge_grant is not None
        and (
            not ascii_token_is_valid(x_purge_grant, PURGE_GRANT_MAX_BYTES)
            or not x_purge_grant.startswith(PURGE_GRANT_PREFIX)
        )
    ):
        return build_rest_error_response(
            error_code="purge_grant_required",
            message="workspace purge grant is missing, invalid, or expired",
            status_code=403,
        )
    # Both storage capabilities and the repository guard precede SQL deletion.
    # Keep the guard through commit and both byte cleanup calls.
    cleanup = None
    cleanup_stack = ExitStack()
    if purge_contents:
        container = get_container_from_app(request)
        try:
            cleanup = cleanup_stack.enter_context(
                container.get_services().workspace_content_storage.prepare(workspace_id)
            )
        except WorkspaceContentStorageError as exc:
            cleanup_stack.close()
            return build_rest_error_response(
                error_code=exc.error_code, message=str(exc), status_code=exc.status_code
            )
    with cleanup_stack:
        try:
            with session_factory.begin() as session:
                if purge_contents:
                    # Take the media-intent -> workspace -> user -> membership
                    # locks before touching the grant row. Besides closing the
                    # earlier dependency-check race, this matches media writes and
                    # membership changes without introducing a lock cycle.
                    svc.workspace_write.require_delete_authorization(
                        session=session,
                        workspace_id=workspace_id,
                        actor=actor,
                    )
                    # S-4: one conditional DELETE, in the SAME transaction as the
                    # purge it gates, before purge_workspace_data runs -- doing
                    # this after would find its own grant row already destroyed
                    # by the purge and 403 every valid request (T-4/T-9). A
                    # rollback of this transaction (T-8) undoes the DELETE along
                    # with everything else, so a failed purge leaves the grant
                    # usable for a retry.
                    if not consume_purge_grant(
                        session,
                        user_id=actor.user_id,
                        workspace_id=workspace_id,
                        token=x_purge_grant,
                    ):
                        raise RejectedByPolicyError(
                            "workspace purge grant is missing, invalid, or expired",
                            error_code="purge_grant_required",
                        )
                    # S-2: the service re-checks this scope itself; it is not
                    # persisted anywhere and exists only for this one call.
                    actor = replace(actor, scopes=actor.scopes + ("workspace-purge",))
                deleted = svc.workspace_write.delete_workspace(
                    session=session,
                    workspace_id=workspace_id,
                    actor=actor,
                    purge_contents=purge_contents,
                )
        except ReadServiceError as exc:
            return read_service_error_response(exc)
        except WorkspaceDeleteRejectedError as exc:
            extra = (
                {
                    "blockers": [
                        {"code": code, "count": count}
                        for code, count in sorted(exc.blockers.items())
                    ]
                }
                if exc.blockers
                else None
            )
            if exc.blockers:
                # S-3: minted in a SEPARATE, freshly-committed transaction. The
                # transaction above already rolled back (it raised from inside
                # `session_factory.begin()`), so a grant written there would
                # never have survived to be returned. Only for a
                # purge-recoverable refusal (non-empty blockers). Policy denials
                # never reach this branch, and no grant can fix those.
                try:
                    with session_factory.begin() as grant_session:
                        # The refusal transaction has rolled back.  Re-lock and
                        # re-check both the workspace and the live owner before
                        # inserting its FK child: another owner may have deleted
                        # the workspace (or changed this actor's role) in between.
                        svc.workspace_write.require_delete_authorization(
                            session=grant_session,
                            workspace_id=workspace_id,
                            actor=actor,
                        )
                        purge_grant, purge_grant_expires_at = issue_purge_grant(
                            grant_session,
                            user_id=actor.user_id,
                            workspace_id=workspace_id,
                        )
                except ReadServiceError as grant_exc:
                    return read_service_error_response(grant_exc)
                extra["purge_grant"] = purge_grant
                extra["purge_grant_expires_at"] = purge_grant_expires_at
            return build_rest_error_response(
                error_code=exc.error_code,
                message=str(exc) or exc.error_code,
                status_code=409,
                extra=extra,
            )
        # Only after the transaction above has committed. The database is the
        # record of what exists, so bytes must not disappear while a rollback could
        # still restore the rows that referenced them. Orphaned bytes are wasted
        # disk, not a correctness failure, so a purge failure is logged rather than
        # turned into an error for a deletion the owner already confirmed and that
        # has, at this point, already happened. Both stores were capability-checked
        # before deletion and the Git management guard is still held here.
        if purge_contents:
            try:
                cleanup.purge()
            except Exception:  # pragma: no cover - defensive, see comment above
                logger.exception(
                    "workspace content purge failed after deletion committed",
                    extra={"workspace_id": str(workspace_id)},
                )
        return {"data": {"deleted_workspace_id": deleted}}
