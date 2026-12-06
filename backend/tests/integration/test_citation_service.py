"""The bibliography write is one atomic, retryable editing command."""

from datetime import timedelta
from functools import partial
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from backend.models.base import utc_now
from backend.models.context import (
    ContextCitation,
    ContextPage,
    ContextPageVersion,
)
from backend.models.document_reference import (
    ContextCitationPublication,
    ContextDocumentReference,
    ContextPublishedCitation,
)
from backend.models.mcp_trace import MCPWriteIdempotency
from backend.models.workspace import Workspace
from backend.policy.auth import ActorContext
from backend.schemas.context_write import CiteRequest
from backend.services.citation_service import CitationService
from backend.services.context_version_copy import copy_context_version_references
from backend.services.document_references import (
    copy_document_references,
    legacy_document_references,
    read_document_references,
)
from backend.services.mcp_trace_capture import derive_artifact_links
from backend.services.page_service import PageConflictError, PageService
from backend.services.read_errors import (
    IdempotencyKeyConflictError,
    OperationOutcomeUnknownError,
    ReadNotFoundError,
    ReadValidationError,
    RejectedByPolicyError,
)

ACTOR = ActorContext(
    actor_kind="mcp_client",
    actor_id="00000000-0000-0000-0000-000000000010",
    scopes=("draft-write", "read"),
    workspace_role="owner",
    role="owner",
    token_kind="system",
)


def test_reference_command_keeps_metadata_cas_receipt_and_trace_atomic(
    session_factory, monkeypatch
):
    # This replaces the removed recommender integration cases. One DB lifecycle
    # is required to observe the command's shared metadata/revision/receipt
    # transaction; a parser or mock cannot prove partial-write rollback.
    pages = PageService(session_factory, actor_context=ACTOR)
    cite_command = partial(CitationService().cite, page_service=pages)

    def version(page, number, status, *, parent=None):
        return ContextPageVersion(
            workspace_id=page.workspace_id,
            page_id=page.id,
            version_no=number,
            body_md=f"# {page.title}",
            content_hash="a" * 64,
            actor_type=ACTOR.actor_kind,
            created_by_actor_kind=ACTOR.actor_kind,
            created_by_actor_id=ACTOR.actor_id,
            version_status=status,
            editing_revision=1,
            parent_version_id=parent.id if parent else None,
        )

    with session_factory.begin() as session:
        ws = session.scalar(select(Workspace).where(Workspace.slug == "default"))
        source = ContextPage(
            workspace_id=ws.id,
            slug="reference-owner",
            title="Owner",
            page_type="overview",
        )
        target = ContextPage(
            workspace_id=ws.id,
            slug="reference-target",
            title="Target",
            page_type="overview",
        )
        session.add_all([source, target])
        session.flush()
        edit = version(source, 1, "draft")
        published = version(target, 1, "published_snapshot")
        session.add_all([edit, published])
        session.flush()
        source.current_version_id = edit.id
        target.current_version_id = target.current_published_version_id = published.id
        target.lifecycle_status = "published"
        ws_id, page_id, edit_id, target_id = ws.id, source.id, edit.id, target.id
    reference = {"target_kind": "context_page", "target_id": target_id}
    command = CiteRequest(
        page_id=page_id,
        version_id=edit_id,
        expected_editing_revision=1,
        idempotency_key="reference-command-first",
        add=[reference],
    )
    with session_factory.begin() as session:
        from backend.services import document_references

        # The command must admit the same metadata+inline union as publication.
        # An existing malformed historical token cannot erase its valid sibling.
        edit = session.get(ContextPageVersion, edit_id)
        extra_id = uuid4()
        edit.body_md = f"@cite{{dtxwiki://index/context/{extra_id}}} @cite{{}}"
        session.flush()
        assert len(read_document_references(session, version=edit, actor=ACTOR)) == 1
        with monkeypatch.context() as limit:
            limit.setattr(document_references, "MAX_DOCUMENT_REFERENCES", 1)
            with pytest.raises(ReadValidationError, match="500 unique"):
                cite_command(session, ws_id, command, actor=ACTOR)
        assert edit.editing_revision == 1
        assert not list(session.scalars(select(ContextDocumentReference)))
        edit.body_md = "# Owner"
        edit.last_saved_at = utc_now() - timedelta(days=1)
        session.flush()
        saved_before_reference_edit = edit.last_saved_at
        first = cite_command(session, ws_id, command, actor=ACTOR)
        assert first.editing_revision == 2
        assert edit.last_saved_at > saved_before_reference_edit
        assert first.added[0].target_id == target_id
        assert session.get(ContextPageVersion, edit_id).body_md == "# Owner"
        links = derive_artifact_links(
            session=session,
            tool_name="cite",
            arguments={},
            payload={"data": first.model_dump(mode="json")},
        )
        assert [(link.resource_id, link.verb.value) for link in links] == [
            (target_id, "cited"),
            (page_id, "edited"),
        ]
        # Owning a citation editing version does not prove its body was read.
        assert all(link.version_id is None and link.root_hash is None for link in links)
    with session_factory.begin() as session:
        lookup = command.model_copy(update={"retry_only": True})
        replay = cite_command(session, ws_id, lookup, actor=ACTOR)
        assert replay.replayed and replay.receipt_id == first.receipt_id
        assert replay.editing_revision == 2
        assert (
            derive_artifact_links(
                session=session,
                tool_name="cite",
                arguments={},
                payload={"data": replay.model_dump(mode="json")},
            )
            == []
        )
        assert len(list(session.scalars(select(ContextDocumentReference)))) == 1
        with pytest.raises(IdempotencyKeyConflictError):
            cite_command(
                session,
                ws_id,
                lookup.model_copy(
                    update={
                        "add": [command.add[0].model_copy(update={"note": "Changed"})]
                    }
                ),
                actor=ACTOR,
            )
        with pytest.raises(PageConflictError):
            cite_command(
                session,
                ws_id,
                command.model_copy(update={"idempotency_key": "stale-reference"}),
                actor=ACTOR,
            )
        invalid = command.model_copy(
            update={
                "expected_editing_revision": 2,
                "idempotency_key": "invalid-reference",
                "add": [command.add[0].model_copy(update={"target_id": uuid4()})],
                "remove": command.add,
            }
        )
        with pytest.raises(ReadNotFoundError):
            cite_command(session, ws_id, invalid, actor=ACTOR)
        assert session.get(ContextPageVersion, edit_id).editing_revision == 2
        assert len(list(session.scalars(select(ContextDocumentReference)))) == 1

        # A lookup cannot reclaim an expired receipt or execute the old CAS.
        receipt = session.scalar(
            select(MCPWriteIdempotency).where(
                MCPWriteIdempotency.workspace_id == ws_id,
                MCPWriteIdempotency.actor_id == ACTOR.actor_id,
                MCPWriteIdempotency.tool_name == "cite",
                MCPWriteIdempotency.idempotency_key == command.idempotency_key,
            )
        )
        assert receipt is not None
        receipt_id, receipt_payload = receipt.id, dict(receipt.result_payload)
        expired_at = utc_now() - timedelta(days=1)
        receipt.expires_at = expired_at
        session.flush()
        with pytest.raises(OperationOutcomeUnknownError):
            cite_command(session, ws_id, lookup, actor=ACTOR)
        preserved = session.get(MCPWriteIdempotency, receipt_id)
        assert preserved is not None
        assert preserved.result_payload == receipt_payload
        assert preserved.expires_at == expired_at
        assert session.get(ContextPageVersion, edit_id).editing_revision == 2
        assert len(list(session.scalars(select(ContextDocumentReference)))) == 1
    with session_factory.begin() as session:
        noop = cite_command(
            session,
            ws_id,
            command.model_copy(
                update={
                    "expected_editing_revision": 2,
                    "idempotency_key": "reference-noop",
                }
            ),
            actor=ACTOR,
        )
        assert noop.editing_revision == 2 and not noop.added and noop.unchanged
        workspace = session.get(Workspace, ws_id)
        workspace.citation_policy = {
            **workspace.citation_policy,
            "accepted_document_kinds": [],
        }
        session.flush()
        # Disabling a kind refuses new registration without erasing existing
        # references, while authors can still remove those registrations.
        with pytest.raises(RejectedByPolicyError):
            cite_command(
                session,
                ws_id,
                command.model_copy(
                    update={
                        "expected_editing_revision": 2,
                        "idempotency_key": "reference-kind-denied",
                    }
                ),
                actor=ACTOR,
            )
        assert session.get(ContextPageVersion, edit_id).editing_revision == 2
        edit = session.get(ContextPageVersion, edit_id)
        edit.body_md = (
            f"@cite{{dtxwiki://index/context/{target_id}}} "
            f"@cite{{dtxwiki://index/context/{extra_id}}} @cite{{}}"
        )
        session.flush()
        assert len(read_document_references(session, version=edit, actor=ACTOR)) == 2
        remove = cite_command(
            session,
            ws_id,
            CiteRequest(
                page_id=page_id,
                version_id=edit_id,
                expected_editing_revision=2,
                idempotency_key="reference-remove",
                remove=[reference],
            ),
            actor=ACTOR,
        )
        assert remove.editing_revision == 3 and remove.removed[0].target_id == target_id
        assert remove.remaining_inline_occurrences == {f"context_page:{target_id}": 1}
        assert not list(session.scalars(select(ContextDocumentReference)))
        edit.body_md = "# Owner"
    with pytest.raises(ValidationError):
        CiteRequest.model_validate({"claim_text": "old discovery must never mutate"})

    # The IDs shown on the published source belong to that immutable
    # baseline, even though the destination copied them under fresh IDs.
    # An ID from a sibling must never authorize a removal.
    with session_factory.begin() as session:
        source = session.get(ContextPage, page_id)
        old = session.get(ContextPageVersion, edit_id)
        old.version_status = "published_snapshot"
        source.current_published_version_id = old.id
        session.get(ContextPage, target_id).lifecycle_status = "archived"
        hidden = ContextPage(
            workspace_id=ws_id,
            slug="hidden-reference-target",
            title="Hidden target",
            page_type="overview",
            lifecycle_status="archived",
        )
        session.add(hidden)
        session.flush()
        authored = ContextDocumentReference(
            workspace_id=ws_id,
            owner_version_id=old.id,
            target_kind="context_page",
            context_page_id=hidden.id,
            sort_order=0,
        )
        legacy = ContextCitation(
            workspace_id=ws_id,
            target_kind="context_page_version",
            target_id=old.id,
            citation_type="context_page",
            cited_context_page_version_id=published.id,
        )
        session.add_all(
            [
                authored,
                legacy,
                ContextCitationPublication(
                    workspace_id=ws_id, version_id=old.id, fingerprint="published"
                ),
            ]
        )
        for order, (target, metadata) in enumerate(
            ((hidden.id, True), (target_id, False))
        ):
            session.add(
                ContextPublishedCitation(
                    workspace_id=ws_id,
                    source_version_id=old.id,
                    target_kind="context_page",
                    context_page_id=target,
                    metadata_present=metadata,
                    legacy_count=0 if metadata else 1,
                    sort_order=order,
                )
            )
        session.flush()
        refs = read_document_references(session, version=old, actor=ACTOR)
        assert {row.metadata_id for row in refs} == {authored.id, legacy.id}
        assert all(row.target_id is None and row.metadata_present for row in refs)
        public = read_document_references(session, version=old, actor=None, public=True)
        assert all(row.metadata_id is None for row in public)
        next_edit = version(source, 2, "draft", parent=old)
        sibling = version(source, 3, "draft", parent=old)
        sibling.graph_status = "branched"
        session.add_all([next_edit, sibling])
        session.flush()
        copy_document_references(session, source=old, target=next_edit)
        copy_context_version_references(session, source=old, target=next_edit)
        sibling_ref = ContextDocumentReference(
            workspace_id=ws_id,
            owner_version_id=sibling.id,
            target_kind="context_page",
            context_page_id=hidden.id,
        )
        session.add(sibling_ref)
        source.current_version_id = source.latest_draft_version_id = next_edit.id
        session.flush()
        next_edit.last_saved_at = sibling.last_saved_at + timedelta(seconds=1)
        old_revision = old.editing_revision
        next_id, authored_id, legacy_id, sibling_id = (
            next_edit.id,
            authored.id,
            legacy.id,
            sibling_ref.id,
        )
    with session_factory.begin() as session:
        with pytest.raises(ReadNotFoundError):
            cite_command(
                session,
                ws_id,
                CiteRequest(
                    page_id=page_id,
                    version_id=next_id,
                    expected_editing_revision=1,
                    idempotency_key="reference-sibling-denied",
                    remove=[{"reference_id": sibling_id}],
                ),
                actor=ACTOR,
            )
        result = cite_command(
            session,
            ws_id,
            CiteRequest(
                page_id=page_id,
                version_id=edit_id,
                expected_editing_revision=old_revision,
                idempotency_key="reference-source-opaque-remove",
                remove=[{"reference_id": authored_id}, {"reference_id": legacy_id}],
            ),
            actor=ACTOR,
        )
        assert result.version_id == next_id
        assert {row.reference_id for row in result.removed} == {authored_id, legacy_id}
        assert session.get(ContextDocumentReference, authored_id) is not None
        assert session.get(ContextCitation, legacy_id) is not None
        assert not session.scalars(
            select(ContextDocumentReference).where(
                ContextDocumentReference.owner_version_id == next_id
            )
        ).all()
        assert not legacy_document_references(
            session, session.get(ContextPageVersion, next_id)
        )

    # Budget exception: body-merge units cannot detect lost SQL registrations
    # or a wrong second-parent bibliography base. This persisted-reference
    # traversal checks that independent failure path using the same case.
    # A bibliography follows the same real Git DAG as the body. Preserve
    # published-only registrations when another shared draft is published,
    # then use the merge commit's second parent as the next merge base.
    with session_factory.begin() as session:
        session.get(Workspace, ws_id).citation_policy = {
            "accepted_document_kinds": ["context_page", "library_item"]
        }

    def published(slug):
        return pages.write_page(
            workspace_slug="default",
            slug=slug,
            title=slug,
            body_md=f"# {slug}\n",
            actor_kind="human",
            actor_id=ACTOR.actor_id,
            actor_provenance="browser_session",
        )

    owner = published("reference-merge-owner")
    target_a, target_b = published("reference-merge-a"), published("reference-merge-b")

    def begin(source=None):
        return pages.begin_context_edit(
            owner.id,
            ws_id,
            "human",
            ACTOR.actor_id,
            "browser_session",
            str(uuid4()),
            from_version_id=source,
        )

    def cite(draft, target, note=None):
        with session_factory.begin() as session:
            result = cite_command(
                session,
                ws_id,
                CiteRequest(
                    page_id=owner.id,
                    version_id=draft.version_id,
                    expected_editing_revision=draft.editing_revision,
                    idempotency_key=str(uuid4()),
                    add=[
                        {
                            "target_kind": "context_page",
                            "target_id": target.id,
                            "note": note,
                        }
                    ],
                ),
                actor=ACTOR,
            )
        return draft.model_copy(update={"editing_revision": result.editing_revision})

    def publish(draft):
        seen = pages.preview_context_merge(owner.id, draft.version_id, ws_id)
        return pages.publish_draft(
            page_id=owner.id,
            version_id=draft.version_id,
            reason="merge references",
            publish_despite_findings=False,
            actor_kind="human",
            actor_id=ACTOR.actor_id,
            actor_provenance="browser_session",
            expected_editing_revision=seen["editing_revision"],
            expected_published_version_id=seen["published_version_id"],
            result_hash=seen["result"]["result_hash"],
        ).page

    seed = publish(begin())
    sources = [seed.version_id, owner.version_id]
    left, right = begin(sources), begin(sources)
    left = cite(left, target_a, "Publication note")
    right = cite(right, target_b)
    publish(left)

    # Each input fits the cap independently. Applying the union must refuse
    # without changing the publication or consuming the editing draft.
    with monkeypatch.context() as limits:
        limits.setattr(document_references, "MAX_DOCUMENT_REFERENCES", 1)
        blocked = pages.preview_context_merge(owner.id, right.version_id, ws_id)
        assert blocked["reference_limit"] == {"count": 2, "limit": 1}
        assert blocked["result"] is None and blocked["result_references"] is None
        with pytest.raises(ReadValidationError) as error:
            pages.publish_draft(
                page_id=owner.id,
                version_id=right.version_id,
                reason="would exceed the bibliography cap",
                publish_despite_findings=False,
                actor_kind="human",
                actor_id=ACTOR.actor_id,
                actor_provenance="browser_session",
            )
        assert error.value.error_code == "reference_limit_exceeded"

    # Both versions changed A. Its later note wins and the preview shows the
    # same union the publication stores.
    right = cite(right, target_a, "Later note")
    preview = pages.preview_context_merge(owner.id, right.version_id, ws_id)
    assert {row["target_id"]: row["note"] for row in preview["result_references"]} == {
        str(target_a.id): "Later note",
        str(target_b.id): None,
    }
    merged = publish(right)
    with session_factory() as session:
        rows = read_document_references(
            session,
            version=session.get(ContextPageVersion, merged.version_id),
            actor=ACTOR,
        )
        assert {row.target_id for row in rows} == {target_a.id, target_b.id}
        assert next(row.note for row in rows if row.target_id == target_a.id) == (
            "Later note"
        )
    continued = cite(begin(right.version_id), target_b, "note from the second parent")
    brought = pages.bring_in_context_version(
        owner.id,
        continued.version_id,
        ws_id,
        continued.editing_revision,
        str(uuid4()),
        "human",
        ACTOR.actor_id,
        "browser_session",
    )
    multi = begin([right.version_id, merged.version_id])
    with session_factory() as session:
        rows = read_document_references(
            session,
            version=session.get(ContextPageVersion, brought.version_id),
            actor=ACTOR,
        )
        assert {row.target_id for row in rows} == {target_a.id, target_b.id}
        assert next(row.note for row in rows if row.target_id == target_b.id) == (
            "note from the second parent"
        )
        rows = read_document_references(
            session,
            version=session.get(ContextPageVersion, multi.version_id),
            actor=ACTOR,
        )
        assert {row.target_id for row in rows} == {target_a.id, target_b.id}

    immutable = CiteRequest(
        page_id=owner.id,
        version_id=merged.version_id,
        expected_editing_revision=merged.editing_revision,
        idempotency_key="reference-immutable-base",
        add=[
            {
                "target_kind": "context_page",
                "target_id": target_a.id,
                "note": "First note",
            }
        ],
    )
    with session_factory.begin() as session:
        _, destination, _ = pages.resolve_page_version_for_read(
            session, page_id=owner.id, actor=ACTOR, for_edit=True
        )
        first = cite_command(
            session, ws_id, immutable, actor=ACTOR, include_references=True
        )
        assert first.version_id == destination.id != immutable.version_id
        assert first.draft_placement.outcome == "joined"
        assert {row.target_id for row in first.references} == {target_a.id, target_b.id}
        latest = cite_command(
            session,
            ws_id,
            immutable.model_copy(
                update={
                    "idempotency_key": "reference-direct-collaborator",
                    "version_id": first.version_id,
                    "expected_editing_revision": first.editing_revision,
                    "add": [
                        immutable.add[0].model_copy(update={"note": "A later note"})
                    ],
                }
            ),
            actor=ACTOR,
        )
        assert latest.editing_revision == first.editing_revision + 1
    with session_factory.begin() as session:
        replay = cite_command(
            session,
            ws_id,
            immutable.model_copy(update={"retry_only": True}),
            actor=ACTOR,
            include_references=True,
        )
        assert replay.replayed and replay.version_id == first.version_id
        assert replay.editing_revision == first.editing_revision
        assert replay.references == first.references
        from backend.mcp.operation_tools import keyed_result

        stored = session.scalar(
            select(MCPWriteIdempotency).where(
                MCPWriteIdempotency.workspace_id == ws_id,
                MCPWriteIdempotency.tool_name == "cite",
                MCPWriteIdempotency.idempotency_key == immutable.idempotency_key,
            )
        )
        assert "references" not in keyed_result("cite", stored.result_payload)

        with pytest.raises(PageConflictError) as conflict:
            cite_command(
                session,
                ws_id,
                immutable.model_copy(
                    update={"idempotency_key": "reference-competing-note"}
                ),
                actor=ACTOR,
            )
        assert conflict.value.server_version_id == latest.version_id
        assert conflict.value.server_editing_revision == latest.editing_revision
        destination = session.get(ContextPageVersion, latest.version_id)
        assert destination.editing_revision == latest.editing_revision
        refs = read_document_references(session, version=destination, actor=ACTOR)
        assert {row.target_id for row in refs} == {target_a.id, target_b.id}
        assert (
            next(row.note for row in refs if row.target_id == target_a.id)
            == "A later note"
        )
