"""Defaults and presets shared by Workspace records and review services."""

from typing import Any

REVIEW_RISK_POLICY_VERSION = "2026-05-31.balanced.v1"
RECONCILIATION_REMINDER_DEFAULT_HOURS = 24
RECONCILIATION_ATTENTION_DEFAULT_DAYS = 14


def _balanced_defaults() -> dict[str, str]:
    # Product decision for Sprint 6: keep routine context drafts/partial updates
    # low risk and full rewrites/publish medium risk in the balanced preset.
    # Context write paths still pass signals.review_required=True, so this
    # choice affects displayed risk and auto-approve eligibility, not whether a
    # ReviewItem is created.
    return {
        "context_draft_create": "low",
        "context_partial_update": "low",
        "context_full_rewrite": "medium",
        "context_publish": "medium",
        "context_ingress_auto": "low",
        "context_ingress_review_required": "medium",
        "direct_page_write_audit": "low",
        "stale_alternative": "medium",
        "inline_comment": "low",
        "agent_sensitive_draft": "high",
        "agent_non_sensitive_draft": "low",
        "agent_sensitive_activation": "high",
        "agent_non_sensitive_activation": "low",
        "tree_mutation": "low",
        # Informational FYI raised when a cited Library source is hard-deleted;
        # the citing page keeps a render-time tombstone, so this is low risk.
        "source_deleted_notice": "low",
    }


def review_policy_for_preset(preset: str) -> dict[str, Any]:
    defaults = _balanced_defaults()
    if preset == "conservative":
        defaults = {
            **defaults,
            "context_draft_create": "medium",
            "context_partial_update": "medium",
            "context_full_rewrite": "high",
            "context_ingress_auto": "medium",
            "inline_comment": "medium",
            "agent_non_sensitive_draft": "medium",
        }
        review_from = "low"
    elif preset == "fast_moving":
        defaults = {
            **defaults,
            "context_publish": "low",
            "context_ingress_review_required": "low",
            "stale_alternative": "low",
        }
        review_from = "medium"
    else:
        preset = "balanced"
        review_from = "medium"
    # Codex #16: a fresh workspace (balanced default) must NOT auto-approve until
    # an admin opts in. Only the explicit fast_moving preset enables low/medium
    # auto-approval; balanced/conservative leave all per-risk rows disabled.
    auto_low_medium = preset == "fast_moving"
    return {
        "preset": preset,
        "policy_version": REVIEW_RISK_POLICY_VERSION,
        "defaults": defaults,
        "risk_rules": {
            "raise_one_level": [
                "manual_citation",
                "decision_page_type",
                "low_placement_confidence",
            ],
            "force_high": [
                "citation_warning",
                "risk_notes_present",
                "sensitive_agent_category",
            ],
        },
        "review_required": {
            "from_risk": review_from,
            "always_for_sensitive_agent": True,
            "always_for_decision_page": True,
            # The one switch that decides whether an AI-authored write needs a
            # person. True keeps a new workspace safe: anything arriving over
            # MCP, OAuth or a PAT waits for a human. Turning it off is how a
            # workspace says "I trust what my agents write" -- those writes then
            # follow exactly the rule a person's do, still carrying a ChangeSet,
            # an approved ReviewItem with this policy snapshot, and an audit
            # event. ReviewRiskResolver.resolve reads it in that one place.
            "always_for_ai_authored": True,
        },
        "automation": {
            "auto_approve_enabled": False,
            "auto_approve_below": "medium",
            "auto_approve_after_hours": 168,
            "auto_approve_by_risk": {
                "low": {"allowed": auto_low_medium, "delay_days": 7},
                "medium": {"allowed": auto_low_medium, "delay_days": 14},
                "high": {"allowed": False, "delay_days": 28},
            },
        },
        "reconciliation": {
            "reminder_after_hours": RECONCILIATION_REMINDER_DEFAULT_HOURS,
            "attention_after_days": RECONCILIATION_ATTENTION_DEFAULT_DAYS,
        },
    }


def default_review_policy() -> dict[str, Any]:
    return review_policy_for_preset("balanced")
