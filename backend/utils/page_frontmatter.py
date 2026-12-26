import json
import re
from dataclasses import dataclass
from datetime import datetime

from backend.utils.frontmatter_header import (
    Header,
    HeaderEntry,
    HeaderProblem,
    header_end_line,
    header_span,
    read_header,
)
from backend.utils.markdown_fence import fence_opener, is_fence_closer
from backend.utils.markdown_parser import COMMONMARK

TAG_MAX_LENGTH = 48
ALIAS_MAX_LENGTH = 80
METADATA_LIST_MAX_ITEMS = 32


def normalize_page_tags(tags: list[str] | None) -> list[str]:
    normalized: list[str] = []
    seen: set[str] = set()
    for tag in tags or []:
        value = str(tag).strip()
        if not value or value in seen:
            continue
        seen.add(value)
        normalized.append(value)
    return normalized


def normalize_page_aliases(aliases: list[str] | None) -> list[str]:
    normalized: list[str] = []
    seen: set[str] = set()
    for alias in aliases or []:
        value = " ".join(str(alias).strip().split())[:80]
        key = value.casefold()
        if not value or key in seen:
            continue
        seen.add(key)
        normalized.append(value)
        if len(normalized) >= 32:
            break
    return normalized


# The one type dtxWiki provides. Every other type is the author's own word.
DEFAULT_PAGE_TYPE = "document"
PAGE_TYPE_MAX_LENGTH = 256
_YAML_RESERVED = {"true", "false", "null", "yes", "no", "on", "off", "~"}
_YAML_UNSAFE_CHARS = set(
    map(chr, (9, 10, 33, 34, 35, 37, 38, 39, 42, 44, 58, 64, 91, 93, 96, 123, 124, 125))
)


@dataclass(frozen=True)
class PageFrontmatter:
    """What a page's header says. The header text itself is never changed here."""

    body: str
    has_frontmatter: bool
    page_type: str | None = None
    tags: list[str] | None = None
    aliases: list[str] | None = None
    title: str | None = None
    description: str | None = None
    # A ``type`` key is present but is not one-line text (empty, list, number).
    type_ignored: bool = False
    header: Header = Header()


def validate_frontmatter_input(markdown: str) -> None:
    """Validate authored metadata before the forgiving read parser deduplicates.

    Reads keep supporting historical metadata. Only write boundaries call this.
    A header that cannot be read is kept as written and reported by lint.
    """
    from backend.domain.input_policy import (
        InputPolicyError,
        validate_labels,
        validate_title,
    )

    header = _header_of(markdown)
    title = _entry_text(header.get("title"))
    if title:
        validate_title(title)
    page_type = _type_text(header.get("type"))
    if page_type is not None:
        normalize_page_type(page_type)
    for field, limit in (("tags", TAG_MAX_LENGTH), ("aliases", ALIAS_MAX_LENGTH)):
        values = _entry_labels(header.get(field))
        if values is None:
            continue
        if None in values:
            raise InputPolicyError(f"{field} entries must be scalar values")
        validate_labels(values, field=field, max_length=limit)


def validate_agent_markdown_input(markdown: str) -> None:
    """Agent titles are explicit metadata, independent of Markdown headings."""
    from backend.domain.input_policy import validate_body

    validate_body(markdown)
    validate_frontmatter_input(markdown)


def validate_page_markdown_input(markdown: str) -> None:
    """Check the complete stored Context Markdown and its derived title."""
    from backend.domain.input_policy import validate_title

    validate_agent_markdown_input(markdown)
    parsed = parse_page_frontmatter(markdown)
    title = title_from_markdown_heading(parsed.body)
    if title is not None:
        validate_title(title)


def title_from_markdown_heading(markdown: str) -> str | None:
    """Return the first prose H1, ignoring CommonMark fenced code blocks."""
    fence = None
    for line in markdown.splitlines():
        if fence is not None:
            if is_fence_closer(line, marker=fence[0], minimum=fence[1]):
                fence = None
            continue
        fence = fence_opener(line)
        if fence is not None:
            continue
        stripped = line.strip()
        if stripped.startswith("# "):
            return stripped[2:].strip() or None
    return None


def normalize_page_type(value: str) -> str:
    """The write contract of a page type: any one-line text."""
    from backend.domain.input_policy import normalize_short_text

    return normalize_short_text(
        value, field="page_type", max_length=PAGE_TYPE_MAX_LENGTH
    )


def is_page_type(value: str | None, *types: str) -> bool:
    """Whether a page has one of these types; letter case does not matter."""
    return value is not None and value.casefold() in {t.casefold() for t in types}


def frontmatter_problem(markdown: str) -> HeaderProblem | None:
    """Why a header has no values.

    Saving keeps such a header as written; this only explains it to the author.
    """
    return _header_of(markdown).problem


def _header_of(markdown: str) -> Header:
    span = header_span(markdown)
    return Header() if span is None else read_header(markdown[span[0] : span[1]])


def _entry_text(entry: HeaderEntry | None) -> str | None:
    """A scalar's own characters: ``title: 2024`` is the title "2024"."""
    if entry is None or entry.text is None or entry.value is None:
        return None
    return entry.text.strip() or None


def public_page_body(markdown: str) -> str:
    """The body anonymous readers get.

    They never got anything from a leading ``---`` block, header or not, and
    what was published under that rule stays hidden.
    """
    parsed = parse_page_frontmatter(markdown)
    lines = parsed.body.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if parsed.has_frontmatter or lines[0].strip() != "---":
        return parsed.body
    for index, line in enumerate(lines[1:], start=1):
        if line.strip() in {"---", "..."}:
            return "\n".join(lines[index + 1 :]).removeprefix("\n")
    return parsed.body


def _type_text(entry: HeaderEntry | None) -> str | None:
    """The text of a ``type`` value, or None when it is not one-line text."""
    if entry is None or not isinstance(entry.value, str):
        return None
    text = entry.value.strip()
    return None if not text or "\n" in text else text


def _entry_labels(entry: HeaderEntry | None) -> list[str | None] | None:
    """The entries of a list field; one scalar is a list with one entry."""
    if entry is None:
        return None
    if entry.items is not None:
        return [item.text for item in entry.items]
    if entry.value is None or entry.text == "":
        return []
    return [entry.text]


def render_frontmatter(fields: dict[str, object]) -> str:
    """Render a small YAML frontmatter mapping without a YAML dependency."""
    lines = ["---"]
    for key, value in fields.items():
        if value is None or value == "" or value == []:
            continue
        if isinstance(value, list):
            rendered = ", ".join(_yaml_scalar(str(item)) for item in value)
            lines.append(f"{key}: [{rendered}]")
        elif isinstance(value, datetime):
            lines.append(f"{key}: {value.isoformat()}")
        else:
            lines.append(f"{key}: {_yaml_scalar(str(value))}")
    lines.append("---")
    return "\n".join(lines)


def _yaml_scalar(text: str) -> str:
    needs_quote = (
        text == ""
        or text != text.strip()
        or text[0] in "-?:"
        or text.lower() in _YAML_RESERVED
        or _is_yaml_numeric(text)
        or any(ch in _YAML_UNSAFE_CHARS for ch in text)
    )
    if not needs_quote:
        return text
    return json.dumps(text)


def _is_yaml_numeric(text: str) -> bool:
    try:
        float(text.replace("_", ""))
    except ValueError:
        return False
    return True


def parse_page_frontmatter(markdown: str) -> PageFrontmatter:
    span = header_span(markdown)
    if span is None:
        return PageFrontmatter(body=markdown, has_frontmatter=False)
    body = markdown[span[2] :].replace("\r\n", "\n").replace("\r", "\n")
    header = read_header(markdown[span[0] : span[1]])
    page_type = _type_text(header.get("type"))
    tags = _entry_labels(header.get("tags"))
    aliases = _entry_labels(header.get("aliases"))
    return PageFrontmatter(
        body=body.removeprefix("\n"),
        has_frontmatter=True,
        page_type=page_type,
        tags=None if tags is None else _dedupe_tags(filter(None, tags)),
        aliases=None if aliases is None else _dedupe_aliases(filter(None, aliases)),
        title=_entry_text(header.get("title")),
        description=_entry_text(header.get("description")),
        type_ignored=header.get("type") is not None and page_type is None,
        header=header,
    )


def _dedupe_tags(tags) -> list[str]:
    normalized: list[str] = []
    seen: set[str] = set()
    for tag in tags:
        value = str(tag).strip().lstrip("#")[:TAG_MAX_LENGTH]
        if not value or value in seen:
            continue
        seen.add(value)
        normalized.append(value)
        if len(normalized) >= METADATA_LIST_MAX_ITEMS:
            break
    return normalized


def _dedupe_aliases(aliases) -> list[str]:
    normalized: list[str] = []
    seen: set[str] = set()
    for alias in aliases:
        value = " ".join(str(alias).strip().split())[:ALIAS_MAX_LENGTH]
        key = value.casefold()
        if not value or key in seen:
            continue
        seen.add(key)
        normalized.append(value)
        if len(normalized) >= METADATA_LIST_MAX_ITEMS:
            break
    return normalized


def derive_nav_description(markdown: str | None, *, max_length: int = 200) -> str:
    """The author's ``description``, or the first prose paragraph without one."""
    if not markdown:
        return ""
    description = parse_page_frontmatter(markdown).description
    if description:
        return _shorten(description, max_length)
    return derive_body_excerpt(markdown, max_length=max_length)


def _shorten(text: str, max_length: int) -> str:
    collapsed = " ".join(text.split())
    if len(collapsed) > max_length:
        return collapsed[: max_length - 1].rstrip() + "…"
    return collapsed


def derive_body_excerpt(markdown: str | None, *, max_length: int = 200) -> str:
    """First prose paragraph of the frontmatter-stripped body.

    Frontmatter-aware (unlike a naive ``\n\n`` splitter): an editor-saved
    body whose closing ``---`` has no trailing blank line must still yield the
    FIRST paragraph, and a single-paragraph page must not come back empty.
    Line-oriented so ``# Heading\nProse`` (no blank line) still yields the
    prose, fenced code never bleeds into the description, and CRLF bodies
    split like LF ones. A paragraph of only Markdown images (or link
    definitions) is not prose: index readers get text only. Returns "" when
    no prose exists, so a stored value is never mistaken for a legacy NULL
    row that needs re-deriving.
    """
    if not markdown:
        return ""
    body = parse_page_frontmatter(markdown).body
    body = body.replace("\r\n", "\n").replace("\r", "\n")
    prose: list[str] = []
    env: dict = {}
    in_fence = False
    skipped_paragraph = False
    for line in body.split("\n"):
        stripped = line.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            if not in_fence and prose and not _has_text(prose, body, env):
                prose = []  # an image-only paragraph must not join later prose
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        if not stripped:
            if prose and _has_text(prose, body, env):
                break  # first prose paragraph complete
            prose = []
            skipped_paragraph = False
            continue
        # Lists and metadata blocks describe the document's administration,
        # rather than its subject. Skip their continuation lines as well.
        structural = stripped.startswith(("#", "---", "|", ">"))
        metadata = re.match(
            r"^(?:[-+*]\s+|\d+[.)]\s+|"
            r"(?:\*\*|__)?(?:status|state|date|created|updated|author|owner|"
            r"title|type|tags|aliases|version|document|source|"
            r"상태|문서\s*상태|날짜|작성일|갱신일|작성자|담당자|소유자|유형|버전|출처)"
            r"(?:\*\*|__)?\s*[:：])",
            stripped,
            re.IGNORECASE,
        )
        if structural or metadata:
            if prose and _has_text(prose, body, env):
                break  # a structural line ends the paragraph
            prose = []
            skipped_paragraph = bool(metadata)
            continue
        if skipped_paragraph:
            continue
        # Keep indentation so the parser still sees an indented code block.
        prose.append(line)
    if not prose or not _has_text(prose, body, env):
        return ""
    return _shorten(" ".join(prose), max_length)


def _has_text(paragraph: list[str], body: str, env: dict) -> bool:
    """Whether a paragraph has content other than images and definitions."""
    source = "\n".join(paragraph)
    if "![" not in source and "]:" not in source:
        return True
    content = _content(source, env)
    if "[" in content and "references" not in env:
        # Leftover brackets may be a reference image, or a reference link
        # around an image, defined elsewhere: parse the body once for them.
        COMMONMARK.parse(body, env)
        env.setdefault("references", {})
        content = _content(source, env)
    return content.strip() != ""


def _content(source: str, env: dict) -> str:
    """Text, code and raw HTML of a paragraph, without images and links."""
    parts: list[str] = []
    for token in COMMONMARK.parse(source, dict(env)):
        if token.type in {"html_block", "code_block"}:
            parts.append(token.content)
        elif token.type == "inline":
            parts.extend(
                child.content
                for child in token.children or ()
                if child.type in {"text", "code_inline", "html_inline"}
            )
    return "".join(parts)


def frontmatter_body_offset(lines: list[str]) -> int:
    """Index of the first body line after a leading header; 0 without one."""
    end = header_end_line(lines)
    return 0 if end is None else end + 1
