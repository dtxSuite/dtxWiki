"""Scope and expiry choices for personal API tokens."""

ALLOWED_API_TOKEN_SCOPES = ("mcp:read", "mcp:write", "mcp:agent")
# D-01v3/P10.3 decision B (.claude/plan/260909-p10-3-multi-workspace-credential.md
# section 2.7): a credential's reach is now an allowed-workspace SET rather
# than one workspace, so an unlimited-lifetime PAT's blast radius on leak is
# larger than it used to be. REST defaults a create request that omits an
# explicit expiry choice to this many days; an explicit `null` choice is
# still honored as unlimited. PATs get no sliding/renewal-on-use -- see
# ApiTokenCreateRequest.resolved_expires_at in backend/schemas/auth.py.
ALLOWED_PAT_EXPIRES_IN_DAYS = (30, 90, 180, 365)
DEFAULT_PAT_EXPIRES_IN_DAYS = 90
