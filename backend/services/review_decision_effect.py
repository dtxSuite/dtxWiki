"""What a review decision changed, recorded so the decision can be undone.

A decision moves review and change-set statuses, page pointers and metadata,
and version statuses through several writers (rejection, publication,
supersession). Rather than mirror each writer, a session listener records the
value each tracked column held before the decision first changed it and the
value the decision left. The record rides in the decision's audit payload.
Undo proves those results did not move since and writes the recorded values back.
Later metadata changes outside the recorded effect, such as a tree rename when
the decision did not change the title, are preserved.

Guarded columns are the decision's result: if any moved since, undo would
discard later work and is refused. Advisory columns are maintenance state the
publication cleared on the decided page (its own stale warning, findings and
tasks); undo restores each one that nothing touched since, and never refuses
because a maintenance worker moved one.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import event, select
from sqlalchemy.orm import Session, attributes

from backend.models.audit import AuditEvent
from backend.models.change import ChangeOperation, ChangeSet
from backend.models.context import ContextPage, ContextPageVersion
from backend.models.delegated_task import ClientDelegatedTask
from backend.models.lint import LintFinding
from backend.models.review import ReviewItem
from backend.repositories.workspace_scoped import (
    get_in_workspace,
    select_in_workspace,
)

# Git snapshot fields require the current model. Older binaries must refuse
# these effects after a schema downgrade rather than access unknown columns.
EFFECT_FORMAT = 2

# model -> (table, guarded columns, advisory columns)
_TRACKED: dict[type, tuple[str, tuple[str, ...], tuple[str, ...]]] = {
    ContextPage: (
        "context_page",
        (
            "current_version_id",
            "current_published_version_id",
            "latest_draft_version_id",
            "lifecycle_status",
            "title",
            "page_type",
            "tags",
            "aliases",
            "placement_parent_node_id",
            "is_public",
            "public_exposure_scope",
            "public_exposed_version_id",
            "content_changed_at",
        ),
        ("stale_candidate",),
    ),
    ContextPageVersion: (
        "context_page_version",
        ("version_status",),
        (),
    ),
    ReviewItem: ("review_item", ("status", "claimed_by", "claimed_at"), ()),
    ChangeSet: ("change_set", ("status",), ()),
    # First-publishing an earlier draft synthesizes staged metadata for its
    # successors. Undo must remove those patches as well as restore the page.
    ChangeOperation: ("change_operation", ("diff_summary", "diff_ref"), ()),
    LintFinding: ("lint_finding", (), ("status", "resolved_at")),
    ClientDelegatedTask: ("client_delegated_task", (), ("status", "lease_expires_at")),
}
_MODEL_BY_TABLE = {table: model for model, (table, *_columns) in _TRACKED.items()}
_ADVISORY = {table: set(advisory) for table, _guarded, advisory in _TRACKED.values()}
# Rows that belong to the decided page, not to the pages publication touches
# on its behalf (dependents flagged stale keep their own maintenance state).
_PAGE_SCOPED = {
    ContextPage: "id",
    ChangeOperation: "target_id",
    LintFinding: "target_id",
    ClientDelegatedTask: "target_id",
}
_UUID_COLUMNS = {
    "current_version_id",
    "current_published_version_id",
    "latest_draft_version_id",
    "placement_parent_node_id",
    "public_exposed_version_id",
    "claimed_by",
}
_DATETIME_COLUMNS = {
    "content_changed_at",
    "resolved_at",
    "lease_expires_at",
    "claimed_at",
}


def _encode(value: object) -> object:
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime):
        aware = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        return aware.astimezone(UTC).isoformat()
    if isinstance(value, list | tuple):
        return [_encode(item) for item in value]
    return value


def _decode(column: str, value: object) -> object:
    if value is None:
        return None
    if column in _UUID_COLUMNS:
        return UUID(str(value))
    if column in _DATETIME_COLUMNS:
        return datetime.fromisoformat(str(value))
    if isinstance(value, list):
        return list(value)
    return value


class DecisionEffectRecorder:
    """Collect the tracked columns one decision changes on ``session``."""

    def __init__(self) -> None:
        self._before: dict[tuple[type, UUID], dict[str, object]] = {}
        self._objects: dict[tuple[type, UUID], object] = {}
        self._created: dict[str, set[UUID]] = {}
        # The decided Context page; set once the decision has locked it.
        self.page_id: UUID | None = None
        # A column changed while its prior value was not loaded has no
        # recorded "before"; such a decision is recorded as not undoable.
        self.complete = True

    def _in_scope(self, obj: object) -> bool:
        model = type(obj)
        if model not in _TRACKED:
            return False
        if isinstance(obj, ChangeOperation) and (
            obj.target_type != "context_page" or obj.operation != "metadata_patch"
        ):
            return False
        attribute = _PAGE_SCOPED.get(model)
        return attribute is None or getattr(obj, attribute) == self.page_id

    def _after_flush(self, session: Session, _flush_context: object) -> None:
        for obj in session.new:
            if self._in_scope(obj):
                table = _TRACKED[type(obj)][0]
                self._created.setdefault(table, set()).add(obj.id)
                self._objects[(type(obj), obj.id)] = obj
        for obj in session.dirty:
            model = type(obj)
            if not self._in_scope(obj) or obj.id in self._created.get(
                _TRACKED[model][0], ()
            ):
                continue
            key = (model, obj.id)
            _table, guarded, advisory = _TRACKED[model]
            for column in (*guarded, *advisory):
                history = attributes.get_history(obj, column)
                if not history.added:
                    continue
                before = self._before.setdefault(key, {})
                self._objects[key] = obj
                if column in before:
                    continue
                if history.deleted:
                    before[column] = history.deleted[0]
                else:
                    self.complete = False

    def effect(self, **extra: object) -> dict | None:
        """The changed columns as ``{table: {id: {column: [before, after]}}}``."""

        if not self.complete:
            return None
        rows: dict[str, dict[str, dict[str, list[object]]]] = {}
        # A newly materialized merge commit remains immutable after undo.
        # Record only its publication status so the ref can move away from it.
        for row_id in self._created.get("context_page_version", ()):
            version = self._objects[(ContextPageVersion, row_id)]
            if version.version_status == "published_snapshot":
                rows.setdefault("context_page_version", {})[str(row_id)] = {
                    "version_status": ["superseded_snapshot", "published_snapshot"]
                }
        for row_id in self._created.get("change_operation", ()):
            patch = self._objects[(ChangeOperation, row_id)]
            rows.setdefault("change_operation", {})[str(row_id)] = {
                column: [None, _encode(getattr(patch, column))]
                for column in _TRACKED[ChangeOperation][1]
            }
        for (model, row_id), before in self._before.items():
            obj = self._objects[(model, row_id)]
            changed = {
                column: [
                    "closed"
                    if isinstance(obj, ContextPageVersion)
                    and column == "version_status"
                    and value == "draft"
                    and obj.commit_oid
                    else _encode(value),
                    _encode(getattr(obj, column)),
                ]
                for column, value in before.items()
                if _encode(value) != _encode(getattr(obj, column))
            }
            if changed:
                rows.setdefault(_TRACKED[model][0], {})[str(row_id)] = changed
        page_row = rows.get("context_page", {}).get(str(self.page_id), {})
        if page_row.get("lifecycle_status", [None])[0] == "archived":
            # Publishing revived an archived page and its tree node; undo does
            # not re-run the archive cascade, so such an approval stays.
            return None
        return {
            "format": EFFECT_FORMAT,
            "page_id": str(self.page_id) if self.page_id is not None else None,
            "rows": rows,
            "created": {
                table: sorted(str(row_id) for row_id in ids)
                for table, ids in self._created.items()
                if table
                in {
                    "review_item",
                    "lint_finding",
                    "client_delegated_task",
                    "change_operation",
                }
            },
            **{key: _encode(value) for key, value in extra.items()},
        }


@contextmanager
def record_decision_effect(session: Session) -> Iterator[DecisionEffectRecorder]:
    # Earlier pending writes in this transaction belong to their own callers
    # (a bulk run decides several reviews in one transaction).
    session.flush()
    recorder = DecisionEffectRecorder()
    event.listen(session, "after_flush", recorder._after_flush)
    try:
        yield recorder
        session.flush()
    finally:
        event.remove(session, "after_flush", recorder._after_flush)


def _load_rows(
    session: Session, workspace_id: UUID, effect: dict
) -> dict[tuple[str, str], object] | None:
    loaded: dict[tuple[str, str], object] = {}
    for table, rows in effect.get("rows", {}).items():
        model = _MODEL_BY_TABLE.get(table)
        if model is None:
            return None
        for row_id in rows:
            obj = get_in_workspace(
                session, model, workspace_id=workspace_id, resource_id=UUID(row_id)
            )
            if obj is None:
                if all(column in _ADVISORY[table] for column in rows[row_id]):
                    continue
                return None
            loaded[(table, row_id)] = obj
    return loaded


def effect_still_current(
    session: Session, workspace_id: UUID, effect: dict, *, decided_at: datetime
) -> bool:
    """Whether every column the decision changed still holds what it left.

    A newer version of the page means someone wrote on top of the result,
    even where no tracked column moved (a fresh draft).
    """

    loaded = _load_rows(session, workspace_id, effect)
    if loaded is None:
        return False
    for (table, row_id), obj in loaded.items():
        for column, (_before, after) in effect["rows"][table][row_id].items():
            if column in _ADVISORY[table]:
                continue
            if _encode(getattr(obj, column)) != after:
                return False
    for review_id in effect["created"].get("review_item", []):
        review = get_in_workspace(
            session, ReviewItem, workspace_id=workspace_id, resource_id=UUID(review_id)
        )
        if review is None or review.status != "pending":
            return False
    page_id = effect.get("page_id")
    if page_id is not None:
        page = get_in_workspace(
            session, ContextPage, workspace_id=workspace_id, resource_id=UUID(page_id)
        )
        # Archiving can happen without changing a column this decision wrote.
        # It still retires the publication and must not be undone indirectly.
        if page is None or page.lifecycle_status == "archived":
            return False
        newer = session.scalar(
            select_in_workspace(
                ContextPageVersion,
                workspace_id=workspace_id,
                criteria=[
                    ContextPageVersion.page_id == UUID(page_id),
                    ContextPageVersion.created_at > decided_at,
                ],
            )
            .with_only_columns(ContextPageVersion.id)
            .limit(1)
        )
        if newer is not None:
            return False
    return True


def decision_audit_query(workspace_id: UUID, *, decided_at: datetime):
    """Find audits written with a decision using the workspace and time index."""
    window = timedelta(minutes=10)
    return select(AuditEvent).where(
        AuditEvent.workspace_id == workspace_id,
        AuditEvent.created_at.between(decided_at - window, decided_at + window),
    )


def publication_has_dependent_version(
    session, workspace_id, effect, *, decision_id, decided_at: datetime
):
    """Detect older drafts that took the approval's publication as a parent."""
    from backend.services.context_draft_workflow import history_for

    page_key = effect.get("page_id")
    if page_key is None:
        return False
    page_effect = effect.get("rows", {}).get("context_page", {}).get(page_key, {})
    published = page_effect.get("current_published_version_id")
    if not published or published[1] is None:
        return False
    page_id = UUID(page_key)
    publication = session.scalar(
        decision_audit_query(workspace_id, decided_at=decided_at)
        .with_only_columns(AuditEvent.payload["version_id"].as_string())
        .where(
            AuditEvent.target_kind == "context_page",
            AuditEvent.target_id == page_id,
            AuditEvent.action == "context_page.draft.publish",
            AuditEvent.payload["review_decision_id"].as_string() == str(decision_id),
        )
        .limit(1)
    )
    # Older supported decision effects already record the exact resulting head.
    published_id = UUID(publication or published[1])
    page = get_in_workspace(
        session, ContextPage, workspace_id=workspace_id, resource_id=page_id
    )
    if page is None:
        return False
    history, versions = history_for(session, page)
    # Every descendant path starts with a direct child, regardless of which
    # parent position the publication holds.
    return published_id in versions and any(
        published_id in history.parents(version_id) for version_id in versions
    )


def restore_effect(
    session: Session, workspace_id: UUID, effect: dict
) -> dict[str, set[str]]:
    """Write every recorded "before" value back; return the columns per table.

    Undo runs only after ``effect_still_current`` proved the rows unchanged.
    """

    loaded = _load_rows(session, workspace_id, effect)
    if loaded is None:
        raise ValueError("decision effect names a row that no longer exists")
    restored: dict[str, set[str]] = {}
    versions = {
        row_id: obj
        for (table, row_id), obj in loaded.items()
        if table == "context_page_version"
    }
    # The partial unique index allows one published_snapshot per page: write
    # the demotion first, then the rest.
    demoted = {
        ("context_page_version", row_id)
        for row_id, obj in versions.items()
        if obj.version_status == "published_snapshot"
        and "version_status" in effect["rows"]["context_page_version"][row_id]
    }
    for batch in (demoted, loaded.keys() - demoted):
        for table, row_id in batch:
            obj = loaded[(table, row_id)]
            if table == "change_operation" and row_id in effect["created"].get(
                table, ()
            ):
                session.delete(obj)
                continue
            for column, (before, after) in effect["rows"][table][row_id].items():
                if isinstance(obj, ContextPageVersion) and column in {
                    "commit_oid",
                    "content_byte_size",
                    "graph_status",
                }:
                    continue
                moved = _encode(getattr(obj, column)) != after
                if column in _ADVISORY[table] and moved:
                    continue
                setattr(obj, column, _decode(column, before))
                restored.setdefault(table, set()).add(column)
            if isinstance(obj, ContextPageVersion) and obj.commit_oid:
                # Old effect payloads may include snapshot fields; immutable
                # Git mappings are never removed by a decision undo. Effects
                # recorded before the draft conversion may still name the
                # retired "editing" status.
                if obj.version_status in {"draft", "editing"}:
                    obj.version_status = "closed"
                if obj.version_status == "closed":
                    from backend.services.context_version_storage import (
                        freeze_context_version,
                    )

                    page = get_in_workspace(
                        session,
                        ContextPage,
                        workspace_id=workspace_id,
                        resource_id=obj.page_id,
                    )
                    if page is None:
                        raise ValueError("decision effect version has no page")
                    freeze_context_version(session, page, obj)
        session.flush()
    # Maintenance the publication queued for the decided page answers a
    # publication that no longer stands.
    now = datetime.now(UTC)
    for table, ids in effect["created"].items():
        for row_id in ids:
            obj = get_in_workspace(
                session,
                _MODEL_BY_TABLE[table],
                workspace_id=workspace_id,
                resource_id=UUID(row_id),
            )
            if isinstance(obj, ClientDelegatedTask) and obj.status == "pending":
                obj.status = "expired"
            elif isinstance(obj, LintFinding) and obj.status == "open":
                obj.status = "fixed"
                obj.resolved_at = now
    session.flush()
    return restored


def review_status_before(effect: dict, review_id: UUID) -> str | None:
    row = effect.get("rows", {}).get("review_item", {}).get(str(review_id), {})
    status = row.get("status")
    return status[0] if status else None
