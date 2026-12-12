from uuid import UUID

from fastapi import status

from backend.api.deps import (
    RestActorDep,
    ServicesDep,
    SessionFactoryDep,
    WorkspaceEditorAccessDep,
    WorkspaceSessionFactoryDep,
    WorkspaceViewerAccessDep,
    read_service_error_response,
    require_workspace_labs_feature,
    require_workspace_labs_owner,
    workspace_labs_feature_enabled,
)
from backend.api.rest_responses import REST_ERROR_RESPONSES
from backend.api.workspace_routes.common import create_workspace_router
from backend.policy.trust_boundaries import actor_can_read_drafts
from backend.schemas.read import (
    TreeListResponse,
    TreeNodeIndexPreviewResponse,
    TreeNodeResponse,
)
from backend.schemas.tree import (
    TreeFolderCreateRequest,
    TreeMoveRequest,
    TreeNodeUpdate,
    TreeReorderRequest,
)
from backend.services.read_errors import ReadNotFoundError, ReadServiceError
from backend.services.tree_service import require_tree_node

router = create_workspace_router()


def _require_labs_tree_section(
    section, workspace_id, access, control_session_factory, *, write=False
):
    if section in {"agent", "ask"}:
        if write and section == "ask":
            require_workspace_labs_owner(access)
        require_workspace_labs_feature(
            workspace_id, access, control_session_factory, section
        )


def _require_labs_tree_node(
    session, workspace_id, node_id, access, control_session_factory, *, write=False
):
    node = require_tree_node(session, workspace_id, node_id)
    _require_labs_tree_section(
        node.section, workspace_id, access, control_session_factory, write=write
    )
    target_section = {"agent_page": "agent", "ask_session": "ask"}.get(node.target_kind)
    if target_section is not None and target_section != node.section:
        _require_labs_tree_section(
            target_section,
            workspace_id,
            access,
            control_session_factory,
            write=write,
        )


@router.get(
    "/{workspace_id}/tree",
    response_model=TreeListResponse,
    responses=REST_ERROR_RESPONSES,
)
def get_tree(
    svc: ServicesDep,
    workspace_id: UUID,
    actor: RestActorDep,
    _access: WorkspaceViewerAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
    control_session_factory: SessionFactoryDep,
    section: str | None = None,
    include_archived: bool = False,
):
    _require_labs_tree_section(section, workspace_id, _access, control_session_factory)
    hidden_sections = {
        feature
        for feature in ("agent", "ask")
        if not workspace_labs_feature_enabled(
            workspace_id, _access, control_session_factory, feature
        )
    }
    with session_factory() as session:
        data = svc.tree_read.list_tree_data(
            session=session,
            workspace_id=workspace_id,
            section=section,
            # archived titles (folders, ask-session refs) are an editor
            # affordance; a viewer's request silently degrades to the
            # visible tree instead of leaking them (design 3.3)
            include_archived=include_archived and actor_can_read_drafts(actor),
            # A-9: the tree is an access surface — filter per actor like
            # get_index/resources instead of serving every node title.
            actor=actor,
        )
        data.nodes = [
            node
            for node in data.nodes
            if node.section not in hidden_sections
            and not ("agent" in hidden_sections and node.target_kind == "agent_page")
            and not ("ask" in hidden_sections and node.target_kind == "ask_session")
        ]
        data.policies = {
            section: policy
            for section, policy in data.policies.items()
            if section not in hidden_sections
        }
        return {"data": data}


@router.post(
    "/{workspace_id}/tree/nodes",
    response_model=TreeNodeResponse,
    status_code=status.HTTP_201_CREATED,
    responses=REST_ERROR_RESPONSES,
)
def create_tree_folder(
    svc: ServicesDep,
    workspace_id: UUID,
    request_body: TreeFolderCreateRequest,
    actor: RestActorDep,
    _access: WorkspaceEditorAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
    control_session_factory: SessionFactoryDep,
):
    try:
        _require_labs_tree_section(
            request_body.section,
            workspace_id,
            _access,
            control_session_factory,
            write=True,
        )
        with session_factory.begin() as session:
            if request_body.parent_id is not None:
                _require_labs_tree_node(
                    session,
                    workspace_id,
                    request_body.parent_id,
                    _access,
                    control_session_factory,
                    write=True,
                )
            return {
                "data": svc.tree.create_folder(
                    session=session,
                    workspace_id=workspace_id,
                    request=request_body,
                    actor_kind=actor.actor_kind,
                    actor_id=actor.actor_id,
                )
            }
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.get(
    "/{workspace_id}/tree/nodes/{node_id}",
    response_model=TreeNodeResponse,
    responses=REST_ERROR_RESPONSES,
)
def get_tree_node(
    svc: ServicesDep,
    workspace_id: UUID,
    node_id: UUID,
    actor: RestActorDep,
    _access: WorkspaceViewerAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
    control_session_factory: SessionFactoryDep,
):
    try:
        with session_factory() as session:
            _require_labs_tree_node(
                session, workspace_id, node_id, _access, control_session_factory
            )
            return {
                "data": svc.tree_read.get_node(
                    session=session,
                    workspace_id=workspace_id,
                    node_id=node_id,
                    # gate the single-node read per actor (A-9): a viewer must
                    # not read a sensitive/draft node's metadata by node id
                    actor=actor,
                )
            }
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.get(
    "/{workspace_id}/tree/nodes/{node_id}/index-preview",
    response_model=TreeNodeIndexPreviewResponse,
    responses=REST_ERROR_RESPONSES,
)
def get_tree_node_index_preview(
    svc: ServicesDep,
    workspace_id: UUID,
    node_id: UUID,
    actor: RestActorDep,
    _access: WorkspaceViewerAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
    control_session_factory: SessionFactoryDep,
):
    # C-6 (design 12.1). Kept as a comment, not a docstring: FastAPI publishes
    # a route docstring as the OpenAPI `description` in the unauthenticated
    # /openapi.json, where a design-item code -- and this route's internals --
    # are noise at best and a leak at worst. (260912 review: the earlier
    # version of this comment said "kept out of the docstring" and then wrote
    # one anyway two lines below. get_settings_policies in settings.py used
    # a comment.)
    #
    # One folder's routing index, rendered exactly as ``get_index`` returns it
    # to an agent -- fanout truncation included, so the preview shows what the
    # agent will actually read rather than the untruncated folder.
    from backend.services.okf import resolve_workspace_slug
    from backend.services.okf_index import (
        IndexNodeNotFoundError,
        build_routing_index,
    )

    try:
        with session_factory() as session:
            _require_labs_tree_node(
                session, workspace_id, node_id, _access, control_session_factory
            )
            workspace_slug = resolve_workspace_slug(session, workspace_id)
            if workspace_slug is None:
                raise ReadNotFoundError("workspace not found")
            # resolve the node's section first: the Agent screen previews
            # agent-section folders, which the default (context, library)
            # projection would 404
            node = svc.tree_read.get_node(
                session=session,
                workspace_id=workspace_id,
                node_id=node_id,
                actor=actor,
            )
            try:
                document = build_routing_index(
                    session,
                    workspace_id,
                    actor=actor,
                    workspace_slug=workspace_slug,
                    sections=(node.section,),
                    node=str(node_id),
                )
            except IndexNodeNotFoundError as exc:
                raise ReadNotFoundError("tree node not found") from exc
            return {
                "data": {
                    "markdown": document.markdown,
                    "entries": [
                        {
                            "kind": entry.kind,
                            "id": entry.target_id,
                            "title": entry.title,
                            "href": entry.href(workspace_id),
                            "summary": entry.summary,
                            "count": entry.count,
                            "draft": entry.draft,
                        }
                        for entry in document.entries
                    ],
                    "overflow": document.overflow,
                }
            }
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.patch(
    "/{workspace_id}/tree/nodes/{node_id}",
    response_model=TreeNodeResponse,
    responses=REST_ERROR_RESPONSES,
)
def update_tree_node(
    svc: ServicesDep,
    workspace_id: UUID,
    node_id: UUID,
    request_body: TreeNodeUpdate,
    actor: RestActorDep,
    _access: WorkspaceEditorAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
    control_session_factory: SessionFactoryDep,
):
    try:
        with session_factory.begin() as session:
            _require_labs_tree_node(
                session,
                workspace_id,
                node_id,
                _access,
                control_session_factory,
                write=True,
            )
            return {
                "data": svc.tree.update_node(
                    session=session,
                    workspace_id=workspace_id,
                    node_id=node_id,
                    request=request_body,
                    actor_kind=actor.actor_kind,
                    actor_id=actor.actor_id,
                    actor=actor,
                )
            }
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.delete(
    "/{workspace_id}/tree/nodes/{node_id}",
    response_model=TreeNodeResponse,
    responses=REST_ERROR_RESPONSES,
)
def delete_tree_node(
    svc: ServicesDep,
    workspace_id: UUID,
    node_id: UUID,
    actor: RestActorDep,
    _access: WorkspaceEditorAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
    control_session_factory: SessionFactoryDep,
):
    try:
        with session_factory.begin() as session:
            _require_labs_tree_node(
                session,
                workspace_id,
                node_id,
                _access,
                control_session_factory,
                write=True,
            )
            return {
                "data": svc.tree.archive_node(
                    session=session,
                    workspace_id=workspace_id,
                    node_id=node_id,
                    actor_kind=actor.actor_kind,
                    actor_id=actor.actor_id,
                    actor=actor,
                )
            }
    except ReadServiceError as exc:
        return read_service_error_response(exc)


@router.post(
    "/{workspace_id}/tree/move",
    response_model=TreeNodeResponse,
    responses=REST_ERROR_RESPONSES,
)
def move_tree_node(
    svc: ServicesDep,
    workspace_id: UUID,
    request_body: TreeMoveRequest,
    actor: RestActorDep,
    _access: WorkspaceEditorAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
    control_session_factory: SessionFactoryDep,
):
    try:
        with session_factory.begin() as session:
            for node_id in (request_body.node_id, request_body.new_parent_id):
                _require_labs_tree_node(
                    session,
                    workspace_id,
                    node_id,
                    _access,
                    control_session_factory,
                    write=True,
                )
            return {
                "data": svc.tree.move_node(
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


@router.post(
    "/{workspace_id}/tree/reorder",
    response_model=TreeNodeResponse,
    responses=REST_ERROR_RESPONSES,
)
def reorder_tree_node(
    svc: ServicesDep,
    workspace_id: UUID,
    request_body: TreeReorderRequest,
    actor: RestActorDep,
    _access: WorkspaceEditorAccessDep,
    session_factory: WorkspaceSessionFactoryDep,
    control_session_factory: SessionFactoryDep,
):
    try:
        with session_factory.begin() as session:
            node_ids = [request_body.root.node_id]
            anchor_id = getattr(request_body.root, "anchor_node_id", None)
            if anchor_id is not None:
                node_ids.append(anchor_id)
            for node_id in node_ids:
                _require_labs_tree_node(
                    session,
                    workspace_id,
                    node_id,
                    _access,
                    control_session_factory,
                    write=True,
                )
            return {
                "data": svc.tree.reorder_node(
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
