"""Canonical Markdown grammar used by reader-facing relationship analysis."""

from __future__ import annotations

import html
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from markdown_it import MarkdownIt
from markdown_it.token import Token
from mdit_py_plugins.footnote import footnote_plugin

GFM_AUTOLINK_LITERAL = re.compile(
    # GFM's extended `www.` autolink can follow punctuation, including an
    # underscore, but not a Unicode letter or digit. The scheme-prefixed form
    # only applies its existing ASCII-letter restriction.
    #
    # `"`/`'` are deliberately NOT excluded here (dtxWiki review, 260827):
    # real GFM only stops an autolink literal at whitespace or `<`, so a mid-
    # literal quote is ordinary URL-body text to it, trimmed off later only
    # when it lands in a *trailing* run (_GFM_AUTOLINK_TRAILING_PUNCTUATION,
    # which already includes both quote characters). Excluding them from the
    # whole body instead truncated the match before a legacy path following a
    # mid-literal quote, missing an occurrence GFM would still render.
    r"(?i)(?:(?<![A-Za-z])https?://|(?<![^\W_])www\.)[^\s\ufeff<>]+"
)
_GFM_AUTOLINK_TRAILING_PUNCTUATION = re.compile(r"[!\"&')*,.:;<>?\]_~]+$")
_GFM_AUTOLINK_RESOURCE_START = re.compile(r"\](?:\(|\[)")
_GFM_TRAILING_NAMED_CHARACTER_REFERENCE = re.compile(r"&[A-Za-z][A-Za-z\d]+;$")
_PAGE_FRONTMATTER_KEYS = frozenset({"title", "slug", "icon", "type", "tags", "aliases"})
_ECMASCRIPT_WHITESPACE = (
    "\u0009\u000a\u000b\u000c\u000d\u0020\u00a0\u1680"
    "\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a"
    "\u2028\u2029\u202f\u205f\u3000\ufeff"
)
_PAGE_FRONTMATTER_KEY_VALUE = re.compile(
    rf"^([A-Za-z_][A-Za-z0-9_-]*)"
    rf"[{_ECMASCRIPT_WHITESPACE}]*:[{_ECMASCRIPT_WHITESPACE}]*"
    r"([^\n\r\u2028\u2029]*)$"
)


@dataclass(frozen=True, slots=True)
class SourceSpan:
    """A half-open source range in Python characters and UTF-8 bytes."""

    char_start: int
    char_end: int
    byte_start: int
    byte_end: int

    def text(self, source: str) -> str:
        return source[self.char_start : self.char_end]


def _parser() -> MarkdownIt:
    return (
        MarkdownIt(
            "commonmark",
            {"html": True, "strikethrough_single_tilde": True},
        )
        .enable("table")
        .enable("strikethrough")
        .use(footnote_plugin, inline=False)
    )


RENDERED_MARKDOWN = _parser()
RENDERED_BLOCKS = _parser().disable(("inline", "footnote_tail", "text_join"))


class RenderedMarkdownAnalysis:
    """Lazily cache structural parsing for one frontmatter-stripped body."""

    __slots__ = ("markdown", "_environment", "_math_mask_value", "_tokens")

    def __init__(self, markdown: str) -> None:
        self.markdown = markdown
        self._environment: dict[str, object] = {}
        self._math_mask_value: bytearray | None = None
        self._tokens: tuple[Token, ...] | None = None

    @property
    def environment(self) -> dict[str, object]:
        self._parse()
        return self._environment

    @property
    def tokens(self) -> tuple[Token, ...]:
        self._parse()
        assert self._tokens is not None
        return self._tokens

    def source_spans_outside_math(
        self,
        spans: tuple[tuple[int, int], ...],
    ) -> frozenset[int]:
        bounded = tuple(
            ordinal
            for ordinal, (start, end) in enumerate(spans)
            if 0 <= start < end <= len(self.markdown)
        )
        if "$" not in self.markdown:
            return frozenset(bounded)
        if self._math_mask_value is None:
            self._math_mask_value = markdown_math_mask(self.markdown)
        return frozenset(
            ordinal
            for ordinal in bounded
            if not any(self._math_mask_value[slice(*spans[ordinal])])
        )

    def _parse(self) -> None:
        if self._tokens is None:
            self._tokens = tuple(
                RENDERED_MARKDOWN.parse(self.markdown, self._environment)
            )


def gfm_literal_url_candidates(literal: str) -> tuple[str, ...]:
    """Return raw href spellings after remark-gfm trailing-token trimming."""

    candidates: list[str] = []
    candidate = literal
    while candidate:
        if candidate not in candidates:
            candidates.append(candidate)
        entity_match = _GFM_TRAILING_NAMED_CHARACTER_REFERENCE.search(candidate)
        if entity_match is not None:
            entity = entity_match.group(0)
            if html.unescape(entity) != entity:
                candidate = candidate[: entity_match.start()]
                continue
        resource_start = _GFM_AUTOLINK_RESOURCE_START.search(candidate)
        if resource_start is not None:
            candidate = candidate[: resource_start.start()]
            continue
        trail_match = _GFM_AUTOLINK_TRAILING_PUNCTUATION.search(candidate)
        if trail_match is not None:
            base = candidate[: trail_match.start()]
            trail = trail_match.group(0)
            opening_parens = base.count("(")
            closing_parens = base.count(")")
            closing_index = trail.find(")")
            while closing_index >= 0 and opening_parens > closing_parens:
                base += trail[: closing_index + 1]
                trail = trail[closing_index + 1 :]
                closing_parens += 1
                closing_index = trail.find(")")
            if base != candidate:
                candidate = base
                continue
        if candidates[-1] != candidate:
            candidates.append(candidate)
            continue
        break
    return tuple(candidates)


def gfm_literal_source_spans_visible(
    markdown: str,
    spans: tuple[tuple[int, int], ...],
    *,
    tokens: Sequence[Token] | None = None,
    math_mask: bytes | bytearray | None = None,
) -> frozenset[int]:
    """Batch-probe exact GFM literal spans outside code, math, and links."""

    if math_mask is None:
        if tokens is None:
            tokens = (
                MarkdownIt("commonmark", {"html": True}).enable("table").parse(markdown)
            )
        math_mask = markdown_math_mask(markdown, tokens=tokens)
    eligible = tuple(
        (ordinal, start, end)
        for ordinal, (start, end) in enumerate(spans)
        if math_mask.find(b"\x01", start, end) < 0
    )
    if not eligible:
        return frozenset()
    if tokens is None:
        tokens = (
            MarkdownIt("commonmark", {"html": True}).enable("table").parse(markdown)
        )
    decoded_text = tuple(
        child.content
        for token in tokens
        if token.type == "inline"
        for child in token.children or ()
        if child.type == "text"
    )
    return _batch_visible_source_spans(
        markdown,
        eligible,
        decoded_text=decoded_text,
        exclude_all_links=True,
    )


def _batch_visible_source_spans(
    markdown: str,
    spans: tuple[tuple[int, int, int], ...],
    *,
    decoded_text: tuple[str, ...],
    exclude_all_links: bool,
) -> frozenset[int]:
    """Resolve position-bound source visibility with one parser probe."""

    if not spans:
        return frozenset()
    ordered = tuple(sorted(spans, key=lambda item: (item[1], item[2], item[0])))
    if any(
        start < 0
        or end <= start
        or end > len(markdown)
        or (ordinal and start < ordered[ordinal - 1][2])
        for ordinal, (_source_id, start, end) in enumerate(ordered)
    ):
        raise ValueError("source visibility spans must be bounded and disjoint")

    nonce = 1
    prefix = f"dtxwikiSourceContextProbe{nonce}x"
    while prefix in markdown or any(prefix in text for text in decoded_text):
        nonce += 1
        prefix = f"dtxwikiSourceContextProbe{nonce}x"

    pieces: list[str] = []
    cursor = 0
    for source_id, start, end in ordered:
        source = markdown[start:end]
        marker_text = f"{prefix}{source_id}End"
        casefolded_source = source.casefold()
        if casefolded_source.startswith(("http://", "https://")):
            # Preserve the URL parse shape.  The ``=`` keeps quoted attributes
            # valid HTML but makes an unquoted value invalid, matching the
            # remark-gfm text/autolink branch instead of MarkdownIt's more
            # permissive raw-HTML classification for the authored URL.
            scheme_end = source.index("://") + 3
            replacement = (
                f"{source[:scheme_end]}dtxwiki-source-probe.invalid/={marker_text}"
            )
        elif casefolded_source.startswith("www."):
            replacement = f"{source[:4]}dtxwiki-source-probe.invalid/={marker_text}"
        else:
            replacement = f":{marker_text}:"
        pieces.extend(
            (
                markdown[cursor:start],
                replacement,
            )
        )
        cursor = end
    pieces.append(markdown[cursor:])
    probe = "".join(pieces)
    marker = re.compile(rf"{re.escape(prefix)}(?P<source_id>\d+)End")

    visible: set[int] = set()
    for token in MarkdownIt("commonmark", {"html": True}).enable("table").parse(probe):
        if token.type != "inline":
            continue
        excluded_link_depth = 0
        for child in token.children or ():
            if child.type == "link_open" and (
                exclude_all_links or child.markup == "autolink"
            ):
                excluded_link_depth += 1
                continue
            if child.type == "link_close" and (
                exclude_all_links or child.markup == "autolink"
            ):
                excluded_link_depth = max(0, excluded_link_depth - 1)
                continue
            if child.type != "text" or excluded_link_depth:
                continue
            visible.update(
                int(match.group("source_id"))
                for match in marker.finditer(child.content)
            )
    return frozenset(visible)


def markdown_math_mask(
    markdown: str,
    *,
    tokens: Sequence[Token] | None = None,
    code_mask: bytes | bytearray | None = None,
) -> bytearray:
    """Mask remark-math dollar-delimited source before destination parsing."""

    if tokens is None:
        tokens = MarkdownIt("commonmark").enable("table").parse(markdown)
    masked = (
        markdown_code_mask(markdown, tokens=tokens)
        if code_mask is None
        else bytearray(code_mask)
    )
    line_offsets = markdown_line_offsets(markdown)
    container_ranges = tuple(
        (token.type, token.map[0], token.map[1])
        for token in tokens
        if token.type in {"blockquote_open", "list_item_open"} and token.map is not None
    )
    table_lines = {
        line
        for token in tokens
        if token.type == "table_open" and token.map is not None
        for line in range(token.map[0], token.map[1])
    }
    _mask_flow_math(
        markdown,
        masked,
        line_offsets=line_offsets,
        container_ranges=container_ranges,
        delimiters=_flow_math_delimiters(
            markdown,
            tokens=tokens,
            line_offsets=line_offsets,
            table_lines=table_lines,
        ),
    )

    # Math text cannot cross a CommonMark inline/block boundary.  Scanning each
    # inline token independently prevents unmatched dollars in sibling list
    # items, headings, HTML blocks, or paragraphs from hiding a live URL.
    inline_ranges = {
        (line_offsets[token.map[0]], line_offsets[token.map[1]])
        for token in tokens
        if token.type == "inline"
        and token.map is not None
        and not any(line in table_lines for line in range(token.map[0], token.map[1]))
    }
    inline_ranges.update(
        _gfm_table_cell_source_ranges(
            markdown,
            line_offsets=line_offsets,
            table_lines=table_lines,
            masked=masked,
        )
    )
    decoded_text = tuple(
        child.content
        for token in tokens
        if token.type == "inline"
        for child in token.children or ()
        if child.type == "text"
    )
    gfm_url_ranges = tuple(
        (match.start(), match.end())
        for match in GFM_AUTOLINK_LITERAL.finditer(markdown)
    )
    opener_visibility = _inline_delimiter_opener_visibility(
        markdown,
        delimiter="$",
        ranges=tuple(sorted(inline_ranges)),
        masked=masked,
        decoded_text=decoded_text,
        gfm_url_ranges=gfm_url_ranges,
    )
    for start, end in sorted(inline_ranges):
        _mask_inline_math(
            markdown,
            masked,
            start=start,
            end=end,
            opener_visibility=opener_visibility,
        )
    return masked


def _mask_flow_math(
    markdown: str,
    masked: bytearray,
    *,
    line_offsets: list[int],
    container_ranges: tuple[tuple[str, int, int], ...],
    delimiters: Mapping[int, int],
) -> None:
    line_count = len(line_offsets) - 1
    line_index = 0
    while line_index < line_count:
        line_end = line_offsets[line_index + 1]
        content_start = delimiters.get(line_index)
        if content_start is None or masked[content_start]:
            line_index += 1
            continue
        opening_end = content_start
        while opening_end < line_end and markdown[opening_end] == "$":
            opening_end += 1
        opening_size = opening_end - content_start
        metadata = markdown[opening_end:line_end].rstrip("\r\n")
        if opening_size < 2 or "$" in metadata:
            line_index += 1
            continue

        opening_containers = _flow_math_container_signature(
            line_index,
            container_ranges,
        )
        scope_end_line = min(
            (end for _kind, _start, end in opening_containers),
            default=line_count,
        )
        closing_line: int | None = None
        probe_line = line_index + 1
        while probe_line < scope_end_line:
            if (
                _flow_math_container_signature(probe_line, container_ranges)
                != opening_containers
            ):
                probe_line += 1
                continue
            probe_end = line_offsets[probe_line + 1]
            closing_start = delimiters.get(probe_line)
            if closing_start is not None and not masked[closing_start]:
                closing_end = closing_start
                while closing_end < probe_end and markdown[closing_end] == "$":
                    closing_end += 1
                if (
                    closing_end - closing_start >= opening_size
                    and not markdown[closing_end:probe_end].strip()
                ):
                    closing_line = probe_line
                    break
            probe_line += 1

        after_math_line = (
            closing_line + 1 if closing_line is not None else scope_end_line
        )
        math_end = line_offsets[after_math_line]
        masked[content_start:math_end] = b"\x01" * (math_end - content_start)
        line_index = max(line_index + 1, after_math_line)


def _flow_math_delimiters(
    markdown: str,
    *,
    tokens: Iterable[object],
    line_offsets: list[int],
    table_lines: set[int],
) -> dict[int, int]:
    """Map remark-math flow fences back to their exact source offsets.

    MarkdownIt's inline token content has already removed CommonMark container
    prefixes using virtual-column rules.  Using that view avoids guessing how
    tabs, long ordered-list markers, and nested blockquote/list indentation map
    to a raw line.  HTML, code, and GFM table blocks have no eligible inline
    token here, matching the renderer's flow-math boundaries.
    """

    delimiters: dict[int, int] = {}
    for token in tokens:
        token_type = getattr(token, "type", None)
        token_map = getattr(token, "map", None)
        if token_type != "inline" or token_map is None:
            continue
        first_line, after_last_line = token_map
        if any(line in table_lines for line in range(first_line, after_last_line)):
            continue
        logical_lines = getattr(token, "content", "").split("\n")
        if len(logical_lines) != after_last_line - first_line:
            # Setext headings and extension-owned constructs can map multiple
            # source lines to a different inline shape.  They cannot safely be
            # treated as remark-math flow fences.
            continue
        for line_index, logical_line in zip(
            range(first_line, after_last_line),
            logical_lines,
            strict=True,
        ):
            logical_start = _flow_math_logical_start(logical_line)
            if logical_start is None:
                continue
            line_start = line_offsets[line_index]
            line_end = line_offsets[line_index + 1]
            source_start = markdown.find("$", line_start, line_end)
            if source_start < 0:
                continue
            logical_run_end = logical_start
            while (
                logical_run_end < len(logical_line)
                and logical_line[logical_run_end] == "$"
            ):
                logical_run_end += 1
            source_run_end = source_start
            while source_run_end < line_end and markdown[source_run_end] == "$":
                source_run_end += 1
            if source_run_end - source_start != logical_run_end - logical_start:
                continue
            delimiters[line_index] = source_start
    return delimiters


def _flow_math_logical_start(line: str) -> int | None:
    cursor = 0
    column = 0
    while cursor < len(line) and line[cursor] in " \t":
        if line[cursor] == "\t":
            column += 4 - (column % 4)
        else:
            column += 1
        if column > 3:
            return None
        cursor += 1
    return cursor if cursor < len(line) and line[cursor] == "$" else None


def _gfm_table_cell_source_ranges(
    markdown: str,
    *,
    line_offsets: list[int],
    table_lines: set[int],
    masked: bytearray,
) -> set[tuple[int, int]]:
    ranges: set[tuple[int, int]] = set()
    for line_index in table_lines:
        line_start = line_offsets[line_index]
        line_end = line_offsets[line_index + 1]
        content_end = line_end
        while content_end > line_start and markdown[content_end - 1] in "\r\n":
            content_end -= 1
        separators = [
            index
            for index in range(line_start, content_end)
            if markdown[index] == "|"
            and not masked[index]
            and not is_markdown_escaped(markdown, index)
        ]
        boundaries = (line_start - 1, *separators, content_end)
        for left, right in zip(boundaries, boundaries[1:], strict=False):
            start = left + 1
            if start < right:
                ranges.add((start, right))
    return ranges


def _flow_math_container_signature(
    line_index: int,
    container_ranges: tuple[tuple[str, int, int], ...],
) -> tuple[tuple[str, int, int], ...]:
    return tuple(
        container
        for container in container_ranges
        if container[1] <= line_index < container[2]
    )


def _mask_inline_math(
    markdown: str,
    masked: bytearray,
    *,
    start: int,
    end: int,
    opener_visibility: dict[int, bool],
) -> None:
    cursor = start
    while cursor < end:
        if (
            masked[cursor]
            or markdown[cursor] != "$"
            or is_markdown_escaped(markdown, cursor)
        ):
            cursor += 1
            continue
        run_end = cursor + 1
        while run_end < end and markdown[run_end] == "$":
            run_end += 1
        if not opener_visibility.get(cursor, False):
            cursor = run_end
            continue
        delimiter = markdown[cursor:run_end]
        search = run_end
        closing = -1
        while search < end:
            found = markdown.find(delimiter, search, end)
            if found < 0:
                break
            before_same = found > start and markdown[found - 1] == "$"
            after_same = (
                found + len(delimiter) < end and markdown[found + len(delimiter)] == "$"
            )
            if not masked[found] and not before_same and not after_same:
                closing = found
                break
            search = found + 1
        if closing < 0:
            cursor = run_end
            continue
        math_end = closing + len(delimiter)
        masked[cursor:math_end] = b"\x01" * (math_end - cursor)
        cursor = math_end


def _inline_delimiter_opener_visibility(
    markdown: str,
    *,
    delimiter: str,
    ranges: tuple[tuple[int, int], ...],
    masked: bytearray,
    decoded_text: tuple[str, ...],
    gfm_url_ranges: tuple[tuple[int, int], ...],
) -> dict[int, bool]:
    """Resolve every possible inline opener with one source-context parse."""

    indices: list[int] = []
    for start, end in ranges:
        cursor = markdown.find(delimiter, start, end)
        while cursor >= 0:
            if not masked[cursor] and not is_markdown_escaped(markdown, cursor):
                indices.append(cursor)
            cursor = markdown.find(delimiter, cursor + 1, end)
    ordered_indices = tuple(sorted(set(indices)))

    # A dollar in a GFM literal URL belongs to that link when no math construct
    # is already open.  Closing delimiters are intentionally not subject to
    # this check: once math opens, its tokenizer consumes link/HTML punctuation
    # as ordinary math data until an exact closing run.
    eligible: list[tuple[int, int, int]] = []
    url_cursor = 0
    for index in ordered_indices:
        while (
            url_cursor < len(gfm_url_ranges) and gfm_url_ranges[url_cursor][1] <= index
        ):
            url_cursor += 1
        if (
            url_cursor < len(gfm_url_ranges)
            and gfm_url_ranges[url_cursor][0] <= index < gfm_url_ranges[url_cursor][1]
        ):
            continue
        eligible.append((index, index, index + 1))

    visible = _batch_visible_source_spans(
        markdown,
        tuple(eligible),
        decoded_text=decoded_text,
        exclude_all_links=False,
    )
    return {index: index in visible for index in ordered_indices}


def markdown_line_offsets(markdown: str) -> list[int]:
    offsets = [0]
    # MarkdownIt treats CRLF, lone CR, and LF as logical line endings. Preserve
    # raw character offsets while counting the same lines so token ``map``
    # indices cannot address a different source-line table.
    offsets.extend(match.end() for match in re.finditer(r"\r\n|\r|\n", markdown))
    if offsets[-1] != len(markdown):
        offsets.append(len(markdown))
    return offsets


def visible_markdown_projection(markdown: str) -> str:
    """Preserve offsets/newlines while hiding code and remark-math payloads."""

    masked = markdown_math_mask(markdown)
    return "".join(
        char if not masked[index] or char in "\r\n" else " "
        for index, char in enumerate(markdown)
    )


def rendered_page_body(markdown: str) -> tuple[str, int]:
    """Mirror the page renderer's known-key frontmatter stripping contract."""

    lines = _crlf_lines_keepends(markdown)
    first_line = ecmascript_trim(lines[0]) if lines else ""
    if len(lines) < 3 or first_line != "---":
        return markdown, 0

    closing_index: int | None = None
    for index, line in enumerate(lines[1:], start=1):
        if ecmascript_trim(line) in {"---", "..."}:
            closing_index = index
            break
    if closing_index is None:
        return markdown, 0

    has_known_key = any(
        (match := _PAGE_FRONTMATTER_KEY_VALUE.match(line.rstrip("\r\n"))) is not None
        and match.group(1) in _PAGE_FRONTMATTER_KEYS
        for line in lines[1:closing_index]
    )
    if not has_known_key:
        return markdown, 0

    body_start = sum(len(line) for line in lines[: closing_index + 1])
    if markdown.startswith("\r\n", body_start):
        body_start += 2
    elif body_start < len(markdown) and markdown[body_start] in "\r\n":
        body_start += 1
    return markdown[body_start:], body_start


def ecmascript_trim(value: str) -> str:
    """Match JavaScript ``String.prototype.trim`` exactly.

    Python's default ``str.strip`` additionally removes controls such as NEL
    (U+0085) and U+001C..U+001F.  Treating those as frontmatter padding would
    let the backend hide text that the React renderer keeps visible.
    """

    return value.strip(_ECMASCRIPT_WHITESPACE)


def _crlf_lines_keepends(source: str) -> list[str]:
    """Split exactly like the frontend's CRLF/CR normalization plus LF split."""

    lines: list[str] = []
    start = 0
    cursor = 0
    while cursor < len(source):
        if source[cursor] == "\r":
            end = cursor + 2 if source.startswith("\r\n", cursor) else cursor + 1
            lines.append(source[start:end])
            start = end
            cursor = end
            continue
        if source[cursor] == "\n":
            end = cursor + 1
            lines.append(source[start:end])
            start = end
        cursor += 1
    lines.append(source[start:])
    return lines


def markdown_code_mask(
    markdown: str, *, tokens: Sequence[Token] | None = None
) -> bytearray:
    masked = bytearray(len(markdown))
    line_offsets = markdown_line_offsets(markdown)
    if tokens is None:
        tokens = MarkdownIt("commonmark").enable("table").parse(markdown)
    for token in tokens:
        if token.type not in {"code_block", "fence"} or token.map is None:
            continue
        first_line, after_last_line = token.map
        start = line_offsets[first_line]
        end = line_offsets[after_last_line]
        masked[start:end] = b"\x01" * (end - start)

    table_lines = {
        line
        for token in tokens
        if token.type == "table_open" and token.map is not None
        for line in range(token.map[0], token.map[1])
    }
    inline_ranges = {
        (line_offsets[token.map[0]], line_offsets[token.map[1]])
        for token in tokens
        if token.type == "inline"
        and token.map is not None
        and not any(line in table_lines for line in range(token.map[0], token.map[1]))
    }
    inline_ranges.update(
        _gfm_table_cell_source_ranges(
            markdown,
            line_offsets=line_offsets,
            table_lines=table_lines,
            masked=masked,
        )
    )
    decoded_text = tuple(
        child.content
        for token in tokens
        if token.type == "inline"
        for child in token.children or ()
        if child.type == "text"
    )
    gfm_url_ranges = tuple(
        (match.start(), match.end())
        for match in GFM_AUTOLINK_LITERAL.finditer(markdown)
    )
    opener_visibility = _inline_delimiter_opener_visibility(
        markdown,
        delimiter="`",
        ranges=tuple(sorted(inline_ranges)),
        masked=masked,
        decoded_text=decoded_text,
        gfm_url_ranges=gfm_url_ranges,
    )
    for start, end in sorted(inline_ranges):
        _mask_inline_code(
            markdown,
            masked,
            start=start,
            end=end,
            opener_visibility=opener_visibility,
        )
    return masked


def _mask_inline_code(
    markdown: str,
    masked: bytearray,
    *,
    start: int,
    end: int,
    opener_visibility: dict[int, bool],
) -> None:
    cursor = start
    while cursor < end:
        if (
            masked[cursor]
            or markdown[cursor] != "`"
            or is_markdown_escaped(markdown, cursor)
        ):
            cursor += 1
            continue
        run_end = cursor + 1
        while run_end < end and markdown[run_end] == "`":
            run_end += 1
        if not opener_visibility.get(cursor, False):
            cursor = run_end
            continue
        run = markdown[cursor:run_end]
        search = run_end
        closing = -1
        while search < end:
            found = markdown.find(run, search, end)
            if found < 0:
                break
            before_same = found > start and markdown[found - 1] == "`"
            after_same = found + len(run) < end and markdown[found + len(run)] == "`"
            if not masked[found] and not before_same and not after_same:
                closing = found
                break
            search = found + 1
        if closing < 0:
            cursor = run_end
            continue
        code_end = closing + len(run)
        masked[cursor:code_end] = b"\x01" * (code_end - cursor)
        cursor = code_end


def is_markdown_escaped(source: str, index: int) -> bool:
    slashes = 0
    cursor = index - 1
    while cursor >= 0 and source[cursor] == "\\":
        slashes += 1
        cursor -= 1
    return slashes % 2 == 1
