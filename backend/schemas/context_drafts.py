"""Read-only Context draft lists for REST and MCP."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from backend.spi.context_drafts import (
    ContextDraftAuthor as ContextDraftAuthor,
)
from backend.spi.context_drafts import (
    ContextDraftInfo as ContextDraftInfo,
)
from backend.spi.context_drafts import (
    ContextDraftReview as ContextDraftReview,
)


class ContextDraftSummary(ContextDraftInfo):
    version_id: UUID
    version_no: int = Field(ge=1)
    version_status: Literal["draft"]
    is_mine: bool
    state: Literal["writing", "reviewing"]


class OpenDrafts(BaseModel):
    total: int = Field(default=0, ge=0)
    items: list[ContextDraftSummary] = Field(default_factory=list)
    next_cursor: str | None = None

    model_config = ConfigDict(extra="forbid")
