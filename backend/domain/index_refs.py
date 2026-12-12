"""Index refs: compact, system-internal targets in a get_index response.

``dtxwiki://index/<kind>/<uuid>`` names a target inside the workspace the
caller passed explicitly. It carries no workspace and is never a browser or
answer link; readers resolve it only within that workspace's scoped reads.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

IndexRefKind = Literal["folder", "context", "library", "agent"]

INDEX_REF_PREFIX = "dtxwiki://index/"
_INDEX_REF = re.compile(
    r"dtxwiki://index/(folder|context|library|agent)/"
    r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})"
)
PAGE_INPUT_REF_GUIDANCE = (
    "Index refs work only in read_concept (context/library) and get_index "
    "(folder). Extract the exact destination from the get_index Markdown "
    "link. For other page tools, pass the page UUID or read_concept's "
    "target_id/stable_url."
)


class IndexRefInputError(ValueError):
    """An index ref sent to a tool input that does not take one."""


@dataclass(frozen=True)
class IndexRef:
    kind: IndexRefKind
    target_id: UUID


def format_index_ref(kind: IndexRefKind, target_id: UUID | str) -> str:
    return f"{INDEX_REF_PREFIX}{kind}/{str(target_id).lower()}"


def parse_index_ref(value: object) -> IndexRef | None:
    """Exact form only: no trimming, decoding, case folding or extra parts."""
    if not isinstance(value, str):
        return None
    match = _INDEX_REF.fullmatch(value)
    if match is None:
        return None
    return IndexRef(match[1], UUID(match[2]))  # type: ignore[arg-type]


def looks_like_index_ref(value: object) -> bool:
    return isinstance(value, str) and value.startswith(INDEX_REF_PREFIX)
