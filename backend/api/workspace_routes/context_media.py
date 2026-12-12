from dataclasses import replace
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Query

from backend.api.deps import (
    RestActorDep,
    ServicesDep,
    SessionFactoryDep,
    WorkspaceAdminAccessDep,
    WorkspaceSessionFactoryDep,
    WorkspaceViewerAccessDep,
)
from backend.api.rest_responses import REST_ERROR_RESPONSES
from backend.api.workspace_routes.common import create_workspace_router
from backend.app.errors import build_rest_error_response
from backend.context_media.domain import ActorIdentity
from backend.policy.rbac import role_allows
from backend.schemas.context_media import (
    ContextMediaAssetUsageResponse,
    ContextMediaAttachmentListResponse,
    ContextMediaOrphanListResponse,
)
from backend.services.actor_display import resolve_actor_display_names
from backend.services.context_media_attachments import (
    asset_usage_read_projection,
    attachment_read_projection,
    decode_attachment_cursor,
    encode_attachment_cursor,
)
from backend.services.context_media_orphan_sweep import (
    list_orphans as list_context_media_orphans,
)
from backend.services.context_media_orphan_sweep import orphan_read_projection
from backend.services.context_media_policy import read_context_media_policy

router = create_workspace_router()


@router.get(
    "/{workspace_id}/context/media/orphans",
    response_model=ContextMediaOrphanListResponse,
    responses=REST_ERROR_RESPONSES,
)
def list_workspace_context_media_orphans(
    workspace_id: UUID,
    access: WorkspaceAdminAccessDep,
    actor: RestActorDep,
    session_factory: WorkspaceSessionFactoryDep,
    control_session_factory: SessionFactoryDep,
):
    # Epic-2 D-7. Kept as a comment, not a docstring: FastAPI publishes a
    # route docstring as this route's `description` in the unauthenticated
    # /openapi.json. (260912 review: the earlier version of this comment said
    # "kept out of the docstring" and then wrote one anyway two lines below --
    # a comment isn't a statement, so that text stayed the docstring and
    # shipped in the public schema. get_settings_policies chose the right
    # shape; this route now matches it.)
    #
    # Every current Context-media orphan for this workspace, regardless of
    # age: visibility is not retention-gated -- only the automatic
    # ``context_media_orphan_sweep`` job is.
    #
    # Workspace-admin scope, unlike the viewer-readable job listing: the rows
    # carry asset filenames and uploader identities, so this is storage
    # housekeeping rather than general status visibility.
    with session_factory() as session:
        items = list_context_media_orphans(
            session,
            workspace_id=workspace_id,
            actor=replace(
                actor,
                workspace_id=workspace_id,
                role=access.role,
                workspace_role=access.role,
            ),
        )
    # The uploader label is resolved on the CONTROL session: `users` is an
    # identity-plane table (plan §2), so the workspace-plane listing above
    # deliberately does not touch it. Same directory-then-route split the
    # media access policy already uses.
    #
    # The Activity routes also use the control plane for `users`, via
    # DeferredIdentityLabels. list_changes and list_recent_review_decisions
    # still resolve labels through services on the workspace session.
    # ACTOR_DISPLAY_IDENTITY_READERS in test_workspace_plane_boundary.py
    # records those reads.
    with control_session_factory() as control_session:
        names = resolve_actor_display_names(
            control_session,
            ((item.created_by_actor_kind, item.created_by_actor_id) for item in items),
        )
    return {
        "data": {
            "items": [
                orphan_read_projection(
                    item,
                    uploaded_by_display_name=names[
                        (item.created_by_actor_kind, item.created_by_actor_id)
                    ],
                )
                for item in items
            ],
        }
    }


@router.get(
    "/{workspace_id}/context/media/attachments",
    response_model=ContextMediaAttachmentListResponse,
    responses=REST_ERROR_RESPONSES,
)
def list_workspace_context_media_attachments(
    svc: ServicesDep,
    workspace_id: UUID,
    actor: RestActorDep,
    access: WorkspaceViewerAccessDep,
    control_session_factory: SessionFactoryDep,
    scope: Annotated[Literal["mine", "workspace"], Query()] = "mine",
    usage: Annotated[Literal["all", "used", "unused"], Query()] = "all",
    orphan_only: bool = False,
    page_id: UUID | None = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: str | None = None,
):
    # Kept as a comment, not a docstring: FastAPI publishes a route docstring
    # as this route's `description` in the unauthenticated /openapi.json.
    #
    # Context attachments in one workspace, newest first.
    #
    # ``scope=mine`` is the default and needs only viewer membership: it
    # discloses nothing the caller did not upload themselves, and defaulting
    # to it keeps the contract role-independent. ``scope=workspace`` names
    # other people's files and uploaders, so it carries the same owner gate
    # the orphan listing established.
    #
    # An owner's "every attachment" is every attachment on a page they can
    # read -- see ``list_workspace_usage``.
    #
    # ``usage`` counts every version, including ones the caller cannot read;
    # ``has_unreadable_usage`` marks rows where some of that usage is hidden.
    #
    # ``orphan_only`` is not ``usage=unused``: unused still contains assets an
    # open draft protects, while orphan_only applies the sweep's own
    # predicate, so what this filter shows is exactly what the sweep reclaims.

    if scope == "workspace" and not role_allows(access.role, "owner"):
        return build_rest_error_response(
            error_code="workspace_role_insufficient",
            message="Listing every uploader's attachments requires the owner role.",
            status_code=403,
        )
    viewer = ActorIdentity(actor.actor_kind, str(actor.actor_id))
    # `has_more`/`next_cursor` come from the repository's SQL window; every
    # filter, `usage` included, runs before that window is cut.
    page, has_more, next_after = svc.context_media.list_workspace_assets(
        workspace_id=workspace_id,
        viewer=viewer,
        viewer_role=access.role,
        created_by=viewer if scope == "mine" else None,
        page_id=page_id,
        orphan_only=orphan_only,
        used=None if usage == "all" else usage == "used",
        filename_contains=q,
        after=decode_attachment_cursor(cursor),
        limit=limit,
    )
    next_cursor = (
        encode_attachment_cursor(next_after[0], next_after[1])
        if has_more and next_after is not None
        else None
    )
    # The identity-plane read runs only after the workspace session above has
    # closed: `users` is control-plane, and holding both open puts two
    # IMMEDIATE transactions on one SQLite file. Same split as the orphan
    # listing directly above.
    with control_session_factory() as control_session:
        retention_policy = read_context_media_policy(
            control_session,
            workspace_id,
            svc.settings_svc.orphan_retention_hours,
        )
        names = resolve_actor_display_names(
            control_session,
            (
                (item.asset.asset.created_by.kind, str(item.asset.asset.created_by.id))
                for item in page
            ),
        )
    caller_may_delete = role_allows(access.role, "editor")
    return {
        "data": {
            "items": [
                attachment_read_projection(
                    item,
                    workspace_id=workspace_id,
                    uploaded_by_display_name=names[
                        (
                            item.asset.asset.created_by.kind,
                            str(item.asset.asset.created_by.id),
                        )
                    ],
                    viewer_actor_kind=actor.actor_kind,
                    viewer_actor_id=str(actor.actor_id),
                    caller_may_delete=caller_may_delete,
                )
                for item in page
            ],
            "next_cursor": next_cursor,
            "scope": scope,
            "retention_policy": retention_policy.metadata(),
        }
    }


@router.get(
    "/{workspace_id}/context/media/assets/{asset_id}/usage",
    response_model=ContextMediaAssetUsageResponse,
    responses=REST_ERROR_RESPONSES,
)
def list_context_media_asset_usage(
    svc: ServicesDep,
    workspace_id: UUID,
    asset_id: UUID,
    actor: RestActorDep,
    access: WorkspaceViewerAccessDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    cursor: str | None = None,
):
    # Versions the caller can read that reference one attachment, newest
    # first. Membership plus the parent page's visibility gate the asset;
    # every listed version passes the ordinary version read rule. Versions
    # the caller cannot read are never listed -- only `has_unreadable_usage`
    # says they exist.
    page = svc.context_media.list_asset_version_usage(
        workspace_id=workspace_id,
        asset_id=asset_id,
        viewer=ActorIdentity(actor.actor_kind, str(actor.actor_id)),
        viewer_role=access.role,
        after=decode_attachment_cursor(cursor),
        limit=limit,
    )
    if page is None:
        return build_rest_error_response(
            error_code="not_found",
            message="media not found",
            status_code=404,
        )
    return {"data": asset_usage_read_projection(page)}
