"""Process-local counters shared by HTTP and MCP entry points."""

from __future__ import annotations

import threading
from collections import defaultdict

from backend.domain.oauth_policy import REFRESH_REFUSAL_REASONS
from backend.mcp.scopes import TOOL_REQUIRED_SCOPES

COUNTER_HELP = {
    "http_requests_total": "Total HTTP requests.",
    "oauth_token_grants_total": "Total OAuth token grant attempts.",
    "mcp_tool_calls_total": "Total MCP tool call attempts.",
}
_LABELS = {
    "http_requests_total": ("method", "status"),
    "oauth_token_grants_total": ("grant_type", "result", "refusal_reason"),
    "mcp_tool_calls_total": ("tool", "status"),
}
_GRANT_TYPES = {"authorization_code", "refresh_token"}
_RESULTS = {
    "success",
    "invalid_grant",
    "invalid_client",
    "invalid_request",
    "rate_limited",
    "error",
}
_TOOL_STATUSES = {"ok", "error", "denied"}
# Closed label set: the tool label only ever carries registry-known names so
# arbitrary client-supplied names cannot grow the counter dict unboundedly.
_KNOWN_TOOLS = frozenset(TOOL_REQUIRED_SCOPES)
_lock = threading.Lock()
_counters: dict[str, defaultdict[tuple[tuple[str, str], ...], int]] = {
    name: defaultdict(int) for name in COUNTER_HELP
}


def inc(metric: str, **labels: str) -> None:
    if metric not in _LABELS:
        raise KeyError(f"unknown metric: {metric}")
    expected = _LABELS[metric]
    if tuple(labels) != expected:
        raise ValueError(f"{metric} labels must be {expected!r}")
    key = tuple((name, str(labels[name])) for name in expected)
    with _lock:
        _counters[metric][key] += 1


def inc_http_request(*, method: str, status: int | str) -> None:
    inc(
        "http_requests_total",
        method=method.upper(),
        status=str(status),
    )


def inc_oauth_token_grant(
    *,
    grant_type: str,
    result: str,
    refusal_reason: str | None = None,
) -> None:
    inc(
        "oauth_token_grants_total",
        grant_type=grant_type if grant_type in _GRANT_TYPES else "other",
        result=result if result in _RESULTS else "error",
        refusal_reason=(
            refusal_reason if refusal_reason in REFRESH_REFUSAL_REASONS else ""
        ),
    )


def inc_mcp_tool_call(*, tool: str, status: str) -> None:
    inc(
        "mcp_tool_calls_total",
        tool=tool if tool in _KNOWN_TOOLS else "unknown",
        status=status if status in _TOOL_STATUSES else "error",
    )


def reset_metrics_for_test() -> None:
    with _lock:
        for counts in _counters.values():
            counts.clear()


def counter_snapshot() -> dict[str, dict[tuple[tuple[str, str], ...], int]]:
    with _lock:
        return {name: dict(counts) for name, counts in _counters.items()}
