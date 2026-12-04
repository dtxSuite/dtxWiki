"""MCP-specific read shapes, independent of REST and retriever identities."""

from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.schemas.context_drafts import ContextDraftInfo
from backend.schemas.read import GuidePayload, SearchPayload
from backend.spi.types import SearchMatchReason, SearchResultType, SearchVersionStatus


class MCPRankedResult(BaseModel):
    id: UUID
    type: SearchResultType
    title: str
    snippet: str
    score: float
    citation_available: bool
    stale: bool = Field(default=False, deprecated=True)
    archived: bool = False
    summary: str | None = None
    location: list[str] | None = None
    concept_type: str | None = None
    version_id: UUID | None = None
    version_status: SearchVersionStatus | None = None
    draft: ContextDraftInfo | None = None
    heading_path: list[str] | None = None
    section_id: str | None = None
    source_ref: dict[str, str] | None = None
    match_reason: SearchMatchReason | None = None
    matched_name: str | None = None
    entity_ref: dict[str, str] | None = None
    stable_url: str | None = None
    link_markdown: str | None = None
    model_config = ConfigDict(extra="forbid")


class MCPSearchPayload(SearchPayload):
    ranked_results: list[MCPRankedResult]

    @model_validator(mode="before")
    @classmethod
    def _model_data(cls, value):
        return value.model_dump() if isinstance(value, BaseModel) else value


class MCPHotConceptEntry(BaseModel):
    kind: str
    id: UUID
    title: str
    stable_url: str | None = None
    score: int
    model_config = ConfigDict(extra="forbid")


class MCPGuidePayload(GuidePayload):
    workspace_summary: dict[str, Any] = Field(
        description=(
            "Workspace summary for the requested detail level, including "
            "public_base_url (the server's public origin, or null if unavailable)."
        ),
    )
    hot_concepts: list[MCPHotConceptEntry] = Field(default_factory=list)
