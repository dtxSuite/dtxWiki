"""Schema metadata shared by wire payload types."""

# Marks a field whose null means "unknown" on the MCP wire. Fields at their
# declared default are left off the wire (backend/mcp/protocol/wire_defaults.py);
# a field carrying this marker is always sent, so an absent value can never be
# confused with an unknown one.
WIRE_EXPLICIT_FIELD = {"x-wire-explicit": True}
