"""The fixed preparation sequence for every authored Context body."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Literal

from backend.context_media.domain import validate_markdown_media_policy
from backend.domain.input_policy import (
    SHORT_TEXT_SPACES,
    validate_body,
    validate_labels,
    validate_title,
)
from backend.domain.prepared_body import PreparedBody, PreparedMetadata
from backend.services.lint.base import LintContext, LintPolicy, LintStage
from backend.services.lint.registry import LintRegistry
from backend.services.lint.rules_format import (
    ignored_type_finding,
    unapplied_metadata_finding,
)
from backend.utils.content_hash import content_hash
from backend.utils.frontmatter_header import edit_header
from backend.utils.page_frontmatter import (
    DEFAULT_PAGE_TYPE,
    normalize_page_aliases,
    normalize_page_tags,
    normalize_page_type,
    parse_page_frontmatter,
    validate_frontmatter_input,
    validate_page_markdown_input,
)

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from backend.models.context import ContextPage, ContextPageVersion
    from backend.models.workspace import Workspace
    from backend.policy.auth import ActorContext

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PageMetadataInput:
    title: str | None
    slug: str
    page_type: str | None = None
    tags: list[str] | None = None
    aliases: list[str] | None = None


@dataclass(frozen=True)
class BodyInput:
    body_md: str
    metadata: PageMetadataInput | None = None
    fallback_metadata: PreparedMetadata | None = None
    baseline_body_md: str | None = None
    defer_reference_limit: bool = False


@dataclass(frozen=True)
class WriteContext:
    workspace: Workspace
    actor_kind: str
    actor_id: str
    actor_provenance: str
    page: ContextPage | None = None
    version: ContextPageVersion | None = None
    session: Session | None = None
    actor: ActorContext | None = None
    source_version: ContextPageVersion | None = None
    link_source: Literal["draft", "published"] | None = None


class BodyPreparer:
    def __init__(
        self,
        registry: LintRegistry | None = None,
        policy_factory: Callable[[Workspace], LintPolicy] = LintPolicy,
        *,
        self_origins: frozenset[str] | None = None,
    ) -> None:
        self.registry = registry if registry is not None else LintRegistry.builtin()
        self.policy_factory = policy_factory
        from backend.services.context_links import configured_self_origins

        self.self_origins = (
            configured_self_origins() if self_origins is None else self_origins
        )

    def prepare(
        self,
        input: BodyInput,
        ctx: WriteContext,
    ) -> PreparedBody:
        return self._prepare(input, ctx)

    def prepare_maintenance(self, input: BodyInput, ctx: WriteContext) -> PreparedBody:
        """Prepare a published source without synchronizing authored metadata."""
        if input.metadata is not None:
            raise ValueError("Maintenance preparation cannot change page metadata")
        return self._prepare(
            input,
            replace(
                ctx,
                source_version=ctx.source_version or ctx.version,
                link_source="published",
            ),
            maintenance=True,
        )

    def preview(self, markdown: str, ctx: WriteContext) -> PreparedBody:
        # "Format now" is an explicit request even when save-time fixing is off.
        return self._prepare(BodyInput(markdown), ctx, preview=True)

    def inspect(self, markdown: str, ctx: WriteContext) -> PreparedBody:
        """Report stored-body findings without validating or transforming bytes."""
        policy = self.policy_factory(ctx.workspace)
        lint_ctx = LintContext(
            session=ctx.session,
            workspace_id=ctx.workspace.id,
            actor=ctx,
            page=ctx.page,
            version=ctx.version,
            self_origins=self.self_origins,
            source_version=ctx.source_version,
            link_source=ctx.link_source,
        )
        findings = tuple(
            finding
            for rule in self.registry.rules_for(
                LintStage.SAVE, policy, target_type="context_page"
            )
            for finding in rule.check_body(markdown, lint_ctx)
        )
        return PreparedBody(markdown, content_hash(markdown), findings=findings)

    def auto_approval_matches(
        self, base_body: str, new_body: str, ctx: WriteContext
    ) -> bool:
        prepared = self.prepare(
            BodyInput(base_body),
            replace(
                ctx,
                source_version=ctx.source_version or ctx.version,
                link_source="published",
            ),
        )
        return prepared.body == new_body and self.auto_approval_allowed(prepared, ctx)

    def auto_approval_allowed(self, prepared: PreparedBody, ctx: WriteContext) -> bool:
        """Judge the actual prepared changes; never rerun a transformation."""
        policy = self.policy_factory(ctx.workspace)
        changed = {module_id for module_id, _count in prepared.module_fix_counts}
        modules = {module.module_id: module for module in self.registry.modules}
        return (
            not prepared.failed_module_ids
            and changed <= modules.keys()
            and all(policy.auto_approve(modules[module_id]) for module_id in changed)
        )

    def _prepare(
        self,
        input: BodyInput,
        ctx: WriteContext,
        *,
        preview: bool = False,
        maintenance: bool = False,
    ) -> PreparedBody:
        body = input.body_md
        if input.metadata is not None:
            # Managed page writes validate authored frontmatter before the
            # forgiving parser deduplicates it. Context preparation must keep
            # citation-only updates and dry-run patches compatible with
            # historical frontmatter and derived titles; actual body inserts
            # still enforce the repository's full Markdown input policy.
            validate_frontmatter_input(body)
            validate_labels(input.metadata.tags, field="tags", max_length=48)
            validate_labels(input.metadata.aliases, field="aliases", max_length=80)

        metadata = PreparedMetadata()
        metadata_overrides: tuple[dict, ...] = ()
        unapplied = ""
        if input.metadata is not None:
            body, metadata, metadata_overrides, unapplied = self._sync_metadata(input)

        policy = self.policy_factory(ctx.workspace)
        lint_ctx = LintContext(
            session=ctx.session,
            workspace_id=ctx.workspace.id,
            actor=ctx,
            page=ctx.page,
            version=ctx.version,
            source_version=ctx.source_version or ctx.version,
            link_source=ctx.link_source or "draft",
            self_origins=self.self_origins,
        )
        fixes: list[str] = []
        module_fix_counts: dict[str, int] = {}
        fix_details: list[dict] = []
        failed_module_ids: list[str] = []
        participants = (
            self.registry.fixers_for_maintenance(policy) if maintenance else None
        )
        normalizer_modules = (
            participants
            if participants is not None
            else sorted(self.registry.modules, key=lambda module: module.order)
        )
        fixer_modules = (
            participants
            if participants is not None
            else self.registry.fixers_for_save(policy, preview=preview)
        )
        transforms = [
            (module, module.normalizer)
            for module in normalizer_modules
            if module.normalizer is not None
        ] + [(module, module.fixer) for module in fixer_modules]
        for module, transform in transforms:
            try:
                result = transform.fix(body, lint_ctx)
                next_body = result.body
                next_fixes = tuple(result.fixes)
                if not isinstance(next_body, str) or not all(
                    isinstance(fix, str) for fix in next_fixes
                ):
                    raise TypeError("Lint fixer must return body text and fix labels")
            except Exception:
                logger.exception(
                    "Lint fixer %s failed; retaining the prior body", module.module_id
                )
                failed_module_ids.append(module.module_id)
                continue
            if next_body != body:
                count = max(1, len(next_fixes))
                module_fix_counts[module.module_id] = (
                    module_fix_counts.get(module.module_id, 0) + count
                )
                details = getattr(result, "details", ())
                if details:
                    fix_details.extend(details)
                else:
                    fix_details.append(
                        {
                            "module_id": module.module_id,
                            "count": max(1, len(next_fixes)),
                        }
                    )
            body = next_body
            fixes.extend(next_fixes)

        if not preview:
            if input.metadata is not None:
                # Preserve managed writes' error precedence: final body budget,
                # explicit title, then derived frontmatter/heading metadata.
                validate_body(body)
                validate_title(metadata.title)
                validate_page_markdown_input(body)
            else:
                validate_body(body)
            validate_markdown_media_policy(body)
            from backend.services.citation.document_references import (
                validate_document_reference_input,
            )

            validate_document_reference_input(
                body,
                workspace_id=ctx.workspace.id,
                session=ctx.session,
                version=ctx.version,
                self_origins=self.self_origins,
                check_limit=not input.defer_reference_limit,
            )
        findings = tuple(
            finding
            for rule in self.registry.rules_for(
                LintStage.SAVE, policy, target_type="context_page"
            )
            for finding in rule.check_body(body, lint_ctx)
        )
        if (
            input.metadata is not None
            and metadata.page_type is not None
            and parse_page_frontmatter(body).type_ignored
        ):
            findings += (
                ignored_type_finding(getattr(ctx.page, "id", None), metadata.page_type),
            )
        if unapplied:
            findings += (
                unapplied_metadata_finding(getattr(ctx.page, "id", None), unapplied),
            )
        return PreparedBody(
            body,
            content_hash(body),
            metadata,
            tuple(fixes),
            findings,
            tuple(module_fix_counts.items()),
            tuple(fix_details),
            tuple(dict.fromkeys(failed_module_ids)),
            metadata_overrides,
        )

    @staticmethod
    def _sync_metadata(
        input: BodyInput,
    ) -> tuple[str, PreparedMetadata, tuple[dict, ...], str]:
        authored = input.metadata
        fallback = input.fallback_metadata or PreparedMetadata()
        parsed = parse_page_frontmatter(input.body_md)
        baseline = (
            parse_page_frontmatter(input.baseline_body_md)
            if input.baseline_body_md is not None
            else None
        )
        overrides: list[dict] = []

        def resolve(field, explicit, incoming, previous, current, default, normalize):
            explicit = normalize(explicit) if explicit is not None else None
            incoming = normalize(incoming) if incoming is not None else None
            previous = normalize(previous) if previous is not None else None
            if explicit is not None:
                if incoming is not None and incoming != explicit:
                    overrides.append({"field": field, "value": explicit})
                return explicit
            # Unchanged managed frontmatter is a snapshot of the old edit,
            # not a request to revert metadata updated elsewhere meanwhile.
            if incoming is not None and (baseline is None or incoming != previous):
                return incoming
            return (normalize(current) if current is not None else None) or default

        title = resolve(
            "title",
            authored.title,
            parsed.title,
            baseline.title if baseline else None,
            fallback.title,
            "제목 없음",
            _normalize_title,
        )
        page_type = resolve(
            "page_type",
            authored.page_type,
            parsed.page_type,
            baseline.page_type if baseline else None,
            fallback.page_type,
            DEFAULT_PAGE_TYPE,
            normalize_page_type,
        )
        tags = resolve(
            "tags",
            authored.tags,
            parsed.tags,
            baseline.tags if baseline else None,
            fallback.tags,
            [],
            normalize_page_tags,
        )
        aliases = resolve(
            "aliases",
            authored.aliases,
            parsed.aliases,
            baseline.aliases if baseline else None,
            fallback.aliases,
            [],
            normalize_page_aliases,
        )
        edited = (
            baseline is None
            or input.body_md != input.baseline_body_md
            or (title, page_type, tags, aliases)
            != (fallback.title, fallback.page_type, fallback.tags, fallback.aliases)
        )
        changes: dict[str, str | list[str]] = {}
        if title != parsed.title:
            changes["title"] = title
        # An unusable type stays as written while the page keeps the type it has.
        if page_type != parsed.page_type and not (
            parsed.type_ignored and page_type in {fallback.page_type, DEFAULT_PAGE_TYPE}
        ):
            changes["type"] = page_type
        if tags != (parsed.tags or []):
            changes["tags"] = tags
        if aliases != (parsed.aliases or []):
            changes["aliases"] = aliases
        body = input.body_md
        unapplied = ""
        if edited:
            changed = edit_header(body, changes)
            if changed is not None:
                body = changed
            elif parsed.header.problem is None:
                # The header is the source: what it could not take did not
                # happen. (An unreadable header has its own finding.)
                unapplied = ", ".join(changes)
                title = parsed.title or fallback.title or title
                page_type = parsed.page_type or fallback.page_type or page_type
                tags = parsed.tags if parsed.tags is not None else fallback.tags or []
                aliases = (
                    parsed.aliases
                    if parsed.aliases is not None
                    else fallback.aliases or []
                )
        metadata = PreparedMetadata(page_type, tags, aliases, title)
        return body, metadata, tuple(overrides), unapplied


def _normalize_title(value: str) -> str | None:
    # The single title policy: the value written to the managed frontmatter is
    # the value stored as the page title, and a blank title means "not given".
    return value.strip(SHORT_TEXT_SPACES) or None
