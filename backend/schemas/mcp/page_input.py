"""One MCP page-locator syntax; REST request types remain UUID-only."""

from typing import Annotated
from uuid import UUID

from pydantic import BeforeValidator, WithJsonSchema

from backend.services.context_links import MCP_PAGE_INPUT_PATTERN
from backend.services.index_refs import looks_like_index_ref, parse_index_ref


def validate_page_input(value: object) -> UUID | str:
    from backend.services.context_links import parse_page_input

    if not isinstance(value, (str, UUID)):
        raise ValueError("Expected a page UUID or /p/ page link")
    if isinstance(value, str) and len(value) > 512:
        raise ValueError("Page locator must be at most 512 characters")
    locator = parse_page_input(value)
    if locator.kind not in {"page_id", "stable_full", "stable_short"}:
        raise ValueError("Expected a Context page UUID or stable /p/ page URL")
    return locator.page_id if locator.kind == "page_id" else str(value)


MCPPageInput = Annotated[
    UUID | str,
    BeforeValidator(validate_page_input),
    WithJsonSchema(
        {
            "type": "string",
            "pattern": MCP_PAGE_INPUT_PATTERN,
            "minLength": 1,
            "maxLength": 512,
            "description": (
                "Context page UUID or relative /p/<workspace_id>/<page_id> "
                "or /p/<page_id> in this workspace."
            ),
        }
    ),
]


def validate_read_concept_path_input(value: object) -> str:
    if not isinstance(value, (str, UUID)):
        raise ValueError("Expected a Context page or Library lookup path")
    raw = str(value)
    if len(raw) > 512:
        raise ValueError("Page locator must be at most 512 characters")
    if looks_like_index_ref(raw):
        ref = parse_index_ref(raw)
        if ref is None or ref.kind not in {"context", "library"}:
            raise ValueError(
                "read_concept accepts exact dtxwiki://index/context/<id> or "
                "dtxwiki://index/library/<id> refs; pass folder refs to get_index.node."
            )
    elif raw.startswith("/workspaces/"):
        from backend.services.context_link_targets import (
            _parse_workspace_navigation_reference,
        )

        parsed = _parse_workspace_navigation_reference(raw)
        if parsed is None or parsed[:2] != ("library", "item"):
            raise ValueError("Expected a canonical Library item URL")
    else:
        validate_page_input(value)
    return raw


MCPReadConceptPathInput = Annotated[
    str,
    BeforeValidator(validate_read_concept_path_input),
    WithJsonSchema(
        {
            "type": "string",
            "minLength": 1,
            "maxLength": 512,
            "description": (
                "Exact dtxwiki://index/context/<id> or dtxwiki://index/library/<id> "
                "Markdown destination from get_index, unchanged with the same "
                "workspace_id. Also accepts a Context page UUID, relative /p/ "
                "page path, or Library /workspaces/<workspace_id>/library/items/"
                "<id> URL."
            ),
        }
    ),
]


def validate_typed_target(value: dict, *, type_field: str, id_field: str) -> dict:
    """Only Context pages accept page locators; other identities stay UUIDs."""
    value = dict(value)
    raw = value.get(id_field)
    if raw is not None:
        value[id_field] = (
            validate_page_input(raw)
            if value.get(type_field) == "context_page"
            else UUID(str(raw))
        )
    return value
