"""Read assignments in systemd environment files."""

from pathlib import Path


def parse_env_key(line: str) -> str:
    """Extract the KEY from a stripped ``KEY=VALUE`` line, tolerating ``export``.

    Some hand-edited env files prefix assignments with ``export``; without this
    the key would parse as ``"export DTXWIKI_X"`` and never match a real setting.
    """

    head = line.split("=", 1)[0].strip()
    if head.startswith("export ") or head.startswith("export\t"):
        head = head[len("export ") :].strip()
    return head


def _strip_quotes(value: str) -> str:
    """Drop one pair of surrounding quotes, mirroring systemd ``EnvironmentFile``.

    A hand-edited ``KEY="value"`` works for the running service (systemd strips
    the quotes), so it must parse to the same value here — otherwise update/
    rollback/config would operate on a quoted string the service never sees
    (e.g. a DATABASE_URL that ``make_url`` rejects, silently skipping the
    pre-update DB backup).
    """

    if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
        return value[1:-1]
    return value


def read_env_file_from_text(text: str) -> dict[str, str]:
    """Parse ``KEY=VALUE`` lines into a dict; comments/blank lines ignored."""

    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        _, value = line.split("=", 1)
        values[parse_env_key(line)] = _strip_quotes(value.strip())
    return values


def read_env_file(path: Path) -> dict[str, str]:
    """Parse an env file into a dict; comments/blank lines ignored."""

    if not path.exists():
        return {}
    return read_env_file_from_text(path.read_text(encoding="utf-8"))
