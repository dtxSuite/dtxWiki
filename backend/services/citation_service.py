"""Explicit bibliography commands shared by MCP and the web editor."""

from uuid import UUID, uuid4

from sqlalchemy.orm import Session

from backend.models.base import utc_now
from backend.models.context import ContextPageVersion
from backend.policy.mcp_scopes import has_required_scope
from backend.repositories.context_page_repo import get_page_by_id_for_update
from backend.repositories.context_visibility import PUBLISHED_CONTEXT_VERSION_STATUSES
from backend.repositories.db_write_intent import acquire_write_intent
from backend.repositories.workspace_scoped import get_in_workspace
from backend.schemas.context_write import (
    CiteRequest,
    CiteResult,
    ReferenceCommandResult,
)
from backend.schemas.page import DraftPlacement
from backend.services.actor_visible_read import (
    context_version_is_visible,
)
from backend.services.audit_service import AuditService
from backend.services.document_references import (
    ReferenceDeltaConflict,
    apply_reference_delta,
    document_references_hash,
    read_document_references,
)
from backend.services.mcp_write_idempotency import (
    execute_idempotent_write,
    request_fingerprint,
)
from backend.services.page_service import (
    PageService,
    _closed_context_draft_conflict,
    _context_combined_draft_conflict,
    _context_draft_closed_reason,
    _editing_revision_conflict,
    _is_closed_publication,
)
from backend.services.read_errors import (
    ReadNotFoundError,
    ReadValidationError,
    ScopeDeniedError,
)
from backend.spi.types import ActorContext


class CitationService:
    """Register chosen document IDs without finding or scoring other documents."""

    def __init__(
        self,
        audit_service: AuditService | None = None,
        *,
        self_origins: frozenset[str] | None = None,
    ) -> None:
        self.audit_service = audit_service or AuditService()
        self.self_origins = self_origins

    def cite(
        self,
        session: Session,
        workspace_id: UUID,
        request: CiteRequest,
        *,
        actor: ActorContext,
        page_service: PageService,
        include_references: bool = False,
    ) -> ReferenceCommandResult:
        if actor.workspace_id is not None and actor.workspace_id != workspace_id:
            raise ReadNotFoundError("context page not found")
        if actor.provenance != "browser_session" and not has_required_scope(
            actor, ("draft-write",)
        ):
            raise ScopeDeniedError("draft-write scope required")

        result_model = CiteResult if include_references else ReferenceCommandResult
        explicit_start = request.start_from_version_id is not None
        if explicit_start and request.start_from_version_id != request.version_id:
            raise ReadValidationError("start_from_version_id must match version_id")

        def execute() -> ReferenceCommandResult:
            page = get_page_by_id_for_update(session, request.page_id)
            if page is None or page.workspace_id != workspace_id:
                raise ReadNotFoundError("context page not found")
            session.refresh(page)
            if page.lifecycle_status == "archived":
                raise ReadNotFoundError("context page not found")
            base = get_in_workspace(
                session,
                ContextPageVersion,
                workspace_id=workspace_id,
                resource_id=request.version_id,
            )
            if base is None or base.page_id != page.id:
                raise ReadNotFoundError("context page version not found")
            # The lock, rather than a possibly long-lived identity map, pins
            # the exact revision whose registrations the caller could see.
            session.refresh(base)
            if not context_version_is_visible(base, actor):
                raise ReadNotFoundError("context page version not found")
            if combined := _context_combined_draft_conflict(
                session, base, explicit_start=explicit_start
            ):
                raise combined
            ended_reason = None
            if explicit_start and (
                base.version_status == "draft" or not base.commit_oid
            ):
                raise ReadValidationError("Draft starting points must be commits")
            if base.version_status != "draft" and not explicit_start:
                closed_reason = _context_draft_closed_reason(session, base)
                if not (
                    base.version_status in PUBLISHED_CONTEXT_VERSION_STATUSES
                    or closed_reason == "merged"
                    or _is_closed_publication(session, page, base, closed_reason)
                ):
                    raise _closed_context_draft_conflict(base, closed_reason)
                ended_reason = "merged" if closed_reason == "merged" else "published"
            if base.editing_revision != request.expected_editing_revision:
                raise _editing_revision_conflict(base)

            version = page_service._select_slot_destination(
                session, page, base, explicit_start=explicit_start
            )
            if version is not base:
                session.refresh(version)
            if not context_version_is_visible(version, actor):
                raise ReadNotFoundError("context page version not found")

            def start_draft():
                return page_service._start_draft_from_commit(
                    session,
                    page,
                    version,
                    actor_kind=actor.actor_kind,
                    actor_id=actor.actor_id,
                )

            destination_was_open = version.version_status == "draft"
            try:
                version, delta = apply_reference_delta(
                    session,
                    base=base,
                    version=version,
                    add=request.add,
                    remove=request.remove,
                    actor=actor,
                    self_origins=self.self_origins,
                    start_draft=None if destination_was_open else start_draft,
                )
            except ReferenceDeltaConflict as exc:
                raise _editing_revision_conflict(version) from exc
            except ValueError as exc:
                raise ReadValidationError(str(exc)) from exc
            changed = bool(delta["changed"])
            receipt_id = uuid4()
            audit_event_id = None
            if changed:
                version.editing_revision += 1
                version.last_saved_at = utc_now()
                page.updated_at = utc_now()
                from backend.services.context_draft_workflow import record_draft_save

                record_draft_save(
                    session,
                    page,
                    version,
                    actor_kind=actor.actor_kind,
                    actor_id=actor.actor_id,
                    reason="context_page.references.update",
                )
                event = self.audit_service.emit(
                    session=session,
                    workspace_id=workspace_id,
                    actor_kind=actor.actor_kind,
                    actor_id=actor.actor_id,
                    action="context_page.references.update",
                    target_kind="context_page",
                    target_id=page.id,
                    payload={
                        "version_id": str(version.id),
                        "editing_revision": version.editing_revision,
                        "receipt_id": str(receipt_id),
                        "added_count": len(delta["added"]),
                        "removed_count": len(delta["removed"]),
                        "actor_provenance": actor.provenance,
                    },
                )
                audit_event_id = event.id
            session.flush()
            placement = DraftPlacement(
                outcome=("joined" if destination_was_open else "started")
                if changed
                else "unchanged",
                version_no=version.version_no
                if version.version_status == "draft"
                else None,
                ended_reason=ended_reason,
            )
            return result_model(
                page_id=page.id,
                version_id=version.id,
                editing_revision=version.editing_revision,
                references_hash=document_references_hash(session, version),
                publication_state="draft" if changed else "unchanged",
                draft_placement=placement,
                receipt_id=receipt_id,
                audit_event_id=audit_event_id,
                # The receipt names changed registrations. Notes are authored
                # content and are read separately with the reference projection;
                # echoing 500 full notes would overwhelm a small MCP command.
                added=[
                    {key: value for key, value in ref.items() if key != "note"}
                    for ref in delta["added"]
                ],
                removed=delta["removed"],
                unchanged=[
                    {key: value for key, value in ref.items() if key != "note"}
                    for ref in delta["unchanged"]
                ],
                remaining_inline_occurrences=delta["remaining_inline_occurrences"],
                **(
                    {
                        "references": read_document_references(
                            session,
                            version=version,
                            actor=actor,
                            self_origins=self.self_origins,
                        )
                    }
                    if include_references
                    else {}
                ),
            )

        if not request.retry_only:
            # Cloning may copy attachment usage. Take media intent before the
            # idempotency workspace FK and the page lock.
            acquire_write_intent(session)
            page_service._lock_context_media_usage_intent(session, workspace_id)
        return execute_idempotent_write(
            session,
            workspace_id=workspace_id,
            actor_kind=actor.actor_kind,
            actor_id=actor.actor_id,
            tool_name="cite",
            idempotency_key=request.idempotency_key,
            fingerprint=request_fingerprint(
                request.model_dump(
                    mode="json",
                    exclude={"idempotency_key", "retry_only", "start_from_version_id"}
                    if not explicit_start
                    else {"idempotency_key", "retry_only"},
                )
            ),
            result_model=result_model,
            execute=execute,
            replay_transform=lambda result: result.model_copy(
                update={"replayed": True}
            ),
            retry_only=request.retry_only,
        )
