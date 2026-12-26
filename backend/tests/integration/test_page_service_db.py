import json
from datetime import timedelta

import pytest
from sqlalchemy import create_engine, delete, event, select
from sqlalchemy.orm import Session, sessionmaker

from backend.models.audit import AuditEvent
from backend.models.base import Base
from backend.models.change import ChangeOperation, ChangeSet
from backend.models.context import (
    ContextCitation,
    ContextPage,
    ContextPageVersion,
    EdgeProjection,
    PageLink,
    PageNameIndex,
)
from backend.models.document_reference import ContextCitationPublication
from backend.models.job import Job
from backend.models.review import ReviewItem
from backend.models.tree import WorkspaceTreeNode
from backend.models.workspace import Workspace
from backend.policy.auth import ActorContext
from backend.repositories import context_page_repo
from backend.schemas.context_write import ReviewDecisionRequest
from backend.schemas.tree import TreeNodeUpdate
from backend.scripts.seed_dev import seed_default_workspace
from backend.services.domain_read import DomainReadService
from backend.services.page_service import (
    PageConflictError,
    PageNotFoundError,
    PageService,
)
from backend.services.review.service import ReviewService
from backend.services.search_service import SearchService
from backend.services.tree_service import TreeService
from backend.tests.utils.context_git import (
    configure_test_context_storage,
    save_then_publish,
)
from backend.utils.page_frontmatter import parse_page_frontmatter


def make_service(change_audit_recorder=None) -> PageService:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    Base.metadata.create_all(engine)
    session_factory = configure_test_context_storage(
        sessionmaker(bind=engine, expire_on_commit=False)
    )
    with session_factory.begin() as session:
        seed_default_workspace(session)
    return PageService(
        session_factory,
        change_audit_recorder=change_audit_recorder,
    )


def _page_service_audit_rows(session: Session) -> list[AuditEvent]:
    """Exclude only the audit created before PageService exercises begin."""

    return session.scalars(
        select(AuditEvent)
        .where(AuditEvent.action != "context_media.legacy_cutover.completed")
        .order_by(AuditEvent.created_at, AuditEvent.id)
    ).all()


def test_page_service_creates_reads_lists_and_audits_page():
    service = make_service()

    created = service.write_page(
        workspace_slug="default",
        slug="hello",
        title="Hello",
        body_md="# Hello",
        actor_kind="human",
        actor_id="dev-local-user",
        actor_provenance="browser_session",
    )
    read = service.read_page(page_id=created.id)
    listed = service.list_pages(workspace_slug="default")

    assert parse_page_frontmatter(read.body_md).body == "# Hello"
    assert read.version_id == created.version_id
    assert listed.pages[0].slug == "hello"

    with service.session_factory() as session:
        audit_rows = _page_service_audit_rows(session)

    assert sorted(row.action for row in audit_rows) == [
        "context_page.draft.publish",
        "page.create",
    ]
    assert all(row.actor_kind == "human" for row in audit_rows)
    assert all(
        row.payload["version_id"] == str(created.version_id) for row in audit_rows
    )


def test_page_service_first_touch_race_converges_on_existing_slug(monkeypatch):
    service = make_service()
    winner = service.write_page(
        workspace_slug="default",
        slug="raced-page",
        title="Raced Page",
        body_md="# Raced Page\n\nFirst writer.",
        actor_kind="human",
        actor_id="dev-local-user",
        actor_provenance="browser_session",
    )
    shared = service.write_page(
        workspace_slug="default",
        slug="raced-page",
        title="Raced Page",
        body_md="# Raced Page\n\nFirst writer.\n\nShared draft.",
        actor_kind="human",
        actor_id="dev-local-user",
        actor_provenance="browser_session",
    )
    original_lookup = context_page_repo.get_page_by_slug_for_update
    original_insert = context_page_repo.insert_page_or_get_locked
    lookups = 0
    inserts = []

    def stale_first_lookup(session, workspace_id, slug):
        nonlocal lookups
        lookups += 1
        return None if lookups == 1 else original_lookup(session, workspace_id, slug)

    def observe_insert(*args, **kwargs):
        page, created = original_insert(*args, **kwargs)
        inserts.append((page.id, created))
        return page, created

    monkeypatch.setattr(
        context_page_repo, "get_page_by_slug_for_update", stale_first_lookup
    )
    monkeypatch.setattr(context_page_repo, "insert_page_or_get_locked", observe_insert)
    updated = service.write_page(
        workspace_slug="default",
        slug="raced-page",
        title="Raced Page",
        body_md="# Second title\n\nFirst writer.",
        actor_kind="human",
        actor_id="dev-local-user",
        base_version_id=winner.version_id,
        base_content_hash=winner.content_hash,
        actor_provenance="browser_session",
    )

    assert inserts == [(winner.id, False)]
    assert updated.version_id == shared.version_id
    assert updated.current_published_version_id == winner.version_id
    assert "Second title" in updated.body_md
    assert "Shared draft." in updated.body_md


def test_legacy_page_publish_enqueues_embed_for_created_version():
    service = make_service()

    created = service.write_page(
        workspace_slug="default",
        slug="embed-me",
        title="Embed me",
        body_md="# Embed me",
        actor_kind="human",
        actor_id="dev-local-user",
        actor_provenance="browser_session",
    )
    with service.session_factory() as session:
        jobs = session.scalars(select(Job).order_by(Job.created_at)).all()

    assert len(jobs) == 1
    assert jobs[0].job_type == "embed"
    assert jobs[0].trigger_type == "context_published"
    assert jobs[0].target_ref == {"kind": "context_page", "id": str(created.id)}


def test_page_service_auto_fix_normalizes_save_path():
    # I7: the regular page editor save path (write_page/update_page) normalizes
    # the body when the workspace has Auto-fix on, and leaves it as authored off.
    service = make_service()

    # off (default): authored body is preserved.
    off = service.write_page(
        workspace_slug="default",
        slug="raw",
        title="Raw",
        body_md="# Raw\n\n* a\n\n\n\nend   \n",
        actor_kind="human",
        actor_id="dev-local-user",
        actor_provenance="browser_session",
    )
    assert "* a" in off.body_md
    assert "- a" not in off.body_md

    with service.session_factory.begin() as session:
        seed_default_workspace(session).auto_fix_enabled = True

    # on: write_page normalizes (markers, blank runs, trailing whitespace).
    created = service.write_page(
        workspace_slug="default",
        slug="fixed",
        title="Fixed",
        body_md="# Fixed\n\n* a\n\n\n\nend   \n",
        actor_kind="human",
        actor_id="dev-local-user",
        actor_provenance="browser_session",
    )
    assert "- a" in created.body_md
    assert "* a" not in created.body_md
    assert "end   " not in created.body_md

    # on: update_page normalizes too.
    updated = service.update_page(
        page_id=created.id,
        title="Fixed",
        body_md="# Fixed\n\n+ b\n\nmore   \n",
        actor_kind="human",
        actor_id="dev-local-user",
        base_version_id=created.version_id,
        base_content_hash=created.content_hash,
        actor_provenance="browser_session",
    )
    assert "- b" in updated.body_md
    assert "+ b" not in updated.body_md


def test_page_service_lists_pages_without_per_page_version_queries():
    service = make_service()
    for index in range(3):
        service.write_page(
            workspace_slug="default",
            slug=f"page-{index}",
            title=f"Page {index}",
            body_md=f"# Page {index}",
            actor_kind="human",
            actor_id="dev-local-user",
            actor_provenance="browser_session",
        )
    engine = service.session_factory.kw["bind"]
    version_statements: list[str] = []

    def count_version_selects(_conn, _cursor, statement, _params, _context, _many):
        if (
            statement.lstrip().lower().startswith("select")
            and "context_page_version" in statement.lower()
        ):
            version_statements.append(statement)

    event.listen(engine, "before_cursor_execute", count_version_selects)
    try:
        listed = service.list_pages(workspace_slug="default", limit=3)
    finally:
        event.remove(engine, "before_cursor_execute", count_version_selects)

    assert len(listed.pages) == 3
    assert len(version_statements) == 1


def test_page_service_updates_with_linear_parent_and_audit_row():
    service = make_service()
    created = service.write_page(
        workspace_slug="default",
        slug="hello",
        title="Hello",
        body_md="# Hello",
        actor_kind="mcp_client",
        actor_id="dev-local-mcp",
        actor_provenance="browser_session",
    )

    with service.session_factory() as session:
        created_audits = _page_service_audit_rows(session)
    assert sorted(audit.action for audit in created_audits) == [
        "context_page.draft.publish",
        "page.create",
    ]
    created_audit_ids = {audit.id for audit in created_audits}

    updated = save_then_publish(
        service.write_page,
        workspace_slug="default",
        slug="hello",
        title="Hello v2",
        body_md="# Hello v2",
        actor_kind="human",
        actor_id="dev-local-user",
        base_version_id=created.version_id,
        base_content_hash=created.content_hash,
        actor_provenance="browser_session",
    )

    assert updated.version_id != created.version_id
    assert updated.parent_version_id == created.version_id
    assert updated.content_hash != created.content_hash

    with service.session_factory() as session:
        audits = {audit.id: audit for audit in _page_service_audit_rows(session)}

    # The two service calls establish the order; wall-clock timestamps do not,
    # because the clock may step back between the writes.
    assert len(audits) == 4
    assert all(audits[audit.id].action == audit.action for audit in created_audits)
    update_audits = [
        audit for key, audit in audits.items() if key not in created_audit_ids
    ]
    assert {audit.action for audit in update_audits} == {
        "context_page.draft.save",
        "context_page.draft.publish",
    }
    saved = next(
        audit for audit in update_audits if audit.action == "context_page.draft.save"
    )
    assert saved.payload["base_version_id"] == str(created.version_id)


def test_page_service_emits_change_review_audit_bundle_for_writes():
    service = make_service()
    created = service.write_page(
        workspace_slug="default",
        slug="hello",
        title="Hello",
        body_md="# Hello",
        actor_kind="human",
        actor_id="dev-local-user",
        actor_provenance="browser_session",
    )
    with service.session_factory() as session:
        created_audits = _page_service_audit_rows(session)
    created_audit_ids = {audit.id for audit in created_audits}

    updated = save_then_publish(
        service.write_page,
        workspace_slug="default",
        slug="hello",
        title="Hello v2",
        body_md="# Hello v2",
        actor_kind="human",
        actor_id="dev-local-user",
        base_version_id=created.version_id,
        base_content_hash=created.content_hash,
        actor_provenance="browser_session",
    )

    with service.session_factory() as session:
        change_sets = session.scalars(select(ChangeSet)).all()
        operations = session.scalars(select(ChangeOperation)).all()
        reviews = session.scalars(select(ReviewItem)).all()
        audits = _page_service_audit_rows(session)

    # The draft save and explicit publication each record their own operation.
    assert len(change_sets) == 4
    assert all(change.status == "applied" for change in change_sets)
    assert {(operation.operation, operation.diff_ref) for operation in operations} == {
        ("create", f"context_page_version:{created.version_id}"),
        ("publish", f"context_page_version:{created.version_id}"),
        ("save_draft", f"context_page_version:{updated.version_id}"),
        ("publish", f"context_page_version:{updated.version_id}"),
    }
    assert [review.status for review in reviews] == ["approved"]
    audits_by_id = {audit.id: audit for audit in audits}
    assert len(audits) == 4
    assert all(
        audits_by_id[audit.id].action == audit.action for audit in created_audits
    )
    assert {audit.action for audit in audits if audit.id not in created_audit_ids} == {
        "context_page.draft.save",
        "context_page.draft.publish",
    }


class FailingRecorder:
    def record_context_page_write(self, session, workspace_id, actor_kind, **_):
        session.add(
            ChangeSet(
                workspace_id=workspace_id,
                trigger_type="manual_edit",
                actor_type=actor_kind,
                status="applied",
            )
        )
        session.flush()
        raise RuntimeError("forced recorder failure")


def test_page_service_rolls_back_write_when_change_audit_recorder_fails():
    service = make_service(change_audit_recorder=FailingRecorder())

    with pytest.raises(RuntimeError, match="forced recorder failure"):
        service.write_page(
            workspace_slug="default",
            slug="rollback",
            title="Rollback",
            body_md="# Rollback",
            actor_kind="human",
            actor_id="dev-local-user",
            actor_provenance="browser_session",
        )

    with service.session_factory() as session:
        assert (
            session.scalar(select(ContextPage).where(ContextPage.slug == "rollback"))
            is None
        )
        assert session.scalars(select(ContextPageVersion)).all() == []
        assert session.scalars(select(ChangeSet)).all() == []
        assert _page_service_audit_rows(session) == []


def test_page_service_rejects_stale_update_without_overwriting():
    service = make_service()
    created = service.write_page(
        workspace_slug="default",
        slug="hello",
        title="Hello",
        body_md="# Hello",
        actor_kind="human",
        actor_id="dev-local-user",
        actor_provenance="browser_session",
    )
    save_then_publish(
        service.write_page,
        workspace_slug="default",
        slug="hello",
        title="Hello v2",
        body_md="# Hello v2",
        actor_kind="human",
        actor_id="dev-local-user",
        base_version_id=created.version_id,
        base_content_hash=created.content_hash,
        actor_provenance="browser_session",
    )

    try:
        service.write_page(
            workspace_slug="default",
            slug="hello",
            title="Stale write",
            body_md="# Stale",
            actor_kind="human",
            actor_id="dev-local-user",
            base_version_id=created.version_id,
            base_content_hash=created.content_hash,
            actor_provenance="browser_session",
        )
    except PageConflictError as exc:
        conflict = exc
    else:
        raise AssertionError("Expected stale update to raise PageConflictError")

    assert conflict.error_code == "context_merge_conflict"
    assert (
        parse_page_frontmatter(service.read_page(page_id=created.id).body_md).body
        == "# Hello v2"
    )


def test_page_update_finishes_every_writer_and_preserves_stale_bytes():
    service = make_service()
    created = service.write_page(
        workspace_slug="default",
        slug="hello",
        title="Hello",
        body_md="# Hello",
        actor_kind="human",
        actor_id="dev-local-user",
        actor_provenance="browser_session",
    )
    with service.session_factory() as session:
        review_ids = set(session.scalars(select(ReviewItem.id)))
    staged = service.update_page(
        page_id=created.id,
        title="Hello",
        body_md="# Hello\n\nFrom a token.",
        actor_kind="human",
        actor_id="dev-local-user",
        base_version_id=created.version_id,
        base_content_hash=created.content_hash,
        actor_provenance="personal_access_token",
    )
    assert staged.review_item_id is None
    assert staged.draft_placement.outcome == "started"
    assert staged.current_published_version_id == created.version_id
    with pytest.raises(PageConflictError) as conflict:
        service.update_page(
            page_id=created.id,
            title="Hello",
            body_md="# Hello\n\nMy stale edit.",
            actor_kind="human",
            actor_id="dev-local-user",
            base_version_id=staged.version_id,
            base_content_hash=staged.content_hash,
            expected_editing_revision=staged.editing_revision - 1,
            actor_provenance="browser_session",
        )
    assert conflict.value.server_editing_revision == staged.editing_revision
    assert conflict.value.server_content_hash == staged.content_hash
    with service.session_factory() as session:
        assert set(session.scalars(select(ReviewItem.id))) == review_ids
        saved = session.get(ContextPageVersion, staged.version_id)
        assert saved.body_md == staged.body_md
    assert (
        parse_page_frontmatter(service.read_page(page_id=created.id).body_md).body
        == "# Hello"
    )

    preview = service.preview_context_merge(created.id, staged.version_id)
    published = service.publish_draft(
        page_id=created.id,
        version_id=staged.version_id,
        reason="Explicit publication after PATCH",
        publish_despite_findings=False,
        expected_editing_revision=preview["editing_revision"],
        expected_published_version_id=created.version_id,
        result_hash=preview["result"]["result_hash"],
        actor_kind="human",
        actor_id="dev-local-user",
        actor_provenance="browser_session",
    )
    assert published.page.current_published_version_id == staged.version_id


def test_page_service_rejects_version_id_belonging_to_another_page():
    service = make_service()
    page_a = service.write_page(
        workspace_slug="default",
        slug="page-a",
        title="Page A",
        body_md="# A",
        actor_kind="human",
        actor_id="dev-local-user",
        actor_provenance="browser_session",
    )
    page_b = service.write_page(
        workspace_slug="default",
        slug="page-b",
        title="Page B",
        body_md="# B",
        actor_kind="human",
        actor_id="dev-local-user",
        actor_provenance="browser_session",
    )

    with pytest.raises(PageNotFoundError):
        service.read_page(page_id=page_a.id, version_id=page_b.version_id)


def test_page_service_rejects_base_version_id_belonging_to_another_page():
    service = make_service()
    page_a = service.write_page(
        workspace_slug="default",
        slug="page-a",
        title="Page A",
        body_md="# A",
        actor_kind="human",
        actor_id="dev-local-user",
        actor_provenance="browser_session",
    )
    page_b = service.write_page(
        workspace_slug="default",
        slug="page-b",
        title="Page B",
        body_md="# B",
        actor_kind="human",
        actor_id="dev-local-user",
        actor_provenance="browser_session",
    )

    with pytest.raises(PageNotFoundError):
        service.update_page(
            page_id=page_a.id,
            title="Page A v2",
            body_md="# A v2",
            actor_kind="human",
            actor_id="dev-local-user",
            base_version_id=page_b.version_id,
            base_content_hash=page_b.content_hash,
            actor_provenance="browser_session",
        )

    assert (
        parse_page_frontmatter(service.read_page(page_id=page_a.id).body_md).body
        == "# A"
    )


def test_wikilink_pin_survives_rename_rescan_and_restore():
    from backend.app.container import assemble
    from backend.app.settings import Settings

    service = make_service()
    self_origin = "https://pin-origin-fixture.invalid:54443"
    configured = assemble(
        Settings(
            database_url="sqlite+pysqlite:///:memory:",
            session_secret="test-session-secret",
            public_base_url=self_origin,
        ),
        session_factory=service.session_factory,
    )
    service = configured.get_page_service()
    reader = configured.get_services().domain_read
    with service.session_factory.begin() as session:
        workspace = session.scalar(select(Workspace).where(Workspace.slug == "default"))
        # This fixture exercises stored legacy locators, not the save fixer.
        workspace.lint_policy = {"link_fix_mode": "suggest"}
    target = service.write_page(
        workspace_slug="default",
        slug="한글-문서",
        title="한글 문서",
        body_md="# 한글 문서",
        actor_kind="human",
        actor_id="dev-local-user",
        actor_provenance="browser_session",
    )
    # One persisted-link lifecycle: several authored locators must bind the
    # same page, coalesce UUID forms, and keep their pins after slug reuse.
    # A pure parser test cannot verify persisted uniqueness or restore/reindex.
    linked_body = (
        "# Link Source\n\nSee [[한글 문서]]. "
        "[Legacy](/context/한글-문서.md) "
        f"[Configured]({self_origin}/context/한글-문서.md) "
        f"[Short](/p/{target.id}) [Full](/p/{target.workspace_id}/{target.id}) "
        f"[Navigation](/context?target={target.id}) "
        "[Opaque](node:/leave/authored) [Custom](s://leave/authored)"
    )
    linked = service.write_page(
        workspace_slug="default",
        slug="link-source",
        title="Link Source",
        body_md=linked_body,
        actor_kind="human",
        actor_id="dev-local-user",
        actor_provenance="browser_session",
    )
    with service.session_factory.begin() as session:
        link = session.scalar(
            select(PageLink).where(
                PageLink.source_version_id == linked.version_id,
                PageLink.locator_key == "wikilink:한글-문서",
            )
        )
        assert link.target_slug == "한글-문서"
        assert link.target_page_id == target.id
        keyed = {
            row.locator_key: row
            for row in session.scalars(
                select(PageLink).where(PageLink.source_version_id == linked.version_id)
            )
        }
        assert set(keyed) == {
            "wikilink:한글-문서",
            f"page_id:{target.id}",
        }
        assert keyed[f"page_id:{target.id}"].target_slug is None
        assert keyed[f"page_id:{target.id}"].occurrence_count == 3
        session.get(ContextPage, target.id).slug = "renamed-korean-page"
    replacement = service.write_page(
        workspace_slug="default",
        slug="한글-문서",
        title="Replacement",
        body_md="# Replacement",
        actor_kind="human",
        actor_id="dev-local-user",
        actor_provenance="browser_session",
    )
    assert replacement.id != target.id

    # One additional DB regression traversal reuses these legacy destinations
    # and pages: reads must hide an old cached-only relation, then remove its
    # retired occurrences from a mixed cached relation before any rescan.
    # A parser/unit check cannot expose stale persisted PageLink/edge reads.
    from backend.services.graph.service import GraphService

    with service.session_factory.begin() as session:
        retired = PageLink(
            workspace_id=target.workspace_id,
            source_page_id=linked.id,
            source_version_id=linked.version_id,
            link_syntax="context_url",
            locator_key="concept_path:한글-문서",
            target_slug="한글-문서",
            target_page_id=replacement.id,
            occurrence_count=2,
        )
        cached = EdgeProjection(
            workspace_id=target.workspace_id,
            source_kind="context_page",
            source_id=linked.id,
            target_kind="context_page",
            target_id=replacement.id,
            edge_kind="wikilink",
            provenance="curated",
            weight=2.0,
            source_ref={"table": "page_links"},
        )
        session.add_all((retired, cached))
        session.flush()
        retired_id, cached_id = retired.id, cached.id
    assert service.list_backlinks(page_id=replacement.id) == []
    with service.session_factory.begin() as session:
        neighbors = GraphService().neighbors(
            session,
            target.workspace_id,
            kind="context_page",
            entity_id=linked.id,
            actor=None,
            edge_kinds=("wikilink",),
            direction="out",
        )
        assert [(entry.id, entry.weight) for entry in neighbors] == [(target.id, 4.0)]
        session.delete(session.get(EdgeProjection, cached_id))
        session.get(PageLink, retired_id).target_page_id = target.id
        active_cached = session.scalar(
            select(EdgeProjection).where(
                EdgeProjection.workspace_id == target.workspace_id,
                EdgeProjection.source_id == linked.id,
                EdgeProjection.target_id == target.id,
                EdgeProjection.edge_kind == "wikilink",
            )
        )
        active_cached.weight = 6.0
    assert service.list_backlinks(page_id=target.id)[0].occurrence_count == 4
    with service.session_factory() as session:
        neighbors = GraphService().neighbors(
            session,
            target.workspace_id,
            kind="context_page",
            entity_id=linked.id,
            actor=None,
            edge_kinds=("wikilink",),
            direction="out",
        )
        assert [(entry.id, entry.weight) for entry in neighbors] == [(target.id, 4.0)]

    duplicate = save_then_publish(
        service.write_page,
        workspace_slug="default",
        slug="link-source",
        title="Link Source",
        body_md=linked_body,
        actor_kind="human",
        actor_id="dev-local-user",
        base_version_id=linked.version_id,
        base_content_hash=linked.content_hash,
        actor_provenance="browser_session",
    )
    save_then_publish(
        service.write_page,
        workspace_slug="default",
        slug="link-source",
        title="Link Source",
        body_md=linked_body + "\n\nChanged.",
        actor_kind="human",
        actor_id="dev-local-user",
        base_version_id=duplicate.version_id,
        base_content_hash=duplicate.content_hash,
        actor_provenance="browser_session",
    )
    restored = service.restore_version(
        page_id=linked.id,
        version_id=linked.version_id,
        actor_kind="human",
        actor_id="dev-local-user",
        actor_provenance="browser_session",
    )
    with service.session_factory.begin() as session:
        pins = session.scalars(
            select(PageLink).where(PageLink.source_page_id == linked.id)
        ).all()
        source_page = session.get(ContextPage, linked.id)
        live_version_ids = {
            source_page.current_published_version_id,
            source_page.latest_draft_version_id,
            source_page.current_version_id,
        } - {None}
        assert {pin.source_version_id for pin in pins} <= live_version_ids
        assert restored.version_id in {pin.source_version_id for pin in pins}
        assert all(pin.target_page_id == target.id for pin in pins)
        workspace = session.scalar(select(Workspace).where(Workspace.slug == "default"))
        detail = reader.read_context_page(
            session=session,
            workspace_id=workspace.id,
            page_id=linked.id,
            version_id=restored.version_id,
            actor=ActorContext(
                actor_kind="human",
                actor_id="editor",
                workspace_role="editor",
                role="editor",
                workspace_id=workspace.id,
            ),
            include_warnings=False,
        )
    assert detail.wikilink_targets[0].target_slug == "한글-문서"
    assert detail.wikilink_targets[0].target_page_id == target.id
    assert detail.wikilink_targets[0].current_slug == "renamed-korean-page"

    assert len(detail.link_targets) == 5
    assert [entry.state for entry in detail.link_targets].count("unavailable") == 2
    supported_targets = [entry for entry in detail.link_targets if entry.state == "ok"]
    assert all(entry.target_page_id == target.id for entry in supported_targets)
    assert restored.body_md == linked.body_md
    backlinks = service.list_backlinks(page_id=target.id)
    assert [entry.id for entry in backlinks] == [linked.id]
    assert backlinks[0].occurrence_count == 4

    # Budget exception: one additional logical DB input covers source-bound
    # authored preparation. The earlier rename/restore checks have one pin per
    # locator; only a competing version's real pin exposes an ingress that
    # ignores its validated base and consults the newest pin across versions.
    with service.session_factory.begin() as session:
        base = session.get(ContextPageVersion, restored.version_id)
        competing = ContextPageVersion(
            workspace_id=target.workspace_id,
            page_id=linked.id,
            version_no=base.version_no + 1,
            body_md=base.body_md,
            content_hash=base.content_hash,
            actor_type="human",
            created_by_actor_kind="human",
            created_by_actor_id="dev-local-user",
            version_status="draft",
            parent_version_id=base.id,
        )
        session.add(competing)
        session.flush()
        session.add(
            PageLink(
                workspace_id=target.workspace_id,
                source_page_id=linked.id,
                source_version_id=competing.id,
                link_syntax="context_url",
                locator_key=f"page_id:{target.id}",
                target_slug="한글-문서",
                target_page_id=replacement.id,
            )
        )
        workspace = session.get(Workspace, target.workspace_id)
        workspace.lint_policy = {"link_fix_mode": "auto"}
    updated = service.update_page(
        page_id=linked.id,
        title="Link Source",
        body_md=linked_body,
        actor_kind="human",
        actor_id="dev-local-user",
        actor_provenance="browser_session",
        base_version_id=restored.version_id,
        base_content_hash=restored.content_hash,
    )
    assert "[Legacy](/context/한글-문서.md)" in updated.body_md
    assert f"[Full](/p/{target.workspace_id}/{target.id})" in updated.body_md
    assert f"/p/{target.workspace_id}/{replacement.id}" not in updated.body_md


def test_context_read_includes_unresolved_wikilink_target():
    service = make_service()
    linked = service.write_page(
        workspace_slug="default",
        slug="unresolved-source",
        title="Unresolved Source",
        body_md="# Unresolved Source\n\nSee [[link to nothing]].",
        actor_kind="human",
        actor_id="dev-local-user",
        actor_provenance="browser_session",
    )
    with service.session_factory.begin() as session:
        workspace = session.scalar(select(Workspace).where(Workspace.slug == "default"))
        detail = DomainReadService().read_context_page(
            session=session,
            workspace_id=workspace.id,
            page_id=linked.id,
            include_warnings=False,
        )
    assert detail.wikilink_targets[0].target_slug == "link-to-nothing"
    assert detail.wikilink_targets[0].target_page_id is None
    assert detail.wikilink_targets[0].current_slug is None


def test_context_read_resolves_wikilink_target_created_after_source():
    # H-1 (260908 UI audit): a link pinned at write time to a page that did
    # not exist yet left target_page_id NULL forever, so the link rendered
    # broken even after the target page was created -- the most common
    # authoring order in a wiki. Reads must fall back to a live slug lookup
    # for exactly the unresolved rows.
    service = make_service()
    linked = service.write_page(
        workspace_slug="default",
        slug="written-first",
        title="Written First",
        body_md="# Written First\n\nSee [[written-second]].",
        actor_kind="human",
        actor_id="dev-local-user",
        actor_provenance="browser_session",
    )
    with service.session_factory.begin() as session:
        workspace = session.scalar(select(Workspace).where(Workspace.slug == "default"))
        detail = DomainReadService().read_context_page(
            session=session,
            workspace_id=workspace.id,
            page_id=linked.id,
            include_warnings=False,
        )
    assert detail.wikilink_targets[0].target_page_id is None

    target = service.write_page(
        workspace_slug="default",
        slug="written-second",
        title="Written Second",
        body_md="# Written Second",
        actor_kind="human",
        actor_id="dev-local-user",
        actor_provenance="browser_session",
    )

    with service.session_factory.begin() as session:
        workspace = session.scalar(select(Workspace).where(Workspace.slug == "default"))
        detail = DomainReadService().read_context_page(
            session=session,
            workspace_id=workspace.id,
            page_id=linked.id,
            include_warnings=False,
        )
    assert detail.wikilink_targets[0].target_slug == "written-second"
    assert detail.wikilink_targets[0].target_page_id == target.id
    assert detail.wikilink_targets[0].current_slug == "written-second"


def test_page_service_noop_duplicate_content_returns_current_version():
    service = make_service()
    created = service.write_page(
        workspace_slug="default",
        slug="hello",
        title="Hello",
        body_md="# Hello",
        actor_kind="human",
        actor_id="dev-local-user",
        actor_provenance="browser_session",
    )

    duplicate = service.write_page(
        workspace_slug="default",
        slug="hello",
        title="Hello",
        body_md="# Hello",
        actor_kind="human",
        actor_id="dev-local-user",
        base_version_id=created.version_id,
        base_content_hash=created.content_hash,
        actor_provenance="browser_session",
    )

    assert duplicate.version_id == created.version_id

    # A pre-manifest page-owned citation is copied once into the first new
    # version. Subsequent ordinary writes must not import the original again.
    with service.session_factory.begin() as session:
        marker = session.get(ContextCitationPublication, created.version_id)
        session.delete(marker)
        session.add(
            ContextCitation(
                workspace_id=created.workspace_id,
                target_kind="context_page",
                target_id=created.id,
                citation_type="context_page",
                cited_context_page_version_id=created.version_id,
            )
        )

    def revise(previous, body):
        saved = save_then_publish(
            service.write_page,
            workspace_slug="default",
            slug="hello",
            title="Hello",
            body_md=body,
            actor_kind="human",
            actor_id="dev-local-user",
            base_version_id=previous.version_id,
            base_content_hash=previous.content_hash,
            actor_provenance="browser_session",
        )
        with service.session_factory() as session:
            citations = session.scalars(
                select(ContextCitation).where(
                    ContextCitation.target_id == saved.version_id,
                )
            ).all()
            assert len(citations) == 1
            # Keep the authored self-reference readable without a Graph loop.
            assert not session.scalar(
                select(EdgeProjection.id).where(
                    EdgeProjection.source_id == saved.id,
                    EdgeProjection.edge_kind == "citation_page",
                )
            )
        return saved

    revised = revise(created, "# Hello\n\nFirst revision.")
    revise(revised, "# Hello\n\nSecond revision.")


def _seed_restored_draft(service):
    created = service.write_page(
        workspace_slug="default",
        slug="restore-meta",
        title="Restore Meta",
        body_md="# Restore Meta\n\nv1",
        actor_kind="human",
        actor_id="dev-local-user",
        actor_provenance="browser_session",
    )
    updated = save_then_publish(
        service.write_page,
        workspace_slug="default",
        slug="restore-meta",
        title="Restore Meta",
        body_md="# Restore Meta\n\nv2",
        actor_kind="human",
        actor_id="dev-local-user",
        base_version_id=created.version_id,
        base_content_hash=created.content_hash,
        actor_provenance="browser_session",
    )
    restored = service.restore_version(
        page_id=created.id,
        version_id=created.version_id,
        actor_kind="human",
        actor_id="dev-local-user",
        actor_provenance="personal_access_token",
    )
    return created, updated, restored


def test_page_and_context_publish_surfaces_dedup_same_content_embed_job():
    service = make_service()
    created, _updated, restored = _seed_restored_draft(service)
    assert restored.content_hash == created.content_hash

    with service.session_factory.begin() as session:
        page = session.get(ContextPage, created.id)
        assert page is not None
        assert restored.review_item_id is not None
        ReviewService().apply_decision(
            session=session,
            workspace_id=page.workspace_id,
            review_item_id=restored.review_item_id,
            request=ReviewDecisionRequest(
                decision_type="approve",
                decision_reason="cross-surface embed dedup",
            ),
            actor_kind="human",
            actor_id="00000000-0000-0000-0000-000000000010",
            actor_role="owner",
            actor_provenance="browser_session",
        )

    expected_key = (
        f"context_page:{created.id}:published:"
        f"{created.version_id}:{created.content_hash}"
    )
    with service.session_factory() as session:
        jobs = session.scalars(
            select(Job).where(Job.idempotency_key == expected_key)
        ).all()

    assert len(jobs) == 1
    assert jobs[0].trigger_type == "context_published"


def test_autosave_updates_restored_shared_draft_and_enqueues_projection_job():
    service = make_service()
    created, _updated, restored = _seed_restored_draft(service)
    with service.session_factory.begin() as session:
        session.execute(delete(Job))

    autosaved = service.autosave_page(
        page_id=created.id,
        workspace_id=created.workspace_id,
        title="Restore Meta",
        body_md="# Restore Meta\n\nautosaved draft only",
        actor_kind="human",
        actor_id="dev-local-user",
        base_version_id=restored.version_id,
        base_content_hash=restored.content_hash,
        version_id=restored.version_id,
        expected_editing_revision=restored.editing_revision,
        actor_provenance="browser_session",
        idempotency_key="restore-meta-autosave",
    )

    with service.session_factory() as session:
        jobs = session.scalars(select(Job)).all()

    # The restore action already has an approved ReviewItem bound to its exact
    # bytes.  Starting a browser autosave session must therefore fork once;
    # subsequent keystrokes may mutate that unreviewed successor in place.
    assert autosaved.version_id == restored.version_id
    assert len(jobs) == 1 and jobs[0].trigger_type == "context_draft"


def test_metadata_only_update_keeps_restore_draft_unpublished(monkeypatch):
    # Draft metadata is version-scoped: the canonical page fields and published
    # name projection remain unchanged while the editor projection gains the
    # pending title.
    service = make_service()
    created, updated, restored = _seed_restored_draft(service)
    with service.session_factory() as session:
        saved_before = session.get(
            ContextPageVersion, restored.version_id
        ).last_saved_at
    saved_at = saved_before + timedelta(seconds=1)
    monkeypatch.setattr("backend.services.page_service.utc_now", lambda: saved_at)

    patched = service.write_page(
        workspace_slug="default",
        slug=created.slug,
        title="Restore Meta Renamed",
        body_md=restored.body_md,
        actor_kind="human",
        actor_id="dev-local-user",
        base_version_id=restored.version_id,
        base_content_hash=restored.content_hash,
        actor_provenance="personal_access_token",
    )

    with service.session_factory() as session:
        page = session.get(ContextPage, created.id)
        draft = session.get(ContextPageVersion, restored.version_id)
        assert draft.last_saved_at == saved_at
        current_version_id = page.current_version_id
        published_version_id = page.current_published_version_id
        draft_status = draft.version_status
        canonical_title = page.title
        index_rows = session.scalars(
            select(PageNameIndex)
            .where(PageNameIndex.page_id == page.id)
            .order_by(PageNameIndex.visibility_scope, PageNameIndex.name)
        ).all()
        metadata_operations = session.scalars(
            select(ChangeOperation)
            .where(ChangeOperation.target_id == page.id)
            .where(ChangeOperation.operation == "metadata_patch")
        ).all()

    assert patched.title == "Restore Meta Renamed"
    assert patched.version_id == restored.version_id
    assert current_version_id == updated.version_id
    assert published_version_id == updated.version_id
    assert draft_status == "draft"
    assert canonical_title == "Restore Meta"
    assert {
        (row.visibility_scope, row.name, row.source_version_id) for row in index_rows
    } == {
        ("published", "restore-meta", updated.version_id),
        ("published", "Restore Meta", updated.version_id),
        ("draft", "restore-meta", restored.version_id),
        ("draft", "Restore Meta Renamed", restored.version_id),
    }
    parsed_metadata_operations = [
        json.loads(operation.diff_summary) for operation in metadata_operations
    ]
    assert parsed_metadata_operations == []

    repeated = service.update_page(
        page_id=created.id,
        title="Restore Meta Renamed",
        body_md=restored.body_md,
        actor_kind="human",
        actor_id="dev-local-user",
        base_version_id=restored.version_id,
        base_content_hash=patched.content_hash,
        expected_editing_revision=patched.editing_revision,
        actor_provenance="browser_session",
    )
    with service.session_factory() as session:
        operation_count = len(
            session.scalars(
                select(ChangeOperation)
                .where(ChangeOperation.target_id == created.id)
                .where(ChangeOperation.operation == "metadata_patch")
            ).all()
        )

    assert repeated.version_id == restored.version_id
    assert operation_count == 0


def test_pending_title_is_editor_only_until_restore_draft_is_published():
    service = make_service()
    created, updated, restored = _seed_restored_draft(service)
    service.update_page(
        page_id=created.id,
        title="Pending Restore Name",
        body_md=restored.body_md,
        actor_kind="human",
        actor_id="dev-local-user",
        base_version_id=restored.version_id,
        base_content_hash=restored.content_hash,
        expected_editing_revision=restored.editing_revision,
        actor_provenance="personal_access_token",
    )

    with service.session_factory() as session:
        page = session.get(ContextPage, created.id)
        workspace_id = page.workspace_id
        viewer = ActorContext(
            actor_kind="human",
            actor_id="viewer",
            workspace_role="viewer",
            role="viewer",
            workspace_id=workspace_id,
        )
        editor = ActorContext(
            actor_kind="human",
            actor_id="editor",
            workspace_role="editor",
            role="editor",
            workspace_id=workspace_id,
        )
        viewer_results = SearchService().search(
            session=session,
            workspace_id=workspace_id,
            query="Pending Restore Name",
            scope="context_page",
            actor=viewer,
        )
        editor_results = SearchService().search(
            session=session,
            workspace_id=workspace_id,
            query="Pending Restore Name",
            scope="context_page",
            actor=editor,
        )

    assert viewer_results.ranked_results == []
    [editor_hit] = editor_results.ranked_results
    assert editor_hit.id == created.id
    assert editor_hit.version_id == restored.version_id
    assert editor_hit.matched_name == "Pending Restore Name"
    assert editor_hit.title == "Pending Restore Name"
    assert editor_hit.version_status == "draft"
    assert editor_hit.citation_available is False

    with service.session_factory.begin() as session:
        node_id = session.scalar(
            select(WorkspaceTreeNode.id).where(
                WorkspaceTreeNode.target_kind == "context_page",
                WorkspaceTreeNode.target_id == created.id,
            )
        )
        TreeService().update_node(
            session,
            workspace_id,
            node_id,
            TreeNodeUpdate(display_name="Immediate Published Rename"),
            actor_kind="human",
            actor_id="editor",
        )
    with service.session_factory() as session:
        page = session.get(ContextPage, created.id)
        renamed_rows = session.scalars(
            select(PageNameIndex).where(PageNameIndex.page_id == created.id)
        ).all()

    assert page.title == "Immediate Published Rename"
    assert {
        row.visibility_scope
        for row in renamed_rows
        if row.name == "Immediate Published Rename"
    } == {"published"}
    assert any(
        row.visibility_scope == "draft" and row.name == "Pending Restore Name"
        for row in renamed_rows
    )
    assert not any(
        row.visibility_scope == "published" and row.name == "Pending Restore Name"
        for row in renamed_rows
    )

    with service.session_factory.begin() as session:
        assert restored.review_item_id is not None
        ReviewService().apply_decision(
            session=session,
            workspace_id=workspace_id,
            review_item_id=restored.review_item_id,
            request=ReviewDecisionRequest(
                decision_type="approve",
                decision_reason="publish restored draft",
                on_conflict="latest",
                result_page_metadata={"title": "Pending Restore Name"},
            ),
            actor_kind="human",
            actor_id="00000000-0000-0000-0000-000000000010",
            actor_role="owner",
            actor_provenance="browser_session",
        )

    with service.session_factory() as session:
        page = session.get(ContextPage, created.id)
        published_rows = session.scalars(
            select(PageNameIndex).where(PageNameIndex.page_id == created.id)
        ).all()
        viewer_results = SearchService().search(
            session=session,
            workspace_id=workspace_id,
            query="Pending Restore Name",
            scope="context_page",
            actor=viewer,
        )

    assert page.title == "Pending Restore Name"
    assert page.current_published_version_id != restored.version_id
    assert {row.visibility_scope for row in published_rows} == {"published"}
    [viewer_hit] = viewer_results.ranked_results
    assert viewer_hit.title == "Pending Restore Name"
    assert viewer_hit.version_id == page.current_published_version_id


def test_autosave_from_reviewed_restore_keeps_one_named_draft_unpublished():
    # A browser autosave updates the restored draft row in place and never
    # advances the published head.
    service = make_service()
    created, updated, restored = _seed_restored_draft(service)

    saved = service.autosave_page(
        page_id=created.id,
        workspace_id=created.workspace_id,
        title=None,
        body_md="# Restore Meta\n\nv1 autosaved",
        actor_kind="human",
        actor_id="dev-local-user",
        base_version_id=restored.version_id,
        base_content_hash=restored.content_hash,
        version_id=restored.version_id,
        expected_editing_revision=restored.editing_revision,
        actor_provenance="browser_session",
        idempotency_key="restore-meta-v1-autosaved",
    )

    with service.session_factory() as session:
        page = session.get(ContextPage, created.id)
        restored_draft = session.get(ContextPageVersion, restored.version_id)
        published_version_id = page.current_published_version_id
        latest_draft_version_id = page.latest_draft_version_id

    assert saved.version_id == restored.version_id
    assert published_version_id == updated.version_id
    assert latest_draft_version_id is None
    assert restored_draft.version_status == "draft"
    assert restored_draft.body_md == saved.body_md
    assert "v1 autosaved" in restored_draft.body_md


def test_autosave_stages_frontmatter_alias_for_draft_scope_only():
    service = make_service()
    created, updated, restored = _seed_restored_draft(service)

    saved = service.autosave_page(
        page_id=created.id,
        workspace_id=created.workspace_id,
        title=None,
        body_md=restored.body_md,
        actor_kind="human",
        actor_id="dev-local-user",
        base_version_id=restored.version_id,
        base_content_hash=restored.content_hash,
        version_id=restored.version_id,
        expected_editing_revision=restored.editing_revision,
        aliases=["Pending Restore Alias"],
        actor_provenance="browser_session",
        idempotency_key="pending-restore-alias-autosave",
    )

    with service.session_factory() as session:
        page = session.get(ContextPage, created.id)
        rows = session.scalars(
            select(PageNameIndex).where(PageNameIndex.page_id == created.id)
        ).all()
        patch = session.scalar(
            select(ChangeOperation)
            .where(ChangeOperation.target_id == created.id)
            .where(ChangeOperation.operation == "metadata_patch")
            .order_by(ChangeOperation.created_at.desc(), ChangeOperation.id.desc())
        )

    assert saved.version_id == restored.version_id
    assert page.aliases == []
    assert patch is None
    assert saved.page_metadata["aliases"] == ["Pending Restore Alias"]
    assert any(
        row.visibility_scope == "draft" and row.name == "Pending Restore Alias"
        for row in rows
    )
    assert not any(
        row.visibility_scope == "published" and row.name == "Pending Restore Alias"
        for row in rows
    )
    assert any(
        row.visibility_scope == "published"
        and row.source_version_id == updated.version_id
        for row in rows
    )


def test_agent_authenticated_legacy_write_is_draft_pending_review():
    service = make_service()
    created = service.write_page(
        workspace_slug="default",
        slug="agent-draft",
        title="Agent draft",
        body_md="# Agent draft",
        actor_kind="human",
        actor_id="dev-local-user",
        actor_provenance="personal_access_token",
    )
    with service.session_factory() as session:
        page = session.get(ContextPage, created.id)
        version = session.get(ContextPageVersion, created.version_id)
        review = session.scalar(
            select(ReviewItem)
            .join(ChangeSet)
            .where(ChangeSet.id == version.change_set_id)
        )
        if review is None:
            review = session.scalar(select(ReviewItem))
        assert version.version_status == "draft"
        assert page.current_published_version_id is None
        assert page.latest_draft_version_id is None
        assert review.status == "pending"


def test_browser_legacy_write_still_publishes_directly():
    service = make_service()
    created = service.write_page(
        workspace_slug="default",
        slug="human-published",
        title="Human published",
        body_md="# Human published",
        actor_kind="human",
        actor_id="dev-local-user",
        actor_provenance="browser_session",
    )
    with service.session_factory() as session:
        page = session.get(ContextPage, created.id)
        version = session.get(ContextPageVersion, created.version_id)
        review = session.scalar(select(ReviewItem))
        assert version.version_status == "published_snapshot"
        assert page.current_published_version_id == version.id
        assert review.status == "approved"
