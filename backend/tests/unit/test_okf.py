from uuid import uuid4

import pytest
from sqlalchemy import select

from backend.models.context import ContextPage, ContextPageVersion
from backend.models.library import LibraryItem
from backend.models.workspace import Workspace
from backend.policy.auth import ActorContext
from backend.services.index_refs import format_index_ref
from backend.services.okf import (
    build_workspace_index,
    project_context_frontmatter,
    render_context_concept,
    render_frontmatter,
)
from backend.services.page_service import sync_page_projections
from backend.utils.frontmatter_header import edit_header
from backend.utils.page_frontmatter import (
    derive_nav_description,
)

pytestmark = pytest.mark.unit


def _actor(role="editor", scopes=()):
    return ActorContext(
        actor_kind="human",
        actor_id=str(uuid4()),
        token_kind="session",
        scopes=tuple(scopes),
        workspace_role=role,
    )


def _workspace_id(session):
    return session.scalar(select(Workspace).where(Workspace.slug == "default")).id


def _add_context_page(
    session, workspace_id, *, slug, title, body, page_type="concept", published=True
):
    page = ContextPage(
        workspace_id=workspace_id,
        slug=slug,
        title=title,
        page_type=page_type,
        tags=["alpha", "beta"],
    )
    session.add(page)
    session.flush()
    version = ContextPageVersion(
        workspace_id=workspace_id,
        page_id=page.id,
        body_md=body,
        content_hash=f"hash-{slug}",
        actor_type="human",
        created_by_actor_kind="human",
        created_by_actor_id="tester",
        version_status="published_snapshot" if published else "draft",
    )
    session.add(version)
    session.flush()
    if published:
        page.current_published_version_id = version.id
    else:
        page.latest_draft_version_id = version.id
    session.flush()
    # Every production write path syncs the name projection; concept
    # resolution reads page_name_index only (no slug fallback since T3).
    sync_page_projections(session, page=page, version=version)
    return page


def _add_library_item(session, workspace_id, *, uri, title, trust_level="unknown"):
    item = LibraryItem(
        workspace_id=workspace_id,
        connector_type="manual_upload",
        uri=uri,
        title=title,
        trust_level=trust_level,
        lifecycle_status="ready",
    )
    session.add(item)
    session.flush()
    return item


# --- pure functions ---------------------------------------------------------


def test_derive_nav_description_skips_headings_and_truncates():
    assert (
        derive_nav_description(
            "# Title\n\n![구조도](/api/media/1)\n\nFirst para.\n\nSecond."
        )
        == "First para."
    )
    assert derive_nav_description("") == ""
    assert derive_nav_description("# only heading") == ""
    long = "word " * 100
    out = derive_nav_description(long, max_length=20)
    assert out is not None and len(out) <= 20 and out.endswith("…")
    assert (
        derive_nav_description(
            "# Title\n\n- 상태: draft\n  wrapped metadata\n- 담당자: owner\n\n"
            "1. checklist\n2) another item\n\n"
            "**Status**: approved\nUpdated: today\n\n"
            "Actual subject paragraph.\n\nLater prose."
        )
        == "Actual subject paragraph."
    )
    assert derive_nav_description("# Title\n\n- list only\n- no prose") == ""


def test_derive_nav_description_is_frontmatter_aware():
    """A-1: an editor-saved body (upserted frontmatter, no blank line after
    the closing ``---``) must yield the FIRST paragraph, and a
    single-paragraph page must not come back empty."""

    body = edit_header("First para.\n\nSecond para.", {"title": "T", "type": "concept"})
    assert derive_nav_description(body) == "First para."
    single = edit_header("Only one paragraph.", {"title": "T", "type": "concept"})
    assert derive_nav_description(single) == "Only one paragraph."


def test_render_frontmatter_skips_empty_and_renders_lists():
    block = render_frontmatter(
        {"type": "concept", "title": "T", "description": "", "tags": ["a", "b"]}
    )
    assert block.startswith("---") and block.endswith("---")
    assert "type: concept" in block
    assert "description:" not in block  # empty skipped
    assert "tags: [a, b]" in block


def test_render_frontmatter_quotes_yaml_special_values():
    """I9 (Codex F6): values with colons/commas/brackets/hashes must produce
    valid YAML, not a scanner error in downstream consumers."""
    import yaml

    block = render_frontmatter(
        {
            "title": "Incident: Alpha",
            "description": "see #ref, and [bracket]",
            "tags": ["one,two", "[bracket]", "key: value"],
            "resource": "/w/x/context/y",
        }
    )
    # The whole frontmatter (minus the --- fences) must parse as valid YAML.
    inner = block.split("---\n", 1)[1].rsplit("\n---", 1)[0]
    parsed = yaml.safe_load(inner)
    assert parsed["title"] == "Incident: Alpha"
    assert parsed["tags"] == ["one,two", "[bracket]", "key: value"]
    assert parsed["resource"] == "/w/x/context/y"  # simple value stays unquoted


def test_render_context_concept_has_frontmatter_and_body(session_factory):
    with session_factory.begin() as session:
        workspace_id = _workspace_id(session)
        page = _add_context_page(
            session, workspace_id, slug="api", title="API", body="# API\n\nThe body."
        )
        version = session.get(ContextPageVersion, page.current_published_version_id)
        doc = render_context_concept(page, version, workspace_slug="default")
    assert doc.startswith("---\n")
    assert "type: concept" in doc
    assert "title: API" in doc
    assert "The body." in doc
    fm = project_context_frontmatter(page, version, workspace_slug="default")
    assert fm["type"] == "concept"
    assert fm["resource"] == f"/p/{workspace_id}/{page.id}"


# --- index per-actor visibility ---------------------------------------------


def test_index_published_visible_to_all_drafts_only_to_editors(session_factory):
    with session_factory.begin() as session:
        workspace_id = _workspace_id(session)
        pub = _add_context_page(
            session, workspace_id, slug="pub", title="Published", body="Pub body."
        )
        draft = _add_context_page(
            session,
            workspace_id,
            slug="draft",
            title="Draftive",
            body="Draft body.",
            published=False,
        )

    with session_factory() as session:
        editor_index = build_workspace_index(
            session,
            workspace_id,
            actor=_actor("editor"),
            workspace_slug="default",
        )
        viewer_index = build_workspace_index(
            session,
            workspace_id,
            actor=_actor("viewer"),
            workspace_slug="default",
        )

    pub_line = f"- [Published]({format_index_ref('context', pub.id)})"
    assert pub_line in editor_index
    assert (
        f"- [Draftive]({format_index_ref('context', draft.id)}) (draft)" in editor_index
    )
    # Viewer sees the published concept but not the draft-only one.
    assert pub_line in viewer_index
    assert str(draft.id) not in viewer_index


def test_index_restricted_library_filtered_by_actor(session_factory):
    with session_factory.begin() as session:
        workspace_id = _workspace_id(session)
        _add_library_item(session, workspace_id, uri="https://x/open", title="Open Doc")
        _add_library_item(
            session,
            workspace_id,
            uri="https://x/secret",
            title="Secret Doc",
            trust_level="restricted",
        )

    with session_factory() as session:
        editor_index = build_workspace_index(
            session, workspace_id, actor=_actor("editor"), workspace_slug="default"
        )
        owner_index = build_workspace_index(
            session, workspace_id, actor=_actor("owner"), workspace_slug="default"
        )

    assert "Open Doc" in editor_index
    assert "Secret Doc" not in editor_index  # editor cannot read restricted
    assert "Secret Doc" in owner_index  # owner can


def test_draft_capable_actor_index_lists_drafted_page(session_factory):
    with session_factory.begin() as session:
        workspace_id = _workspace_id(session)
        page = _add_context_page(
            session,
            workspace_id,
            slug="dual-head",
            title="Dual Head",
            body="Published body.",
        )
        draft = ContextPageVersion(
            workspace_id=workspace_id,
            page_id=page.id,
            version_no=2,
            body_md="Draft body.",
            content_hash="hash-dual-head-draft",
            actor_type="human",
            created_by_actor_kind="human",
            created_by_actor_id="tester",
            version_status="draft",
        )
        session.add(draft)
        session.flush()
        page.latest_draft_version_id = draft.id
        sync_page_projections(session, page=page, version=draft)

    with session_factory() as session:
        editor_index = build_workspace_index(
            session, workspace_id, actor=_actor("editor"), workspace_slug="default"
        )

    assert f"- [Dual Head]({format_index_ref('context', page.id)})" in editor_index
