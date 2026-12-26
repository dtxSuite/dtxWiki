from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    field_serializer,
    field_validator,
    model_validator,
)

from backend.schemas.common import (
    ContextClosedReason,
    ContextHistoryStatus,
    DraftReviewReason,
    RESTConflictErrorBody,
    RESTResponseBase,
)
from backend.schemas.context_drafts import (
    ContextDraftAuthor,
    ContextDraftInfo,
    OpenDrafts,
)
from backend.schemas.context_ingress import ContextPageType
from backend.schemas.context_merge import (
    CONTENT_HASH_PATTERN,
    ContextMergeCandidate,
    ContextMergeReferenceLimit,
)
from backend.schemas.document_reference import ReferenceView
from backend.schemas.edit_receipt import EditReceipt
from backend.schemas.input_policy import InputRequest
from backend.schemas.read import (
    ContextLinkTarget,
    DiagramRendererView,
    PendingReviewInfo,
    PublishedVersionInfo,
    TreePathEntry,
    WikilinkTarget,
)
from backend.utils.page_frontmatter import DEFAULT_PAGE_TYPE

BODY_MD_MAX_LENGTH = 1_000_000

SLUG_PATTERN = r"^[a-z0-9]+(?:-[a-z0-9]+)*$"
PAGE_SLUG_PATTERN = r"^[\p{L}\p{N}-]+$"
PAGE_LIST_LIMIT_MAX = 100
PAGE_LIST_CURSOR_MAX_OFFSET = 10_000
PAGE_LIST_CURSOR_MAX_LENGTH = 512
PAGE_LIST_CURSOR_PATTERN = r"^[A-Za-z0-9_-]+={0,2}$"

# P8.5: the caller generates and holds this before the FIRST send, not on a
# retry -- there is no branch that executes because the field was omitted,
# unlike the MCP write tools' still-optional `idempotency_key` (P8.6 unifies
# those onto the same required contract later). Pattern/length match
# `backend.mcp.protocol.tool_descriptors.IDEMPOTENCY_KEY_FIELD` so a client
# can mint one key shape across Browser and MCP.
IDEMPOTENCY_KEY_PATTERN = r"^[A-Za-z0-9._:-]+$"
CONTEXT_COMMAND_IDEMPOTENCY_KEY_FIELD = Field(
    min_length=1,
    max_length=160,
    pattern=IDEMPOTENCY_KEY_PATTERN,
    description=(
        "24-hour retry key scoped to actor, workspace, and command. "
        "Generate and hold it before the first send."
    ),
)


class PageSummary(BaseModel):
    id: UUID
    slug: str
    title: str
    page_type: str = DEFAULT_PAGE_TYPE
    tags: list[str] = Field(default_factory=list)
    aliases: list[str] = Field(default_factory=list)
    # Nullable to match ContextPage.current_version_id (set after the first
    # ContextPageVersion insert). Page-service write paths always pair page
    # row creation with a version insert, but exposing the underlying nullable
    # contract here means a mid-creation read (or admin tooling) cannot 500
    # on schema validation.
    visible_version_id: UUID | None = None
    current_version_id: UUID | None = None
    current_published_version_id: UUID | None = None
    published_version_no: int | None = None
    # Describes the version represented by this row/payload. Optional for
    # backwards-compatible schema generation and hand-constructed summaries.
    version_status: str | None = None
    history_status: ContextHistoryStatus | None = None
    # history_status="closed" only: why the draft ended.
    closed_reason: ContextClosedReason | None = None
    combined_into_version_id: UUID | None = None
    # Set only with history_status="state_inconsistent": which invariant
    # failed, as stable codes.
    inconsistency_reasons: list[str] = Field(default_factory=list)
    graph_status: str | None = None
    is_visible_head: bool = False
    is_published_head: bool = False
    is_draft_head: bool = False
    is_alternative: bool = False
    is_discarded: bool = False
    updated_at: datetime
    content_hash: str = Field(pattern=CONTENT_HASH_PATTERN)
    # Whether the page is published to the unauthenticated public read surface
    # (T16). Exposed on the authenticated read/list payloads so the publish UI
    # can initialize/reconcile its toggle without probing the anonymous URL.
    is_public: bool = False

    model_config = ConfigDict(extra="forbid")


class DraftPlacement(BaseModel):
    outcome: Literal["joined", "started", "unchanged"]
    version_no: int | None = None
    ended_reason: Literal["published", "merged", "combined"] | None = None


class PagePayload(PageSummary):
    _draft_info: ContextDraftInfo | None = PrivateAttr(default=None)
    references: list[ReferenceView] = Field(default_factory=list)
    references_hash: str = Field(default="", pattern=r"^(?:[a-f0-9]{64})?$")
    # Explicit permalinks (`/p/{workspace_id}/{page_id}`) can open while a
    # different Workspace is selected. The authorized read response therefore
    # carries the owning Workspace identity so the client can switch before
    # resolving the page in that Workspace's Context tree. Public payloads do
    # not expose this field.
    workspace_id: UUID
    body_md: str
    version_id: UUID
    block_map_stale: bool = Field(
        default=False,
        description=(
            "Whether the stored block map is missing or differs from the body; "
            "a whole-body save rebuilds it."
        ),
    )
    # P2.4 conflict-check value: bumped on every save to this version row
    # (autosave/update, editing or draft alike), covering body + title + slug
    # + tags + aliases + private metadata + usage as one monotonic counter.
    # A caller staging the next save states the value it last saw as
    # `expected_editing_revision`; content_hash alone cannot catch a
    # metadata-only change (see PageUpdateRequest's docstring).
    editing_revision: int = 1
    parent_version_id: UUID | None = None
    parent_version_ids: list[UUID] = Field(default_factory=list)
    page_metadata: dict[str, Any] = Field(default_factory=dict)
    autosave_merged: bool = False
    draft_placement: DraftPlacement | None = None
    start_from_version_id: UUID | None = None
    bring_in_version_ids: list[UUID] = Field(default_factory=list)
    created_at: datetime
    change_set_id: UUID | None = None
    review_item_id: UUID | None = None
    superseded_review_count: int = 0
    # When this session last staged draft bytes, for the editor's "saved"
    # affordance only. `updated_at` keeps meaning the published/visible
    # instant, so the two must not be merged: an in-place autosave moves
    # page.updated_at but not the published version's created_at, and the
    # editor needs to show that a checkpoint landed even though the page's
    # visible timestamp did not move.
    draft_saved_at: datetime | None = None
    # Why this version is not published. Every draft carries at least one
    # stable reason, whether it is an everyday autosave, a workflow draft, or a
    # body with an objective format defect.
    publish_blocked_reasons: list[DraftReviewReason] = Field(default_factory=list)
    lint_report: dict[str, Any] = Field(
        default_factory=lambda: {"fixes": [], "findings": []},
        description="Save-time fixes and findings for the final stored body.",
    )
    # What the write that produced this payload changed. Set by the MCP edit
    # commands and read by their handlers; a private attribute, so the REST
    # payload stays unchanged. The command ledger retains it separately for
    # an identical receipt when an idempotent patch is replayed.
    _edit_receipt: EditReceipt | None = PrivateAttr(default=None)
    _metadata_overrides: list[dict] = PrivateAttr(default_factory=list)
    _replayed: bool = PrivateAttr(default=False)
    _placement_parent_node_id: UUID | None = PrivateAttr(default=None)
    _placement_changed: bool = PrivateAttr(default=False)
    # Whether the actor this payload was built for may submit this exact
    # version for review now. Private so MCP tool schemas stay unchanged; REST
    # exposes it as ``ContextPageDetail.can_submit_for_review``.
    _can_submit_for_review: bool = PrivateAttr(default=False)
    # Whether the stored placement in page_metadata is a pending move.
    # REST projects the node ID from that snapshot. Receipts retain only this
    # comparison result, which would change once the draft is published.
    _has_draft_destination: bool = PrivateAttr(default=False)


class PublicPagePayload(BaseModel):
    """The ONLY fields exposed by the unauthenticated public read endpoint
    (T16). A dedicated model that physically lacks every internal field —
    version ids, content hashes, change set / review ids, tags/aliases, actor
    identities, etc. — so no internal metadata can leak (security: this is NOT
    a filtered PagePayload). `id` is included (O-T16-2) to drive the
    logged-in→in-app redirect; the UUID grants no access on its own. The
    exposure scope is safe public policy state needed by the SPA to apply the
    crawler directive only to unlisted shares.
    """

    id: UUID
    slug: str
    title: str
    body_md: str
    updated_at: datetime
    exposure_scope: Literal["indexed_web", "unlisted_web"]
    link_targets: list[ContextLinkTarget] = Field(default_factory=list)
    references: list[ReferenceView] = Field(default_factory=list)
    diagrams: list[DiagramRendererView] = Field(default_factory=list)

    model_config = ConfigDict(extra="forbid")


class PublishPageRequest(BaseModel):
    is_public: bool
    acknowledge_public_exposure: bool = False
    expected_published_version_id: UUID | None = None

    model_config = ConfigDict(extra="forbid")


class PublishPageVersionRequest(InputRequest):
    result_body_md: str | None = Field(default=None, max_length=BODY_MD_MAX_LENGTH)
    result_page_metadata: "PageMetadataPatch | None" = None
    expected_editing_revision: int = Field(ge=1)
    expected_published_version_id: UUID | None
    result_hash: str = Field(pattern=CONTENT_HASH_PATTERN)
    on_conflict: Literal["keep_both", "latest"] | None = None
    idempotency_key: str = CONTEXT_COMMAND_IDEMPOTENCY_KEY_FIELD
    reason: str = Field(min_length=1)
    publish_despite_findings: bool = False
    # The content the caller staged and means to publish. A draft row is
    # mutable, so without this a concurrent session of the same author can
    # change the body between staging and publishing. Required: this model is
    # only bound by the external publish route, and an omitted hash is an
    # opt-out of the check it exists to perform. In-process callers (review
    # approval, PageService) publish a version they already hold under the
    # write lock and call PageService.publish_draft directly, which keeps its
    # own optional parameter -- they never construct this request model.
    expected_content_hash: str = Field(pattern=CONTENT_HASH_PATTERN)
    expected_references_hash: str | None = Field(
        default=None,
        pattern=CONTENT_HASH_PATTERN,
        description=("Required when a browser publishes an editing or draft version."),
    )
    expected_review_item_id: UUID | None = Field(
        default=None,
        description=(
            "The open review the caller showed for this draft, or null when it "
            "showed none. When sent, publication refuses with "
            "context_review_changed unless it is still the draft's latest open "
            "review (the one a publish approves)."
        ),
    )

    model_config = ConfigDict(extra="forbid")


class PageBacklink(BaseModel):
    id: UUID
    slug: str
    title: str
    updated_at: datetime
    occurrence_count: int = Field(ge=1)
    snippet: str | None = None

    model_config = ConfigDict(extra="forbid")


TAG_MAX_LENGTH = 48
TAGS_MAX_ITEMS = 32
ALIAS_MAX_LENGTH = 80
ALIASES_MAX_ITEMS = 32

# Maximum size of a single page body in bytes (UTF-8 chars).
# Beyond this clients see a 422 — protects the anchor resolver's distant-fuzzy
# scan (anchor_resolver.fuzzy_match with window=None) from DoS-grade scans on
# multi-megabyte pages, and bounds DB write / version_diff cost.
# 1 MB is generous for real markdown; raise only after re-checking the
# resolver and diff paths above.


def _check_tag_lengths(tags: list[str] | None) -> list[str] | None:
    if tags is None:
        return None
    for value in tags:
        if not isinstance(value, str):
            raise ValueError("tag must be a string")
        if len(value) > TAG_MAX_LENGTH:
            raise ValueError(
                f"tag too long: max {TAG_MAX_LENGTH} characters, got {len(value)}"
            )
    return tags


def _check_alias_lengths(aliases: list[str] | None) -> list[str] | None:
    if aliases is None:
        return None
    for value in aliases:
        if not isinstance(value, str):
            raise ValueError("alias must be a string")
        if len(value) > ALIAS_MAX_LENGTH:
            raise ValueError(
                f"alias too long: max {ALIAS_MAX_LENGTH} characters, got {len(value)}"
            )
    return aliases


class PageCreateRequest(InputRequest):
    workspace_slug: str = Field(min_length=1)
    # P2.3: omitting slug is page-first creation -- title defaults to "제목
    # 없음", slug to a fresh `p-{page_id}` (never a lookup key, so this never
    # upserts into an existing page), and an empty body is allowed. Naming a
    # slug keeps today's behavior: create if unused, else update that page
    # (PageService.write_page's existing slug-keyed contract, unchanged).
    slug: str | None = Field(
        default=None, min_length=1, max_length=64, pattern=PAGE_SLUG_PATTERN
    )
    title: str | None = Field(default=None, min_length=1)
    body_md: str = Field(default="", max_length=BODY_MD_MAX_LENGTH)
    page_type: ContextPageType | None = None
    tags: list[str] | None = Field(
        default=None,
        max_length=TAGS_MAX_ITEMS,
    )
    aliases: list[str] | None = Field(
        default=None,
        max_length=ALIASES_MAX_ITEMS,
    )
    placement_parent_node_id: UUID | None = None
    as_draft: bool = False

    model_config = ConfigDict(extra="forbid")

    @field_validator("tags")
    @classmethod
    def _validate_tag_items(cls, value: list[str] | None) -> list[str] | None:
        return _check_tag_lengths(value)

    @field_validator("aliases")
    @classmethod
    def _validate_alias_items(cls, value: list[str] | None) -> list[str] | None:
        return _check_alias_lengths(value)

    @model_validator(mode="after")
    def _require_title_and_body_for_named_slug(self) -> "PageCreateRequest":
        # Only page-first creation (no slug) gets the "제목 없음" / empty-body
        # defaults -- naming a slug is today's write_page upsert contract,
        # which has always required both.
        if self.slug is not None and (not self.title or not self.body_md):
            raise ValueError("title and body_md are required when slug is given")
        return self


class PageVersionEntry(BaseModel):
    version_id: UUID
    version_no: int
    parent_version_id: UUID | None = None
    version_status: str
    review_disposition: Literal["rejected", "pending", "approved", "none"] = "none"
    history_status: ContextHistoryStatus
    # history_status="closed" only: why the draft ended.
    closed_reason: ContextClosedReason | None = None
    combined_into_version_id: UUID | None = None
    graph_status: str
    actor_type: str
    actor_display_name: str | None = None
    created_at: datetime
    content_hash: str = Field(pattern=CONTENT_HASH_PATTERN)
    is_current: bool = False
    is_current_published: bool = False
    is_latest_draft: bool = False
    is_visible_head: bool = False
    review_status: str | None = None
    review_item_id: UUID | None = None
    is_published_head: bool = False
    is_draft_head: bool = False
    is_alternative: bool = False
    is_discarded: bool = False
    reconciliation_available: bool = False

    model_config = ConfigDict(extra="forbid")


class PageVersionDiff(BaseModel):
    references_before: list[ReferenceView] = Field(default_factory=list)
    references_after: list[ReferenceView] = Field(default_factory=list)
    baseline: Literal["version", "empty", "publish_result"] = "version"
    # baseline="publish_result" only: the merge the diff shows (the current
    # published version -> what publishing `to_version_id` would publish) and
    # the published version it was computed against, so a caller can tell it
    # still matches the merge preview it shows next to the publish button.
    merge_kind: Literal["fast_forward", "automatic_merge"] | None = None
    published_version_id: UUID | None = None
    # The save revision of `to_version_id` the diff read: a draft row changes
    # in place, so a caller can tell which revision of it was compared.
    editing_revision: int | None = None
    from_version_id: UUID | None = None
    to_version_id: UUID
    from_version_no: int
    to_version_no: int
    lines: list[str] = Field(default_factory=list)
    additions: int = Field(ge=0)
    deletions: int = Field(ge=0)
    metadata_changes: list[
        Literal["title", "tags", "aliases", "page_type", "placement", "references"]
    ] = Field(default_factory=list)

    model_config = ConfigDict(extra="forbid")


class PageInlineCommentAnchor(BaseModel):
    anchor_text: str = Field(min_length=1, max_length=2000)
    context_before: str = Field(default="", max_length=500)
    context_after: str = Field(default="", max_length=500)
    version_id: UUID
    char_offset_hint: int = Field(ge=0)

    model_config = ConfigDict(extra="forbid")


class PageInlineCommentResolved(BaseModel):
    char_offset: int | None = Field(..., ge=0)
    end_offset: int | None = Field(..., ge=0)
    status: Literal["exact", "fuzzy", "fuzzy_distant", "orphan"]
    resolved_text: str | None = Field(...)

    model_config = ConfigDict(extra="forbid")


class PageInlineComment(BaseModel):
    id: UUID
    page_id: UUID
    review_item_id: UUID
    change_set_id: UUID
    change_operation_id: UUID
    status: str
    risk_level: str
    note: str
    anchor: PageInlineCommentAnchor
    resolved: PageInlineCommentResolved
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(extra="forbid")


class PageUpdateRequest(InputRequest):
    title: str | None = Field(default=None, min_length=1)
    body_md: str = Field(min_length=1, max_length=BODY_MD_MAX_LENGTH)
    page_type: ContextPageType | None = None
    tags: list[str] | None = Field(
        default=None,
        max_length=TAGS_MAX_ITEMS,
    )
    aliases: list[str] | None = Field(
        default=None,
        max_length=ALIASES_MAX_ITEMS,
    )
    base_version_id: UUID
    base_content_hash: str = Field(pattern=CONTENT_HASH_PATTERN)
    # base_content_hash alone only covers the markdown body, so a save that
    # changes only title/tags/aliases/metadata does not move it -- a second,
    # stale caller whose body still matches would pass the hash check and
    # silently overwrite the metadata change. A caller that states the
    # editing_revision value it last saw closes that gap (see
    # ContextPageVersion.editing_revision's docstring); omitting it skips only
    # this narrower check, the base_version_id/base_content_hash check above
    # still applies.
    expected_editing_revision: int | None = Field(default=None, ge=1)
    destination_node_id: UUID | None = None
    start_from_version_id: UUID | None = Field(
        default=None,
        description="Continue the slot of this commit. Must match base_version_id.",
    )
    on_stale: Literal["conflict"] = "conflict"

    model_config = ConfigDict(extra="forbid")

    @field_validator("tags")
    @classmethod
    def _validate_tag_items(cls, value: list[str] | None) -> list[str] | None:
        return _check_tag_lengths(value)

    @field_validator("aliases")
    @classmethod
    def _validate_alias_items(cls, value: list[str] | None) -> list[str] | None:
        return _check_alias_lengths(value)


class DraftBaseSnapshot(BaseModel):
    body_md: str = Field(max_length=BODY_MD_MAX_LENGTH)
    page_metadata: dict[str, Any] = Field(default_factory=dict)

    model_config = ConfigDict(extra="forbid")


class PageAutosaveRequest(PageUpdateRequest):
    """Save the named shared draft using its revision and browser baseline."""

    base_version_id: UUID | None = None
    base_content_hash: str | None = Field(default=None, pattern=CONTENT_HASH_PATTERN)
    version_id: UUID
    session_version_id: UUID | None = None
    base_snapshot: DraftBaseSnapshot | None = None
    on_conflict: Literal["keep_both", "latest"] | None = None
    expected_editing_revision: int = Field(ge=1)
    start_from_version_id: UUID | None = Field(
        default=None,
        description="Continue the slot of this commit. Must match version_id.",
    )

    idempotency_key: str = CONTEXT_COMMAND_IDEMPOTENCY_KEY_FIELD
    # REST retains lookup-only retries; MCP uses get_operation_status instead.
    retry_only: bool = False


class UpdateContextEditRequest(InputRequest):
    """Save a whole body from an observed shared draft or commit."""

    title: str | None = Field(default=None, min_length=1)
    body_md: str = Field(min_length=1, max_length=BODY_MD_MAX_LENGTH)
    page_type: ContextPageType | None = None
    tags: list[str] | None = Field(default=None, max_length=TAGS_MAX_ITEMS)
    aliases: list[str] | None = Field(default=None, max_length=ALIASES_MAX_ITEMS)
    # Binds the save to the editing row the caller read. The revision alone
    # cannot say WHICH row that was: a draft closed since, and a
    # new one opened in its place, used to start from the same revisions.
    version_id: UUID = Field(
        description=(
            "The version_id from your last create/begin/update/patch response "
            "(or read_structure_map with that version_id). If that draft was "
            "published or merged since, the save continues the page's latest "
            "shared draft; if it was discarded or rejected, or the editing "
            "revision has changed, the call is a conflict and nothing is saved."
        ),
    )
    expected_editing_revision: int = Field(
        ge=1,
        description=(
            "The editing_revision from your last create/begin/update/patch "
            "response for this edit. Any other value is a conflict and nothing "
            "is saved; re-read the edit before trying again."
        ),
    )
    placement_parent_node_id: UUID | None = None
    start_from_version_id: UUID | None = Field(
        default=None,
        description="Pass the commit basis returned by begin, when present.",
    )
    idempotency_key: str = CONTEXT_COMMAND_IDEMPOTENCY_KEY_FIELD

    model_config = ConfigDict(extra="forbid")

    @field_validator("tags")
    @classmethod
    def _validate_tag_items(cls, value: list[str] | None) -> list[str] | None:
        return _check_tag_lengths(value)

    @field_validator("aliases")
    @classmethod
    def _validate_alias_items(cls, value: list[str] | None) -> list[str] | None:
        return _check_alias_lengths(value)


class MyContextEditSummary(BaseModel):
    """A shared draft the caller created or contributed to, without its body."""

    page_id: UUID
    version_id: UUID
    title: str
    slug: str
    base_version_id: UUID | None = None
    editing_revision: int = Field(ge=1)
    content_hash: str = Field(pattern=CONTENT_HASH_PATTERN)
    last_saved_at: datetime

    model_config = ConfigDict(extra="forbid")


class ListMyContextEditsResult(BaseModel):
    items: list[MyContextEditSummary] = Field(default_factory=list)
    next_cursor: str | None = None

    model_config = ConfigDict(extra="forbid")


class PageMetadataPatch(InputRequest):
    """Metadata-only subset shared by REST page writes and MCP context writes."""

    title: str | None = Field(default=None, min_length=1)
    page_type: ContextPageType | None = None
    tags: list[str] | None = Field(default=None, max_length=TAGS_MAX_ITEMS)
    aliases: list[str] | None = Field(default=None, max_length=ALIASES_MAX_ITEMS)
    placement_parent_node_id: UUID | None = None

    model_config = ConfigDict(extra="forbid")

    @field_validator("tags")
    @classmethod
    def _validate_tag_items(cls, value: list[str] | None) -> list[str] | None:
        return _check_tag_lengths(value)

    @field_validator("aliases")
    @classmethod
    def _validate_alias_items(cls, value: list[str] | None) -> list[str] | None:
        return _check_alias_lengths(value)


class PageRestoreRequest(BaseModel):
    version_id: UUID

    model_config = ConfigDict(extra="forbid")


class BeginContextEditCommand(BaseModel):
    """Read the shared draft or commit that will be the basis of the first write."""

    from_version_id: UUID | list[UUID] | None = Field(default=None, alias="from")
    on_conflict: Literal["keep_both", "latest"] | None = Field(
        default=None,
        description="Deprecated. Retained to replay saved begin receipts.",
        json_schema_extra={"deprecated": True},
    )
    base_version_id: UUID | None = None
    base_content_hash: str | None = None
    idempotency_key: str = CONTEXT_COMMAND_IDEMPOTENCY_KEY_FIELD

    model_config = ConfigDict(extra="forbid")


class BeginContextEditRequest(BeginContextEditCommand):
    __doc__ = BeginContextEditCommand.__doc__

    retry_only: bool = False


class SubmitContextEditCommand(InputRequest):
    version_id: UUID
    expected_editing_revision: int = Field(ge=1)
    reason: str = Field(default="author submitted for review", min_length=1)
    feedback_id: UUID | None = Field(
        default=None,
        description=(
            "The feedback item this request addresses. It is linked to the "
            "request and marked draft_created."
        ),
    )
    idempotency_key: str = CONTEXT_COMMAND_IDEMPOTENCY_KEY_FIELD

    model_config = ConfigDict(extra="forbid")


class SubmitContextEditRequest(SubmitContextEditCommand):
    retry_only: bool = False


class DiscardContextEditCommand(BaseModel):
    version_id: UUID
    idempotency_key: str = CONTEXT_COMMAND_IDEMPOTENCY_KEY_FIELD

    model_config = ConfigDict(extra="forbid")


class DiscardContextEditRequest(DiscardContextEditCommand):
    retry_only: bool = False


class DiscardContextEditResult(BaseModel):
    """P8.5: the idempotency ledger needs a durable `BaseModel` result to
    replay, so `discard_context_edit` returns this instead of `None`."""

    version_id: UUID
    page_archived: bool
    replayed: bool = False

    model_config = ConfigDict(extra="forbid")


class PageInlineCommentCreateRequest(InputRequest):
    note: str = Field(min_length=1, max_length=5000)
    anchor: PageInlineCommentAnchor

    model_config = ConfigDict(extra="forbid")

    @field_validator("note")
    @classmethod
    def note_must_not_be_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("note must not be blank")
        return stripped


class ContextPageCreateRequest(InputRequest):
    """Create a page with its first shared mutable draft."""

    title: str | None = Field(default=None, min_length=1)
    body_md: str = Field(default="", max_length=BODY_MD_MAX_LENGTH)
    page_type: ContextPageType | None = None
    tags: list[str] | None = Field(default=None, max_length=TAGS_MAX_ITEMS)
    aliases: list[str] | None = Field(default=None, max_length=ALIASES_MAX_ITEMS)
    placement_parent_node_id: UUID | None = None

    model_config = ConfigDict(extra="forbid")

    @field_validator("tags")
    @classmethod
    def _validate_tag_items(cls, value: list[str] | None) -> list[str] | None:
        return _check_tag_lengths(value)

    @field_validator("aliases")
    @classmethod
    def _validate_alias_items(cls, value: list[str] | None) -> list[str] | None:
        return _check_alias_lengths(value)


class ContextPageWriteDetail(PagePayload):
    """Existing common Context response fields, without draft discovery facts.

    Write commands preserve their original page fields and default enrichment
    values. Only a dedicated read computes the draft discovery metadata.
    """

    latest_draft_version_id: UUID | None = None
    can_submit_for_review: bool = Field(
        default=False,
        description=(
            "Whether the caller may submit this exact version for review now: "
            "an editable shared draft without an existing open review request."
        ),
    )
    published_version_info: PublishedVersionInfo | None = None
    tree_path: list[TreePathEntry] = Field(default_factory=list)
    parent_node_id: UUID | None = None
    draft_destination_node_id: UUID | None = Field(
        default=None,
        description=(
            "Saved draft destination when publishing would change placement. "
            "Null when the draft has no pending move or the version is not a draft."
        ),
    )
    children_count: int | None = Field(
        default=None,
        description="Direct child count; null until requested by the inspector.",
    )
    backlink_count: int | None = Field(
        default=None,
        description="Visible backlink count; null until requested by the inspector.",
    )
    wikilink_targets: list[WikilinkTarget] = Field(default_factory=list)
    link_targets: list[ContextLinkTarget] = Field(default_factory=list)

    warnings: list[str] = Field(
        default_factory=list,
        description=(
            "Legacy field, not computed by the canonical detail read. Request "
            "inspector section=summary for the displayed version's warnings."
        ),
    )
    pending_draft_version_id: UUID | None = None
    pending_draft_warnings: list[str] = Field(
        default_factory=list,
        deprecated=True,
        description=(
            "Deprecated compatibility field; always empty. Pending review state "
            "is provided by pending_review and pending_draft_version_id."
        ),
    )
    pending_review: PendingReviewInfo | None = None
    reconciliation_pending_count: int = Field(default=0, ge=0)
    reconciliation_pending_count_truncated: bool = False
    next_reconciliation_version_id: UUID | None = None
    reconciliation_available: bool = False


class ContextPageDetail(ContextPageWriteDetail):
    """Read-only Context detail with facts about the selected and open drafts."""

    draft: ContextDraftInfo | None = None
    open_drafts: OpenDrafts = Field(default_factory=OpenDrafts)
    open_review_count: int = Field(default=0, ge=0)


class ContextMergeSideMetadata(BaseModel):
    title: str
    page_type: str
    placement_parent_node_id: UUID | None

    model_config = ConfigDict(extra="forbid")


class ContextMergeSide(BaseModel):
    version_id: UUID
    saved_by: ContextDraftAuthor | None
    last_saved_at: datetime | None
    metadata: ContextMergeSideMetadata

    model_config = ConfigDict(extra="forbid")


class ContextMergeSides(BaseModel):
    ours: ContextMergeSide
    theirs: ContextMergeSide

    model_config = ConfigDict(extra="forbid")


class ContextBringInPreview(BaseModel):
    mode: Literal["unchanged", "bring_in", "combine"]
    target_version_id: UUID | None = None
    destination_version_id: UUID | None = None
    destination_version_no: int | None = None
    destination_editing_revision: int | None = None
    source_open_review_count: int = 0
    destination_open_review_count: int = 0
    confirmation_hash: str | None = Field(default=None, pattern=CONTENT_HASH_PATTERN)
    matches_target: bool = False

    model_config = ConfigDict(extra="forbid")


class ContextCombineDiffLine(BaseModel):
    side: Literal["before", "after"]
    line: int = Field(ge=1)
    column: int = Field(ge=1, description="One-based Unicode code-point offset.")
    text: str

    model_config = ConfigDict(extra="forbid")


class ContextCombineDiff(BaseModel):
    result_hash: str | None = Field(pattern=CONTENT_HASH_PATTERN)
    granularity: Literal["line", "range"]
    body_changed: bool
    metadata_changes: list[str]
    references_changed: bool
    lines: list[ContextCombineDiffLine]
    next_cursor: str | None

    model_config = ConfigDict(extra="forbid")


class ContextMergePreviewData(BaseModel):
    page_id: UUID
    version_id: UUID
    content_hash: str = Field(description="Content hash of version_id.")
    references_hash: str = Field(description="Document references hash of version_id.")
    editing_revision: int
    published_version_id: UUID | None
    target_version_id: UUID | None
    parent_version_ids: list[UUID]
    kind: Literal["fast_forward", "automatic_merge", "conflict"]
    result: ContextMergeCandidate | None
    keep_both: ContextMergeCandidate | None
    latest: ContextMergeCandidate | None
    metadata_conflicts: list[str]
    base_conflicted: bool
    latest_side: Literal["ours", "theirs"]
    offset_unit: Literal["unicode_code_points"] = Field(
        description=(
            "Offsets are Unicode code points; when conflict_body_md is present "
            "the offsets index into it, otherwise into body_md."
        )
    )
    sides: ContextMergeSides | None
    bring_in: ContextBringInPreview | None = None
    reference_limit: ContextMergeReferenceLimit | None = None
    result_references: list[ReferenceView] | None = None
    combine_diff: ContextCombineDiff | None = None

    model_config = ConfigDict(extra="forbid")


class ContextMergeConflictBody(RESTConflictErrorBody):
    server_editing_revision: int
    server_snapshot: DraftBaseSnapshot
    merge_preview: ContextMergePreviewData

    @field_serializer("merge_preview")
    def serialize_merge_preview(self, preview: ContextMergePreviewData):
        # Keep required nullable fields while omitting unset candidate fields.
        return preview.model_dump(mode="json", exclude_unset=True)


class ContextMergePreviewResponse(RESTResponseBase):
    data: ContextMergePreviewData

    model_config = ConfigDict(extra="forbid")


class ContextDraftListResponse(RESTResponseBase):
    data: OpenDrafts

    model_config = ConfigDict(extra="forbid")


class ContextPageDetailResponse(RESTResponseBase):
    data: ContextPageDetail

    model_config = ConfigDict(extra="forbid")


class ContextPageWriteResponse(RESTResponseBase):
    data: ContextPageWriteDetail

    model_config = ConfigDict(extra="forbid")


class ContextPageInspector(BaseModel):
    page_id: UUID
    version_id: UUID
    section: Literal["summary", "backlinks"]
    warnings: list[str] = Field(default_factory=list)
    backlink_count: int | None = None
    children_count: int | None = None


class ContextPageInspectorResponse(RESTResponseBase):
    data: ContextPageInspector

    model_config = ConfigDict(extra="forbid")


class PublicPageResponse(RESTResponseBase):
    data: PublicPagePayload

    model_config = ConfigDict(extra="forbid")


class PageBacklinkListResponse(RESTResponseBase):
    data: list[PageBacklink]

    model_config = ConfigDict(extra="forbid")


class PageVersionListResponse(RESTResponseBase):
    data: list[PageVersionEntry]
    next_cursor: str | None = None

    model_config = ConfigDict(extra="forbid")


class PageVersionResponse(RESTResponseBase):
    data: PageVersionEntry

    model_config = ConfigDict(extra="forbid")


class PageVersionDiffResponse(RESTResponseBase):
    data: PageVersionDiff

    model_config = ConfigDict(extra="forbid")


class PageTagListResponse(RESTResponseBase):
    data: list[str] = Field(default_factory=list)
    # Types the workspace's pages use, most used first; `q` does not filter them.
    page_types: list[str] = Field(default_factory=list)

    model_config = ConfigDict(extra="forbid")


class PageInlineCommentResponse(RESTResponseBase):
    data: PageInlineComment

    model_config = ConfigDict(extra="forbid")


class PageInlineCommentListResponse(RESTResponseBase):
    data: list[PageInlineComment]

    model_config = ConfigDict(extra="forbid")


class ContextCombineDiffRequest(BaseModel):
    cursor: str | None = Field(
        default=None, max_length=64, pattern=r"^1\.[0-9]+\.[0-9]+\.[0-9]+$"
    )
    confirmation_hash: str | None = Field(default=None, pattern=CONTENT_HASH_PATTERN)
    result_hash: str | None = Field(default=None, pattern=CONTENT_HASH_PATTERN)

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def cursor_requires_pins(self):
        if self.cursor is not None and (
            self.confirmation_hash is None or self.result_hash is None
        ):
            raise ValueError("combine diff cursor requires both preview hashes")
        return self


class ContextMergePreviewRequest(BaseModel):
    version_id: UUID
    # Omitted: the current published version, as publication merges it.
    commit_version_id: UUID | None = None
    for_bring_in: bool = False
    start_from_version_id: UUID | None = None
    purpose: Literal["publish", "bring_in"] | None = Field(
        default=None,
        description=(
            "Selects the reference preview. Defaults to bring_in when "
            "commit_version_id is set and publish otherwise."
        ),
    )
    on_conflict: Literal["keep_both", "latest"] | None = None
    body_md: str | None = Field(default=None, max_length=BODY_MD_MAX_LENGTH)
    page_metadata: dict[str, Any] | None = None
    combine_diff: ContextCombineDiffRequest | None = None
    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def combine_diff_requires_bring_in(self):
        if self.combine_diff is not None and not self.for_bring_in:
            raise ValueError("combine_diff requires for_bring_in")
        return self


class BringInContextVersionRequest(InputRequest):
    version_id: UUID
    commit_version_id: UUID | None = None
    start_from_version_id: UUID | None = None
    expected_editing_revision: int = Field(ge=1)
    on_conflict: Literal["keep_both", "latest"] | None = None
    result_hash: str | None = Field(default=None, pattern=CONTENT_HASH_PATTERN)
    confirmation_hash: str | None = Field(default=None, pattern=CONTENT_HASH_PATTERN)
    result_body_md: str | None = Field(default=None, max_length=BODY_MD_MAX_LENGTH)
    result_page_metadata: PageMetadataPatch | None = None
    idempotency_key: str = CONTEXT_COMMAND_IDEMPOTENCY_KEY_FIELD
    retry_only: bool = False
    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def result_requires_commit_pin(self):
        if (
            self.result_hash is not None
            and self.commit_version_id is None
            and self.confirmation_hash is None
        ):
            raise ValueError(
                "result_hash requires commit_version_id or confirmation_hash"
            )
        return self
