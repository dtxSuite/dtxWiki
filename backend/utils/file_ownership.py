"""Apply service-group read access to root-owned deployment files."""

import os
import shutil
from collections.abc import Callable
from pathlib import Path

_ROOT_GROUP_READABLE_MODE = 0o640


def set_key_ownership(
    path: Path,
    service_group: str | int,
    *,
    echo: Callable[[str], None] = lambda _msg: None,
    geteuid: Callable[[], int] | None = None,
    chown: Callable[..., None] | None = None,
    chmod: Callable[[Path, int], None] | None = None,
) -> bool:
    """Make a root-generated JWT key readable by the systemd service account.

    The service runs as ``User=dtxwiki`` / ``Group=<service_group>`` but a key
    written by root defaults to ``root:root 0600`` — unreadable by the service,
    which then fails the production JWT-key startup guard. When running as root
    on POSIX, set the key to ``root:<service_group> 0640`` (group-readable).
    Returns ``True`` if ownership was applied. No-op (returns ``False``) when not
    root, so manual/local installs keep their own perms. Callables are injectable
    for testing.
    """

    return set_root_group_readable(
        path,
        service_group,
        label="key",
        echo=echo,
        geteuid=geteuid,
        chown=chown,
        chmod=chmod,
    )


def set_root_group_readable(
    path: Path,
    service_group: str | int,
    *,
    label: str,
    echo: Callable[[str], None],
    geteuid: Callable[[], int] | None,
    chown: Callable[..., None] | None,
    chmod: Callable[[Path, int], None] | None,
) -> bool:
    geteuid = geteuid or getattr(os, "geteuid", lambda: -1)
    chown = chown or shutil.chown
    chmod = chmod or os.chmod

    if geteuid() != 0:
        echo(
            f"    not root: leaving {path} ownership unchanged "
            f"(the '{service_group}' service account must be able to read it)"
        )
        return False
    try:
        chown(path, user="root", group=service_group)
        chmod(path, _ROOT_GROUP_READABLE_MODE)
    except (LookupError, PermissionError, OSError) as exc:
        echo(
            f"    WARN: could not set {path} to root:{service_group} 0640 ({exc}); "
            f"ensure the service account can read the {label}"
        )
        return False
    echo(f"    {label} permissions: root:{service_group} 0640")
    return True
