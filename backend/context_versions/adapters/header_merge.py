"""Merge a page's YAML header key by key and its body as text."""

from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from typing import Any

from backend.context_versions.domain import TextConflict, TextMergeResult
from backend.context_versions.ports import TextMerger
from backend.utils.frontmatter_header import (
    header_comments,
    header_span,
    plain_header,
    read_header,
)

# Their values merge as page metadata, which the prepared header then states.
_PAGE_METADATA_KEYS = {"title", "type", "tags", "aliases"}


@dataclass(frozen=True)
class _Document:
    """``head``: everything up to and including the closing delimiter line."""

    head: str = ""
    body: str = ""
    opening: str = ""
    closing: str = ""
    # Each key's own lines, with the comments that follow it; the comments
    # above the first key are under None. The whole is None when the header
    # cannot be read.
    keys: dict[str | None, str] | None = None
    values: dict[str, Any] = field(default_factory=dict)


def _split(markdown: str) -> _Document:
    span = header_span(markdown)
    if span is None:
        return _Document(body=markdown, keys={None: ""})
    start, end, body = span
    text = markdown[start:end]
    header = read_header(text)
    keys = None
    opening = markdown[:start]
    # An edit gives a header in an unusual form one key per line. Compare all
    # sides in that form, or every key would look changed.
    plain = plain_header(text)
    if plain is not None:
        text, header = plain, read_header(plain)
        starts = [
            max(text.rfind("\n", 0, entry.start), text.rfind("\r", 0, entry.start)) + 1
            for entry in header.entries
        ]
        ends = [*starts, len(text)]
        keys = {None: text[: ends[0]]} | {
            entry.key: text[first:last]
            for entry, first, last in zip(header.entries, starts, ends[1:], strict=True)
        }
    closing = markdown[end:body]
    # A page can end at its closing delimiter; a body cannot follow on it.
    if not closing.endswith(("\n", "\r")):
        closing += "\n"
    return _Document(
        markdown[:end] + closing,
        markdown[body:],
        opening,
        closing,
        keys,
        header.values,
    )


class HeaderTextMerge:
    """Two changes to different keys never conflict; a header has no "both"."""

    def __init__(self, body_merger: TextMerger) -> None:
        self.body_merger = body_merger

    def merge(
        self, base: str, ours: str, theirs: str, *, prefer_ours: bool
    ) -> TextMergeResult:
        old, mine, other = _split(base), _split(ours), _split(theirs)
        if not mine.head and not other.head:
            return self.body_merger.merge(base, ours, theirs, prefer_ours=prefer_ours)
        head, conflicts = _merge_heads(old, mine, other, prefer_ours)
        body = self.body_merger.merge(
            old.body, mine.body, other.body, prefer_ours=prefer_ours
        )
        shift = len(head)
        moved = tuple(
            replace(
                item,
                keep_both_start=item.keep_both_start + shift,
                keep_both_end=item.keep_both_end + shift,
                latest_start=item.latest_start + shift,
                latest_end=item.latest_end + shift,
            )
            for item in body.conflicts
        )
        return TextMergeResult(
            None if conflicts or body.clean is None else head + body.clean,
            head + body.keep_both,
            head + body.latest,
            (*conflicts, *moved),
        )


def _merge_heads(
    old: _Document, mine: _Document, other: _Document, prefer_ours: bool
) -> tuple[str, tuple[TextConflict, ...]]:
    if mine.head == other.head or other.head == old.head:
        return mine.head, ()
    if mine.head == old.head:
        return other.head, ()
    latest = mine if prefer_ours else other
    if None not in (old.keys, mine.keys, other.keys):
        merged = _merge_keys(old, mine, other, prefer_ours)
        if merged is not None:
            return merged
    # The whole header is one value when it cannot be merged by key.
    conflict = TextConflict(
        mine.head, other.head, 0, len(latest.head), 0, len(latest.head)
    )
    return latest.head, (conflict,)


def _merge_keys(
    old: _Document, mine: _Document, other: _Document, prefer_ours: bool
) -> tuple[str, tuple[TextConflict, ...]] | None:
    base, ours, theirs = old.keys or {}, mine.keys or {}, other.keys or {}
    frame = mine if mine.head else other
    # Keys only they have follow the key they were written after.
    after: dict[str | None, list[str | None]] = {}
    before = None
    for key in theirs:
        if key is None or key in ours:
            before = key
        else:
            after.setdefault(before, []).append(key)
    order = [key for own in ours for key in (own, *after.get(own, ()))]
    parts = [frame.opening]
    offset = len(frame.opening)
    conflicts = []
    values: dict[str | None, Any] = {}
    for key in order:
        left, right, was = ours.get(key), theirs.get(key), base.get(key)
        if left == right or right == was:
            chosen = left
        elif left == was:
            chosen = right
        else:
            chosen = left if prefer_ours else right
            # Page metadata settles these values, but not their comments.
            notes = header_comments(left or ""), header_comments(right or "")
            is_list = isinstance(mine.values.get(key), list) or isinstance(
                other.values.get(key), list
            )
            if (
                key not in _PAGE_METADATA_KEYS
                or notes[0] != notes[1]
                # Which entry a comment speaks of can have changed.
                or (is_list and notes[0])
            ):
                end = offset + len(chosen or "")
                conflicts.append(
                    TextConflict(left or "", right or "", offset, end, offset, end)
                )
            elif chosen is None:
                chosen = left or right
        if chosen and key is not None:
            values[key] = (mine if chosen == left else other).values.get(key)
        parts.append(chosen or "")
        offset += len(chosen or "")
    head = "".join((*parts, frame.closing))
    # A key can take its value from another one through an anchor, so the
    # result must still say what the side each line came from said.
    result = _split(head)
    if result.head != head or result.keys is None:
        return None
    if json.dumps(result.values, sort_keys=True) != json.dumps(values, sort_keys=True):
        return None
    return head, tuple(conflicts)
