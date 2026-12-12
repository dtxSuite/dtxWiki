"""Shared policy for OAuth refresh outcomes."""

REFRESH_REFUSAL_REASONS = frozenset(
    {
        "expired",
        "revoked",
        "rotated_reuse",
        "client_mismatch",
        "consent_missing",
        "user_inactive",
    }
)
