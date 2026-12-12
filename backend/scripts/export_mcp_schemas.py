"""Export the checked-in MCP tool contracts under ``shared/schemas/mcp/v1``.

``main()`` does not only write: it also DELETES the top-level ``*.json`` of any
tool that ``build_mcp_schemas()`` no longer registers, so that a removed tool
reaches ``make verify-generated-schemas`` as a visible deletion instead of a
stale contract nobody rewrote. A hand-written file in that directory whose stem
is not a registered tool will therefore not survive a regeneration.
"""

import json
from pathlib import Path

from backend.mcp.protocol.tool_schemas import build_mcp_schemas
from backend.scripts._schema_artifact import write_schema_artifact

# Anchored to the directory that holds the `backend` package, not to the
# process cwd: main() deletes stale contracts, and a cwd-relative target would
# make the delete set depend on where the exporter happened to be launched
# from. That anchor is the repo root in a source checkout; in an installed
# wheel (backend.scripts is packaged) it is site-packages, which has no
# contract directory to maintain -- hence the is_dir() guard in main(), which
# keeps both the writes and the deletes off such an environment instead of
# materialising a stray shared/schemas tree there.
SCHEMA_DIR = Path(__file__).resolve().parents[2] / "shared" / "schemas" / "mcp" / "v1"


def main(schema_dir: Path | None = None) -> None:
    # SCHEMA_DIR is read here, at call time, and deliberately NOT written as a
    # `schema_dir: Path = SCHEMA_DIR` default: such a default binds at import
    # time, which would make a test's monkeypatch of the module global silently
    # ineffective and point the unlink below at the checked-in contracts.
    target = SCHEMA_DIR if schema_dir is None else schema_dir
    if not target.is_dir():
        # Never create the tree: outside a source checkout (an installed wheel
        # anchors at site-packages) there is no contract directory to maintain,
        # and a script that unlinks *.json has no business inventing one.
        raise SystemExit(
            f"MCP contract directory not found: {target}. This exporter maintains "
            "a source checkout's shared/schemas/mcp/v1 and deletes the contracts "
            "of tools that are no longer registered; run it from a checkout, via "
            "`make export-schemas`."
        )
    schemas = build_mcp_schemas()
    for tool_name, schema in schemas.items():
        write_schema_artifact(
            target / f"{tool_name}.json",
            json.dumps(schema, indent=2, sort_keys=True) + "\n",
        )
    # A removed tool leaves its JSON behind untouched, so the drift check in
    # `make verify-generated-schemas` sees no change and certifies a directory
    # that still advertises a tool the server no longer implements. Pruning here
    # turns the stale file into a deletion git can see. Runs after the writes so
    # an interrupted export cannot leave the directory emptier than it started
    # (pinned by test_mcp_schema_export_prunes_only_after_the_writes_succeed).
    for artifact in sorted(target.glob("*.json")):
        if artifact.stem not in schemas:
            artifact.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
