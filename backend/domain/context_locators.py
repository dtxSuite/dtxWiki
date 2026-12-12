"""Pure address and locator grammar shared by Context and MCP."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from urllib.parse import parse_qs, unquote, urlsplit
from uuid import UUID

from backend.domain.browser_routes import (
    is_app_link_path,
    legacy_workspace_entry,
    match_browser_route,
    match_context_reference,
    safe_browser_query,
)
from backend.domain.index_refs import (
    PAGE_INPUT_REF_GUIDANCE,
    IndexRefInputError,
    looks_like_index_ref,
)

_UUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
MCP_PAGE_INPUT_PATTERN = rf"^(?:{_UUID}|/p/{_UUID}(?:/{_UUID})?(?:#[^\s]*)?)$"
WIKILINK_PATTERN = re.compile(r"\[\[([^\]\n|]+)(?:\|([^\]\n]+))?\]\]")


def format_stable_url(
    workspace_id: UUID | str, page_id: UUID | str, fragment: str | None = None
) -> str:
    href = f"/p/{workspace_id}/{page_id}"
    return href + (f"#{fragment.lstrip('#')}" if fragment else "")


@dataclass(frozen=True)
class Locator:
    kind: str
    workspace_id: UUID | None = None
    page_id: UUID | None = None
    node_id: UUID | None = None
    slug: str | None = None
    fragment: str | None = None
    href: str = ""
    absolute: bool = False
    edit: bool = False

    @property
    def key(self) -> str:
        if self.page_id is not None:
            return f"page_id:{self.page_id}"
        if self.node_id is not None:
            return f"nav_target:{self.node_id}"
        return f"{self.kind}:{self.slug or self.href}"


def _uuid(value: str) -> UUID | None:
    return UUID(value) if re.fullmatch(_UUID, value) else None


def _slug(value: str) -> str:
    return unicodedata.normalize("NFKC", value).strip()


def normalize_wikilink_target(value: str | None) -> str:
    normalized = unicodedata.normalize("NFKC", (value or "").strip()).lower()
    return re.sub(r"[\W_]+", "-", normalized).strip("-")[:80]


def normalize_heading(value: str) -> str:
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9-]+", "-", value.strip().lower())).strip(
        "-"
    )[:80]


def _self_origin(parts, self_origins) -> bool:
    try:
        port = parts.port or (443 if parts.scheme.lower() == "https" else 80)
        for value in self_origins:
            expected = urlsplit(value if "://" in value else "https://" + value)
            if parts.hostname != expected.hostname:
                continue
            if "://" not in value:
                if expected.port is None or port == expected.port:
                    return True
            elif parts.scheme.lower() == expected.scheme.lower() and port == (
                expected.port or (443 if expected.scheme == "https" else 80)
            ):
                return True
    except ValueError:
        return False
    return False


def classify(href: str, self_origins=()) -> Locator:
    wiki = WIKILINK_PATTERN.fullmatch(href) if isinstance(href, str) else None
    if wiki:
        target, _, fragment = wiki[1].partition("#")
        return Locator(
            "wikilink" if target.strip() else "local",
            slug=normalize_wikilink_target(target),
            fragment=normalize_heading(fragment) or None,
            href=href,
        )
    if (
        not isinstance(href, str)
        or not href
        or href != href.strip()
        or re.search(r"[\x00-\x20\\]", href)
        or href.startswith("//")
    ):
        return Locator("unknown", href=href if isinstance(href, str) else "")
    if (page_id := _uuid(href)) is not None:
        return Locator("page_id", page_id=page_id, href=href)
    try:
        parts = urlsplit(href)
        if parts.username is not None or parts.password is not None:
            return Locator("unknown", href=href)
        absolute = parts.scheme.lower() in {"http", "https"}
        if absolute and not _self_origin(parts, self_origins):
            return Locator("external", href=href)
        if parts.scheme and not absolute and parts.scheme != "dtxwiki":
            return Locator(
                "media"
                if parts.scheme in {"asset", "context-media", "dtx-media"}
                else "external",
                href=href,
            )
        path = parts.path
        if re.search(r"%(?:2f|5c|2e|25|00)", path, re.I) or re.search(
            r"%(?![0-9a-fA-F]{2})", path
        ):
            return Locator("unknown", href=href)
        decoded = unquote(path, errors="strict")
        if any(part in {".", ".."} for part in decoded.split("/")):
            return Locator("unknown", href=href)
        base = dict(href=href, fragment=parts.fragment or None, absolute=absolute)
        if href.startswith("#"):
            return Locator("local", **base)
        if re.fullmatch(r"/w/[^/]+/pages/[^/]+", decoded):
            return Locator("public_reader", **base)
        if decoded.startswith(("/api/", "/uploads/")):
            return Locator("media", **base)
        if parts.scheme == "dtxwiki":
            # Context resource URIs have no query contract. Preserve the
            # authored URI for diagnosis instead of resolving by slug and
            # silently dropping an unsupported query during canonicalization.
            if "?" in href.split("#", 1)[0]:
                return Locator("unknown", **base)
            match = re.fullmatch(rf"/({_UUID})/context/pages/([^/]+)", decoded)
            if parts.netloc == "workspaces" and match:
                return Locator(
                    "resource_uri",
                    workspace_id=UUID(match[1]),
                    slug=_slug(match[2]),
                    **base,
                )
            return Locator("unknown", **base)
        browser_route = match_browser_route(path)
        document_route = match_context_reference(path)
        if (
            parts.query
            and decoded != "/context"
            and (
                decoded.startswith(("/p/", "/context/", "/workspaces/", "/pages/"))
                or browser_route is not None
            )
        ):
            if not (
                document_route is not None and safe_browser_query(parts.query, path)
            ):
                return Locator("unknown", **base)
        if document_route is not None:
            workspace_id = document_route.params.get("workspaceId")
            return Locator(
                document_route.route.locator_kind,
                workspace_id=UUID(workspace_id) if workspace_id else None,
                page_id=UUID(document_route.params["pageId"]),
                edit=document_route.route.edit,
                **base,
            )
        if decoded == "/context":
            query = parse_qs(parts.query)
            values = query.get("target", [])
            if len(values) == 1 and (node_id := _uuid(values[0])) is not None:
                return Locator("nav_target", node_id=node_id, **base)
        return Locator(
            "unknown" if absolute or is_app_link(href, self_origins) else "external",
            **base,
        )
    except (ValueError, UnicodeError):
        return Locator("unknown", href=href)


def is_app_link(href: str, self_origins=()) -> bool:
    """Recognize unsupported app destinations without resolving a target."""
    href = re.sub(r"^[\x00-\x20]+", "", href)
    href = href.replace("\r", "").replace("\n", "").replace("\t", "")
    if href.startswith("//"):
        return False
    try:
        parts = urlsplit(href)
        if parts.scheme.lower() not in {"", "http", "https"}:
            return False
        if parts.netloc and (
            parts.scheme.lower() not in {"http", "https"}
            or not _self_origin(parts, self_origins)
        ):
            return False
        path = unquote(parts.path, errors="strict")
    except (ValueError, UnicodeError):
        return False
    return is_app_link_path(path)


def parse_page_input(value: str | UUID) -> Locator:
    if looks_like_index_ref(value):
        raise IndexRefInputError(PAGE_INPUT_REF_GUIDANCE)
    locator = classify(str(value))
    if locator.kind not in {"page_id", "stable_full", "stable_short"}:
        raise ValueError("Expected a Context page UUID or permanent page URL")
    # Browser navigation accepts case and trailing-slash variants. Page inputs
    # retain their existing exact identity syntax through the same path grammar.
    if locator.kind != "page_id":
        parts = urlsplit(str(value))
        if (
            parts.query
            or match_context_reference(parts.path, identity_input=True) is None
        ):
            raise ValueError("Expected a Context page UUID or permanent page URL")
    return locator


def parse_workspace_navigation_reference(
    href: str,
    *,
    self_origins: frozenset[str] = frozenset(),
) -> tuple[str, str, UUID | None, UUID | None] | None:
    try:
        if href.startswith("//") or href != href.strip() or any(
            ord(char) < 32 or ord(char) == 127 for char in href
        ):
            return None
        parts = urlsplit(href)
        if parts.scheme or parts.netloc:
            if parts.username or parts.password:
                return None
            locator = classify(href, self_origins)
            if not locator.absolute:
                return None
            if parts.path.startswith("//"):
                return None
            href = f"{parts.path}?{parts.query}" if parts.query else parts.path
            parts = urlsplit(href)
        if parts.scheme or parts.netloc or parts.username or parts.password:
            return None
        landing = legacy_workspace_entry(parts.path, parts.query)
        if landing is not None and is_app_link_path(parts.path):
            return landing.split("/", 1)[0], "overview", None, None
        navigation_path = parts.path.rstrip("/")
        if "//" in navigation_path:
            return None
        legacy_sections = {
            "/context": "context",
            "/library": "library",
            "/agent": "agent",
            "/review": "review",
            "/ask": "ask",
            "/lint": "lint",
        }
        if navigation_path in legacy_sections:
            query = parse_qs(parts.query, strict_parsing=True)
            expected_query = {
                "context": "target",
                "library": "target",
                "agent": "target",
                "review": "review",
                "ask": "target",
                "lint": "finding",
            }[legacy_sections[navigation_path]]
            if set(query) != {expected_query} or len(query[expected_query]) != 1:
                return None
            return (
                legacy_sections[navigation_path],
                "legacy_target",
                UUID(query[expected_query][0]),
                None,
            )
        chat_match = re.fullmatch(r"/chats/([0-9a-fA-F-]{36})", navigation_path)
        if chat_match is not None and not parts.query:
            return "chats", "legacy_target", UUID(chat_match[1]), None
        if not safe_browser_query(parts.query, parts.path):
            return None
        match = match_browser_route(parts.path)
        if match is None:
            return None
        route, params = match.route, match.params
        if route.locator_kind is not None:
            # Context document reads keep the existing pin/version resolver.
            return None
        return (
            route.section,
            route.kind,
            UUID(params[route.target_param]) if route.target_param else None,
            UUID(params["workspaceId"]) if "workspaceId" in params else None,
        )
    except (ValueError, UnicodeError):
        return None
