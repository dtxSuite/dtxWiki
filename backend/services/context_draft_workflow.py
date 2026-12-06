"""SQL boundary for mutable Context drafts and immutable merge decisions."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import asdict, dataclass, field, replace
from graphlib import CycleError, TopologicalSorter
from typing import Literal
from uuid import UUID

from sqlalchemy import func

from backend.app.context_version_storage import build_context_merger
from backend.context_versions.domain import (
    MergeCandidate,
    MergeSnapshot,
    PageMetadata,
    VersionNode,
)
from backend.context_versions.history import HistoryGraph
from backend.context_versions.merge import prefer_ours, result_hash
from backend.models.base import utc_now
from backend.models.change import ChangeOperation, ChangeSet
from backend.models.context import (
    ContextPageVersion,
    ContextVersionHistoryParent,
    ContextVersionParent,
)
from backend.repositories.workspace_scoped import (
    delete_in_workspace,
    get_in_workspace,
    select_in_workspace,
)
from backend.services.context_version_refs import context_version_ref
from backend.services.document_references import ReferenceLimitError
from backend.services.read_errors import (
    ReadNotFoundError,
    ReadValidationError,
    StaleBaseVersionError,
)
from backend.utils.block_identity import compute_block_map_with_ids
from backend.utils.content_hash import content_hash
from backend.utils.uuid import parse_uuid_or_none


def metadata_dict(value: PageMetadata) -> dict:
    data = asdict(value)
    data["tags"] = list(value.tags)
    data["aliases"] = list(value.aliases)
    data["placement_parent_node_id"] = (
        str(value.placement_parent_node_id) if value.placement_parent_node_id else None
    )
    return data


def metadata_for(page, version=None) -> PageMetadata:
    return metadata_from_dict(page, getattr(version, "page_metadata", None) or {})


def metadata_from_dict(page, data: Mapping) -> PageMetadata:
    return PageMetadata(
        data.get("title", page.title),
        data.get("page_type", page.page_type),
        tuple(data.get("tags", page.tags or []) or []),
        tuple(data.get("aliases", page.aliases or []) or []),
        parse_uuid_or_none(data.get("placement_parent_node_id"))
        if "placement_parent_node_id" in data
        else page.placement_parent_node_id,
    )


def parents_for(session, version) -> tuple[UUID, ...]:
    additional = session.scalars(
        select_in_workspace(
            ContextVersionParent,
            workspace_id=version.workspace_id,
            conditions=(
                ContextVersionParent.page_id == version.page_id,
                ContextVersionParent.version_id == version.id,
            ),
        ).order_by(ContextVersionParent.ordinal)
    ).all()
    return tuple(
        ([version.parent_version_id] if version.parent_version_id else [])
        + [row.parent_version_id for row in additional]
    )


def set_parents(session, version, parents) -> None:
    ids = list(dict.fromkeys(parents))
    for parent_id in ids:
        parent = session.scalar(
            select_in_workspace(
                ContextPageVersion,
                workspace_id=version.workspace_id,
                conditions=(
                    ContextPageVersion.page_id == version.page_id,
                    ContextPageVersion.id == parent_id,
                ),
            )
        )
        if parent is None or not parent.commit_oid or parent_id == version.id:
            raise ReadValidationError("Draft parents must be commits from this page")
    version.parent_version_id = ids[0] if ids else None
    session.execute(
        delete_in_workspace(
            ContextVersionParent,
            workspace_id=version.workspace_id,
            conditions=(
                ContextVersionParent.page_id == version.page_id,
                ContextVersionParent.version_id == version.id,
            ),
        )
    )
    for ordinal, parent_id in enumerate(ids[1:], 1):
        session.add(
            ContextVersionParent(
                workspace_id=version.workspace_id,
                page_id=version.page_id,
                version_id=version.id,
                ordinal=ordinal,
                parent_version_id=parent_id,
            )
        )
    session.flush()


# A saved v0.2 parent and the first Git parent the conversion assigned.
HistoryParent = tuple[UUID | None, UUID | None]


def history_parent_overrides(session, page) -> dict[UUID, HistoryParent]:
    """The page's saved v0.2 parents that History draws, by version.

    One that would close a cycle with later Git parents is left out.
    """
    overrides = {
        version_id: (parent_id, converted_id)
        for version_id, parent_id, converted_id in session.execute(
            select_in_workspace(
                ContextVersionHistoryParent,
                workspace_id=page.workspace_id,
                conditions=(ContextVersionHistoryParent.page_id == page.id,),
            ).with_only_columns(
                ContextVersionHistoryParent.version_id,
                ContextVersionHistoryParent.parent_version_id,
                ContextVersionHistoryParent.converted_parent_version_id,
            )
        )
    }
    if not overrides:
        return {}
    # The first slot stays even when NULL, so additional parents keep theirs.
    parents: dict[UUID, list[UUID | None]] = {
        version_id: [parent_id]
        for version_id, parent_id in session.execute(
            select_in_workspace(
                ContextPageVersion,
                workspace_id=page.workspace_id,
                conditions=(ContextPageVersion.page_id == page.id,),
            ).with_only_columns(
                ContextPageVersion.id, ContextPageVersion.parent_version_id
            )
        )
    }
    for version_id, parent_id in session.execute(
        select_in_workspace(
            ContextVersionParent,
            workspace_id=page.workspace_id,
            conditions=(ContextVersionParent.page_id == page.id,),
        )
        .with_only_columns(
            ContextVersionParent.version_id, ContextVersionParent.parent_version_id
        )
        .order_by(ContextVersionParent.version_id, ContextVersionParent.ordinal)
    ):
        parents.setdefault(version_id, []).append(parent_id)
    return acyclic_history_overrides(parents, overrides)


def history_merge_parent_ids(
    git_parents: Sequence[UUID], first_git_parent: UUID | None, saved=None
) -> list[UUID]:
    """The Git parents History draws beside a version's previous version.

    With a saved v0.2 parent, that parent and the first Git parent the
    conversion assigned are the ones left out; otherwise the first Git parent.
    """
    left_out = set(saved) if saved is not None else {first_git_parent}
    return [parent_id for parent_id in git_parents if parent_id not in left_out]


def acyclic_history_overrides(
    parents: Mapping[UUID, Sequence[UUID | None]],
    overrides: Mapping[UUID, HistoryParent],
) -> dict[UUID, HistoryParent]:
    """The saved parents History can draw without a cycle.

    ``parents`` holds each version's ordered Git parents, the first of which
    may be None. Git ancestry alone is acyclic, so a cycle runs through a
    saved parent: one such edge per cycle is left out until none is.
    """
    kept = dict(overrides)

    def edges(version_id: UUID) -> list[UUID]:
        git = [parent_id for parent_id in parents[version_id] if parent_id]
        if version_id not in kept:
            return git
        saved = kept[version_id]
        return [
            *([saved[0]] if saved[0] else []),
            *history_merge_parent_ids(git, None, saved),
        ]

    while True:
        # Sorted, so every History page leaves out the same saved edges.
        graph = {version_id: edges(version_id) for version_id in sorted(parents)}
        try:
            TopologicalSorter(graph).prepare()
        except CycleError as error:
            cycle = error.args[1]
            # The cycle runs parent -> child; leaving a saved edge out must
            # remove it, so the child's own Git parents cannot name it.
            candidates = sorted(
                child
                for parent, child in zip(cycle, cycle[1:], strict=False)
                if child in kept
                and kept[child][0] == parent
                and parent not in parents[child]
            )
            if not candidates:
                return kept
            del kept[candidates[0]]
        else:
            return kept


def snapshot(page, version) -> MergeSnapshot:
    return MergeSnapshot(
        page.workspace_id,
        page.id,
        version.id,
        version.body_md,
        metadata_for(page, version),
        version.last_saved_at or version.created_at,
        version.block_map,
    )


def history_for(session, page):
    rows = session.scalars(
        select_in_workspace(
            ContextPageVersion,
            workspace_id=page.workspace_id,
            conditions=(
                ContextPageVersion.page_id == page.id,
                ContextPageVersion.version_status != "discarded",
            ),
        )
    ).all()
    extras = session.scalars(
        select_in_workspace(
            ContextVersionParent,
            workspace_id=page.workspace_id,
            conditions=(ContextVersionParent.page_id == page.id,),
        )
    ).all()
    by_child = {}
    for row in sorted(extras, key=lambda row: row.ordinal):
        by_child.setdefault(row.version_id, []).append(row.parent_version_id)
    nodes = [
        VersionNode(
            page.workspace_id,
            page.id,
            row.id,
            tuple(
                ([row.parent_version_id] if row.parent_version_id else [])
                + by_child.get(row.id, [])
            ),
        )
        for row in rows
    ]
    return HistoryGraph(nodes), {row.id: row for row in rows}


def _candidate(value):
    block_map = value.block_map or compute_block_map_with_ids(
        value.body_md,
        previous_body_md=None,
        previous_block_map=None,
        identity_seed=str(value.version_id),
    )
    return MergeCandidate(
        value.body_md,
        value.metadata,
        block_map,
        result_hash(value.body_md, value.metadata, block_map),
    )


@dataclass(frozen=True)
class DraftMergePreview:
    version_id: UUID
    editing_revision: int
    published_version_id: UUID | None
    parent_version_ids: tuple[UUID, ...]
    kind: str
    clean: MergeCandidate | None
    keep_both: MergeCandidate
    latest: MergeCandidate
    metadata_conflicts: tuple[str, ...] = ()
    base_conflicted: bool = False
    latest_side: str = "ours"
    conflict_bodies: dict[str, str] | None = None
    # The commit merged into the draft: the published version for publication,
    # the named commit for bring-in, the draft itself for two saves of it.
    target_version_id: UUID | None = None
    # The facts `prefer_ours` compared, shown to the person choosing (REST).
    sides: dict | None = None
    reference_owner: ContextPageVersion | None = None
    reference_rows: tuple = ()
    reference_error: ReferenceLimitError | None = None
    choice_reference_errors: dict[str, ReferenceLimitError] = field(
        default_factory=dict
    )

    def choose(self, on_conflict=None, *, edited: bool = False):
        if on_conflict not in {None, "keep_both", "latest"}:
            raise ReadValidationError("on_conflict must be keep_both or latest")
        error = (
            self.choice_reference_errors.get(on_conflict)
            if on_conflict is not None
            else self.reference_error
        )
        if error is not None and not edited:
            raise error
        if on_conflict is not None:
            return getattr(self, on_conflict)
        if self.clean is None:
            error = StaleBaseVersionError(
                "Context changes conflict; choose keep_both or latest"
            )
            error.error_code = "context_merge_conflict"
            raise error
        return self.clean

    def payload(self):
        def dump(name, candidate):
            result = {
                "body_md": candidate.body_md,
                "page_metadata": metadata_dict(candidate.metadata),
                "block_map": candidate.block_map,
                "result_hash": candidate.result_hash,
                "conflicts": [asdict(item) for item in candidate.conflicts],
                "offset_unit": "unicode_code_points",
            }
            original = (self.conflict_bodies or {}).get(name)
            if (
                candidate.conflicts
                and original is not None
                and original != candidate.body_md
            ):
                result["conflict_body_md"] = original
            if error := self.choice_reference_errors.get(name):
                result["reference_limit"] = {"count": error.count, "limit": error.limit}
            return result

        include_candidates = self.reference_error is None
        return {
            "version_id": str(self.version_id),
            "editing_revision": self.editing_revision,
            "published_version_id": str(self.published_version_id)
            if self.published_version_id
            else None,
            "parent_version_ids": [str(key) for key in self.parent_version_ids],
            "kind": self.kind,
            "result": dump("result", self.clean)
            if self.clean and include_candidates
            else None,
            "keep_both": dump("keep_both", self.keep_both)
            if include_candidates
            else None,
            "latest": dump("latest", self.latest) if include_candidates else None,
            "metadata_conflicts": list(self.metadata_conflicts),
            "base_conflicted": self.base_conflicted,
            "latest_side": self.latest_side,
            "offset_unit": "unicode_code_points",
            **(
                {
                    "reference_limit": {
                        "count": self.reference_error.count,
                        "limit": self.reference_error.limit,
                    }
                }
                if self.reference_error is not None
                else {}
            ),
        }

    def seal_candidate(self, session, candidate, *, self_origins=None):
        """Bind the prepared body, metadata, identities and effective references."""
        from backend.services.document_references import merged_document_references_hash
        from backend.services.mcp_write_idempotency import request_fingerprint

        if self.reference_owner is None:
            return candidate
        digest = merged_document_references_hash(
            session,
            version=self.reference_owner,
            rows=self.reference_rows,
            body_md=candidate.body_md,
            self_origins=self_origins,
        )
        return replace(
            candidate,
            result_hash=request_fingerprint(
                {
                    "result": result_hash(
                        candidate.body_md, candidate.metadata, candidate.block_map
                    ),
                    "references": digest,
                }
            ),
        )

    def reuses_publication_version(self, page, version, candidate) -> bool:
        return (
            self.kind == "fast_forward"
            and version.version_status != "draft"
            and version.commit_oid is not None
            and result_hash(candidate.body_md, candidate.metadata, candidate.block_map)
            == _candidate(snapshot(page, version)).result_hash
        )

    def result_references(
        self,
        session,
        *,
        page,
        actor,
        self_origins,
        purpose: Literal["publish", "bring_in"],
    ):
        from backend.services.document_references import read_document_references

        if (
            self.clean is None
            or self.reference_error is not None
            or self.reference_owner is None
        ):
            return None
        publication = purpose == "publish"
        return read_document_references(
            session,
            version=self.reference_owner,
            actor=actor,
            self_origins=self_origins,
            _prepared_body=self.clean.body_md,
            _prepared_rows=self.reference_rows,
            _publication_preview=publication,
            _reuse_publication=publication
            and self.reuses_publication_version(page, self.reference_owner, self.clean),
        )

    def result_reference_views(self, session, *, page, actor, self_origins, purpose):
        references = self.result_references(
            session, page=page, actor=actor, self_origins=self_origins, purpose=purpose
        )
        return (
            [view.model_dump(mode="json") for view in references]
            if references is not None
            else None
        )

    def rest_payload(
        self,
        page_id: UUID,
        *,
        content_hash: str,
        references_hash: str,
    ):
        """REST projection: the choices only for a conflict, plus both sides."""
        data = self.payload()
        conflict = self.kind == "conflict"
        return {
            **data,
            "page_id": str(page_id),
            "content_hash": content_hash,
            "references_hash": references_hash,
            "target_version_id": str(self.target_version_id)
            if self.target_version_id
            else None,
            "keep_both": data["keep_both"] if conflict else None,
            "latest": data["latest"] if conflict else None,
            "sides": self.sides if self.kind != "fast_forward" else None,
        }


def merge_side(version, value: MergeSnapshot, *, saved_by=None) -> dict:
    """One side of a merge as the person sees it: who saved it, when, and its
    single-valued metadata. `saved_by` overrides the row's last saver."""
    if saved_by is None:
        actor_id = version.actor_id or version.created_by_actor_id
        saved_by = (
            {
                "actor_kind": version.actor_type
                if version.actor_id
                else version.created_by_actor_kind,
                "actor_id": str(actor_id),
                "display_name": version.actor_display_name,
            }
            if actor_id
            else None
        )
    return {
        "version_id": str(value.version_id),
        "saved_by": saved_by,
        "last_saved_at": value.last_saved_at.isoformat()
        if value.last_saved_at
        else None,
        "metadata": {
            "title": value.metadata.title,
            "page_type": value.metadata.page_type,
            "placement_parent_node_id": str(value.metadata.placement_parent_node_id)
            if value.metadata.placement_parent_node_id
            else None,
        },
    }


def preview_merge(
    session, page, version, *, commit_version_id=None, prepare=None, self_origins=None
):
    history, rows = history_for(session, page)
    target_id = commit_version_id or page.current_published_version_id
    # Both sides must be versions in this page's history; any other id (a
    # discarded row, another page's version, nothing at all) is not found.
    if version.id not in rows or (target_id is not None and target_id not in rows):
        raise ReadNotFoundError("context page version not found")
    metadata_conflicts = ()
    base_conflicted = False
    latest_side = "ours"
    sides = None
    if (
        target_id is None
        or target_id == version.id
        or history.is_ancestor(target_id, version.id)
    ):
        candidate = _candidate(snapshot(page, version))
        clean = both = latest = candidate
        kind = "fast_forward"
    else:
        target = rows[target_id]
        if not target.commit_oid:
            raise ReadValidationError("Merge target must be a commit from this page")
        # Hydrate only this pair's ancestors, excluding unrelated history bodies.
        ancestors = set()
        pending = [version.id, target.id]
        while pending:
            key = pending.pop()
            if key in ancestors:
                continue
            ancestors.add(key)
            pending.extend(history.node(key).parents)
        snapshots = {key: snapshot(page, rows[key]) for key in ancestors}
        outcome = build_context_merger().merge_from_history(
            history,
            snapshots,
            version.id,
            target.id,
            published_side="theirs",
            identity_seed=f"context-merge:{version.id}:{target.id}:{version.editing_revision}",
        )
        clean, both, latest = outcome.clean, outcome.keep_both, outcome.latest
        metadata_conflicts = outcome.metadata_conflicts
        base_conflicted = outcome.base_conflicted
        latest_side = (
            "ours"
            if prefer_ours(snapshots[version.id], snapshots[target.id])
            else "theirs"
        )
        sides = {
            "ours": merge_side(version, snapshots[version.id]),
            "theirs": merge_side(target, snapshots[target.id]),
        }
        kind = "conflict" if clean is None else "automatic_merge"
    conflict_bodies = {"keep_both": both.body_md, "latest": latest.body_md}
    if clean is not None:
        conflict_bodies["result"] = clean.body_md
    if prepare is not None and kind == "fast_forward":
        clean = both = latest = prepare(clean)
    elif prepare is not None:
        both = prepare(both)
        latest = prepare(latest)
        clean = prepare(clean) if clean else None
    preview = DraftMergePreview(
        version.id,
        version.editing_revision,
        page.current_published_version_id,
        parents_for(session, version),
        kind,
        clean,
        both,
        latest,
        metadata_conflicts=metadata_conflicts,
        base_conflicted=base_conflicted,
        latest_side=latest_side,
        conflict_bodies=conflict_bodies,
        target_version_id=target_id,
        sides=sides,
    )
    return _seal_preview_references(
        session, preview, history, rows, version, target_id, self_origins=self_origins
    )


def _seal_preview_references(
    session, preview, history, rows, owner, target_id, *, self_origins
):
    from backend.services.document_reference_merge import (
        authored_reference_snapshot,
        merge_authored_references_from_history,
        saved_later,
    )

    if preview.kind == "fast_forward":
        references = tuple(authored_reference_snapshot(session, owner).values())
    else:
        references = merge_authored_references_from_history(
            history,
            owner.id,
            target_id,
            lambda key: authored_reference_snapshot(session, rows[key]),
            prefer_source=saved_later(owner, rows[target_id]),
        ).rows
    return _bind_preview_references(
        session, preview, owner, references, self_origins=self_origins
    )


def _bind_preview_references(session, preview, owner, references, *, self_origins):
    preview = replace(preview, reference_owner=owner, reference_rows=references)

    def seal(candidate):
        try:
            sealed = preview.seal_candidate(
                session, candidate, self_origins=self_origins
            )
        except ReferenceLimitError as exc:
            # Keep the body available to compose a resolution, even if this
            # option cannot be applied as it stands.
            return candidate, exc
        return sealed, None

    if preview.kind == "fast_forward":
        clean, clean_error = seal(preview.clean)
        both = latest = clean
        both_error = latest_error = clean_error
    else:
        clean, clean_error = (
            seal(preview.clean) if preview.clean is not None else (None, None)
        )
        both, both_error = seal(preview.keep_both)
        latest, latest_error = seal(preview.latest)
    return replace(
        preview,
        clean=clean,
        keep_both=both,
        latest=latest,
        reference_error=clean_error
        if clean is not None
        else (both_error and latest_error),
        choice_reference_errors={
            name: error
            for name, error in (("keep_both", both_error), ("latest", latest_error))
            if error is not None
        },
    )


def matches_reference_result(
    session,
    preview,
    candidate,
    version,
    *,
    self_origins,
    previous_body_md=None,
):
    from backend.services.document_reference_merge import authored_reference_snapshot
    from backend.services.document_references import merged_document_references_hash

    target_refs = authored_reference_snapshot(session, version).values()
    return merged_document_references_hash(
        session,
        version=version,
        rows=target_refs,
        body_md=candidate.body_md if previous_body_md is None else previous_body_md,
        self_origins=self_origins,
    ) == merged_document_references_hash(
        session,
        version=preview.reference_owner,
        rows=preview.reference_rows,
        body_md=candidate.body_md,
        self_origins=self_origins,
    )


_PUBLISHED_PIN = object()


def verify_preview(preview, request, candidate, *, expected_target=_PUBLISHED_PIN):
    """Bind a write to the preview its caller saw.

    The other-side pin is the published version for publication and approval,
    and the named commit for bring-in; both compare with the preview's target.
    """
    revision = getattr(request, "expected_editing_revision", None)
    if expected_target is _PUBLISHED_PIN:
        expected_target = getattr(request, "expected_published_version_id", None)
    expected_hash = getattr(request, "result_hash", None)
    if (
        (revision is not None and revision != preview.editing_revision)
        or (expected_hash is not None and expected_target != preview.target_version_id)
        or (expected_hash is not None and expected_hash != candidate.result_hash)
    ):
        raise StaleBaseVersionError(
            "The merge preview changed; request a new preview",
            latest_version_id=preview.version_id,
        )


def merge_write_candidate(
    session,
    page,
    version,
    request,
    *,
    prepare,
    commit_version_id=None,
    expected_target=_PUBLISHED_PIN,
    self_origins=None,
):
    """Select and verify the exact prepared result used by policy and storage."""
    preview = preview_merge(
        session,
        page,
        version,
        commit_version_id=commit_version_id,
        prepare=prepare,
        self_origins=self_origins,
    )
    body = getattr(request, "result_body_md", None)
    metadata = getattr(request, "result_page_metadata", None)
    edited = body is not None or metadata is not None
    candidate = preview.choose(getattr(request, "on_conflict", None), edited=edited)
    if edited:
        candidate = preview.seal_candidate(
            session,
            prepare(
                edit_merge_candidate(candidate, body_md=body, page_metadata=metadata)
            ),
            self_origins=self_origins,
        )
    verify_preview(preview, request, candidate, expected_target=expected_target)
    return preview, candidate


def direct_publication_risk(
    session,
    page,
    candidate,
    *,
    workspace,
    reviews,
    actor_provenance,
    risk_resolver,
    lint_registry=None,
):
    """Apply the existing direct-write policy to the selected result itself."""
    from backend.services.auto_approval import evaluate_context_write
    from backend.services.review_risk_policy import REVIEW_RISK_SIGNALS

    signals = {
        key: any((review.risk_signals or {}).get(key) for review in reviews)
        for key in REVIEW_RISK_SIGNALS
    }
    gate = evaluate_context_write(
        session,
        workspace_id=page.workspace_id,
        needs_review=signals["caller_needs_review"],
        body=candidate.body_md,
        lint_registry=lint_registry,
    )
    signals["lint_error"] = "lint_error" in gate.vetoes
    signals["decision_page_type"] = candidate.metadata.page_type == "decision"
    return risk_resolver.resolve(
        workspace=workspace,
        event="direct_page_write_audit",
        signals={**signals, "ai_authored": True},
        actor_provenance=actor_provenance,
    )


def record_draft_save(
    session,
    page,
    version,
    *,
    actor_kind,
    actor_id,
    reason="page.autosave.draft",
    lint_registry=None,
    refresh_review_risk=True,
):
    change_set = ChangeSet(
        workspace_id=page.workspace_id,
        reason=reason,
        trigger_type="manual_edit",
        actor_type=actor_kind,
        actor_id=parse_uuid_or_none(actor_id),
        status="applied",
        risk_level="low",
    )
    session.add(change_set)
    session.flush()
    session.add(
        ChangeOperation(
            workspace_id=page.workspace_id,
            change_set_id=change_set.id,
            target_type="context_page",
            target_id=page.id,
            operation="save_draft",
            diff_summary=reason,
            diff_ref=context_version_ref(version.id),
        )
    )
    if version.change_set_id is None:
        version.change_set_id = change_set.id
    version.actor_type, version.actor_id = actor_kind, parse_uuid_or_none(actor_id)
    page.updated_at = utc_now()
    from backend.services.audit_service import AuditService

    AuditService().emit(
        session=session,
        workspace_id=page.workspace_id,
        actor_kind=actor_kind,
        actor_id=actor_id,
        action="context_page.draft.save",
        target_kind="context_page",
        target_id=page.id,
        payload={
            "version_id": str(version.id),
            "base_version_id": str(version.parent_version_id)
            if version.parent_version_id
            else None,
            "editing_revision": version.editing_revision,
            "change_set_id": str(change_set.id),
        },
    )
    if refresh_review_risk:
        refresh_draft_review_risk(session, page, version, lint_registry=lint_registry)
    return change_set


def refresh_draft_review_risk(session, page, version, *, lint_registry=None):
    """Keep pending approval policy evidence bound to the mutable draft.

    Preserve the request's explicit human-review intent and author signals,
    then recalculate content-derived flags and measured risk from current
    bytes, metadata and references using the existing policy resolver.
    """
    from backend.models.workspace import Workspace
    from backend.services.auto_approval import evaluate_context_write
    from backend.services.context_write_service import (
        ContextWriteService,
        _measure_update_event,
    )
    from backend.services.document_references import document_references_hash
    from backend.services.review_risk_policy import (
        ReviewRiskResolver,
        review_risk_snapshot,
    )

    reviews = ContextWriteService._reviews_for_version(session, version, only_open=True)
    if not reviews:
        return
    workspace = session.get(Workspace, page.workspace_id)
    if workspace is None:
        return
    parent = (
        get_in_workspace(
            session,
            ContextPageVersion,
            workspace_id=page.workspace_id,
            resource_id=version.parent_version_id,
        )
        if version.parent_version_id
        else None
    )
    before = parent.body_md if parent is not None else ""
    measured_event = _measure_update_event(before, version.body_md)
    reference_change = (
        (
            document_references_hash(session, parent)
            != document_references_hash(session, version)
        )
        if parent is not None
        else bool(
            document_references_hash(session, version)
            != document_references_hash(session, None)
        )
    )
    gate = evaluate_context_write(
        session,
        workspace_id=page.workspace_id,
        needs_review=False,
        body=version.body_md,
        lint_registry=lint_registry,
    )
    for review in reviews:
        old_signals = dict(review.risk_signals or {})
        signals = {
            key: value
            for key, value in old_signals.items()
            if key
            not in {
                "reason_codes",
                "lint_error",
                "human_review_required",
                "manual_citation",
                "decision_page_type",
            }
        }
        signals.update(
            {
                "review_required": True,
                "manual_citation": reference_change,
                "decision_page_type": metadata_for(page, version).page_type
                == "decision",
                **gate.force_signals(),
            }
        )
        resolution = ReviewRiskResolver().resolve(
            workspace=workspace,
            event=measured_event,
            signals=signals,
            floor_level=(review.risk_policy_snapshot or {}).get("default"),
        )
        review.risk_level = resolution.risk_level
        for key, value in review_risk_snapshot(resolution).items():
            setattr(review, key, value)
        change_set = get_in_workspace(
            session,
            ChangeSet,
            workspace_id=page.workspace_id,
            resource_id=review.change_set_id,
        )
        if change_set is not None:
            change_set.risk_level = resolution.risk_level


def materialize_publication(
    session,
    page,
    version,
    preview,
    candidate,
    *,
    writer,
    actor_kind,
    actor_id,
    self_origins,
):
    from backend.services.context_lifecycle import (
        CLOSE_REASON_MERGED,
        record_context_decision,
    )

    if preview.kind == "fast_forward" and version.version_status == "draft":
        target = version
    elif preview.reuses_publication_version(page, version, candidate):
        return version
    else:
        if version.version_status == "draft":
            record_context_decision(
                session,
                action="close",
                page=page,
                version=version,
                context_version_writer=writer,
                actor_kind=actor_kind,
                actor_id=actor_id,
                reason=CLOSE_REASON_MERGED,
            )
        target = ContextPageVersion(
            workspace_id=page.workspace_id,
            page_id=page.id,
            version_no=session.scalar(
                select_in_workspace(
                    ContextPageVersion,
                    workspace_id=page.workspace_id,
                    conditions=(ContextPageVersion.page_id == page.id,),
                ).with_only_columns(func.max(ContextPageVersion.version_no))
            )
            + 1,
            parent_version_id=page.current_published_version_id,
            version_status="draft",
            body_md=candidate.body_md,
            content_hash=content_hash(candidate.body_md),
            block_map=deepcopy(candidate.block_map),
            page_metadata=metadata_dict(candidate.metadata),
            actor_type=actor_kind,
            actor_id=parse_uuid_or_none(actor_id),
            created_by_actor_kind=actor_kind,
            created_by_actor_id=actor_id,
            rendering_profile=version.rendering_profile,
            last_saved_at=utc_now(),
        )
        session.add(target)
        session.flush()
        set_parents(
            session,
            target,
            [version.id]
            if preview.kind == "fast_forward"
            else [page.current_published_version_id, version.id],
        )
        from backend.services.context_version_copy import (
            copy_context_version_references,
        )

        copy_context_version_references(session, source=version, target=target)
    target.body_md = candidate.body_md
    if preview.reference_owner is not None and (
        preview.kind != "fast_forward" or target is not version
    ):
        from backend.services.document_references import (
            replace_authored_document_references,
        )

        replace_authored_document_references(
            session,
            version=target,
            rows=preview.reference_rows,
            inherit_deleted_from=version if target is not version else None,
            self_origins=self_origins,
        )
    target.content_hash = content_hash(candidate.body_md)
    target.block_map = deepcopy(candidate.block_map)
    target.page_metadata = metadata_dict(candidate.metadata)
    return target


def edit_merge_candidate(candidate, *, body_md=None, page_metadata=None):
    """Apply a reviewer's explicit result edit before preparation and hashing."""
    from backend.schemas.page import PageMetadataPatch

    metadata = candidate.metadata
    if page_metadata is not None:
        edit = PageMetadataPatch.model_validate(page_metadata)
        # Placement is the one field whose null is a value (Context / Inbox):
        # it changes when the edit sets it, as the metadata patch writer reads
        # it (context_write_service). The other fields change when not null.
        metadata = PageMetadata(
            edit.title if edit.title is not None else metadata.title,
            edit.page_type if edit.page_type is not None else metadata.page_type,
            tuple(edit.tags) if edit.tags is not None else metadata.tags,
            tuple(edit.aliases) if edit.aliases is not None else metadata.aliases,
            edit.placement_parent_node_id
            if "placement_parent_node_id" in edit.model_fields_set
            else metadata.placement_parent_node_id,
        )
    body = candidate.body_md if body_md is None else body_md
    block_map = (
        candidate.block_map
        if body == candidate.body_md
        else compute_block_map_with_ids(
            body,
            previous_body_md=candidate.body_md,
            previous_block_map=candidate.block_map,
            identity_seed=f"context-result:{candidate.result_hash}",
        )
    )
    return replace(
        candidate,
        body_md=body,
        metadata=metadata,
        block_map=block_map,
        result_hash=result_hash(body, metadata, block_map),
    )


class ContextTransactionFactory:
    """Let a public writer participate in its caller's existing transaction."""

    def __init__(self, session):
        self.session = session

    def begin(self):
        from contextlib import nullcontext

        if not self.session.in_transaction():
            raise RuntimeError("Context writer requires an active caller transaction")
        return nullcontext(self.session)

    def __call__(self):
        return self.begin()
