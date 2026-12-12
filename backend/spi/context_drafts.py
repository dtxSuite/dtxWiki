"""Context draft metadata shared by search plugins and wire schemas."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from backend.domain.wire_contract import WIRE_EXPLICIT_FIELD


class ContextDraftAuthor(BaseModel):
    actor_kind: str
    actor_id: str
    display_name: str | None = None

    model_config = ConfigDict(extra="forbid")


class ContextDraftReview(BaseModel):
    id: UUID
    status: str

    model_config = ConfigDict(extra="forbid")


class ContextDraftInfo(BaseModel):
    author: ContextDraftAuthor
    parent_version_ids: list[UUID] = Field(default_factory=list)
    last_saved_at: datetime
    is_editing: bool
    review: ContextDraftReview | None = None
    is_behind: bool | None = Field(
        default=None,
        json_schema_extra=WIRE_EXPLICIT_FIELD,
        description=(
            "Whether the current published version is absent from this draft's "
            "ancestry; null for incomplete or cyclic ancestry."
        ),
    )

    model_config = ConfigDict(extra="forbid")
