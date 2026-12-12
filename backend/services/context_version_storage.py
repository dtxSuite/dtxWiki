"""SQL publication bridge; callers hold the existing publication transaction."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.context_versions.application import ContextVersionWriter
from backend.context_versions.domain import (
    ContentPayload,
    ContextVersionStorageError,
    SnapshotRecord,
)
from backend.domain.read_errors import (
    ContextStorageServiceError as ContextStorageServiceError,
)
from backend.models.context import ContextPage, ContextPageVersion, ContextVersionParent
from backend.models.workspace import Workspace
from backend.repositories.workspace_scoped import (
    get_in_workspace,
    select_in_workspace,
    select_projection_in_workspace,
)


def resolve_writer(
    session: Session, writer: ContextVersionWriter | None = None
) -> ContextVersionWriter:
    resolved = (
        writer if writer is not None else session.info.get("context_version_writer")
    )
    if resolved is None:
        raise ContextStorageServiceError("context_repository_unavailable")
    return resolved


def ordered_parent_version_ids(session: Session, version: ContextPageVersion) -> tuple:
    additional = session.scalars(
        select_in_workspace(
            ContextVersionParent,
            workspace_id=version.workspace_id,
            conditions=(
                ContextVersionParent.page_id == version.page_id,
                ContextVersionParent.version_id == version.id,
            ),
        )
        .with_only_columns(ContextVersionParent.parent_version_id)
        .order_by(ContextVersionParent.ordinal)
    ).all()
    values = ([version.parent_version_id] if version.parent_version_id else []) + list(
        additional
    )
    if version.id in values or len(set(values)) != len(values):
        raise ContextStorageServiceError("context_snapshot_invalid")
    return tuple(values)


def ordered_parent_oids(
    session: Session, version: ContextPageVersion
) -> tuple[str, ...]:
    result = []
    for parent_id in ordered_parent_version_ids(session, version):
        parent = get_in_workspace(
            session,
            ContextPageVersion,
            workspace_id=version.workspace_id,
            resource_id=parent_id,
        )
        if parent is None or parent.page_id != version.page_id or not parent.commit_oid:
            raise ContextStorageServiceError("context_snapshot_invalid")
        result.append(parent.commit_oid)
    return tuple(result)


def freeze_context_version(
    session: Session, page: ContextPage, version: ContextPageVersion, writer=None
) -> SnapshotRecord:
    """Finish a draft without changing the published ref."""
    prepared = prepare_publication(session, page, version, writer)
    version.commit_oid = prepared.commit_oid
    version.content_byte_size = prepared.content_byte_size
    version.version_status = "closed"
    version.body_md = None
    # New commits archive the map; older content-only commits retain their map.
    resolved = resolve_writer(session, writer)
    if (
        resolved.reader.read_block_map(
            workspace_id=page.workspace_id,
            page_id=page.id,
            commit_oid=prepared.commit_oid,
            descriptor=version.content_descriptor(),
        )
        is not None
    ):
        version.block_map = None
    session.add(version)
    session.flush()
    return prepared


def prepare_publication(
    session: Session,
    page: ContextPage,
    version: ContextPageVersion,
    writer: ContextVersionWriter | None = None,
) -> SnapshotRecord:
    """Prepare immutable bytes before changing SQL snapshot states."""
    writer = resolve_writer(session, writer)
    parents = ordered_parent_oids(session, version)
    try:
        if not writer.repository_exists(page.workspace_id):
            has_objects = session.scalar(
                select_projection_in_workspace(
                    ContextPageVersion,
                    workspace_id=page.workspace_id,
                    columns=(ContextPageVersion.id,),
                    predicates=(ContextPageVersion.commit_oid.is_not(None),),
                ).limit(1)
            )
            if has_objects is not None:
                raise ContextStorageServiceError("context_snapshot_invalid")
        return writer.prepare_snapshot(
            workspace_id=page.workspace_id,
            page_id=page.id,
            version_id=version.id,
            created_at=version.created_at,
            payload=ContentPayload(
                data=version.body_md.encode("utf-8"),
                descriptor=version.content_descriptor(),
                block_map=version.block_map,
            ),
            parents=parents,
            existing_oid=version.commit_oid,
        )
    except ContextVersionStorageError as exc:
        raise ContextStorageServiceError(exc.code) from exc


def align_publication(
    session: Session, page: ContextPage, commit_oid: str | None, writer=None
) -> None:
    """Move the derived head and keep only the live snapshot's SQL body.

    Publication, replay, history repair and approval undo share this operation.
    The caller retains the publication transaction until commit or rollback.
    """
    writer = resolve_writer(session, writer)
    if commit_oid is None and page.current_published_version_id is not None:
        raise ContextStorageServiceError("context_snapshot_invalid")
    try:
        if commit_oid is not None:
            _align_database_bodies(session, page, commit_oid, writer.reader)
        writer.align_head(page.workspace_id, page.id, commit_oid)
    except ContextVersionStorageError as exc:
        raise ContextStorageServiceError(exc.code) from exc


def _align_database_bodies(session, page, commit_oid, reader) -> None:
    from backend.context_versions.codecs import codec_for

    current = session.scalar(
        select_in_workspace(
            ContextPageVersion,
            workspace_id=page.workspace_id,
            conditions=(
                ContextPageVersion.page_id == page.id,
                ContextPageVersion.commit_oid == commit_oid,
                ContextPageVersion.version_status == "published_snapshot",
            ),
        )
    )
    if current is None:
        raise ContextStorageServiceError("context_snapshot_invalid")
    data = reader.read(
        workspace_id=page.workspace_id,
        page_id=page.id,
        commit_oid=commit_oid,
        descriptor=current.content_descriptor(),
    )
    if len(data) != current.content_byte_size or (
        current._body_md is not None and data != current._body_md.encode("utf-8")
    ):
        raise ContextStorageServiceError("context_snapshot_invalid")
    if current._body_md is None:
        current.body_md = codec_for(current.content_descriptor()).decode(data)
    archived_map = reader.read_block_map(
        workspace_id=page.workspace_id,
        page_id=page.id,
        commit_oid=commit_oid,
        descriptor=current.content_descriptor(),
    )
    if archived_map is not None:
        if current._block_map is not None and current._block_map != archived_map:
            raise ContextStorageServiceError("context_snapshot_invalid")
        if current._block_map is None:
            current.block_map = archived_map
    historical = session.scalars(
        select_in_workspace(
            ContextPageVersion,
            workspace_id=page.workspace_id,
            conditions=(
                ContextPageVersion.page_id == page.id,
                ContextPageVersion.version_status.in_(
                    ("closed", "superseded_snapshot")
                ),
                ContextPageVersion.body_md.is_not(None),
            ),
        )
    )
    for version in historical:
        stored = version._body_md
        if stored is not None:
            if version.commit_oid is None:
                raise ContextStorageServiceError("context_snapshot_invalid")
            data = reader.read(
                workspace_id=page.workspace_id,
                page_id=page.id,
                commit_oid=version.commit_oid,
                descriptor=version.content_descriptor(),
            )
            if data != stored.encode("utf-8") or len(data) != version.content_byte_size:
                raise ContextStorageServiceError("context_snapshot_invalid")
        archived_map = reader.read_block_map(
            workspace_id=page.workspace_id,
            page_id=page.id,
            commit_oid=version.commit_oid,
            descriptor=version.content_descriptor(),
        )
        if archived_map is not None and (
            version._block_map is not None and version._block_map != archived_map
        ):
            raise ContextStorageServiceError("context_snapshot_invalid")
        version.body_md = None
        # Legacy content-only commits cannot recover the original identities.
        # Release the SQL copy only after verifying the exact archived map.
        if archived_map is not None:
            version.block_map = None
    session.flush()


def verify_context_storage(session: Session, store) -> dict[str, int]:
    """Installation operator verification, scoped independently per workspace."""
    checked = workspaces = 0
    for workspace_id in session.scalars(select(Workspace.id)):
        checked += _verify_workspace(session, store, workspace_id)
        workspaces += 1
    return {"verified_snapshots": checked, "workspaces": workspaces}


def _verify_workspace(session: Session, store, workspace_id) -> int:
    versions = list(
        session.scalars(
            select_in_workspace(ContextPageVersion, workspace_id=workspace_id)
        )
    )
    by_id = {version.id: version for version in versions}
    checked = 0
    for version in versions:
        snapshot = version.version_status in {
            "published_snapshot",
            "superseded_snapshot",
            "closed",
        }
        if snapshot != (version.commit_oid is not None):
            raise ContextStorageServiceError("context_snapshot_invalid")
        if (version._body_md is None) != (
            version.version_status in {"closed", "superseded_snapshot"}
        ):
            raise ContextStorageServiceError("context_snapshot_invalid")
        if not snapshot:
            continue
        try:
            data = store.verify_snapshot(
                workspace_id=workspace_id,
                page_id=version.page_id,
                version_id=version.id,
                commit_oid=version.commit_oid,
                descriptor=version.content_descriptor(),
            )
        except ContextVersionStorageError as exc:
            raise ContextStorageServiceError(exc.code) from exc
        try:
            archived_map = store.read_block_map(
                workspace_id=workspace_id,
                page_id=version.page_id,
                commit_oid=version.commit_oid,
                descriptor=version.content_descriptor(),
            )
        except ContextVersionStorageError as exc:
            raise ContextStorageServiceError(exc.code) from exc
        if archived_map is not None and (
            (version._block_map is not None and version._block_map != archived_map)
            or (
                version.version_status == "published_snapshot"
                and version._block_map is None
            )
        ):
            raise ContextStorageServiceError("context_snapshot_invalid")
        if len(data) != version.content_byte_size:
            raise ContextStorageServiceError("context_snapshot_invalid")
        if store.read_parents(
            workspace_id=workspace_id,
            page_id=version.page_id,
            commit_oid=version.commit_oid,
        ) != ordered_parent_oids(session, version):
            raise ContextStorageServiceError("context_snapshot_invalid")
        if version._body_md is not None:
            valid = data == version._body_md.encode("utf-8")
        else:
            from backend.context_versions.codecs import codec_for
            from backend.utils.content_hash import content_hash

            valid = (
                content_hash(codec_for(version.content_descriptor()).decode(data))
                == version.content_hash
            )
        if not valid:
            raise ContextStorageServiceError("context_snapshot_invalid")
        checked += 1
    heads = {}
    for page in session.scalars(
        select_in_workspace(ContextPage, workspace_id=workspace_id)
    ):
        if page.current_published_version_id is not None:
            version = by_id.get(page.current_published_version_id)
            if (
                version is None
                or version.page_id != page.id
                or version.version_status != "published_snapshot"
                or not version.commit_oid
            ):
                raise ContextStorageServiceError("context_snapshot_invalid")
            heads[page.id] = version.commit_oid
    try:
        if store.list_heads(workspace_id) != heads:
            raise ContextStorageServiceError("context_snapshot_invalid")
    except ContextVersionStorageError as exc:
        raise ContextStorageServiceError(exc.code) from exc
    return checked


def maintenance_observations(session) -> dict:
    """Last job outcomes; no new mutable storage or separate metrics table."""
    from backend.models.job import Job

    summary = {}
    workspace_ids = list(session.scalars(select(Workspace.id)))
    for state in ("completed", "failed"):
        jobs = [
            session.scalar(
                select_in_workspace(
                    Job,
                    workspace_id=workspace_id,
                    conditions=(
                        Job.job_type == "context_repository_maintenance",
                        Job.status == state,
                    ),
                )
                .order_by(Job.updated_at.desc())
                .limit(1)
            )
            for workspace_id in workspace_ids
        ]
        job = max(
            (job for job in jobs if job is not None),
            key=lambda row: row.updated_at,
            default=None,
        )
        summary["last_success" if state == "completed" else "last_failure"] = (
            {
                "at": job.updated_at.isoformat(),
                "workspace_id": str(job.workspace_id),
                "error": job.last_error if state == "failed" else None,
            }
            if job
            else None
        )
    return summary
