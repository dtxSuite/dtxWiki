"""One publication traversal covers shared drafts, stale previews and Git ancestry."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text

from backend.models.context import ContextPageVersion, ContextVersionHistoryParent
from backend.models.tree import WorkspaceTreeNode
from backend.models.workspace import Workspace
from backend.policy.auth import ActorContext
from backend.services import document_references
from backend.services.domain_read import DomainReadService
from backend.services.read_errors import ReadValidationError, StaleBaseVersionError


def test_shared_drafts_merge_independently_and_keep_closed_commits(
    page_service, monkeypatch
):
    # Transition-budget exception: one persisted publication/review traversal
    # proves independent shared branches, stale merge decisions and immutable
    # closed Git parents. A pure merge test cannot expose DB head changes or a
    # rejected review rewriting its original decision; the transport scenario
    # below covers concurrent saves against a different mutable-draft boundary.
    actor = str(uuid4())
    initial = page_service.write_page(
        workspace_slug="default",
        slug="shared-dag",
        title="Shared DAG",
        body_md=(
            "# Shared DAG\n\nFirst paragraph.\n\nMiddle paragraph.\n\nLast paragraph.\n"
        ),
        actor_kind="human",
        actor_id=actor,
        actor_provenance="browser_session",
    )
    with page_service.session_factory() as session:
        workspace_id = session.scalar(
            select(Workspace.id).where(Workspace.slug == "default")
        )

    def begin(source=None):
        return page_service.begin_context_edit(
            initial.id,
            workspace_id,
            "human",
            actor,
            "browser_session",
            str(uuid4()),
            from_version_id=source,
        )

    def save(draft, body, writer=actor, **changes):
        return page_service.autosave_page(
            page_id=initial.id,
            workspace_id=workspace_id,
            title=draft.title,
            body_md=body,
            actor_kind="human",
            actor_id=writer,
            base_version_id=draft.version_id,
            base_content_hash=draft.content_hash,
            actor_provenance="browser_session",
            idempotency_key=str(uuid4()),
            expected_editing_revision=draft.editing_revision,
            version_id=draft.version_id,
            **changes,
        )

    def preview(draft):
        return page_service.preview_context_merge(
            initial.id, draft.version_id, workspace_id, actor_id=actor
        )

    def publish(draft, seen, choice=None, key=None):
        candidate = seen["result"] or seen[choice]
        return page_service.publish_draft(
            page_id=initial.id,
            version_id=draft.version_id,
            reason="Reviewed merge",
            publish_despite_findings=False,
            actor_kind="human",
            actor_id=actor,
            actor_provenance="browser_session",
            expected_content_hash=draft.content_hash,
            expected_editing_revision=seen["editing_revision"],
            expected_published_version_id=seen["published_version_id"],
            result_hash=candidate["result_hash"],
            on_conflict=choice,
            idempotency_key=key,
        )

    seed = begin()
    seed = publish(seed, preview(seed)).page

    def independent_pair(head):
        # An explicit multi-commit start keeps separate branches available.
        sources = [head, initial.version_id]
        return begin(sources), begin(sources)

    left, right = independent_pair(seed.version_id)
    assert left.version_id != right.version_id
    left = save(left, left.body_md.replace("First paragraph.", "First edited by left."))
    right = save(
        right,
        right.body_md.replace("Last paragraph.", "Last edited by right."),
        str(uuid4()),
    )
    assert begin(right.version_id).version_id == right.version_id
    stale = preview(right)
    publish(left, preview(left))
    with pytest.raises(StaleBaseVersionError):
        publish(right, stale)
    final_preview = preview(right)
    combined = publish(right, final_preview, key="shared-final-publication")
    replayed = publish(right, final_preview, key="shared-final-publication")
    assert (
        replayed.page.version_id == combined.page.version_id and replayed.page._replayed
    )
    assert "First edited by left." in combined.page.body_md
    assert "Last edited by right." in combined.page.body_md
    assert combined.page.version_id != right.version_id
    with page_service.session_factory() as session:
        closed = session.get(ContextPageVersion, right.version_id)
        assert (
            closed.version_status == "closed"
            and closed.commit_oid
            and closed._body_md is None
        )
    withdrawn = begin()
    withdrawn = save(
        withdrawn,
        withdrawn.body_md.replace("Middle paragraph.", "Middle kept in a commit."),
    )
    page_service.discard_context_edit(
        initial.id, withdrawn.version_id, workspace_id, "human", actor, str(uuid4())
    )
    restarted = begin(withdrawn.version_id)
    assert restarted.parent_version_id == withdrawn.version_id
    # Several commits start one merged draft with both as parents.
    merged = begin([combined.page.version_id, withdrawn.version_id])
    assert "First edited by left." in merged.body_md
    assert "Middle kept in a commit." in merged.body_md
    assert merged.parent_version_ids == [
        combined.page.version_id,
        withdrawn.version_id,
    ]
    continued = save(
        right,
        right.body_md.replace("Last edited by right.", "Last continued after merge."),
    )
    assert continued.version_id == merged.version_id
    assert continued.draft_placement.outcome == "joined"
    assert continued.draft_placement.ended_reason == "merged"
    assert "Middle kept in a commit." in continued.body_md
    assert "Last continued after merge." in continued.body_md

    conflict_left, conflict_right = independent_pair(combined.page.version_id)

    def inline_citation(slug):
        target = page_service.write_page(
            workspace_slug="default",
            slug=slug,
            title=slug,
            body_md=f"# {slug}\n",
            actor_kind="human",
            actor_id=actor,
            actor_provenance="browser_session",
        )
        return f"@cite{{/p/{workspace_id}/{target.id}}}"

    left_citation = inline_citation("left-merge-reference")
    right_citation = inline_citation("right-merge-reference")
    conflict_left = save(
        conflict_left,
        conflict_left.body_md.replace(
            "Middle paragraph.", f"Middle from left. {left_citation}"
        ),
    )
    conflict_right = save(
        conflict_right,
        conflict_right.body_md.replace(
            "Middle paragraph.", f"Middle from right. {right_citation}"
        ),
    )
    publish(conflict_left, preview(conflict_left))
    with monkeypatch.context() as limits:
        limits.setattr(document_references, "MAX_DOCUMENT_REFERENCES", 1)
        conflict_preview = preview(conflict_right)
        assert conflict_preview["kind"] == "conflict"
        assert "reference_limit" not in conflict_preview
        assert conflict_preview["keep_both"]["reference_limit"] == {
            "count": 2,
            "limit": 1,
        }
        blocked = page_service.preview_context_merge(
            initial.id, conflict_right.version_id, workspace_id, on_conflict="keep_both"
        )
        assert blocked["reference_limit"] == {"count": 2, "limit": 1}
        assert blocked["result"] is None
        with pytest.raises(ReadValidationError) as error:
            publish(conflict_right, conflict_preview, "keep_both")
        assert error.value.error_code == "reference_limit_exceeded"
        edited = page_service.preview_context_merge(
            initial.id,
            conflict_right.version_id,
            workspace_id,
            on_conflict="keep_both",
            body_md=conflict_preview["keep_both"]["body_md"].replace(left_citation, ""),
        )
        assert "reference_limit" not in edited and len(edited["result_references"]) == 1
        latest_preview = page_service.preview_context_merge(
            initial.id, conflict_right.version_id, workspace_id, on_conflict="latest"
        )
        assert latest_preview["result"] == conflict_preview["latest"]
        assert len(latest_preview["result_references"]) == 1
        resolved = publish(conflict_right, latest_preview, "latest")
    assert "Middle from right." in resolved.page.body_md
    assert right_citation in resolved.page.body_md
    assert left_citation not in resolved.page.body_md

    # Bringing the published version into a draft is bound to the result the
    # person saw, edits included: an unedited result's hash is refused, and the
    # edited result is saved with the commit added to the draft's parents.
    behind, ahead = independent_pair(resolved.page.version_id)
    ahead = save(ahead, ahead.body_md.replace("Middle from right.", "Middle moved."))
    moved = publish(ahead, preview(ahead)).page.version_id
    edited = behind.body_md.replace("Middle from right.", "Middle moved.") + (
        "\nKept while bringing in.\n"
    )
    seen = page_service.preview_context_merge(
        initial.id,
        behind.version_id,
        workspace_id,
        actor_id=actor,
        commit_version_id=moved,
        body_md=edited,
    )

    def bring(draft, result_hash, **result):
        return page_service.bring_in_context_version(
            page_id=initial.id,
            version_id=draft.version_id,
            workspace_id=workspace_id,
            expected_editing_revision=draft.editing_revision,
            idempotency_key=str(uuid4()),
            actor_kind="human",
            actor_id=actor,
            actor_provenance="browser_session",
            commit_version_id=moved,
            result_hash=result_hash,
            **result,
        )

    # As if the upgrade from v0.2 had saved another first parent for this
    # draft: History keeps it and draws the brought-in commit beside it.
    saved = UUID(str(combined.page.version_id))
    with page_service.session_factory() as session:
        draft = session.get(ContextPageVersion, UUID(str(behind.version_id)))
        session.add(
            ContextVersionHistoryParent(
                workspace_id=workspace_id,
                page_id=draft.page_id,
                version_id=draft.id,
                parent_version_id=saved,
                converted_parent_version_id=draft.parent_version_id,
            )
        )
        session.commit()
    with pytest.raises(StaleBaseVersionError):
        bring(behind, preview(behind)["result"]["result_hash"], result_body_md=edited)
    brought = bring(behind, seen["result"]["result_hash"], result_body_md=edited)
    assert "Kept while bringing in." in brought.body_md
    assert "Middle moved." in brought.body_md
    assert moved in brought.parent_version_ids
    editor = ActorContext(
        actor_kind="human",
        actor_id=actor,
        token_kind="session",
        scopes=("read",),
        workspace_id=workspace_id,
        workspace_role="editor",
        role="editor",
    )
    with page_service.session_factory() as session:
        entry = next(
            entry
            for entry in DomainReadService()
            .list_changes(
                session,
                workspace_id,
                "context_page",
                initial.id,
                order_context_by_save_time=True,
                actor=editor,
            )
            .versions
            if str(entry.version_id) == str(brought.version_id)
        )
    assert (entry.prior_version_id, entry.history_merge_parent_version_ids) == (
        saved,
        [UUID(str(moved))],
    )

    # Bringing in a commit the draft already contains is bound the same way:
    # the edited result is saved (the commit is not added twice) and a wrong
    # hash is refused. An explicit null placement (Context / Inbox) replaces
    # the draft's folder; an omitted placement keeps it.
    with page_service.session_factory() as session:
        inbox = session.scalar(
            select(WorkspaceTreeNode.id).where(
                WorkspaceTreeNode.workspace_id == workspace_id,
                WorkspaceTreeNode.section == "context",
                WorkspaceTreeNode.slug == "inbox",
            )
        )
    placed = save(brought, brought.body_md, destination_node_id=inbox)
    again = placed.body_md + "\nBrought in again.\n"
    to_inbox = {"placement_parent_node_id": None}

    def contained(**edit):
        return page_service.preview_context_merge(
            initial.id,
            placed.version_id,
            workspace_id,
            actor_id=actor,
            commit_version_id=moved,
            body_md=again,
            **edit,
        )["result"]

    kept, inboxed = contained(), contained(page_metadata=to_inbox)
    assert kept["page_metadata"]["placement_parent_node_id"] == str(inbox)
    assert inboxed["page_metadata"]["placement_parent_node_id"] is None
    with pytest.raises(StaleBaseVersionError):
        bring(
            placed,
            kept["result_hash"],
            result_body_md=again,
            result_page_metadata=to_inbox,
        )
    rebrought = bring(
        placed,
        inboxed["result_hash"],
        result_body_md=again,
        result_page_metadata=to_inbox,
    )
    assert "Brought in again." in rebrought.body_md
    assert rebrought.page_metadata["placement_parent_node_id"] is None
    assert rebrought.parent_version_ids == brought.parent_version_ids

    # Tie two rows using both SQLite storage forms, including the pre-upgrade
    # CURRENT_TIMESTAMP representation without a fractional part.
    with page_service.session_factory.begin() as session:
        earlier = session.get(ContextPageVersion, restarted.version_id)
        same_second = earlier.last_saved_at.replace(microsecond=0)
        earlier.last_saved_at = same_second
        session.execute(
            text("UPDATE context_page_version SET last_saved_at=:time WHERE id=:id"),
            {
                "time": same_second.strftime("%Y-%m-%d %H:%M:%S"),
                "id": merged.version_id.hex,
            },
        )

    history = DomainReadService().list_changes
    options = {
        "workspace_id": workspace_id,
        "target_type": "context_page",
        "target_id": initial.id,
        "actor": editor,
    }
    rest_options = {**options, "order_context_by_save_time": True}

    with page_service.session_factory() as session:
        # Walk one page per row to exercise both sides of the tie breaking
        # cursor, and confirm the list contains all the same visible versions.
        legacy = history(session, **options, limit=50).versions
        assert [row.version_no for row in legacy] == sorted(
            (row.version_no for row in legacy), reverse=True
        )
        first = history(session, **rest_options, limit=1)
        paged = first.versions.copy()
        cursor = first.next_cursor
        for _ in legacy[1:]:
            assert cursor is not None
            page = history(session, **rest_options, limit=1, cursor=cursor)
            assert len(page.versions) == 1
            paged.extend(page.versions)
            cursor = page.next_cursor
        assert cursor is None
        assert paged == sorted(
            legacy, key=lambda row: (row.last_saved_at, row.version_no), reverse=True
        )
        ids = [row.version_id for row in paged]
        assert ids.index(moved) < ids.index(restarted.version_id)
        old_entry = paged[ids.index(restarted.version_id)]

    resaved = save(restarted, restarted.body_md + "\nRevisited the older draft.\n")
    with page_service.session_factory() as session:
        latest = history(session, **rest_options, limit=1)
        entry = latest.versions[0]
        assert entry.version_id == old_entry.version_id == resaved.version_id
        assert entry.created_at == old_entry.created_at
        assert entry.last_saved_at > old_entry.last_saved_at
        older = history(session, **rest_options, limit=50, cursor=first.next_cursor)
        assert [row.version_id for row in older.versions] == [
            version_id for version_id in ids[1:] if version_id != resaved.version_id
        ]

    rejected = begin([moved, initial.version_id])
    submitted = page_service.submit_context_edit_for_review(
        initial.id,
        rejected.version_id,
        workspace_id,
        "human",
        actor,
        "browser_session",
        rejected.editing_revision,
        str(uuid4()),
    )
    from backend.schemas.context_write import ReviewDecisionRequest
    from backend.services.review_service import ReviewService

    with page_service.session_factory.begin() as session:
        ReviewService().apply_decision(
            session,
            workspace_id,
            submitted.review_item_id,
            ReviewDecisionRequest(decision_type="reject"),
            actor_kind="human",
            actor_id=actor,
            actor_provenance="browser_session",
            actor_role="owner",
        )
        closed = session.get(ContextPageVersion, rejected.version_id)
        assert closed.version_status == "closed" and closed.commit_oid
    assert begin(rejected.version_id).parent_version_id == rejected.version_id


def test_two_editors_merge_browser_baseline_but_mcp_requires_current_revision(
    page_service, mcp_default_actor
):
    # Budget exception required by the approved second PR3 scenario: a real
    # browser baseline, two authenticated contributors and the MCP handler's
    # revision refusal must preserve the same persisted draft. A body-merge
    # unit cannot detect transport omissions or a wrong-version write.
    from uuid import UUID

    from fastapi.testclient import TestClient

    from backend.mcp.router import dispatch
    from backend.tests.conftest import authenticate_test_client_in_workspace
    from backend.tests.integration._cross_transport_helpers import make_client

    owner = make_client(page_service)
    workspace_id = owner.get("/api/v1/workspaces").json()["data"][
        "current_workspace_id"
    ]
    owner_id = owner.get("/api/v1/auth/me").json()["data"]["user_id"]
    peer = TestClient(owner.app)
    assert (
        authenticate_test_client_in_workspace(
            peer,
            page_service.session_factory,
            email="concurrent-draft-peer@example.com",
            role="editor",
        )
        == workspace_id
    )
    pages_url = f"/api/v1/workspaces/{workspace_id}/context/pages"
    response = owner.post(
        pages_url,
        json={
            "title": "Concurrent shared draft",
            "body_md": "# Concurrent\n\nFirst paragraph.\n\nLast paragraph.\n",
        },
    )
    assert response.status_code == 201, response.text
    draft = response.json()["data"]
    baseline = {"body_md": draft["body_md"], "page_metadata": draft["page_metadata"]}
    url = f"{pages_url}/{draft['id']}/autosave"
    first = owner.post(
        url,
        json={
            "version_id": draft["version_id"],
            "expected_editing_revision": draft["editing_revision"],
            "base_snapshot": baseline,
            "body_md": draft["body_md"].replace(
                "First paragraph.", "First edited by owner."
            ),
            "idempotency_key": "concurrent-owner-save",
        },
    )
    assert first.status_code == 200, first.text
    second = peer.post(
        url,
        json={
            "version_id": draft["version_id"],
            "expected_editing_revision": draft["editing_revision"],
            "base_snapshot": baseline,
            "body_md": draft["body_md"].replace(
                "Last paragraph.", "Last edited by peer."
            ),
            "idempotency_key": "concurrent-peer-save",
        },
    )
    assert second.status_code == 200, second.text
    merged = second.json()["data"]
    assert merged["version_id"] == draft["version_id"]
    assert merged["autosave_merged"] is True
    assert merged["editing_revision"] == first.json()["data"]["editing_revision"] + 1
    assert "First edited by owner." in merged["body_md"]
    assert "Last edited by peer." in merged["body_md"]

    actor = mcp_default_actor(
        actor_id=owner_id, user_id=UUID(owner_id), scopes=("draft-write", "read")
    )
    refused = dispatch(
        "update_context_edit",
        {
            "workspace_id": workspace_id,
            "page_id": draft["id"],
            "version_id": draft["version_id"],
            "expected_editing_revision": draft["editing_revision"],
            "body_md": draft["body_md"].replace(
                "First paragraph.", "Unseen overwrite."
            ),
            "idempotency_key": "concurrent-stale-mcp-save",
        },
        actor=actor,
        page_service=page_service,
    )
    assert refused.envelope.result_status == "conflict"
    assert refused.envelope.error_code == "editing_revision_conflict"
    with page_service.session_factory() as session:
        stored = session.get(ContextPageVersion, UUID(draft["version_id"]))
        assert stored.body_md == merged["body_md"]
        assert stored.editing_revision == merged["editing_revision"]

    # An overlapping browser save returns both choices and the draft the merge
    # used; confirming a choice is an ordinary save on that draft, and the
    # same confirmation merges onto the draft if it moved again meanwhile.
    overlap = peer.post(
        url,
        json={
            "version_id": draft["version_id"],
            "expected_editing_revision": draft["editing_revision"],
            "base_snapshot": baseline,
            "body_md": draft["body_md"].replace(
                "First paragraph.", "First rewritten by peer."
            ),
            "idempotency_key": "concurrent-peer-overlap",
        },
    )
    assert overlap.status_code == 409, overlap.text
    conflict = overlap.json()
    assert conflict["error_code"] == "context_merge_conflict"
    choices = conflict["merge_preview"]
    assert choices["kind"] == "conflict" and choices["latest_side"] == "ours"
    assert choices["result"] is None
    assert choices["sides"]["theirs"]["version_id"] == draft["version_id"]
    assert conflict["server_editing_revision"] == merged["editing_revision"]
    preview = peer.post(
        f"{pages_url}/{draft['id']}/merge-preview",
        json={"version_id": merged["version_id"]},
    )
    assert preview.status_code == 200, preview.text
    for payload in (choices, preview.json()["data"]):
        assert payload["version_id"] == merged["version_id"]
        assert payload["content_hash"] == merged["content_hash"]
        assert payload["references_hash"] == merged["references_hash"]
    kept = choices["keep_both"]["body_md"]
    assert "First edited by owner." in kept and "First rewritten by peer." in kept
    confirm = {
        "version_id": draft["version_id"],
        "expected_editing_revision": conflict["server_editing_revision"],
        "base_content_hash": conflict["server_content_hash"],
        "base_snapshot": conflict["server_snapshot"],
        "body_md": kept,
    }
    saved = peer.post(url, json={**confirm, "idempotency_key": "concurrent-confirm"})
    assert saved.status_code == 200, saved.text
    saved = saved.json()["data"]
    assert saved["autosave_merged"] is False
    assert "First rewritten by peer." in saved["body_md"]
    moved = owner.post(
        url,
        json={
            "version_id": draft["version_id"],
            "expected_editing_revision": saved["editing_revision"],
            "base_snapshot": {
                "body_md": saved["body_md"],
                "page_metadata": saved["page_metadata"],
            },
            "body_md": saved["body_md"].replace(
                "Last edited by peer.", "Last moved by owner."
            ),
            "idempotency_key": "concurrent-owner-move",
        },
    )
    assert moved.status_code == 200, moved.text
    again = peer.post(url, json={**confirm, "idempotency_key": "concurrent-reconfirm"})
    assert again.status_code == 200, again.text
    again = again.json()["data"]
    assert again["autosave_merged"] is True
    assert "Last moved by owner." in again["body_md"]
    assert "First rewritten by peer." in again["body_md"]

    published = page_service.publish_draft(
        page_id=UUID(draft["id"]),
        version_id=UUID(draft["version_id"]),
        reason="Set the published base for the Keep changes flow",
        publish_despite_findings=False,
        expected_content_hash=again["content_hash"],
        actor_kind="human",
        actor_id=owner_id,
        actor_provenance="browser_session",
    ).page.model_dump(mode="json")
    page_url = url.removesuffix("/autosave")

    def save(client, source, body, **changes):
        return client.post(
            url,
            json={
                "version_id": source["version_id"],
                "expected_editing_revision": source["editing_revision"],
                "base_snapshot": {
                    "body_md": source["body_md"],
                    "page_metadata": source["page_metadata"],
                },
                "body_md": body,
                "idempotency_key": str(uuid4()),
                **changes,
            },
        )

    before_close = save(owner, published, published["body_md"] + "\nSaved in C.\n")
    assert before_close.status_code == 200, before_close.text
    before_close = before_close.json()["data"]
    late = save(
        peer,
        before_close,
        before_close["body_md"].replace("Last moved by owner.", "Late peer save."),
    )
    assert late.status_code == 200, late.text
    closed = owner.post(
        f"{page_url}/discard-edit",
        json={
            "version_id": before_close["version_id"],
            "idempotency_key": str(uuid4()),
        },
    )
    assert closed.status_code == 204, closed.text
    independent = save(
        owner,
        published,
        published["body_md"].replace("First rewritten by peer.", "Independent D edit."),
    )
    assert independent.status_code == 200, independent.text
    independent = independent.json()["data"]
    unsaved = before_close["body_md"].replace("Saved in C.", "Unsaved owner changes.")
    keep = save(
        owner, before_close, unsaved, start_from_version_id=before_close["version_id"]
    )
    assert keep.status_code == 409, keep.text
    assert keep.json()["error_code"] == "context_start_has_shared_draft"
    merge_target = {
        "version_id": keep.json()["server_version_id"],
        "commit_version_id": before_close["version_id"],
    }
    assert merge_target["version_id"] == independent["version_id"]
    preview = owner.post(f"{page_url}/merge-preview", json=merge_target)
    assert preview.status_code == 200, preview.text
    preview = preview.json()["data"]
    assert preview["result"] is not None
    brought = owner.post(
        f"{page_url}/bring-in",
        json={
            **merge_target,
            "expected_editing_revision": preview["editing_revision"],
            "result_hash": preview["result"]["result_hash"],
            "idempotency_key": str(uuid4()),
        },
    )
    assert brought.status_code == 200, brought.text
    brought = brought.json()["data"]
    kept = save(
        owner,
        before_close,
        unsaved,
        version_id=brought["version_id"],
        expected_editing_revision=brought["editing_revision"],
    )
    assert kept.status_code == 200, kept.text
    kept = kept.json()["data"]
    assert kept["version_id"] == independent["version_id"]
    assert "Late peer save." in kept["body_md"]
    assert "Unsaved owner changes." in kept["body_md"]
    assert "Independent D edit." in kept["body_md"]


def test_finished_version_saves_continue_the_latest_shared_draft(
    page_service, mcp_default_actor
):
    from fastapi.testclient import TestClient

    from backend.mcp.router import dispatch
    from backend.tests.conftest import authenticate_test_client_in_workspace
    from backend.tests.integration._cross_transport_helpers import make_client

    owner = make_client(page_service)
    workspace_id = owner.get("/api/v1/workspaces").json()["data"][
        "current_workspace_id"
    ]
    owner_id = owner.get("/api/v1/auth/me").json()["data"]["user_id"]
    peer = TestClient(owner.app)
    assert (
        authenticate_test_client_in_workspace(
            peer,
            page_service.session_factory,
            email="published-draft-peer@example.com",
            role="editor",
        )
        == workspace_id
    )
    initial = page_service.write_page(
        workspace_slug="default",
        slug="continue-shared-draft",
        title="Shared draft",
        body_md="# Shared draft\n\nFirst paragraph.\n\nLast paragraph.\n",
        actor_kind="human",
        actor_id=owner_id,
        actor_provenance="browser_session",
    ).model_dump(mode="json")
    page_url = f"/api/v1/workspaces/{workspace_id}/context/pages/{initial['id']}"

    def post(path, *, client=owner, status=200, **payload):
        if path != "merge-preview":
            payload["idempotency_key"] = str(uuid4())
        response = client.post(f"{page_url}/{path}", json=payload)
        assert response.status_code == status, response.text
        if status == 200:
            return response.json()["data"]
        if status != 204:
            return response.json()
        return None

    def snapshot(data):
        return {field: data[field] for field in ("body_md", "page_metadata")}

    def save(base, body, **changes):
        return post(
            "autosave",
            version_id=base["version_id"],
            expected_editing_revision=base["editing_revision"],
            base_content_hash=base["content_hash"],
            base_snapshot=snapshot(base),
            body_md=body,
            **changes,
        )

    def versions():
        with page_service.session_factory() as session:
            return {
                str(key): (status, number)
                for key, status, number in session.execute(
                    select(
                        ContextPageVersion.id,
                        ContextPageVersion.version_status,
                        ContextPageVersion.version_no,
                    ).where(ContextPageVersion.page_id == UUID(initial["id"]))
                )
            }

    original = initial["body_md"]
    unchanged = save(initial, original)
    assert unchanged["version_id"] == initial["version_id"]
    assert unchanged["draft_placement"]["outcome"] == "unchanged"
    assert unchanged["draft_placement"]["version_no"] is None
    assert list(versions()) == [initial["version_id"]]

    first = save(
        initial,
        original.replace("First paragraph.", "First edited."),
    )
    joined = save(
        initial,
        original.replace("Last paragraph.", "Last edited."),
        client=peer,
    )
    draft_id = first["version_id"]
    assert first["draft_placement"]["outcome"] == "started"
    assert joined["version_id"] == draft_id
    assert joined["editing_revision"] == first["editing_revision"] + 1
    assert joined["autosave_merged"] is True
    assert "First edited." in joined["body_md"] and "Last edited." in joined["body_md"]
    assert len(versions()) == 2
    draft_no = versions()[draft_id][1]
    assert joined["draft_placement"] == {
        "outcome": "joined",
        "version_no": draft_no,
        "ended_reason": "published",
    }

    begun = post("begin-edit")
    assert begun["version_id"] == draft_id
    assert begun["draft_placement"] == {
        "outcome": "joined",
        "version_no": draft_no,
        "ended_reason": None,
    }
    mcp_actor = mcp_default_actor(
        actor_id=owner_id, user_id=UUID(owner_id), scopes=("draft-write", "read")
    )

    def mcp(tool, **fields):
        return dispatch(
            tool,
            {
                "workspace_id": workspace_id,
                "page_id": initial["id"],
                "idempotency_key": str(uuid4()),
                **fields,
            },
            actor=mcp_actor,
            page_service=page_service,
        )

    mcp_begin = mcp(
        "begin_context_edit",
        **{"from": initial["version_id"]},
        base_version_id=initial["version_id"],
        base_content_hash=initial["content_hash"],
    )
    assert mcp_begin.envelope.result_status == "succeeded", mcp_begin.envelope
    assert str(mcp_begin.data.version_id) == draft_id
    assert mcp_begin.data.draft_placement.outcome == "joined"

    seen = post("merge-preview", version_id=draft_id)
    published = post(
        f"versions/{draft_id}/publish",
        reason="Publish the shared draft",
        expected_content_hash=joined["content_hash"],
        expected_editing_revision=seen["editing_revision"],
        expected_published_version_id=seen["published_version_id"],
        result_hash=seen["result"]["result_hash"],
    )
    assert published["version_id"] == draft_id
    assert published["version_status"] == "published_snapshot"
    before = versions()
    conflict = save(
        first,
        first["body_md"].replace("Last paragraph.", "Conflicting edit."),
        status=409,
        client=peer,
    )
    assert conflict["error_code"] == "context_merge_conflict"
    assert conflict["server_version_id"] == draft_id
    assert conflict["server_editing_revision"] == published["editing_revision"]
    assert conflict["server_snapshot"] == snapshot(published)
    assert conflict["merge_preview"]["version_id"] == draft_id
    assert conflict["merge_preview"]["sides"]["theirs"]["version_id"] == draft_id
    assert versions() == before

    latest = post("begin-edit", base_version_id=draft_id)
    assert latest["draft_placement"]["outcome"] == "started"
    latest_id = latest["version_id"]
    latest = save(latest, latest["body_md"].replace("First edited.", "First advanced."))
    continued = save(
        joined,
        joined["body_md"].replace("Last edited.", "Last continued."),
        client=peer,
    )
    assert continued["version_id"] == latest_id
    assert continued["draft_placement"] == {
        "outcome": "joined",
        "version_no": versions()[latest_id][1],
        "ended_reason": "published",
    }
    assert continued["autosave_merged"] is True
    assert "First advanced." in continued["body_md"]
    assert "Last continued." in continued["body_md"]

    mcp_overlap = mcp(
        "update_context_edit",
        version_id=draft_id,
        expected_editing_revision=published["editing_revision"],
        body_md=published["body_md"].replace("First edited.", "Conflicting MCP edit."),
    )
    assert mcp_overlap.envelope.error_code == "editing_revision_conflict"
    assert f"server_version_id={latest_id}" in mcp_overlap.envelope.error_message
    mcp_joined = mcp(
        "update_context_edit",
        version_id=draft_id,
        expected_editing_revision=published["editing_revision"],
        body_md=published["body_md"],
        tags=["agent edit"],
    )
    assert mcp_joined.envelope.result_status == "succeeded", mcp_joined.envelope
    assert str(mcp_joined.data.version_id) == latest_id
    assert mcp_joined.data.draft_placement.outcome == "joined"

    post("discard-edit", version_id=latest_id, status=204)
    refused = save(continued, continued["body_md"], status=409, client=peer)
    assert refused["error_code"] == "context_draft_closed"
    assert refused["envelope"]["result_status"] == "conflict"
    assert refused["server_version_id"] == latest_id
    assert refused["closed_reason"] == "discarded"
    # Keep: everything the editor holds restarts as a draft from the discarded
    # one, with what was saved to it after the editor's last save (the tag).
    restarted = save(
        continued,
        continued["body_md"].replace("Last continued.", "Last restarted."),
        start_from_version_id=latest_id,
        client=peer,
    )
    assert restarted["parent_version_id"] == latest_id
    assert restarted["draft_placement"]["outcome"] == "started"
    assert "Last restarted." in restarted["body_md"]
    assert "First advanced." in restarted["body_md"]
    assert "agent edit" in restarted["tags"]

    fork_body = original.replace("First paragraph.", "Forked from history.")
    fork = save(initial, fork_body, start_from_version_id=initial["version_id"])
    repeated = save(initial, fork_body, start_from_version_id=initial["version_id"])
    assert repeated["version_id"] == fork["version_id"]
    assert fork["parent_version_id"] == initial["version_id"]
    assert "Last paragraph." in repeated["body_md"]
    assert {key for key, (status, _) in versions().items() if status == "draft"} == {
        fork["version_id"],
        restarted["version_id"],
    }

    def open_from(source):
        response = owner.get(
            page_url, params={"for_edit": "true", "start_from": source["version_id"]}
        )
        assert response.status_code == 200, response.text
        return response.json()["data"]

    # X still has a shared draft even though the current publication has
    # a newer slot and a draft of its own.
    historical = open_from(initial)
    assert historical["version_id"] == fork["version_id"]
    assert historical["start_offer"] is None
    historical = save(
        initial,
        original.replace("Last paragraph.", "Saved from the old publication."),
        start_from_version_id=initial["version_id"],
    )
    assert historical["version_id"] == fork["version_id"]
    assert "Forked from history." in historical["body_md"]
    assert "Saved from the old publication." in historical["body_md"]
    post("discard-edit", version_id=fork["version_id"], status=204)
    empty_slot = open_from(historical)
    assert empty_slot["version_id"] == historical["version_id"]
    assert empty_slot["start_offer"] is None
    before = versions()
    no_change = save(
        empty_slot,
        empty_slot["body_md"],
        start_from_version_id=historical["version_id"],
    )
    assert no_change["version_id"] == historical["version_id"]
    assert versions() == before

    arrived = save(
        initial,
        original.replace("First paragraph.", "A new shared draft arrived."),
        start_from_version_id=initial["version_id"],
        client=peer,
    )
    assert arrived["parent_version_id"] == initial["version_id"]
    offered = open_from(historical)
    assert offered["version_id"] == arrived["version_id"]
    assert offered["start_offer"] == {
        "commit_version_id": historical["version_id"],
        "version_no": before[historical["version_id"]][1],
    }
    refused = save(
        empty_slot,
        empty_slot["body_md"] + "\nAn unsaved edit.\n",
        start_from_version_id=historical["version_id"],
        status=409,
    )
    assert refused["error_code"] == "context_start_has_shared_draft"
    assert refused["envelope"]["result_status"] == "conflict"
    assert refused["server_version_id"] == arrived["version_id"]
    assert refused["server_content_hash"] == arrived["content_hash"]
    assert refused["server_editing_revision"] == arrived["editing_revision"]
    save(initial, original, start_from_version_id=historical["version_id"], status=422)
    save(
        initial,
        original,
        start_from_version_id=initial["version_id"],
        new_draft_key="removed-key",
        status=422,
    )
