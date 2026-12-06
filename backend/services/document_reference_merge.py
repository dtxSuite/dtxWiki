"""Merge version-owned bibliography metadata alongside a stale body patch."""

from dataclasses import dataclass
from itertools import product
from uuid import NAMESPACE_URL, uuid5

from backend.context_versions.domain import VersionNode
from backend.services.document_references import (
    authored_document_references,
    deleted_document_references,
)
from backend.services.read_errors import ReadValidationError


@dataclass(frozen=True)
class AuthoredReferenceMerge:
    rows: tuple
    changed: bool


def authored_reference_snapshot(session, version):
    rows = {
        row.reference.key: row for row in authored_document_references(session, version)
    }
    for key, value in deleted_document_references(session, version).items():
        _tombstone, entry = value
        if entry.get(
            "metadata_present", entry.get("registration_origin") == "metadata"
        ):
            rows[key] = value
    return rows


def _notes(rows):
    return {
        key: row[1].get("note") if isinstance(row, tuple) else row.note
        for key, row in rows.items()
    }


def _not_one_page():
    return ReadValidationError("Both versions must belong to the same page.")


_MISSING = object()


def _base_note_options(source, head, history, snapshot):
    """Merge every best base while retaining unresolved ancestral note values.

    This is the metadata virtual-base rule used by ContextMergeService: an
    ambiguous ancestor remains a set of possible values until the actual tips
    agree, rather than choosing one old note and silently dropping the other.
    """
    options = {}
    bases_cache = {}

    def state(version_id):
        if version_id not in options:
            options[version_id] = {
                key: frozenset((note,))
                for key, note in _notes(snapshot(version_id)).items()
            }
        return options[version_id]

    def frame(ours_id, theirs_id):
        bases = history.merge_bases(ours_id, theirs_id)
        return [(ours_id, theirs_id), bases, bases[0] if bases else None, 1]

    stack = [frame(source.version_id, head.version_id)]
    while stack:
        key, bases, current_id, index = stack[-1]
        if index >= len(bases):
            bases_cache[key] = current_id
            stack.pop()
            continue
        other_id = bases[index]
        dependency = (current_id, other_id)
        if dependency not in bases_cache:
            stack.append(frame(*dependency))
            continue
        base_id = bases_cache[dependency]
        base = state(base_id) if base_id else {}
        ours, theirs = state(current_id), state(other_id)
        combined = {}
        for reference in dict.fromkeys((*base, *ours, *theirs)):
            old = base.get(reference, frozenset((_MISSING,)))
            mine = ours.get(reference, frozenset((_MISSING,)))
            other = theirs.get(reference, frozenset((_MISSING,)))
            possible = set()
            for left, right in product(mine, other):
                if left == right or old == {right}:
                    possible.add(left)
                elif old == {left}:
                    possible.add(right)
                else:
                    possible.update((left, right))
            combined[reference] = frozenset(possible)
        virtual_id = uuid5(
            NAMESPACE_URL, f"context-reference-base:{current_id}:{other_id}"
        )
        if virtual_id not in options:
            history = history.with_node(
                VersionNode(
                    source.workspace_id,
                    source.page_id,
                    virtual_id,
                    (current_id, other_id),
                )
            )
            options[virtual_id] = combined
        stack[-1][2] = virtual_id
        stack[-1][3] += 1
    base_id = bases_cache[(source.version_id, head.version_id)]
    return state(base_id) if base_id else {}


def saved_later(left, right) -> bool:
    """The body's "latest" rule: the later save wins, a tie keeps ``left``."""
    from backend.context_versions.merge import saved_at_utc

    return saved_at_utc(left.last_saved_at or left.created_at) >= saved_at_utc(
        right.last_saved_at or right.created_at
    )


def merge_authored_references_from_history(
    history, source, head, snapshot, *, prefer_source
):
    """Combine both bibliographies into one entry per document; never refuse.

    Bibliography metadata uses the same page DAG as authored content. All best
    common bases contribute to the comparison, including merge parents and
    unresolved virtual-base notes. A side that changed an entry (its note, an
    addition or a removal) wins over a side that kept it; when both changed
    it, the later save wins (``prefer_source``). Inline references remain
    owned by the merged body; legacy evidence stays on the normal copy path.
    The reference limit is checked on the whole merged result when it is
    sealed, with the counts the person needs to fix it.
    """
    ours = snapshot(source)
    current = snapshot(head)
    our_notes, current_notes = _notes(ours), _notes(current)
    if our_notes == current_notes:
        return AuthoredReferenceMerge(tuple(current.values()), False)
    base_options = _base_note_options(
        history.node(source), history.node(head), history, snapshot
    )
    missing = _MISSING
    merged = {}
    # Keep current numbering stable; append source-only registrations in
    # their authored order. The command API has no bibliography reorder edit.
    for key in dict.fromkeys((*current, *ours)):
        our_note = our_notes.get(key, missing)
        current_note = current_notes.get(key, missing)
        old = base_options.get(key, frozenset((missing,)))
        if our_note == current_note or old == {current_note}:
            selected = ours.get(key)
        elif old == {our_note} or not prefer_source:
            selected = current.get(key)
        else:
            selected = ours.get(key)
        if selected is not None:
            merged[key] = selected
    return AuthoredReferenceMerge(
        tuple(merged.values()), _notes(merged) != current_notes
    )


def merge_authored_document_references(session, *, source, head):
    from backend.models.context import ContextPage
    from backend.repositories.workspace_scoped import get_in_workspace
    from backend.services.context_draft_workflow import history_for

    if (source.workspace_id, source.page_id) != (head.workspace_id, head.page_id):
        raise _not_one_page()
    page = get_in_workspace(
        session,
        ContextPage,
        workspace_id=source.workspace_id,
        resource_id=source.page_id,
    )
    if page is None:
        raise _not_one_page()
    history, versions = history_for(session, page)
    return merge_authored_references_from_history(
        history,
        source.id,
        head.id,
        lambda version_id: authored_reference_snapshot(session, versions[version_id]),
        prefer_source=saved_later(versions[source.id], versions[head.id]),
    )
