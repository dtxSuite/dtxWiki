import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request

from backend.api.deps import RestActorDep, SessionFactoryDep
from backend.policy.trust_boundaries import (
    check_actor_can_access,
    required_role_to_action,
)
from backend.policy.workspace_resolution import (
    WorkspaceAmbiguityError,
    resolve_workspace_for_actor,
    workspace_existence_is_hidden,
)

# Keep the logger name used by existing workspace route diagnostics.
logger = logging.getLogger("backend.api.read")


def require_workspace_access(
    request: Request,
    actor: RestActorDep,
    session_factory: SessionFactoryDep,
) -> None:
    raw_workspace_id = request.path_params.get("workspace_id")
    if raw_workspace_id is None:
        return
    workspace_id = UUID(str(raw_workspace_id))
    with session_factory() as session:
        try:
            ws = resolve_workspace_for_actor(
                session=session,
                actor=actor,
                requested_workspace_id=workspace_id,
            )
            check_actor_can_access(
                actor,
                ws.workspace_id,
                required_role_to_action(required_role_for_request(request)),
                session=session,
            )
        except WorkspaceAmbiguityError as exc:
            if workspace_existence_is_hidden(
                session,
                actor=actor,
                workspace_id=workspace_id,
            ):
                raise HTTPException(
                    status_code=404,
                    detail={
                        "error_code": "not_found",
                        "message": "workspace not found",
                    },
                ) from exc
            raise HTTPException(
                status_code=403,
                detail={
                    "error_code": "workspace_ambiguous",
                    "message": str(exc) or "workspace access denied",
                },
            ) from exc
        except PermissionError as exc:
            if workspace_existence_is_hidden(
                session,
                actor=actor,
                workspace_id=workspace_id,
            ):
                raise HTTPException(
                    status_code=404,
                    detail={
                        "error_code": "not_found",
                        "message": "workspace not found",
                    },
                ) from exc
            error_code = str(exc).split(":", 1)[0] or "workspace_access_denied"
            raise HTTPException(
                status_code=403,
                detail={
                    "error_code": error_code,
                    "message": str(exc) or "workspace access denied",
                },
            ) from exc


def required_role_for_request(request: Request) -> str:
    if request.method == "GET":
        return "viewer"
    if request.method == "PUT" and _authorization_path(request).endswith(
        "/favorites/{target_kind}/{target_id}"
    ):
        return "viewer"
    if request.method == "POST":
        path = _authorization_path(request)
        if path.endswith(("/search", "/feedback")) or path in {
            "/api/v1/workspaces/{workspace_id}/ask/sessions",
            "/api/v1/workspaces/{workspace_id}/ask/sessions/{ask_session_id}/turns",
        }:
            return "viewer"
    return "editor"


def _authorization_path(request: Request) -> str:
    """The path an authorization decision may look at.

    The matched route's template when there is one, otherwise the ASGI path
    the router matched. Never ``request.url``: Starlette rebuilds that from
    the client-supplied Host header, so ``Host: x/search?`` made every POST
    look like a viewer-level search.
    """

    route = request.scope.get("route")
    template = getattr(route, "path", None)
    if isinstance(template, str) and template:
        return template
    return str(request.scope.get("path") or "")


def create_workspace_router() -> APIRouter:
    return APIRouter(
        prefix="/workspaces",
        tags=["read"],
        dependencies=[Depends(require_workspace_access)],
    )
