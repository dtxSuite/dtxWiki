"""Advisory lock that tells maintenance commands a dtxWiki runtime is alive.

``dtxwiki serve`` and the worker hold a *shared* lock on ``.runtime.lock`` in
the data directory for as long as they run. ``dtxwiki update``, ``dtxwiki
rollback`` and ``dtxwiki migrate-data`` take an *exclusive* non-blocking lock
and refuse while any runtime still holds its shared one. The SQLite write-lock
probe could not answer that question: an idle server holds no database lock at
all, so the probe passed while a live process kept the old code and the old
schema in memory.

The lock is advisory and per open file description. POSIX uses ``flock``;
Windows uses ``LockFileEx`` on one byte through ``ctypes``. The Windows path is
best effort by design: any failure other than a lock that is provably held by
another process is logged and treated as "no lock", so it can never stop the
desktop engine from starting or break this module's import.
"""

from __future__ import annotations

import logging
from pathlib import Path

from backend.utils.file_lock import RuntimeLock, RuntimeLockHeldError, acquire_path

logger = logging.getLogger("dtxwiki.runtime_lock")

LOCK_FILENAME = ".runtime.lock"


def lock_path(data_dir: Path | None = None) -> Path:
    if data_dir is None:
        from backend.app.data_dir import data_dir as resolve_data_dir

        data_dir = resolve_data_dir()
    return Path(data_dir) / LOCK_FILENAME


def acquire_shared(data_dir: Path | None = None) -> RuntimeLock | None:
    """Hold the runtime lock in shared mode for a serving process or worker.

    Raises :class:`RuntimeLockHeldError` while a maintenance command holds the
    exclusive lock. Returns ``None`` when the lock file cannot be created or
    locked for any other reason (read-only data directory, unsupported
    platform primitive): the runtime then starts without the guard and says so
    in the log instead of refusing to run.
    """

    path = lock_path(data_dir)
    try:
        return acquire_path(path, "shared", strict=False)
    except RuntimeLockHeldError:
        raise
    except OSError as exc:
        logger.warning(
            "runtime lock unavailable at %s (%s); maintenance commands cannot "
            "detect this process",
            path,
            exc,
        )
        return None


def acquire_exclusive(data_dir: Path | None = None) -> RuntimeLock:
    """Take the runtime lock exclusively or refuse.

    Unlike :func:`acquire_shared`, an I/O failure here propagates: a
    maintenance command that cannot prove no runtime is alive must not proceed
    as if it had.
    """

    return acquire_path(lock_path(data_dir), "exclusive", strict=False)


__all__ = [
    "LOCK_FILENAME",
    "RuntimeLock",
    "RuntimeLockHeldError",
    "acquire_exclusive",
    "acquire_shared",
    "acquire_path",
    "lock_path",
]
