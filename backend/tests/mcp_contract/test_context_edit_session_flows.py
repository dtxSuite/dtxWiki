"""Whole MCP editing sessions, not single calls.

Every test in test_context_edit_tools.py makes one write and stops. The
failures agents actually hit came from the second and later writes in a
session: a whole-body update left the block map describing the previous body,
so the next block patch was refused; a second update forked a draft; two
unscoped replace_text ops in one batch always "overlapped". These tests drive
the realistic sequences end to end.
"""

from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select

from backend.domain.input_policy import InputPolicyError
from backend.mcp.router import dispatch
from backend.models.base import utc_now
from backend.models.change import ChangeOperation
from backend.models.context import ContextPageVersion
from backend.models.mcp_trace import MCPWriteIdempotency
from backend.models.review import ReviewDecision, ReviewItem
from backend.models.workspace import Workspace
from backend.schemas.context_write import ReviewDecisionRequest
from backend.services.mcp_chat.mcp_write_idempotency import request_fingerprint
from backend.services.review.service import ReviewService
from backend.utils.block_identity import compute_block_map_with_ids
from backend.utils.page_frontmatter import parse_page_frontmatter


@pytest.fixture
def actor(mcp_default_actor):
    return mcp_default_actor(
        actor_id="session-flow-actor", scopes=("draft-write", "read")
    )


def _workspace(page_service):
    with page_service.session_factory() as session:
        return session.scalar(select(Workspace).where(Workspace.slug == "default")).id


def _create(page_service, actor, workspace_id, body_md):
    response = dispatch(
        "create_context_page",
        {
            "workspace_id": str(workspace_id),
            "title": "Session Flow Page",
            "body_md": body_md,
            "idempotency_key": str(uuid4()),
        },
        actor=actor,
        page_service=page_service,
    )
    assert response.envelope.result_status == "succeeded", response.envelope
    return response.data


def _update(page_service, actor, workspace_id, base, body_md, key):
    return dispatch(
        "update_context_edit",
        {
            "workspace_id": str(workspace_id),
            "page_id": str(base.id),
            "title": base.title,
            "body_md": body_md,
            "version_id": str(base.version_id),
            "expected_editing_revision": base.editing_revision,
            "idempotency_key": key,
        },
        actor=actor,
        page_service=page_service,
    )


def _patch(page_service, actor, workspace_id, base, operations, key):
    start_from = getattr(base, "start_from_version_id", None)
    return dispatch(
        "patch_context_edit",
        {
            "workspace_id": str(workspace_id),
            "page_id": str(base.id),
            "version_id": str(base.version_id),
            "expected_editing_revision": base.editing_revision,
            "operations": operations,
            "idempotency_key": key,
            **({"start_from_version_id": str(start_from)} if start_from else {}),
        },
        actor=actor,
        page_service=page_service,
    )


def _structure_map(page_service, actor, workspace_id, page_id):
    response = dispatch(
        "read_structure_map",
        {"workspace_id": str(workspace_id), "page_id": str(page_id)},
        actor=actor,
        page_service=page_service,
    )
    assert response.envelope.result_status == "succeeded", response.envelope
    return response


def _block(structure, preview):
    return next(block for block in structure.blocks if block.preview == preview)


def _review_statuses_for_page(page_service, page_id):
    with page_service.session_factory() as session:
        return sorted(
            session.scalars(
                select(ReviewItem.status)
                .join(
                    ChangeOperation,
                    ChangeOperation.change_set_id == ReviewItem.change_set_id,
                )
                .where(
                    ChangeOperation.target_type == "context_page",
                    ChangeOperation.target_id == page_id,
                )
            ).all()
        )


def _save(
    page_service,
    actor,
    workspace_id,
    page_id,
    body_md,
    revision,
    key,
    *,
    version_id,
    start_from_version_id=None,
):
    """update_context_edit as an agent sends it: no base, only the revision
    it last saw and the edit's version_id."""

    return dispatch(
        "update_context_edit",
        {
            "workspace_id": str(workspace_id),
            "page_id": str(page_id),
            "version_id": str(version_id),
            "body_md": body_md,
            "expected_editing_revision": revision,
            "idempotency_key": key,
            **(
                {"start_from_version_id": str(start_from_version_id)}
                if start_from_version_id
                else {}
            ),
        },
        actor=actor,
        page_service=page_service,
    )


def _open_edit_details(envelope) -> tuple[str, int]:
    """The (version_id, editing_revision) a stale-write conflict names."""

    by_field = {detail.field: detail for detail in envelope.error_details}
    assert {"version_id", "expected_editing_revision"} <= set(by_field), envelope
    version_id = by_field["version_id"].message.split("version_id=")[1].rstrip(".")
    revision = by_field["expected_editing_revision"].message.split("editing_revision=")[
        1
    ]
    return version_id, int(revision.rstrip("."))


def _stored(page_service, version_id) -> ContextPageVersion:
    with page_service.session_factory() as session:
        version = session.get(ContextPageVersion, version_id)
        assert version is not None
        session.expunge(version)
        return version


def test_repeated_updates_stay_on_one_editing_row_until_submit(page_service, actor):
    workspace_id = _workspace(page_service)
    created = _create(page_service, actor, workspace_id, "# Hello\n\nInitial body.")
    short_link = f"/p/{created.id}"
    full_link = f"/p/{workspace_id}/{created.id}"
    opened_at = _stored(page_service, created.version_id).last_saved_at

    first = _update(
        page_service,
        actor,
        workspace_id,
        created,
        f"# Hello\n\nFirst save. [Self]({short_link})",
        "u-1",
    )
    assert first.envelope.result_status == "succeeded", first.envelope
    first_saved_at = _stored(page_service, created.version_id).last_saved_at
    assert first_saved_at > opened_at
    second = _update(
        page_service,
        actor,
        workspace_id,
        first.data,
        f"# Hello\n\nSecond save. [Self]({short_link})",
        "u-2",
    )
    assert second.envelope.result_status == "succeeded", second.envelope
    assert _stored(page_service, created.version_id).last_saved_at > first_saved_at

    # A second autosave must not fork a draft: same row, still editing.
    assert second.data.version_id == created.version_id
    assert second.data.version_status == "draft"
    assert second.data.editing_revision == created.editing_revision + 2
    # Autosaves of a draft are not review events.
    assert _review_statuses_for_page(page_service, created.id) == []
    assert second.data.review_item_id is None

    operations = [
        {
            "op": "replace_text",
            "old_text": f"Second save. [Self]({full_link})",
            "new_text": f"Patched. [Self]({short_link})",
        }
    ]
    patched = _patch(
        page_service,
        actor,
        workspace_id,
        second.data,
        operations,
        "p-1",
    )
    assert patched.envelope.result_status == "succeeded", patched.envelope
    # An open edit is the page's draft head while it is being edited; that is
    # the normal state, not an inconsistency to report on every save.
    resumed = dispatch(
        "begin_context_edit",
        {
            "workspace_id": str(workspace_id),
            "page_id": str(created.id),
            "idempotency_key": "b-1",
            "from": str(created.version_id),
        },
        actor=actor,
        page_service=page_service,
    )
    assert resumed.data.version_id == created.version_id
    assert resumed.data.version_status == "draft"
    assert resumed.data.history_status == "current_draft"
    assert resumed.data.inconsistency_reasons == []
    assert resumed.data.references == []

    # The existing session fixture checks final normalized bytes at MCP update
    # and typed patch boundaries; the stored map, report and retry must agree.
    patch_replay = _patch(
        page_service, actor, workspace_id, second.data, operations, "p-1"
    )
    assert patch_replay.data.replayed is True
    assert patch_replay.data.model_dump(exclude={"replayed"}) == (
        patched.data.model_dump(exclude={"replayed"})
    )
    structure = _structure_map(page_service, actor, workspace_id, created.id)
    stored = _stored(page_service, created.version_id)
    assert not structure.document.map_repaired
    assert (
        structure.document.content_hash
        == patched.data.content_hash
        == stored.content_hash
    )
    assert {block["id"]: block["hash"] for block in stored.block_map} == {
        block.id: block.hash for block in structure.blocks
    }
    assert (
        parse_page_frontmatter(stored.body_md).body
        == f"# Hello\n\nPatched. [Self]({full_link})"
    )
    assert patched.data.lint_report == {
        "fixes": [
            {
                "module_id": "links",
                "rule_id": "link.internal-noncanonical",
                "before": short_link,
                "after": full_link,
                "category": "format",
            }
        ],
        "findings": [],
    }

    submitted = dispatch(
        "submit_context_edit_for_review",
        {
            "workspace_id": str(workspace_id),
            "page_id": str(created.id),
            "version_id": str(created.version_id),
            "expected_editing_revision": patched.data.editing_revision,
            "idempotency_key": "s-1",
        },
        actor=actor,
        page_service=page_service,
    )
    assert submitted.envelope.result_status == "succeeded", submitted.envelope
    assert _review_statuses_for_page(page_service, created.id) == ["pending"]


def test_resubmitting_invalid_legacy_edit_is_rejected_atomically(page_service, actor):
    workspace_id = _workspace(page_service)
    created = _create(page_service, actor, workspace_id, "# Valid\n\nOriginal body.")
    # Simulate an editing draft written before the policy existed. Historical
    # text stays stored and readable; submitting it is a new write boundary.
    # The Context-only H1 rule proves the full stored-body validator runs; its
    # body, tag-count and NUL rules are unit-tested in test_content_input_policy.
    legacy_body = "# " + "x" * 257
    with page_service.session_factory.begin() as session:
        version = session.get(ContextPageVersion, created.version_id)
        version.body_md = legacy_body

    with pytest.raises(InputPolicyError):
        dispatch(
            "submit_context_edit_for_review",
            {
                "workspace_id": str(workspace_id),
                "page_id": str(created.id),
                "version_id": str(created.version_id),
                "expected_editing_revision": created.editing_revision,
                "idempotency_key": "reject-legacy-submit",
            },
            actor=actor,
            page_service=page_service,
        )
    stored = _stored(page_service, created.version_id)
    assert stored.version_status == "draft"
    assert stored.body_md == legacy_body
    assert stored.editing_revision == created.editing_revision
    assert _review_statuses_for_page(page_service, created.id) == []


def test_a_whole_body_update_stores_the_map_of_its_own_body(page_service, actor):
    """The block map is a durable claim about the body; an update must rewrite
    it with the body. Checked right after the update: a later patch would
    rebuild a stale map and hide the defect."""

    from backend.utils.block_identity import validated_block_map_for_version

    workspace_id = _workspace(page_service)
    created = _create(page_service, actor, workspace_id, "# Hello\n\nInitial body.")
    updated = _update(
        page_service,
        actor,
        workspace_id,
        created,
        "# Hello\n\nOne.\n\nTwo.\n\nThree.",
        "u-1",
    )
    assert updated.envelope.result_status == "succeeded", updated.envelope

    with page_service.session_factory() as session:
        version = session.get(ContextPageVersion, created.version_id)
        assert version is not None
        assert (
            parse_page_frontmatter(version.body_md).body
            == "# Hello\n\nOne.\n\nTwo.\n\nThree."
        )
        # Raises BlockMapTransitionError when the map describes another body.
        validated_block_map_for_version(version.block_map, version.body_md)


def test_two_unscoped_replace_texts_apply_together(page_service, actor):
    workspace_id = _workspace(page_service)
    created = _create(
        page_service,
        actor,
        workspace_id,
        "# Hello\n\nThe alpha word lives here.\n\nThe omega word lives there.",
    )
    response = _patch(
        page_service,
        actor,
        workspace_id,
        created,
        [
            {"op": "replace_text", "old_text": "alpha", "new_text": "ALPHA"},
            {"op": "replace_text", "old_text": "omega", "new_text": "OMEGA"},
        ],
        "p-1",
    )
    assert response.envelope.result_status == "succeeded", response.envelope
    assert response.data.editing_revision == created.editing_revision + 1
    body = _stored(page_service, created.version_id).body_md
    assert "The ALPHA word lives here." in body
    assert "The OMEGA word lives there." in body
    # Both edits in one splice: the document is not duplicated.
    assert body.count("# Hello") == 1
    assert body.count("lives here") == 1


def test_really_overlapping_replace_texts_still_reject_with_indices(
    page_service, actor
):
    workspace_id = _workspace(page_service)
    created = _create(
        page_service, actor, workspace_id, "# Hello\n\nThe alpha omega phrase."
    )
    response = _patch(
        page_service,
        actor,
        workspace_id,
        created,
        [
            {"op": "replace_text", "old_text": "alpha omega", "new_text": "x"},
            {"op": "replace_text", "old_text": "omega phrase", "new_text": "y"},
        ],
        "p-1",
    )
    assert response.envelope.result_status == "failed"
    assert response.envelope.error_code == "operations_overlap"
    details = response.envelope.error_details
    assert details, "an overlap must say which operations collided"
    assert details[0].field == "operations[1]"
    assert "operations[0]" in details[0].message
    assert "operations[1]" in details[0].message


def test_replace_block_with_an_unclosed_fence_is_a_reflow_error(page_service, actor):
    workspace_id = _workspace(page_service)
    created = _create(
        page_service, actor, workspace_id, "# Hello\n\nFirst.\n\nSecond.\n\nThird."
    )
    structure = _structure_map(page_service, actor, workspace_id, created.id)
    first = _block(structure, "First.")
    response = _patch(
        page_service,
        actor,
        workspace_id,
        created,
        [
            {
                "op": "replace_block",
                "block": first.id,
                "expected": first.hash,
                "content": "```python\nprint('never closed')",
            }
        ],
        "p-1",
    )
    assert response.envelope.result_status == "failed"
    assert response.envelope.error_code == "block_reflow"


def test_a_drifted_map_on_an_open_edit_heals_instead_of_failing(page_service, actor):
    """Rows written before the map was kept in step still carry a map for an
    older body. For the author's own open edit that is recoverable: unchanged
    blocks keep their ids, changed ones get deterministic fresh ids."""

    workspace_id = _workspace(page_service)
    created = _create(
        page_service, actor, workspace_id, "# Hello\n\nOne.\n\nTwo.\n\nThree."
    )
    with page_service.session_factory.begin() as session:
        version = session.get(ContextPageVersion, created.version_id)
        stale = compute_block_map_with_ids(
            "# Hello\n\nOld one.\n\nTwo.\n\nThree.",
            previous_body_md=None,
            previous_block_map=None,
        )
        version.block_map = stale
    stale_ids = {entry["hash"]: entry["id"] for entry in stale}

    structure = _structure_map(page_service, actor, workspace_id, created.id)
    assert structure.document.map_repaired is True
    two = _block(structure, "Two.")
    assert two.id == stale_ids[two.hash]
    one = _block(structure, "One.")
    response = _patch(
        page_service,
        actor,
        workspace_id,
        created,
        [
            {
                "op": "replace_block",
                "block": one.id,
                "expected": one.hash,
                "content": "One, patched.",
            }
        ],
        "p-1",
    )
    assert response.envelope.result_status == "succeeded", response.envelope
    assert "One, patched." in _stored(page_service, created.version_id).body_md


def test_a_patch_receipt_is_enough_to_chain_the_next_block_patch(
    page_service, actor, mcp_default_actor
):
    """The receipt names every changed block's new id/hash and the unchanged
    ones keep theirs, so an agent can keep patching without re-reading."""

    workspace_id = _workspace(page_service)
    published = page_service.write_page(
        workspace_slug="default",
        slug="first-patch-receipt",
        title="Hello",
        body_md="# Hello\n\nOne.\n\nTwo.\n\nThree.",
        actor_kind="human",
        actor_id=actor.actor_id,
        actor_provenance="browser_session",
    )
    begin_request = {
        "workspace_id": str(workspace_id),
        "page_id": str(published.id),
        "idempotency_key": "patch-begin",
    }
    begun = dispatch(
        "begin_context_edit", begin_request, actor=actor, page_service=page_service
    )
    assert begun.envelope.result_status == "succeeded", begun.envelope
    assert begun.data.version_id == published.version_id
    structure = _structure_map(page_service, actor, workspace_id, published.id)
    one = _block(structure, "One.")
    two = _block(structure, "Two.")
    operation = {
        "op": "replace_block",
        "block": one.id,
        "expected": one.hash,
        "content": "One.",
    }
    unchanged = _patch(
        page_service, actor, workspace_id, begun.data, [operation], "patch-no-change"
    )
    assert unchanged.envelope.result_status == "succeeded", unchanged.envelope
    assert unchanged.data.version_id == published.version_id
    with page_service.session_factory() as session:
        assert list(
            session.scalars(
                select(ContextPageVersion.id).where(
                    ContextPageVersion.page_id == published.id
                )
            )
        ) == [published.version_id]

    # A second editor opens the slot after begin. The first editor's addressed
    # patch still uses the block IDs read on the published commit.
    peer = mcp_default_actor(actor_id="patch-peer", scopes=("draft-write", "read"))
    peer_saved = _update(
        page_service,
        peer,
        workspace_id,
        begun.data,
        published.body_md.replace("Three.", "Three, edited by peer."),
        "patch-peer-first-save",
    )
    assert peer_saved.envelope.result_status == "succeeded", peer_saved.envelope
    assert peer_saved.data.version_id != published.version_id
    edits = [{**operation, "content": "One, edited."}]
    first = _patch(page_service, actor, workspace_id, begun.data, edits, "p-1")
    assert first.envelope.result_status == "succeeded", first.envelope
    assert first.data.version_id == peer_saved.data.version_id
    receipt = first.data.edit_receipt
    assert receipt is not None
    assert receipt.edit_mode == "patch"
    assert receipt.editing_revision_after == first.data.editing_revision
    assert receipt.operations[0].op == "replace_block"
    assert receipt.operations[0].affected_block_ids == [one.id]
    saved_third = _stored(page_service, first.data.version_id).block_map[-1]
    changed = {(block.id, block.hash) for block in receipt.changed_blocks}
    assert (saved_third["id"], saved_third["hash"]) in changed
    # The receipt quotes the replaced region itself, not the page around it.
    assert [
        (change.line, change.context_before, change.removed, change.added)
        for change in receipt.changes
    ] == [(7, "One", "", ", edited")]

    # `two` was untouched, so the id/hash read before the first patch still
    # addresses it.
    second = _patch(
        page_service,
        actor,
        workspace_id,
        first.data,
        [
            {
                "op": "replace_block",
                "block": two.id,
                "expected": two.hash,
                "content": "Two, edited.",
            }
        ],
        "p-2",
    )
    assert second.envelope.result_status == "succeeded", second.envelope
    # And the block the first patch changed is addressable from the receipt.
    changed = next(
        block for block in first.data.edit_receipt.changed_blocks if block.id == one.id
    )
    third = _patch(
        page_service,
        actor,
        workspace_id,
        second.data,
        [
            {
                "op": "replace_block",
                "block": changed.id,
                "expected": changed.hash,
                "content": "One, edited twice.",
            }
        ],
        "p-3",
    )
    assert third.envelope.result_status == "succeeded", third.envelope
    final_body = _stored(page_service, first.data.version_id).body_md
    assert "One, edited twice." in final_body
    assert "Three, edited by peer." in final_body

    legacy_key = "legacy-begin-with-selection"
    # A pre-upgrade receipt with an explicit conflict choice must remain
    # replayable through the wire after conflict handling moves to bring-in.
    with page_service.session_factory.begin() as session:
        session.add(
            MCPWriteIdempotency(
                workspace_id=workspace_id,
                actor_kind=actor.actor_kind,
                actor_id=actor.actor_id,
                tool_name="begin_context_edit",
                idempotency_key=legacy_key,
                request_fingerprint=request_fingerprint(
                    {
                        "page_id": str(published.id),
                        "from": published.version_id,
                        "base_version_id": None,
                        "base_content_hash": None,
                        "on_conflict": "latest",
                    }
                ),
                result_payload=published.model_dump(mode="json"),
                expires_at=utc_now() + timedelta(hours=1),
            )
        )
    replayed = dispatch(
        "begin_context_edit",
        {
            **begin_request,
            "idempotency_key": legacy_key,
            "from": str(published.version_id),
            "on_conflict": "latest",
        },
        actor=actor,
        page_service=page_service,
    )
    assert replayed.envelope.result_status == "succeeded", replayed.envelope
    assert replayed.data.replayed
    assert replayed.data.version_id == published.version_id


def test_update_receipt_and_update_without_base_fields(page_service, actor):
    workspace_id = _workspace(page_service)
    created = _create(
        page_service, actor, workspace_id, "# Hello\n\n## Part A\n\nKeep.\n"
    )
    response = dispatch(
        "update_context_edit",
        {
            "workspace_id": str(workspace_id),
            "page_id": str(created.id),
            "body_md": "# Hello\n\n## Part A\n\nKeep.\n\n## Part B\n\nNew text.\n",
            "version_id": str(created.version_id),
            "expected_editing_revision": created.editing_revision,
            "idempotency_key": "u-no-base",
        },
        actor=actor,
        page_service=page_service,
    )
    assert response.envelope.result_status == "succeeded", response.envelope
    receipt = response.data.edit_receipt
    assert receipt.edit_mode == "whole_body"
    assert receipt.editing_revision_before == created.editing_revision
    assert receipt.lines_added >= 3
    assert ["Hello", "Part B"] in receipt.changed_sections
    assert "New text." in receipt.changes[0].added

    stale = dispatch(
        "update_context_edit",
        {
            "workspace_id": str(workspace_id),
            "page_id": str(created.id),
            "body_md": "# Hello\n\nLost update.\n",
            "version_id": str(created.version_id),
            "expected_editing_revision": created.editing_revision,
            "idempotency_key": "u-no-base-stale",
        },
        actor=actor,
        page_service=page_service,
    )
    assert stale.envelope.result_status == "conflict"
    assert (
        f"server_editing_revision={response.data.editing_revision}"
        in stale.envelope.error_message
    )


def test_patch_conflict_names_the_current_revision(page_service, actor):
    workspace_id = _workspace(page_service)
    created = _create(page_service, actor, workspace_id, "# Hello\n\nBody.")
    first = _patch(
        page_service,
        actor,
        workspace_id,
        created,
        [{"op": "replace_text", "old_text": "Body.", "new_text": "Body 1."}],
        "p-1",
    )
    stale = _patch(
        page_service,
        actor,
        workspace_id,
        created,
        [{"op": "replace_text", "old_text": "Body 1.", "new_text": "Body 2."}],
        "p-2",
    )
    assert stale.envelope.result_status == "conflict"
    assert (
        f"server_editing_revision={first.data.editing_revision}"
        in stale.envelope.error_message
    )


def _read_visible(page_service, reader, workspace_id, page_id):
    return dispatch(
        "read_structure_map",
        {"workspace_id": str(workspace_id), "page_id": str(page_id)},
        actor=reader,
        page_service=page_service,
    )


def test_discarding_an_edited_new_page_keeps_a_closed_starting_commit(
    page_service, actor, mcp_default_actor
):
    workspace_id = _workspace(page_service)
    created = _create(page_service, actor, workspace_id, "# Shared\n\nFirst.")
    patched = _patch(
        page_service,
        actor,
        workspace_id,
        created,
        [{"op": "replace_text", "old_text": "First.", "new_text": "Retained."}],
        "p-1",
    )
    assert patched.envelope.result_status == "succeeded", patched.envelope
    discarded = dispatch(
        "discard_context_edit",
        {
            "workspace_id": str(workspace_id),
            "page_id": str(created.id),
            "version_id": str(created.version_id),
            "idempotency_key": "d-1",
        },
        actor=actor,
        page_service=page_service,
    )
    assert discarded.envelope.result_status == "succeeded", discarded.envelope
    assert discarded.data.page_archived is False
    other = mcp_default_actor(actor_id="another-editor", scopes=("draft-write", "read"))
    stored = dispatch(
        "read_structure_map",
        {
            "workspace_id": str(workspace_id),
            "page_id": str(created.id),
            "version_id": str(created.version_id),
        },
        actor=other,
        page_service=page_service,
    )
    assert stored.envelope.result_status == "succeeded", stored.envelope
    assert stored.document.version_status == "closed"
    assert any("Retained." in block.preview for block in stored.blocks)
    # No published version exists, so an omitted from has nothing to copy.
    unanchored = dispatch(
        "begin_context_edit",
        {
            "workspace_id": str(workspace_id),
            "page_id": str(created.id),
            "idempotency_key": "new-without-from",
        },
        actor=other,
        page_service=page_service,
    )
    assert unanchored.envelope.error_code == "validation_failed", unanchored.envelope
    begun = dispatch(
        "begin_context_edit",
        {
            "workspace_id": str(workspace_id),
            "page_id": str(created.id),
            "from": str(created.version_id),
            "idempotency_key": "new-from-closed",
        },
        actor=other,
        page_service=page_service,
    )
    assert begun.envelope.result_status == "succeeded", begun.envelope
    assert begun.data.version_id == created.version_id
    assert begun.data.start_from_version_id == created.version_id
    assert "Retained." in begun.data.body_md
    saved = _patch(
        page_service,
        other,
        workspace_id,
        begun.data,
        [{"op": "replace_text", "old_text": "Retained.", "new_text": "Continued."}],
        "new-from-closed-patch",
    )
    assert saved.envelope.result_status == "succeeded", saved.envelope
    assert saved.data.version_id != created.version_id
    saved_row = _stored(page_service, saved.data.version_id)
    assert saved_row.parent_version_id == created.version_id


def test_discarding_an_edit_of_a_published_page_restores_its_head(
    page_service, actor, mcp_default_actor
):
    workspace_id = _workspace(page_service)
    published = page_service.write_page(
        workspace_slug="default",
        slug="discard-restores-head",
        title="Discard Restores Head",
        body_md="# Public\n\nPublished text.",
        actor_kind="human",
        actor_id="session-flow-publisher",
        actor_provenance="browser_session",
    )
    begun = dispatch(
        "begin_context_edit",
        {
            "workspace_id": str(workspace_id),
            "page_id": str(published.id),
            "idempotency_key": "b-1",
        },
        actor=actor,
        page_service=page_service,
    )
    assert begun.envelope.result_status == "succeeded", begun.envelope
    patched = _patch(
        page_service,
        actor,
        workspace_id,
        begun.data,
        [
            {
                "op": "replace_text",
                "old_text": "Published text.",
                "new_text": "Private rewrite.",
            }
        ],
        "p-1",
    )
    assert patched.envelope.result_status == "succeeded", patched.envelope

    discarded = dispatch(
        "discard_context_edit",
        {
            "workspace_id": str(workspace_id),
            "page_id": str(published.id),
            "version_id": str(patched.data.version_id),
            "idempotency_key": "d-1",
        },
        actor=actor,
        page_service=page_service,
    )
    assert discarded.envelope.result_status == "succeeded", discarded.envelope
    assert discarded.data.page_archived is False

    other_editor = mcp_default_actor(
        actor_id="session-flow-other-editor-2", scopes=("draft-write", "read")
    )
    seen = _read_visible(page_service, other_editor, workspace_id, published.id)
    assert seen.envelope.result_status == "succeeded", seen.envelope
    assert seen.document.version_id == published.version_id
    assert "Private rewrite." not in "".join(block.preview for block in seen.blocks)
    # Naming the discarded row directly does not reveal it either: it was a
    # private edit, and discarding it must not publish it to other editors.
    by_id = dispatch(
        "read_structure_map",
        {
            "workspace_id": str(workspace_id),
            "page_id": str(published.id),
            "version_id": str(patched.data.version_id),
        },
        actor=other_editor,
        page_service=page_service,
    )
    assert by_id.envelope.result_status == "succeeded", by_id.envelope
    assert by_id.document.version_status == "closed"
    with page_service.session_factory() as session:
        from backend.models.context import ContextPage

        page = session.get(ContextPage, published.id)
        assert page.latest_draft_version_id is None
        assert page.current_version_id == published.version_id


def test_submit_conflict_names_the_current_revision(page_service, actor):
    """Every conflict on the caller's own open edit names where that edit
    stands now -- submit included, not only patch and update."""

    workspace_id = _workspace(page_service)
    created = _create(page_service, actor, workspace_id, "# Hello\n\nBody.")
    patched = _patch(
        page_service,
        actor,
        workspace_id,
        created,
        [{"op": "replace_text", "old_text": "Body.", "new_text": "Body 1."}],
        "p-1",
    )
    assert patched.envelope.result_status == "succeeded", patched.envelope

    stale = dispatch(
        "submit_context_edit_for_review",
        {
            "workspace_id": str(workspace_id),
            "page_id": str(created.id),
            "version_id": str(created.version_id),
            "expected_editing_revision": created.editing_revision,
            "idempotency_key": "s-stale",
        },
        actor=actor,
        page_service=page_service,
    )
    assert stale.envelope.result_status == "conflict"
    assert stale.envelope.error_code == "editing_revision_conflict"
    assert (
        f"server_editing_revision={patched.data.editing_revision}"
        in stale.envelope.error_message
    )
    assert _open_edit_details(stale.envelope) == (
        str(created.version_id),
        patched.data.editing_revision,
    )

    retried = dispatch(
        "submit_context_edit_for_review",
        {
            "workspace_id": str(workspace_id),
            "page_id": str(created.id),
            "version_id": str(created.version_id),
            "expected_editing_revision": patched.data.editing_revision,
            "idempotency_key": "s-retry",
        },
        actor=actor,
        page_service=page_service,
    )
    assert retried.envelope.result_status == "succeeded", retried.envelope


def test_a_copy_slip_is_forgiven_in_a_block_and_refused_without_one(
    page_service, actor
):
    """A lower-tier model copies a sentence with one wrong letter. Scoped to
    the block it read, the edit lands and the receipt says it was forgiven;
    unscoped, nothing changes and the refusal points at the block to use."""

    workspace_id = _workspace(page_service)
    sentence = "Install the package and restart the service afterwards."
    typo = sentence.replace("restart", "restat")
    created = _create(
        page_service,
        actor,
        workspace_id,
        f"# Guide\n\n{sentence}\n\nKeep the default port as it is.",
    )

    refused = _patch(
        page_service,
        actor,
        workspace_id,
        created,
        [
            {"op": "replace_text", "old_text": "Guide", "new_text": "Manual"},
            {"op": "replace_text", "old_text": typo, "new_text": "Replaced."},
        ],
        "p-unscoped",
    )
    assert refused.envelope.result_status == "failed"
    assert refused.envelope.error_code == "text_match_not_found"
    detail = refused.envelope.error_details[0]
    assert detail.operation_index == 1
    structure = _structure_map(page_service, actor, workspace_id, created.id)
    block = _block(structure, sentence)
    assert detail.candidates[0].block_id == block.id
    # A refusal is atomic: the first, valid operation did not land either.
    assert structure.document.editing_revision == created.editing_revision
    with page_service.session_factory() as session:
        stored = session.get(ContextPageVersion, created.version_id)
        assert parse_page_frontmatter(stored.body_md).body.startswith("# Guide")
        assert stored.editing_revision == created.editing_revision

    forgiven = _patch(
        page_service,
        actor,
        workspace_id,
        created,
        [
            {
                "op": "replace_text",
                "old_text": typo,
                "new_text": "Install the package, then restart the service.",
                "at": {"by": "block", "block": block.id, "expected": block.hash},
            }
        ],
        "p-block",
    )
    assert forgiven.envelope.result_status == "succeeded", forgiven.envelope
    body = _stored(page_service, created.version_id).body_md
    assert "Install the package, then restart the service." in body
    assert sentence not in body
    receipt_op = forgiven.data.edit_receipt.operations[0]
    assert receipt_op.match_kind == "fuzzy"
    assert 0.9 < receipt_op.match_similarity < 1


def test_an_ai_save_never_lands_on_an_edit_begun_after_the_one_it_saw(
    page_service, actor
):
    """B-5. One person works through an AI client and the browser; both are
    the same actor. The AI saves its edit; in the browser the person discards
    it, begins a new one and types. The AI's next save carries the revision
    it last saw. Every new editing row used to restart at revision 1, so that
    revision matched the browser's row and the AI's text silently replaced
    the person's new work."""

    workspace_id = _workspace(page_service)
    created = _create(page_service, actor, workspace_id, "# Doc\n\nFirst body.\n")
    ai_saved = _save(
        page_service,
        actor,
        workspace_id,
        created.id,
        "# Doc\n\nAI draft text.\n",
        created.editing_revision,
        "ai-1",
        version_id=created.version_id,
    )
    assert ai_saved.envelope.result_status == "succeeded", ai_saved.envelope
    seen_by_ai = ai_saved.data.editing_revision

    # The browser, as the same actor.
    page_service.discard_context_edit(
        page_id=created.id,
        version_id=created.version_id,
        workspace_id=workspace_id,
        actor_kind=actor.actor_kind,
        actor_id=actor.actor_id,
        idempotency_key="browser-discard",
    )
    begun = page_service.begin_context_edit(
        page_id=created.id,
        workspace_id=workspace_id,
        actor_kind=actor.actor_kind,
        actor_id=actor.actor_id,
        actor_provenance="browser_session",
        idempotency_key="browser-begin",
        from_version_id=created.version_id,
    )
    assert begun.version_id == created.version_id
    assert parse_page_frontmatter(begun.body_md).body == "# Doc\n\nAI draft text.\n"
    assert begun.editing_revision == seen_by_ai
    typed = page_service.autosave_page(
        page_id=created.id,
        workspace_id=workspace_id,
        title=None,
        body_md="# Doc\n\nThe person's new work.\n",
        actor_kind=actor.actor_kind,
        actor_id=actor.actor_id,
        base_version_id=begun.version_id,
        base_content_hash=begun.content_hash,
        actor_provenance="browser_session",
        idempotency_key="browser-save",
        expected_editing_revision=begun.editing_revision,
        version_id=begun.version_id,
        start_from_version_id=begun.start_from_version_id,
    )
    assert typed.version_id != created.version_id

    stale = _save(
        page_service,
        actor,
        workspace_id,
        created.id,
        "# Doc\n\nAI draft text, second pass.\n",
        seen_by_ai,
        "ai-2",
        version_id=created.version_id,
    )
    assert stale.envelope.result_status == "conflict", stale.envelope
    assert stale.envelope.error_code == "context_draft_closed"
    stored = _stored(page_service, typed.version_id)
    assert stored.body_md == typed.body_md
    assert stored.editing_revision == typed.editing_revision
    assert f"version_id={created.version_id}" in stale.envelope.error_message
    assert "discarded" in stale.envelope.error_message
    assert "begin_context_edit" in stale.envelope.error_message
    assert "current shared draft" in stale.envelope.error_message


def test_an_update_naming_its_edit_refuses_any_other_one(page_service, actor):
    """version_id binds update_context_edit to the edit the caller read: a
    revision that happens to match the edit open now is not enough."""

    workspace_id = _workspace(page_service)
    created = _create(page_service, actor, workspace_id, "# Doc\n\nFirst body.\n")
    bound = _save(
        page_service,
        actor,
        workspace_id,
        created.id,
        "# Doc\n\nSaved on the first edit.\n",
        created.editing_revision,
        "u-1",
        version_id=str(created.version_id),
    )
    assert bound.envelope.result_status == "succeeded", bound.envelope
    assert bound.data.version_id == created.version_id

    discarded = dispatch(
        "discard_context_edit",
        {
            "workspace_id": str(workspace_id),
            "page_id": str(created.id),
            "version_id": str(created.version_id),
            "idempotency_key": "d-1",
        },
        actor=actor,
        page_service=page_service,
    )
    assert discarded.envelope.result_status == "succeeded", discarded.envelope
    assert discarded.data.page_archived is False

    # No edit is open after discarding the private-only page.
    none_open = _save(
        page_service,
        actor,
        workspace_id,
        created.id,
        "# Doc\n\nLost.\n",
        bound.data.editing_revision,
        "u-2",
        version_id=str(created.version_id),
    )
    assert none_open.envelope.error_code == "context_draft_closed", none_open.envelope

    begun = dispatch(
        "begin_context_edit",
        {
            "workspace_id": str(workspace_id),
            "page_id": str(created.id),
            "from": str(created.version_id),
            "idempotency_key": "b-1",
        },
        actor=actor,
        page_service=page_service,
    )
    assert begun.envelope.result_status == "succeeded", begun.envelope
    assert (
        parse_page_frontmatter(begun.data.body_md).body
        == "# Doc\n\nSaved on the first edit.\n"
    )
    assert begun.data.version_id == created.version_id
    opened = _save(
        page_service,
        actor,
        workspace_id,
        created.id,
        "# Doc\n\nStarted the second edit.\n",
        begun.data.editing_revision,
        "u-2b",
        version_id=begun.data.version_id,
        start_from_version_id=begun.data.start_from_version_id,
    )
    assert opened.envelope.result_status == "succeeded", opened.envelope
    second = opened.data
    assert second.version_id != created.version_id

    # The right revision for the open edit, but the old edit's id: refused.
    wrong_row = _save(
        page_service,
        actor,
        workspace_id,
        created.id,
        "# Doc\n\nMeant for the discarded edit.\n",
        second.editing_revision,
        "u-3",
        version_id=str(created.version_id),
    )
    assert wrong_row.envelope.result_status == "conflict", wrong_row.envelope
    assert wrong_row.envelope.error_code == "context_draft_closed"
    assert f"version_id={created.version_id}" in wrong_row.envelope.error_message
    assert parse_page_frontmatter(
        _stored(page_service, second.version_id).body_md
    ).body == ("# Doc\n\nStarted the second edit.\n")

    right_row = _save(
        page_service,
        actor,
        workspace_id,
        created.id,
        "# Doc\n\nSaved on the second edit.\n",
        second.editing_revision,
        "u-4",
        version_id=str(second.version_id),
    )
    assert right_row.envelope.result_status == "succeeded", right_row.envelope
    assert right_row.data.version_id == second.version_id
    assert right_row.data.editing_revision == second.editing_revision + 1


def test_a_hard_break_only_save_is_stored(page_service, actor):
    """M-7. The content hash ignores trailing spaces, and the no-op check
    compared hashes: adding or removing a hard break was answered as
    succeeded and never stored -- the browser's autosave lost it the same
    way."""

    workspace_id = _workspace(page_service)
    created = _create(
        page_service, actor, workspace_id, "# Poem\n\nline one\nline two\n"
    )
    added = _save(
        page_service,
        actor,
        workspace_id,
        created.id,
        "# Poem\n\nline one  \nline two\n",
        created.editing_revision,
        "u-1",
        version_id=created.version_id,
    )
    assert added.envelope.result_status == "succeeded", added.envelope
    assert added.data.editing_revision == created.editing_revision + 1
    receipt = added.data.edit_receipt
    assert receipt.chars_added - receipt.chars_removed == 2
    stored = _stored(page_service, created.version_id)
    assert (
        parse_page_frontmatter(stored.body_md).body
        == "# Poem\n\nline one  \nline two\n"
    )
    assert stored.editing_revision == added.data.editing_revision

    removed = page_service.autosave_page(
        page_id=created.id,
        workspace_id=workspace_id,
        title=None,
        body_md="# Poem\n\nline one\nline two\n",
        actor_kind=actor.actor_kind,
        actor_id=actor.actor_id,
        base_version_id=created.version_id,
        base_content_hash=stored.content_hash,
        actor_provenance="browser_session",
        idempotency_key="browser-save",
        expected_editing_revision=stored.editing_revision,
    )
    assert removed.editing_revision == stored.editing_revision + 1
    assert parse_page_frontmatter(
        _stored(page_service, created.version_id).body_md
    ).body == ("# Poem\n\nline one\nline two\n")


def test_discarding_an_edit_never_brings_back_a_rejected_draft(page_service, actor):
    """M-7. Rejection moves the page's pointers off the rejected draft, but
    the row keeps its "draft" status. Discarding a later edit used to pick it
    up as the page's live draft, so the refused text came back as the page."""

    from uuid import UUID

    from backend.models.context import ContextPage
    from backend.schemas.context_write import ReviewDecisionRequest, WriteDraftRequest
    from backend.services.context_write_service import ContextWriteService
    from backend.services.review.service import ReviewService

    owner = str(actor.user_id)
    published = page_service.write_page(
        workspace_slug="default",
        slug="discard-after-reject",
        title="Discard After Reject",
        body_md="# Discard After Reject\n\nPublished text.",
        actor_kind="human",
        actor_id=owner,
        actor_provenance="browser_session",
    )
    workspace_id = _workspace(page_service)
    with page_service.session_factory.begin() as session:
        proposal = ContextWriteService().write_draft(
            session=session,
            workspace_id=workspace_id,
            request=WriteDraftRequest(
                title=published.title,
                page_type="overview",
                body_markdown=f"{published.body_md}\n\nREJECTED PROPOSAL.",
                reason="proposal",
            ),
            actor_kind="mcp_client",
            actor_id=owner,
            actor_role="editor",
        )
        ReviewService().apply_decision(
            session=session,
            workspace_id=workspace_id,
            review_item_id=proposal.review_item_id,
            request=ReviewDecisionRequest(decision_type="reject", decision_reason="no"),
            actor_kind="human",
            actor_id=owner,
            actor_user_id=UUID(owner),
            actor_role="owner",
            actor_provenance="browser_session",
        )

    begun = dispatch(
        "begin_context_edit",
        {
            "workspace_id": str(workspace_id),
            "page_id": str(published.id),
            "idempotency_key": "b-1",
        },
        actor=actor,
        page_service=page_service,
    )
    assert begun.envelope.result_status == "succeeded", begun.envelope
    saved = _save(
        page_service,
        actor,
        workspace_id,
        published.id,
        "# Discard After Reject\n\nMy private edit.",
        begun.data.editing_revision,
        "u-1",
        version_id=begun.data.version_id,
    )
    assert saved.envelope.result_status == "succeeded", saved.envelope
    discarded = dispatch(
        "discard_context_edit",
        {
            "workspace_id": str(workspace_id),
            "page_id": str(published.id),
            "version_id": str(saved.data.version_id),
            "idempotency_key": "d-1",
        },
        actor=actor,
        page_service=page_service,
    )
    assert discarded.envelope.result_status == "succeeded", discarded.envelope

    with page_service.session_factory() as session:
        page = session.get(ContextPage, published.id)
        assert page.latest_draft_version_id is None
        assert page.current_version_id == published.version_id
        rejected = session.get(ContextPageVersion, proposal.draft_version_id)
        assert rejected.version_status == "closed"


def test_a_stale_block_id_after_reordered_groups_is_not_found(page_service, actor):
    """B-6. Each group carries the same label. After two groups swap, the
    label ids could no longer follow their groups; one was handed to another
    group's label, and a replace_block with the id read before the swap
    edited the wrong section. It must fail as block_not_found instead."""

    label = "**Acceptance criteria:**"
    workspace_id = _workspace(page_service)
    created = _create(
        page_service,
        actor,
        workspace_id,
        f"# Spec\n\n{label}\n\n- login works for alpha\n\n{label}\n\n"
        f"- export works for beta\n\n{label}\n\n- sync works for gamma\n",
    )
    before = _structure_map(page_service, actor, workspace_id, created.id).blocks
    gamma_label = before[5]
    assert gamma_label.preview == label
    assert before[6].preview == "- sync works for gamma"

    swapped = _patch(
        page_service,
        actor,
        workspace_id,
        created,
        [
            {
                "op": "replace_text",
                "old_text": (
                    f"- login works for alpha\n\n{label}\n\n- export works for beta"
                ),
                "new_text": (
                    f"- export works for beta\n\n{label}\n\n- login works for alpha"
                ),
            }
        ],
        "p-1",
    )
    assert swapped.envelope.result_status == "succeeded", swapped.envelope

    stale = _patch(
        page_service,
        actor,
        workspace_id,
        swapped.data,
        [
            {
                "op": "replace_block",
                "block": gamma_label.id,
                "expected": gamma_label.hash,
                "content": "**Gamma acceptance criteria:**",
            }
        ],
        "p-2",
    )
    assert stale.envelope.result_status == "failed", stale.envelope
    assert stale.envelope.error_code == "block_not_found"
    assert (
        _stored(page_service, created.version_id).content_hash
        == swapped.data.content_hash
    )


def test_a_submission_that_was_once_published_is_never_reopened(page_service, actor):
    """Undoing an approval returns its draft to pending, but as_of reads still
    serve that version for the time it was live. Reopening it would rewrite
    published history, so the same chat gets a new version instead."""

    workspace_id = _workspace(page_service)
    published = page_service.write_page(
        workspace_slug="default",
        slug="published-once-not-reopened",
        title="Published Once",
        body_md="# Public\n\nPublished text.",
        actor_kind="human",
        actor_id="session-flow-publisher",
        actor_provenance="browser_session",
    )

    def call(tool, **fields):
        response = dispatch(
            tool,
            {
                "workspace_id": str(workspace_id),
                "page_id": str(published.id),
                **fields,
            },
            actor=actor,
            page_service=page_service,
            conversation_token="conv_undo",
        )
        assert response.envelope.result_status == "succeeded", response.envelope
        return response.data

    edit = call("begin_context_edit", idempotency_key="b-1")
    edit = call(
        "patch_context_edit",
        version_id=str(edit.version_id),
        expected_editing_revision=edit.editing_revision,
        operations=[{"op": "append_document", "content": "Approved change."}],
        idempotency_key="p-1",
    )
    submitted = call(
        "submit_context_edit_for_review",
        version_id=str(edit.version_id),
        expected_editing_revision=edit.editing_revision,
        idempotency_key="s-1",
    )
    reviews = ReviewService()
    owner = {
        "actor_kind": "human",
        "actor_id": "session-flow-owner",
        "actor_role": "owner",
        "actor_provenance": "browser_session",
    }
    with page_service.session_factory.begin() as session:
        reviews.apply_decision(
            session=session,
            workspace_id=workspace_id,
            review_item_id=submitted.review_item_id,
            request=ReviewDecisionRequest(decision_type="approve"),
            **owner,
        )
    with page_service.session_factory.begin() as session:
        decision_id = session.scalar(
            select(ReviewDecision.id).where(
                ReviewDecision.review_item_id == submitted.review_item_id
            )
        )
        reviews.undo_decision(
            session, workspace_id, submitted.review_item_id, decision_id, **owner
        )

    begun = call("begin_context_edit", idempotency_key="b-2")
    assert begun.version_id != edit.version_id
