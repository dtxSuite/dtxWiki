"""Markdown rendering for workspace index entries."""

import re

from backend.domain.index_refs import (
    IndexRef as IndexRef,
)
from backend.domain.index_refs import (
    IndexRefKind as IndexRefKind,
)
from backend.domain.index_refs import (
    format_index_ref as format_index_ref,
)
from backend.domain.index_refs import (
    parse_index_ref as parse_index_ref,
)

_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")
_TITLE_SYNTAX = re.compile(r"([\\\[\]`<])")


def index_line(ref: str, title: str, *, suffix: str = "", summary: str = "") -> str:
    """One index entry that starts with its scoped ref as a Markdown link.

    Titles and summaries are untrusted one-line text. Escaping the title keeps
    it inside the link text, so the line's leading link is always the system
    ref. The summary follows that link and is left as written.
    """
    if parse_index_ref(ref) is None:
        raise ValueError("Index links require an exact system index ref")
    line = f"- [{title_text(title)}]({ref}){suffix}"
    summary = one_line(summary)
    return f"{line} — {summary}" if summary else line


def one_line(text: str) -> str:
    """Untrusted text as one line: controls and line breaks become spaces."""
    return " ".join(_CONTROL.sub(" ", text).split())


def title_text(text: str) -> str:
    """One line whose ``\\ [ ] ` <`` cannot open a link, code span or HTML."""
    return _TITLE_SYNTAX.sub(r"\\\1", one_line(text))
