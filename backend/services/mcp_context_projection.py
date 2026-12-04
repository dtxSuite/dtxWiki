"""Project actor-visible service data onto the MCP Context-link contract."""

from uuid import UUID

from pydantic import BaseModel

from backend.app.settings import Settings, get_settings
from backend.policy.public_origin import resolve_public_origin
from backend.services.context_links import (
    escape_link_label,
    format_stable_url,
    link_markdown,
)
from backend.services.workspace_urls import (
    folder_url,
    library_item_url,
    workspace_path,
)


def configured_mcp_public_origin(settings: Settings | None) -> str | None:
    return resolve_public_origin((settings or get_settings()).public_base_url).origin


def page_links(workspace_id: UUID, page_id: UUID, title: str) -> dict[str, str]:
    return {
        "stable_url": format_stable_url(workspace_id, page_id),
        "link_markdown": link_markdown(workspace_id, page_id, title),
    }


def library_links(workspace_id: UUID, item_id: UUID, title: str) -> dict[str, str]:
    return _links(library_item_url(workspace_id, item_id), title)


def folder_links(workspace_id: UUID, node) -> dict[str, str]:
    """A section root opens its section; any other folder opens its route."""
    href = (
        f"{workspace_path(workspace_id)}/{node.section}"
        if node.parent_id is None
        else folder_url(workspace_id, node.section, node.id)
    )
    return _links(href, node.title)


def _links(href: str, title: str) -> dict[str, str]:
    label = escape_link_label(title)
    return {"stable_url": href, "link_markdown": f"[{label}]({href})"}


def _context_references(
    result: dict, workspace_id: UUID, fallback_page_id: UUID | None = None
) -> None:
    for field in ("source_ref", "entity_ref"):
        reference = result.get(field)
        if not isinstance(reference, dict):
            continue
        page_id = fallback_page_id
        if reference.get("kind") == "context_page":
            page_id = UUID(reference["id"])
        elif (
            reference.get("kind") == "content_chunk"
            and reference.get("document_kind") == "context_page"
        ):
            page_id = UUID(reference["document_id"])
        if page_id is None:
            continue
        result[field] = {
            key: item
            for key, item in reference.items()
            if key not in {"resource_uri", "link_markdown"}
        }
        result[field]["stable_url"] = format_stable_url(workspace_id, page_id)


def context_record(value: dict, workspace_id: UUID, page_id: UUID, title: str) -> dict:
    result = dict(value)
    result.pop("resource_uri", None)
    result.update(page_links(workspace_id, page_id, title))
    _context_references(result, workspace_id, page_id)
    return result


def search_payload(data: BaseModel, workspace_id: UUID) -> dict:
    result = data.model_dump(mode="json")
    for row in result["ranked_results"]:
        if row["type"] in {"context_page", "context_claim"}:
            page_id = (
                row["id"]
                if row["type"] == "context_page"
                else (row.get("source_ref") or {})["id"]
            )
            row.update(context_record(row, workspace_id, UUID(page_id), row["title"]))
        else:
            if row["type"] in {"library_item", "library_artifact"}:
                ref = row.get("entity_ref") or row.get("source_ref") or {}
                item_id = ref.get("document_id") or ref.get("id") or row["id"]
                row.update(
                    library_links(workspace_id, UUID(str(item_id)), row["title"])
                )
        _context_references(row, workspace_id)
    for row in result.get("nearest_candidates", []):
        if row.get("kind") == "context_page":
            row.update(context_record(row, workspace_id, UUID(row["id"]), row["title"]))
    return result


def guide_payload(
    data: BaseModel, workspace_id: UUID, *, public_base_url: str | None
) -> dict:
    result = data.model_dump(mode="json")
    result["workspace_summary"]["public_base_url"] = public_base_url
    for row in result["hot_concepts"]:
        if row["kind"] == "context_page":
            row["stable_url"] = format_stable_url(workspace_id, UUID(row["id"]))
    return result
