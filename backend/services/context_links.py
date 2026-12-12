"""Workspace-scoped authored link identity, resolution, extraction and fixes.

Foreign locators never cause a target database read, and an existing pin
always precedes a name lookup. Lint findings and save-time fixes share one
decision per link.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from types import SimpleNamespace
from urllib.parse import urlsplit
from uuid import UUID

from markdown_it.token import Token
from sqlalchemy.orm import Session

from backend.domain.context_locators import (
    MCP_PAGE_INPUT_PATTERN as MCP_PAGE_INPUT_PATTERN,
)
from backend.domain.context_locators import (
    WIKILINK_PATTERN,
    parse_workspace_navigation_reference,
)
from backend.domain.context_locators import (
    Locator as Locator,
)
from backend.domain.context_locators import (
    classify as classify,
)
from backend.domain.context_locators import (
    format_stable_url as format_stable_url,
)
from backend.domain.context_locators import (
    is_app_link as is_app_link,
)
from backend.domain.context_locators import (
    normalize_wikilink_target as normalize_wikilink_target,
)
from backend.domain.context_locators import (
    parse_page_input as parse_page_input,
)
from backend.domain.index_refs import parse_index_ref
from backend.domain.rendered_markdown import SourceSpan
from backend.models.context import (
    ContextPage,
    ContextPageVersion,
    PageLink,
    PageNameIndex,
)
from backend.repositories.page_links import (
    active_page_link_condition as active_page_link_condition,
)
from backend.repositories.workspace_scoped import join_in_workspace, select_in_workspace
from backend.services.context_visibility import visible_context_version_id
from backend.utils.markdown_link_rewrite import (
    LinkRewrite,
    LinkSource,
    apply_link_rewrites,
    decode_destination,
)
from backend.utils.markdown_link_rewrite import (
    escape_link_label as escape_link_label,
)
from backend.utils.request_markdown_memo import memoize_markdown_analysis


def link_markdown(
    workspace_id: UUID | str,
    page_id: UUID | str,
    title: str,
    fragment: str | None = None,
) -> str:
    href = format_stable_url(workspace_id, page_id, fragment)
    return f"[{escape_link_label(title)}]({href})"


def configured_self_origins(settings=None) -> frozenset[str]:
    if settings is None:
        from backend.app.settings import get_settings

        settings = get_settings()
    values = set()
    public_base_url = getattr(settings, "public_base_url", None)
    allowed_hosts = getattr(settings, "allowed_hosts", None)
    if public_base_url:
        values.add(public_base_url)
    for host in (allowed_hosts or "").split(","):
        host = host.strip()
        if host and host != "*":
            values.add(host)
    return frozenset(values)


class PageLocatorNotFound(ValueError):
    pass


@dataclass(frozen=True)
class LinkContext:
    session: Session
    workspace_id: UUID
    actor: object | None = None
    source_page_id: UUID | None = None
    source_version_id: UUID | None = None
    source_is_published: bool = False
    self_origins: frozenset[str] = frozenset()
    # Authored copies can inherit older pins before their own projection is
    # built. Arbitrary reader buffers must stay within the authorized version.
    allow_pin_fallback: bool = True


@dataclass(frozen=True)
class Resolution:
    state: str
    page_id: UUID | None = None
    href: str | None = None
    target_slug: str | None = None
    published: bool = False


_LINK_LOOKUP_CHUNK_SIZE = 400


def _chunks(values: list, size: int = _LINK_LOOKUP_CHUNK_SIZE):
    for start in range(0, len(values), size):
        yield values[start : start + size]


class LinkResolutionBatch:
    """Request-local, workspace-scoped reads shared by authored-link resolvers.

    The snapshot lasts for one read or preparation pass inside the caller's
    transaction; it is never reused across writes.
    """

    def __init__(
        self,
        locators: list[Locator],
        ctx: LinkContext,
        *,
        include_navigation: bool = False,
    ) -> None:
        self.workspace_id = ctx.workspace_id
        self.source_version_id = ctx.source_version_id
        self.navigation_targets: dict[tuple[str, UUID], object] = {}
        self.visible_index_folders: set[UUID] = set()
        if include_navigation:
            self._prefetch_navigation(locators, ctx)
        self.pins: dict[str, UUID] = {}
        self.latest_pins: dict[str, tuple[datetime, UUID]] = {}
        self.node_page_ids: dict[UUID, UUID] = {}
        self.pages_by_id: dict[UUID, ContextPage] = {}
        self.pages_by_slug: dict[str, list[ContextPage]] = {}
        self.alias_pages: dict[str, list[ContextPage]] = {}
        self.visible_version_ids: dict[UUID, UUID | None] = {}
        self.versions: dict[UUID, ContextPageVersion] = {}

        eligible = [
            locator
            for locator in locators
            if locator.kind
            not in {"external", "public_reader", "local", "media", "unknown"}
            and locator.workspace_id in {None, ctx.workspace_id}
            and (locator.kind != "index_ref" or locator.page_id is not None)
        ]
        if not eligible:
            return

        keys = {locator.key for locator in eligible}
        node_ids = {locator.node_id for locator in eligible if locator.node_id}
        if node_ids:
            keys.update(f"page_id:{node_id}" for node_id in node_ids)
        if ctx.source_page_id is not None:
            key_list = list(keys)
            for key_chunk in _chunks(key_list):
                conditions = [
                    PageLink.source_page_id == ctx.source_page_id,
                    PageLink.target_page_id.is_not(None),
                    PageLink.locator_key.in_(key_chunk),
                ]
                if ctx.source_version_id is not None:
                    conditions.append(
                        PageLink.source_version_id == ctx.source_version_id
                    )
                rows = ctx.session.execute(
                    select_in_workspace(
                        PageLink, workspace_id=ctx.workspace_id, conditions=conditions
                    )
                    .with_only_columns(
                        PageLink.locator_key,
                        PageLink.target_page_id,
                        PageLink.created_at,
                    )
                    .order_by(PageLink.created_at.desc())
                )
                for key, target_id, _created_at in rows:
                    self.pins.setdefault(key, target_id)
            if ctx.source_version_id is not None and ctx.allow_pin_fallback:
                # The scalar fallback chooses the newest pin across the
                # locator's legacy aliases, not a fixed key priority. Keep
                # that ordering for nav_target/page_id dual-key migrations.
                fallback_keys: set[str] = set()
                for locator in eligible:
                    if locator.key in self.pins:
                        continue
                    if (
                        locator.node_id is not None
                        and f"page_id:{locator.node_id}" in self.pins
                    ):
                        continue
                    fallback_keys.add(locator.key)
                    if locator.node_id is not None:
                        fallback_keys.add(f"page_id:{locator.node_id}")
                for key_chunk in _chunks(list(fallback_keys)):
                    rows = ctx.session.execute(
                        select_in_workspace(
                            PageLink,
                            workspace_id=ctx.workspace_id,
                            conditions=(
                                PageLink.source_page_id == ctx.source_page_id,
                                PageLink.locator_key.in_(key_chunk),
                                PageLink.target_page_id.is_not(None),
                            ),
                        )
                        .with_only_columns(
                            PageLink.locator_key,
                            PageLink.target_page_id,
                            PageLink.created_at,
                        )
                        .order_by(PageLink.created_at.desc())
                    )
                    for key, target_id, created_at in rows:
                        self.latest_pins.setdefault(key, (created_at, target_id))

        if node_ids:
            from backend.models.tree import WorkspaceTreeNode

            for node_chunk in _chunks(list(node_ids)):
                nodes = ctx.session.scalars(
                    select_in_workspace(
                        WorkspaceTreeNode,
                        workspace_id=ctx.workspace_id,
                        conditions=(
                            WorkspaceTreeNode.id.in_(node_chunk),
                            WorkspaceTreeNode.target_kind == "context_page",
                            WorkspaceTreeNode.target_id.is_not(None),
                        ),
                    )
                )
                self.node_page_ids.update((node.id, node.target_id) for node in nodes)

        page_ids = {
            locator.page_id for locator in eligible if locator.page_id is not None
        }
        page_ids.update(node_ids)
        page_ids.update(self.pins.values())
        page_ids.update(
            target_id for _created_at, target_id in self.latest_pins.values()
        )
        page_ids.update(self.node_page_ids.values())
        direct_slugs = {
            locator.slug for locator in eligible if locator.slug is not None
        }
        from backend.services.entity_ref import normalize_entity_name

        for page_id_chunk in _chunks(list(page_ids)):
            pages = ctx.session.scalars(
                select_in_workspace(
                    ContextPage,
                    workspace_id=ctx.workspace_id,
                    conditions=(ContextPage.id.in_(page_id_chunk),),
                )
            )
            for page in pages:
                self._add_page(page)
        for slug_chunk in _chunks(list(direct_slugs)):
            pages = ctx.session.scalars(
                select_in_workspace(
                    ContextPage,
                    workspace_id=ctx.workspace_id,
                    conditions=(ContextPage.slug.in_(slug_chunk),),
                )
            )
            for page in pages:
                self._add_page(page)

        missing_aliases = {
            slug for slug in direct_slugs if not self.pages_by_slug.get(slug)
        }
        alias_names: dict[str, set[str]] = {}
        for slug in missing_aliases:
            alias_names.setdefault(normalize_entity_name(slug), set()).add(slug)
        alias_name_list = list(alias_names)
        if alias_name_list:
            for name_chunk in _chunks(alias_name_list):
                rows = ctx.session.execute(
                    join_in_workspace(
                        select_in_workspace(ContextPage, workspace_id=ctx.workspace_id),
                        ContextPage,
                        PageNameIndex,
                        workspace_id=ctx.workspace_id,
                        on=(PageNameIndex.page_id == ContextPage.id)
                        & (PageNameIndex.name_norm.in_(name_chunk)),
                    ).add_columns(PageNameIndex.name_norm)
                ).unique()
                for page, name in rows:
                    self._add_page(page)
                    for original_slug in alias_names.get(name, ()):
                        values = self.alias_pages.setdefault(original_slug, [])
                        if all(existing.id != page.id for existing in values):
                            values.append(page)

        all_page_ids = list(self.pages_by_id)
        if not all_page_ids:
            return
        from backend.repositories.context_visibility import (
            visible_context_version_expression,
        )

        for id_chunk in _chunks(all_page_ids):
            rows = ctx.session.execute(
                select_in_workspace(
                    ContextPage,
                    workspace_id=ctx.workspace_id,
                    conditions=(ContextPage.id.in_(id_chunk),),
                ).with_only_columns(
                    ContextPage.id,
                    visible_context_version_expression(ctx.actor),
                )
            )
            for page_id, version_id in rows:
                self.visible_version_ids[page_id] = version_id
        version_ids = {
            version_id
            for version_id in self.visible_version_ids.values()
            if version_id is not None
        }
        version_ids.update(
            page.current_published_version_id
            for page in self.pages_by_id.values()
            if page.current_published_version_id is not None
        )
        for id_chunk in _chunks(list(version_ids)):
            versions = ctx.session.scalars(
                select_in_workspace(
                    ContextPageVersion,
                    workspace_id=ctx.workspace_id,
                    conditions=(ContextPageVersion.id.in_(id_chunk),),
                )
            )
            self.versions.update((version.id, version) for version in versions)

    def _prefetch_navigation(self, locators: list[Locator], ctx: LinkContext) -> None:
        ids: dict[str, set[UUID]] = {}
        index_folder_ids: set[UUID] = set()
        for locator in locators:
            ref = parse_index_ref(locator.href)
            if ref is not None and ref.kind != "context":
                ids.setdefault(ref.kind, set()).add(ref.target_id)
                if ref.kind == "folder":
                    index_folder_ids.add(ref.target_id)
                continue
            if locator.kind != "unknown":
                continue
            reference = parse_workspace_navigation_reference(
                locator.href, self_origins=ctx.self_origins
            )
            if reference is None:
                continue
            section, kind, target_id, workspace_id = reference
            route_kind = _WORKSPACE_ROUTE_KINDS.get((section, kind))
            if (
                route_kind is not None
                and target_id is not None
                and workspace_id == ctx.workspace_id
            ):
                ids.setdefault(route_kind, set()).add(target_id)
        if not ids:
            return
        from backend.models.agent import AgentPage
        from backend.models.library import LibraryItem
        from backend.models.tree import WorkspaceTreeNode

        models = {
            "library": LibraryItem,
            "agent": AgentPage,
            "folder": WorkspaceTreeNode,
        }
        for kind, target_ids in ids.items():
            model = models[kind]
            for id_chunk in _chunks(list(target_ids)):
                targets = ctx.session.scalars(
                    select_in_workspace(
                        model,
                        workspace_id=ctx.workspace_id,
                        conditions=(model.id.in_(id_chunk),),
                    )
                )
                self.navigation_targets.update(
                    ((kind, target.id), target) for target in targets
                )
        if index_folder_ids and ctx.actor is not None:
            from backend.services.tree_read import TreeReadService

            # One actor-filtered projection covers all folder refs and their
            # ancestor chains. Authored SPA routes retain their old policy.
            folders = [
                target
                for (kind, target_id), target in self.navigation_targets.items()
                if kind == "folder" and target_id in index_folder_ids
            ]
            self.visible_index_folders = TreeReadService.visible_node_ids(
                ctx.session, folders, ctx.actor
            )

    def _add_page(self, page: ContextPage) -> None:
        self.pages_by_id[page.id] = page
        values = self.pages_by_slug.setdefault(page.slug, [])
        if all(existing.id != page.id for existing in values):
            values.append(page)

    def page(self, page_id: UUID) -> ContextPage | None:
        return self.pages_by_id.get(page_id)

    def pin_for(self, locator: Locator) -> tuple[bool, UUID | None]:
        if locator.key in self.pins:
            return True, self.pins[locator.key]
        if self.source_version_id is not None and locator.node_id is not None:
            # A legacy navigation locator can share this version's UUID pin.
            # An unrelated draft's newer pin may only fill a missing one.
            key = f"page_id:{locator.node_id}"
            if key in self.pins:
                return True, self.pins[key]
        if self.source_version_id is None:
            return False, None
        candidate_keys = [locator.key]
        if locator.node_id is not None:
            candidate_keys.append(f"page_id:{locator.node_id}")
        candidates = [
            self.latest_pins[candidate]
            for candidate in candidate_keys
            if candidate in self.latest_pins
        ]
        if candidates:
            return True, max(candidates, key=lambda pin: pin[0])[1]
        return False, None

    def visible(self, page: ContextPage, actor: object | None) -> bool:
        if page.lifecycle_status == "archived":
            return False
        version_id = self.visible_version_ids.get(page.id)
        if version_id is None:
            return False
        from backend.services.actor_visible_read import context_version_is_visible

        version = self.versions.get(version_id)
        return (
            version is not None
            and version.workspace_id == self.workspace_id
            and version.page_id == page.id
            and context_version_is_visible(version, actor)
        )

    def published(self, page: ContextPage) -> bool:
        if page.current_published_version_id is None:
            return False
        version = self.versions.get(page.current_published_version_id)
        return (
            version is not None
            and version.workspace_id == self.workspace_id
            and version.page_id == page.id
            and version.version_status in {"published_snapshot", "superseded_snapshot"}
        )


def resolve(
    locator: Locator,
    ctx: LinkContext,
    *,
    preserved_pins: Mapping[str, UUID] | None = None,
    batch: LinkResolutionBatch | None = None,
) -> Resolution:
    if locator.kind in {"unknown", "concept_path", "slug"}:
        return Resolution("unavailable")
    if locator.workspace_id is not None and locator.workspace_id != ctx.workspace_id:
        return Resolution("foreign")
    if locator.kind in {"external", "public_reader", "local", "media"}:
        return Resolution("ignored")
    session = ctx.session
    pinned = (preserved_pins or {}).get(locator.key)
    if pinned is None and locator.node_id is not None:
        pinned = (preserved_pins or {}).get(f"page_id:{locator.node_id}")
    batch_pin_known = False
    if pinned is None and batch is not None:
        batch_pin_known, pinned = batch.pin_for(locator)
    if (
        pinned is None
        and not batch_pin_known
        and batch is None
        and ctx.source_page_id is not None
    ):
        keys = [locator.key]
        if ctx.source_version_id is not None and locator.node_id is not None:
            keys.append(f"page_id:{locator.node_id}")
        conditions = [
            PageLink.source_page_id == ctx.source_page_id,
            PageLink.target_page_id.is_not(None),
            PageLink.locator_key.in_(keys),
        ]
        # During a rolling upgrade the legacy model has no locator_key yet.
        if ctx.source_version_id is not None:
            conditions.append(PageLink.source_version_id == ctx.source_version_id)
        statement = select_in_workspace(
            PageLink, workspace_id=ctx.workspace_id, conditions=conditions
        ).with_only_columns(PageLink.target_page_id)
        pinned = session.scalar(
            statement.order_by(
                (PageLink.locator_key == locator.key).desc(), PageLink.created_at.desc()
            ).limit(1)
        )
        if (
            pinned is None
            and ctx.source_version_id is not None
            and ctx.allow_pin_fallback
        ):
            # A newly opened copy has no projection yet. Live source pins
            # still own its locators before the save-time fixer runs.
            pinned = session.scalar(
                select_in_workspace(
                    PageLink,
                    workspace_id=ctx.workspace_id,
                    conditions=(
                        PageLink.source_page_id == ctx.source_page_id,
                        PageLink.locator_key.in_(keys),
                        PageLink.target_page_id.is_not(None),
                    ),
                )
                .with_only_columns(PageLink.target_page_id)
                .order_by(PageLink.created_at.desc())
                .limit(1)
            )
    page_id = pinned or locator.page_id
    if page_id is None and locator.node_id is not None:
        page_id = (
            locator.node_id
            if batch is not None and batch.page(locator.node_id) is not None
            else (
                batch.node_page_ids.get(locator.node_id)
                if batch is not None
                else session.scalar(
                    select_in_workspace(
                        ContextPage,
                        workspace_id=ctx.workspace_id,
                        conditions=(ContextPage.id == locator.node_id,),
                    ).with_only_columns(ContextPage.id)
                )
            )
        )
        if page_id is None and batch is None:
            from backend.models.tree import WorkspaceTreeNode

            page_id = session.scalar(
                select_in_workspace(
                    WorkspaceTreeNode,
                    workspace_id=ctx.workspace_id,
                    conditions=(
                        WorkspaceTreeNode.id == locator.node_id,
                        WorkspaceTreeNode.target_kind == "context_page",
                    ),
                ).with_only_columns(WorkspaceTreeNode.target_id)
            )
    if page_id is not None:
        condition = ContextPage.id == page_id
    elif locator.slug is not None:
        condition = ContextPage.slug == locator.slug
    else:
        return Resolution("unavailable")
    if batch is not None:
        page = batch.page(page_id) if page_id is not None else None
        pages = [page] if page is not None else []
        if page_id is None and locator.slug is not None:
            pages = batch.pages_by_slug.get(locator.slug, [])
            if not pages:
                visible_aliases = [
                    candidate
                    for candidate in batch.alias_pages.get(locator.slug, [])
                    if batch.visible(candidate, ctx.actor)
                ]
                if len(visible_aliases) == 1:
                    return Resolution("needs_review", page_id=visible_aliases[0].id)
                if len(visible_aliases) > 1:
                    return Resolution("ambiguous")
    else:
        pages = list(
            session.scalars(
                select_in_workspace(
                    ContextPage, workspace_id=ctx.workspace_id, conditions=(condition,)
                )
            )
        )
    if len(pages) != 1:
        if len(pages) > 1:
            return Resolution("ambiguous")
        if locator.slug and batch is not None:
            visible = [
                candidate
                for candidate in batch.alias_pages.get(locator.slug, [])
                if batch.visible(candidate, ctx.actor)
            ]
            if len(visible) == 1:
                return Resolution("needs_review", page_id=visible[0].id)
            if len(visible) > 1:
                return Resolution("ambiguous")
        elif locator.slug:
            from backend.services.entity_ref import normalize_entity_name

            candidates = (
                session.scalars(
                    join_in_workspace(
                        select_in_workspace(ContextPage, workspace_id=ctx.workspace_id),
                        ContextPage,
                        PageNameIndex,
                        workspace_id=ctx.workspace_id,
                        on=(PageNameIndex.page_id == ContextPage.id)
                        & (
                            PageNameIndex.name_norm
                            == normalize_entity_name(locator.slug)
                        ),
                    )
                )
                .unique()
                .all()
            )
            visible = [page for page in candidates if _visible_page(page, ctx)]
            if len(visible) == 1:
                return Resolution("needs_review", page_id=visible[0].id)
            if len(visible) > 1:
                return Resolution("ambiguous")
        return Resolution("unavailable")
    page = pages[0]
    if not (
        batch.visible(page, ctx.actor)
        if batch is not None
        else _visible_page(page, ctx)
    ):
        return Resolution("unavailable")
    return Resolution(
        "ok",
        page.id,
        format_stable_url(ctx.workspace_id, page.id, locator.fragment),
        page.slug,
        batch.published(page) if batch is not None else _published_page(page, ctx),
    )


def _published_page(page, ctx) -> bool:
    if page.current_published_version_id is None:
        return False
    version = ctx.session.scalar(
        select_in_workspace(
            ContextPageVersion,
            workspace_id=ctx.workspace_id,
            conditions=(
                ContextPageVersion.page_id == page.id,
                ContextPageVersion.id == page.current_published_version_id,
            ),
        )
    )
    return version is not None and version.version_status in {
        "published_snapshot",
        "superseded_snapshot",
    }


def _visible_page(page, ctx) -> bool:
    if page.lifecycle_status == "archived":
        return False
    version_id, _ = visible_context_version_id(page, ctx.actor)
    if version_id is None:
        return False
    version = ctx.session.scalar(
        select_in_workspace(
            ContextPageVersion,
            workspace_id=ctx.workspace_id,
            conditions=(
                ContextPageVersion.page_id == page.id,
                ContextPageVersion.id == version_id,
            ),
        )
    )
    from backend.services.actor_visible_read import context_version_is_visible

    return version is not None and context_version_is_visible(version, ctx.actor)


def resolve_page_input(value: str | UUID, ctx: LinkContext) -> UUID:
    result = resolve(parse_page_input(value), ctx)
    if result.state not in {"ok", "needs_review"} or result.page_id is None:
        raise PageLocatorNotFound("Context page not found")
    return result.page_id


@dataclass(frozen=True)
class LinkOccurrence:
    href: str
    kind: str
    span: SourceSpan
    slug: str | None = None
    label: str | None = None
    snippet: str = ""
    source: LinkSource | None = None

    @property
    def destination_span(self) -> SourceSpan:
        return self.source.destination_span if self.source is not None else self.span

    @property
    def syntax_span(self) -> SourceSpan:
        return self.source.syntax_span if self.source is not None else self.span


def _span(body: str, start: int, end: int) -> SourceSpan:
    return SourceSpan(
        start, end, len(body[:start].encode("utf-8")), len(body[:end].encode("utf-8"))
    )


def _markdown_parser():
    from markdown_it import MarkdownIt

    return MarkdownIt("commonmark", {"html": True}).enable("table")


def _rendered_destinations(body: str) -> list[str]:
    return [
        child.attrGet("href")
        for token in _markdown_parser().parse(body)
        for child in token.children or ()
        if child.type == "link_open"
    ]


def _plain_text_nodes(body: str, *, tokens: Sequence[Token] | None = None) -> list[str]:
    if tokens is None:
        tokens = _markdown_parser().parse(body)
    result = []
    for token in tokens:
        link_depth = 0
        for child in token.children or ():
            if child.type == "link_open":
                link_depth += 1
            elif child.type == "link_close":
                link_depth -= 1
            elif child.type == "text" and not link_depth:
                result.append(child.content)
    return result


@memoize_markdown_analysis
def extract_links(body: str) -> tuple[LinkOccurrence, ...]:
    """Verified authored links, excluding shared reference definitions."""
    return _extract_links(body)


@memoize_markdown_analysis
def _normalizable_links(body: str) -> tuple[LinkOccurrence, ...]:
    return _extract_links(body, allow_shared_link_definitions=True)


def _extract_links(
    body: str, *, allow_shared_link_definitions: bool = False
) -> tuple[LinkOccurrence, ...]:
    """Verify exact source destinations against the original rendered structure.

    Shared definitions are excluded by default. The short-link normalizer may
    include one only when every rendered use is an ordinary link. The probe
    never creates eligibility; original text-node membership is checked before
    probing a wikilink.
    """
    from collections import Counter
    from hashlib import sha256

    from backend.context_media.domain.markdown_media import (
        _parse_bracket,
        _parse_definition_line,
        _parse_image_use,
        _parse_inline_image_destination,
        _parse_link_reference,
    )
    from backend.domain.rendered_markdown import (
        GFM_AUTOLINK_LITERAL,
        gfm_literal_source_spans_visible,
        gfm_literal_url_candidates,
        is_markdown_escaped,
        markdown_code_mask,
        markdown_line_offsets,
        markdown_math_mask,
        rendered_page_body,
    )

    rendered, offset = rendered_page_body(body)
    # These helpers share the CommonMark/HTML/table profile on the same source.
    # Marker and destination probes below still parse their own changed source.
    tokens = _markdown_parser().parse(rendered)
    code_mask = markdown_code_mask(rendered, tokens=tokens)
    math_mask = markdown_math_mask(rendered, tokens=tokens, code_mask=code_mask)
    masked = bytearray(math_mask)
    # Citation addresses are owned by the citation parser, including malformed
    # historical tokens. Rewriting an inner autolink would corrupt the marker.
    from backend.services.citation_parser import citation_token_spans

    citation_spans = citation_token_spans(rendered)
    line_offsets = markdown_line_offsets(rendered)
    for token in tokens:
        if token.type == "html_block" and token.map:
            start, end = line_offsets[token.map[0]], line_offsets[token.map[1]]
            masked[start:end] = b"\x01" * (end - start)
    # Raw HTML, including its contents, does not participate in authored links.
    # Track paired tags so nesting and mixed-case closing tags cannot leave
    # part of an HTML region eligible. Quoted attribute values may contain >.
    html_stack: list[tuple[str, int]] = []
    void_tags = {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
    for match in re.finditer(
        r"<!--.*?(?:-->|$)|</?(?P<tag>[A-Za-z][\w:-]*)(?=\s|/?>)"
        r"(?:\"[^\"]*\"|'[^']*'|[^'\"<>])*?>",
        rendered,
        re.S,
    ):
        start, end = match.span()
        if masked[start]:
            continue
        masked[start:end] = b"\x01" * (end - start)
        if match["tag"] is None:
            continue
        tag = match["tag"].lower()
        if match[0].startswith("</"):
            for index in range(len(html_stack) - 1, -1, -1):
                if html_stack[index][0] == tag:
                    start = html_stack[index][1]
                    masked[start:end] = b"\x01" * (end - start)
                    del html_stack[index:]
                    break
        elif tag not in void_tags and not match[0].endswith("/>"):
            html_stack.append((tag, start))
    for _, start in html_stack:
        masked[start:] = b"\x01" * (len(rendered) - start)

    definitions = {}
    definition_counts = Counter()
    definition_ranges = []
    cursor = 0
    for line in rendered.splitlines(keepends=True):
        end = cursor + len(line.rstrip("\r\n"))
        definition = _parse_definition_line(rendered, cursor, end, masked)
        if definition is not None and not any(
            masked[definition.syntax_start : definition.syntax_end]
        ):
            definitions[definition.label] = definition
            definition_counts[definition.label] += 1
            definition_ranges.append((cursor, cursor + len(line)))
        cursor += len(line)

    candidates = []
    syntax_ranges = {}
    uses = Counter()
    reference_uses = []
    original_text = _plain_text_nodes(rendered, tokens=tokens)
    eligible_wikis = {
        match[0] for node in original_text for match in WIKILINK_PATTERN.finditer(node)
    }
    wiki_candidates = []
    salt = sha256(body.encode()).hexdigest()[:16]
    while f"dtxlinkprobe{salt}" in rendered:
        salt += "x"
    cursor = 0
    citation_index = 0
    while cursor < len(rendered):
        definition_end = next(
            (end for start, end in definition_ranges if start <= cursor < end), None
        )
        if definition_end is not None:
            cursor = definition_end
            continue
        if masked[cursor] or is_markdown_escaped(rendered, cursor):
            cursor += 1
            continue
        while (
            citation_index < len(citation_spans)
            and citation_spans[citation_index][1] <= cursor
        ):
            citation_index += 1
        if (
            citation_index < len(citation_spans)
            and citation_spans[citation_index][0] <= cursor
        ):
            cursor = citation_spans[citation_index][1]
            continue
        if rendered.startswith("![", cursor):
            image = _parse_image_use(rendered, cursor, masked)
            if image is not None:
                if image.reference_label:
                    uses[image.reference_label] += 1
                cursor = image.syntax_end
                continue
        wiki = WIKILINK_PATTERN.match(rendered, cursor)
        if wiki:
            raw = wiki[0]
            # Replacing [[tar*get*]] with a probe FIRST would incorrectly turn
            # emphasis/text into a valid wikilink. Keep the original parse.
            decoded = decode_destination(raw).text
            if decoded in eligible_wikis:
                wiki_candidates.append(
                    (cursor, wiki.end(), raw, decoded, wiki[1], wiki[2])
                )
            cursor = wiki.end()
            continue
        if rendered[cursor] == "[":
            bracket = _parse_bracket(rendered, cursor, masked)
            if bracket:
                bracket_end, label = bracket
                if bracket_end < len(rendered) and rendered[bracket_end] == "(":
                    parsed = _parse_inline_image_destination(rendered, bracket_end)
                    if parsed:
                        start, end, syntax_end = parsed
                        if not any(masked[start:end]):
                            syntax_ranges[(start, end)] = (cursor, syntax_end)
                            candidates.append(
                                (
                                    start,
                                    end,
                                    rendered[start:end],
                                    "markdown",
                                    None,
                                    label,
                                )
                            )
                        cursor = syntax_end
                        continue
                reference = _parse_link_reference(rendered, cursor, masked)
                if reference and reference[0] in definitions:
                    label_key, syntax_end = reference
                    uses[label_key] += 1
                    reference_uses.append((label_key, label))
                    cursor = syntax_end
                    continue
        if rendered[cursor] == "<":
            angle = re.match(
                r"<((?:https?://|dtxwiki://)[^<>\s]+)>", rendered[cursor:], re.I
            )
            if angle:
                candidates.append(
                    (
                        cursor,
                        cursor + len(angle[0]),
                        angle[1],
                        "autolink",
                        None,
                        angle[1],
                    )
                )
                cursor += len(angle[0])
                continue
        cursor += 1
    # Insert markers around, never instead of, original wiki syntax. A single
    # parse qualifies every occurrence without an O(links) document reparse.
    marked_parts = []
    cursor = 0
    marked_wikis = []
    for index, (start, end, raw, decoded, slug, label) in enumerate(wiki_candidates):
        before, after = f"dtxlinkprobe{salt}a{index}x", f"dtxlinkprobe{salt}b{index}x"
        marked_parts.extend((rendered[cursor:start], before, raw, after))
        cursor = end
        marked_wikis.append((before + decoded + after, start, end, raw, slug, label))
    marked_parts.append(rendered[cursor:])
    qualified_nodes = (
        _plain_text_nodes("".join(marked_parts)) if wiki_candidates else []
    )
    for marker, start, end, raw, slug, label in marked_wikis:
        if any(marker in node for node in qualified_nodes):
            candidates.append((start, end, raw, "wikilink", slug, label))

    reference_link_counts = Counter(key for key, _ in reference_uses)
    reference_multiplicity = {}
    for label_key, label in reference_uses:
        definition = definitions[label_key]
        span = (definition.destination_start, definition.destination_end)
        if (
            definition_counts[label_key] == 1
            and (
                uses[label_key] == 1
                or (
                    allow_shared_link_definitions
                    and uses[label_key] == reference_link_counts[label_key]
                )
            )
            and span not in reference_multiplicity
        ):
            reference_multiplicity[span] = reference_link_counts[label_key]
            syntax_ranges[span] = (definition.syntax_start, definition.syntax_end)
            candidates.append(
                (
                    definition.destination_start,
                    definition.destination_end,
                    definition.destination,
                    "markdown",
                    None,
                    label,
                )
            )

    literals = []
    citation_index = 0
    for match in GFM_AUTOLINK_LITERAL.finditer(rendered):
        while (
            citation_index < len(citation_spans)
            and citation_spans[citation_index][1] <= match.start()
        ):
            citation_index += 1
        if (
            citation_index < len(citation_spans)
            and citation_spans[citation_index][0] <= match.start()
        ):
            continue
        if any(masked[match.start() : match.end()]):
            continue
        # The last candidate has GFM punctuation/entity trimming applied.
        href = gfm_literal_url_candidates(match[0])[-1]
        end = match.start() + len(href)
        if any(match.start() < stop and end > start for start, stop, *_ in candidates):
            continue
        literals.append((match.start(), end, href))
    visible_literals = gfm_literal_source_spans_visible(
        rendered,
        tuple((start, end) for start, end, _ in literals),
        tokens=tokens,
        math_mask=math_mask,
    )
    candidates.extend(
        (start, end, href, "literal_autolink", None, href)
        for index, (start, end, href) in enumerate(literals)
        if index in visible_literals
    )

    # All Markdown destinations are probed together, once, like Context media.
    # Every unique marker must be a rendered link exactly once, not an image.
    probes = {}
    pieces = []
    cursor = 0
    ordered = sorted(candidates)
    for index, (start, end, _href, kind, _slug, _label) in enumerate(ordered):
        if start < cursor:
            continue
        probe = f"https://dtxlinkprobe.invalid/{salt}/{index}"
        replacement = f"<{probe}>" if kind == "autolink" else probe
        if kind in {"wikilink", "literal_autolink"}:
            replacement = rendered[start:end]
        pieces.extend((rendered[cursor:start], replacement))
        cursor = end
        probes[index] = probe
    pieces.append(rendered[cursor:])
    rendered_probes = Counter(_rendered_destinations("".join(pieces)))
    result = []
    for index, (start, end, _href, kind, slug, label) in enumerate(ordered):
        if index not in probes or (
            kind not in {"wikilink", "literal_autolink"}
            and rendered_probes[probes[index]]
            != reference_multiplicity.get((start, end), 1)
        ):
            continue
        destination_start = start + (1 if kind == "autolink" else 0)
        destination_end = end - (1 if kind == "autolink" else 0)
        raw_destination = rendered[destination_start:destination_end]
        decoded = decode_destination(
            raw_destination, markdown=kind not in {"autolink", "literal_autolink"}
        )
        raw_href = decoded.text
        # remark-gfm gives www literals an implicit HTTP scheme. Readers see
        # that destination while the authored label and span stay unchanged.
        if kind == "literal_autolink" and raw_href.lower().startswith("www."):
            raw_href = "http://" + raw_href
        result.append(
            LinkOccurrence(
                raw_href,
                kind,
                _span(body, offset + start, offset + end),
                decode_destination(slug).text if slug is not None else None,
                decode_destination(label).text
                if kind == "wikilink" and label is not None
                else label,
                body[max(0, offset + start - 60) : offset + end + 60],
                LinkSource(
                    kind,
                    _span(
                        body,
                        offset + syntax_ranges.get((start, end), (start, end))[0],
                        offset + syntax_ranges.get((start, end), (start, end))[1],
                    ),
                    _span(body, offset + destination_start, offset + destination_end),
                    raw_destination,
                    decoded,
                    reference_multiplicity.get((start, end), 1),
                ),
            )
        )
    return tuple(result)


@dataclass(frozen=True)
class LinkDecision:
    action: str
    href: str | None = None
    finding: str | None = None
    severity: str = "warning"


def _is_context_edit_route(locator: Locator) -> bool:
    return locator.kind == "canonical_route" and locator.edit


def decide(
    locator: Locator,
    resolution: Resolution,
    *,
    context_workspace_id: UUID | None = None,
    source_is_published: bool = False,
) -> LinkDecision:
    if resolution.state == "ignored":
        return LinkDecision("keep")
    if resolution.state == "foreign":
        # Foreign slug resources are not stable identities, so retain their
        # existing diagnostic. Full UUID links are already explicit and must
        # remain untouched without claiming that an unread foreign target is
        # broken or noncanonical.
        if locator.kind == "resource_uri":
            return LinkDecision("finding", finding="link.foreign")
        return LinkDecision("keep")
    if resolution.state != "ok":
        return LinkDecision("finding", finding="link.unresolved")
    if source_is_published and not resolution.published:
        return LinkDecision(
            "finding", finding="link.target-unpublished", severity="info"
        )
    if _is_context_edit_route(locator):
        # An editor destination expresses a different action from reading the
        # document. Preserve its route/view while removing a verified self host.
        if locator.absolute:
            relative = urlsplit(locator.href)._replace(scheme="", netloc="").geturl()
            return LinkDecision("fix", relative, "link.internal-noncanonical")
        return LinkDecision("keep")
    noncanonical = (
        locator.kind not in {"stable_full", "stable_short", "wikilink", "page_id"}
        or locator.absolute
    )
    if locator.kind == "wikilink" and locator.slug != resolution.target_slug:
        noncanonical = True
    if noncanonical:
        return LinkDecision("fix", resolution.href, "link.internal-noncanonical")
    return LinkDecision("keep")


def editor_link_actor(
    actor_kind: str,
    actor_id: str,
    *,
    workspace_id: UUID | None = None,
    actor_context: object | None = None,
) -> object:
    """Keep the scoped caller's capabilities, or conservative write authority.

    Legacy internal writers supply identity and provenance only. An editor
    fallback keeps their own Context edits readable without inventing owner
    roles or token scopes for restricted Library and sensitive Agent targets.
    """
    if (
        actor_context is not None
        and getattr(actor_context, "actor_kind", None) == actor_kind
        and getattr(actor_context, "actor_id", None) == actor_id
        and (
            getattr(actor_context, "workspace_id", None) == workspace_id
            or actor_kind == "system"
        )
    ):
        return actor_context
    return SimpleNamespace(
        actor_kind=actor_kind,
        actor_id=actor_id,
        workspace_id=workspace_id,
        workspace_role="editor",
        role="editor",
        scopes=(),
        token_kind=None,
        user_id=None,
        token_workspace_ids=(),
    )


_WORKSPACE_ROUTE_KINDS = {
    ("library", "item"): "library",
    ("agent", "page"): "agent",
    ("agent", "page_edit"): "agent",
    ("context", "folder"): "folder",
    ("library", "folder"): "folder",
    ("agent", "folder"): "folder",
}


def _live_route(
    ctx: LinkContext,
    kind: str,
    target_id: UUID,
    section: str | None = None,
    *,
    batch: LinkResolutionBatch | None = None,
) -> str | None:
    """Canonical route of a live Library item, Agent page or folder in W.

    Only existence and lifecycle are checked here; who may open the target is
    decided by its own reader when the link is followed.
    """
    from backend.models.agent import AgentPage
    from backend.models.library import LibraryItem
    from backend.models.tree import WorkspaceTreeNode
    from backend.repositories.workspace_scoped import get_in_workspace
    from backend.services.okf import EXCLUDED_LIBRARY_LIFECYCLE_STATUSES
    from backend.services.workspace_urls import (
        agent_page_url,
        folder_url,
        library_item_url,
    )

    model = {"library": LibraryItem, "agent": AgentPage, "folder": WorkspaceTreeNode}
    target = (
        batch.navigation_targets.get((kind, target_id))
        if batch is not None
        else get_in_workspace(
            ctx.session,
            model[kind],
            workspace_id=ctx.workspace_id,
            resource_id=target_id,
        )
    )
    if target is None:
        return None
    if kind == "library":
        if target.lifecycle_status in EXCLUDED_LIBRARY_LIFECYCLE_STATUSES:
            return None
        return library_item_url(ctx.workspace_id, target.id)
    if kind == "agent":
        if target.lifecycle_status == "archived":
            return None
        return agent_page_url(ctx.workspace_id, target.id)
    if (
        target.node_kind != "folder"
        or target.visibility_status != "visible"
        or (section is not None and target.section != section)
    ):
        return None
    return folder_url(ctx.workspace_id, target.section, target.id)


def _visible_index_route(
    ctx: LinkContext,
    kind: str,
    target_id: UUID,
    *,
    batch: LinkResolutionBatch | None,
) -> str | None:
    """Resolve system refs with the ordinary reader's visibility in W."""
    from backend.services.actor_visible_read import (
        agent_page_visible,
        library_item_visible,
    )
    from backend.services.index_refs import format_index_ref

    if batch is None:
        batch = LinkResolutionBatch(
            [Locator("index_ref", href=format_index_ref(kind, target_id))],
            ctx,
            include_navigation=True,
        )
    target = batch.navigation_targets.get((kind, target_id))
    if target is None:
        return None
    if kind == "library":
        visible = library_item_visible(target, ctx.actor, workspace_id=ctx.workspace_id)
    elif kind == "agent":
        visible = agent_page_visible(target, ctx.actor, workspace_id=ctx.workspace_id)
    else:
        visible = target_id in batch.visible_index_folders
    if not visible:
        return None
    return _live_route(ctx, kind, target_id, batch=batch)


def _workspace_route(
    href: str, ctx: LinkContext, *, batch: LinkResolutionBatch | None = None
) -> tuple[bool, str | None]:
    """Typed Library item, Agent page and folder routes in an authored body.

    Another workspace's route is kept as written; that workspace decides when
    it is followed. Other product routes keep the Context resolver's result.
    """
    reference = parse_workspace_navigation_reference(
        href, self_origins=ctx.self_origins
    )
    if reference is None:
        return False, None
    section, kind, target_id, workspace_id = reference
    route_kind = _WORKSPACE_ROUTE_KINDS.get((section, kind))
    if route_kind is None or workspace_id is None or target_id is None:
        # These are syntactically valid workspace UI destinations, but this
        # resolver is a Context-link lint/write boundary, not the readers for
        # reviews, chats, Ask, Lint, or Library artifacts. Keep their authored
        # bytes and let each route's reader decide availability and access.
        if kind == "overview" or (
            workspace_id is not None
            and (
                section in {"review", "ask", "chats", "lint"}
                or (section == "library" and kind == "artifact")
            )
        ):
            return True, href
        return False, None
    if workspace_id != ctx.workspace_id:
        return True, href
    return True, _live_route(ctx, route_kind, target_id, section, batch=batch)


def link_decision_batch(
    occurrences: tuple[LinkOccurrence, ...], ctx: LinkContext
) -> LinkResolutionBatch:
    from backend.services.context_link_targets import _classify_context_navigation

    return LinkResolutionBatch(
        [
            (
                Locator(
                    "index_ref",
                    page_id=ref.target_id if ref.kind == "context" else None,
                    href=occurrence.href,
                )
                if (ref := parse_index_ref(occurrence.href)) is not None
                else _classify_context_navigation(occurrence.href, ctx.self_origins)
            )
            for occurrence in occurrences
        ],
        ctx,
        include_navigation=True,
    )


def decide_link(
    href: str, ctx: LinkContext, *, batch: LinkResolutionBatch | None = None
) -> tuple[Locator, Resolution | None, LinkDecision]:
    """Resolve known index refs inside W; otherwise retain authored-link rules."""
    ref = parse_index_ref(href)
    if ref is not None:
        locator = Locator(
            "index_ref",
            page_id=ref.target_id if ref.kind == "context" else None,
            href=href,
        )
        if ref.kind != "context":
            target = _visible_index_route(ctx, ref.kind, ref.target_id, batch=batch)
            return (
                locator,
                None,
                (
                    LinkDecision("fix", target, "link.internal-noncanonical")
                    if target is not None
                    else LinkDecision("finding", finding="link.unresolved")
                ),
            )
    else:
        locator = classify(href, ctx.self_origins)
    try:
        has_query = bool(urlsplit(href).query)
    except ValueError:
        has_query = False
    if has_query:
        # Preserve the authored view state after proving its route/query grammar.
        # Identity overrides fail this classifier and remain unavailable.
        from backend.services.context_link_targets import (
            _classify_context_navigation,
        )

        view_locator = _classify_context_navigation(href, ctx.self_origins)
        if view_locator.kind in {
            "canonical_route",
            "stable_full",
            "stable_short",
        }:
            resolution = resolve(view_locator, ctx, batch=batch)
            decision = decide(
                view_locator,
                resolution,
                context_workspace_id=ctx.workspace_id,
                source_is_published=ctx.source_is_published,
            )
            if decision.action == "fix" and not _is_context_edit_route(view_locator):
                decision = LinkDecision("keep")
            return view_locator, resolution, decision
    if locator.kind == "unknown":
        handled, target = _workspace_route(href, ctx, batch=batch)
        if handled:
            return (
                locator,
                None,
                (
                    LinkDecision("keep")
                    if target is not None
                    else LinkDecision("finding", finding="link.unresolved")
                ),
            )
        if is_app_link(href, ctx.self_origins):
            return locator, None, LinkDecision("finding", finding="link.unresolved")
    resolution = resolve(locator, ctx, batch=batch)
    return (
        locator,
        resolution,
        decide(
            locator,
            resolution,
            context_workspace_id=ctx.workspace_id,
            source_is_published=ctx.source_is_published,
        ),
    )


_CITATION_OPEN = "@cite{"


def citation_link_occurrences(body: str) -> tuple[LinkOccurrence, ...]:
    """Addresses inside complete ``@cite{...}`` markers, as their own kind.

    Each span covers only the address, so a rewrite keeps the marker. They are
    never PageLinks: only the authored-link rewrite and link rules read them.
    Historical display keys are not addresses and keep their own finding.
    """
    if _CITATION_OPEN not in body:
        return ()
    from backend.services.citation_parser import (
        extract_inline_citations,
        is_legacy_citation_key,
    )

    return tuple(
        LinkOccurrence(
            occurrence.href,
            "citation",
            _span(body, occurrence.start + len(_CITATION_OPEN), occurrence.end - 1),
        )
        for occurrence in extract_inline_citations(body, strict=False)
        if not is_legacy_citation_key(occurrence.href)
    )


def _citable(href: str, ctx: LinkContext) -> bool:
    from backend.services.document_references import document_ref_from_href
    from backend.services.read_errors import ReadNotFoundError

    if not href or re.search(r"[\s{}]", href):
        return False
    try:
        document_ref_from_href(href, ctx.workspace_id, self_origins=ctx.self_origins)
    except ReadNotFoundError:
        return False
    return True


def _link_rewrite(body: str, occurrence: LinkOccurrence, href: str) -> LinkRewrite:
    source = occurrence.source
    if source is None:
        raw = occurrence.destination_span.text(body)
        source = LinkSource(
            occurrence.kind,
            occurrence.syntax_span,
            occurrence.destination_span,
            raw,
            decode_destination(raw, markdown=occurrence.kind == "markdown"),
        )
    return LinkRewrite(
        source,
        href,
        occurrence.label or occurrence.slug or occurrence.href,
    )


def citation_href_decision(
    href: str, ctx: LinkContext, *, batch: LinkResolutionBatch | None = None
) -> tuple[Locator, Resolution | None, LinkDecision]:
    """The authored-link decision, limited to documents a citation can name.

    A destination that is not a document of this workspace (a folder, another
    workspace, an external URL) is never written into a marker and is
    reported unresolved instead.
    """
    locator, resolution, decision = decide_link(href, ctx, batch=batch)
    if decision.action == "finding":
        return locator, resolution, decision
    written = decision.href if decision.action == "fix" and decision.href else href
    if _citable(written, ctx):
        return locator, resolution, decision
    return locator, resolution, LinkDecision("finding", finding="link.unresolved")


def _rewrite_links_with_report(
    body: str, ctx: LinkContext, *, index_refs_only: bool = False
) -> tuple[str, tuple[str, ...], tuple[dict, ...], tuple[str, ...]]:
    """Apply only proved destination edits; all other source bytes are reused."""
    changes = []
    details = []
    unavailable: dict[str, None] = {}
    occurrences = tuple(
        occurrence
        for occurrence in extract_links(body) + citation_link_occurrences(body)
        if not index_refs_only or parse_index_ref(occurrence.href) is not None
    )
    batch = link_decision_batch(occurrences, ctx)
    for occurrence in occurrences:
        decide_occurrence = (
            citation_href_decision if occurrence.kind == "citation" else decide_link
        )
        locator, resolution, decision = decide_occurrence(
            occurrence.href, ctx, batch=batch
        )
        if (
            decision.finding == "link.unresolved"
            and parse_index_ref(occurrence.href) is not None
        ):
            unavailable.setdefault(occurrence.href, None)
        if decision.action != "fix" or not decision.href:
            continue
        # A draft-only destination cannot be newly disclosed by a published
        # source; retain its written bytes and let the info finding explain it.
        if (
            resolution is not None
            and ctx.source_is_published
            and resolution.state == "ok"
            and not resolution.published
        ):
            continue
        after_locator = classify(decision.href, ctx.self_origins)
        if _is_context_edit_route(locator):
            from backend.services.context_link_targets import (
                _classify_context_navigation,
            )

            # The relative edit destination retains validated UI query state.
            after_locator = _classify_context_navigation(
                decision.href, ctx.self_origins
            )
        if resolution is None:
            # Non-Context index targets were proved by the workspace-scoped
            # lifecycle lookup above; their route is not a Context locator.
            same_target = locator.kind == "index_ref"
        else:
            after = resolve(after_locator, ctx, batch=batch)
            same_target = after.state == "ok" and after.page_id == resolution.page_id
        if same_target:
            changes.append(_link_rewrite(body, occurrence, decision.href))
            details.append(
                {
                    "module_id": "links",
                    "rule_id": "link.internal-noncanonical",
                    "before": occurrence.href,
                    "after": decision.href,
                    "category": "format"
                    if locator.kind
                    in {
                        "stable_full",
                        "stable_short",
                        "canonical_route",
                        "wikilink",
                        "index_ref",
                    }
                    else "repair",
                }
            )
    rewritten, applied = apply_link_rewrites(body, changes, parser=_markdown_parser())
    return (
        rewritten,
        tuple("link.internal-noncanonical" for _ in applied),
        tuple(details[index] for index in applied),
        tuple(unavailable),
    )


def rewrite_links_with_report(
    body: str, ctx: LinkContext, *, index_refs_only: bool = False
) -> tuple[str, tuple[str, ...], tuple[dict, ...]]:
    rewritten, fixes, details, _ = _rewrite_links_with_report(
        body, ctx, index_refs_only=index_refs_only
    )
    return rewritten, fixes, details


def normalize_short_page_links_with_report(
    body: str, ctx: LinkContext
) -> tuple[str, tuple[str, ...], tuple[dict, ...]]:
    """Expand MCP page shorthand using only the source workspace identity."""
    from backend.services.context_link_targets import _classify_context_navigation

    changes = []
    details = []
    for occurrence in _normalizable_links(body):
        locator = _classify_context_navigation(occurrence.href, ctx.self_origins)
        if locator.kind != "stable_short":
            continue
        canonical_path = format_stable_url(ctx.workspace_id, locator.page_id)
        href = (
            urlsplit(occurrence.href)
            ._replace(scheme="", netloc="", path=canonical_path)
            .geturl()
        )
        changes.append(_link_rewrite(body, occurrence, href))
        details.append(
            {
                "module_id": "links",
                "rule_id": "link.internal-noncanonical",
                "before": occurrence.href,
                "after": href,
                "category": "format",
            }
        )
    rewritten, applied = apply_link_rewrites(body, changes, parser=_markdown_parser())
    return (
        rewritten,
        tuple("link.internal-noncanonical" for _ in applied),
        tuple(details[index] for index in applied),
    )


def normalize_index_refs_with_report(
    body: str, ctx: LinkContext
) -> tuple[str, tuple[str, ...], tuple[dict, ...], tuple[str, ...]]:
    """Normalize exact system refs using the caller's workspace and authority.

    This authored-input step is independent of optional general link fixes.
    Unavailable refs retain their source and expose only the authored locator;
    hidden and missing targets have the same diagnostic.
    """
    return _rewrite_links_with_report(body, ctx, index_refs_only=True)


def rewrite_links(body: str, ctx: LinkContext) -> tuple[str, tuple[str, ...]]:
    rewritten, fixes, _ = rewrite_links_with_report(body, ctx)
    return rewritten, fixes
