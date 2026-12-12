"""Round-trip tests for the pre-update backup/restore service."""

import hashlib
import os
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest

from backend.app.settings import Settings
from backend.services import backup_service


def _make_db(path: Path, rows: int) -> None:
    """Append ``rows`` rows (autoincrement id, no PK collision on repeat calls)."""
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS t "
            "(id INTEGER PRIMARY KEY AUTOINCREMENT, v TEXT)"
        )
        conn.executemany("INSERT INTO t (v) VALUES (?)", [("x",)] * rows)
        conn.commit()
    finally:
        conn.close()


def _row_count(path: Path) -> int:
    conn = sqlite3.connect(str(path))
    try:
        return conn.execute("SELECT COUNT(*) FROM t").fetchone()[0]
    finally:
        conn.close()


def _settings_for(db: Path, jwt: Path, *, library_root: Path | None = None) -> Settings:
    return Settings(
        database_url=f"sqlite+pysqlite:///{db.as_posix()}",
        oauth_jwt_private_key_path=str(jwt),
        library_blob_root=str(library_root) if library_root else None,
        app_env="development",
    )


def _add_library_blob(db: Path, library_root: Path, content: bytes) -> tuple[Path, str]:
    sha256 = hashlib.sha256(content).hexdigest()
    storage_key = f"sha256/{sha256[:2]}/{sha256[2:4]}/{sha256}"
    blob = library_root / "blobs" / Path(storage_key)
    blob.parent.mkdir(parents=True, exist_ok=True)
    blob.write_bytes(content)
    connection = sqlite3.connect(str(db))
    try:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS library_blob "
            "(sha256 TEXT NOT NULL, byte_size INTEGER NOT NULL, "
            "storage_key TEXT NOT NULL)"
        )
        connection.execute(
            "INSERT INTO library_blob (sha256, byte_size, storage_key) "
            "VALUES (?, ?, ?)",
            (sha256, len(content), storage_key),
        )
        connection.commit()
    finally:
        connection.close()
    return blob, storage_key


def _add_context_snapshot(db: Path, root: Path, content: bytes):
    from backend.context_versions.adapters.git_libgit2 import GitSnapshotStore
    from backend.context_versions.domain import ContentPayload
    from backend.utils.content_hash import content_hash

    workspace_id, page_id, version_id = uuid4(), uuid4(), uuid4()
    store = GitSnapshotStore(root)
    oid = store.commit(
        workspace_id=workspace_id,
        page_id=page_id,
        version_id=version_id,
        created_at=datetime(2026, 11, 9, tzinfo=UTC),
        payload=ContentPayload(content),
        parents=[],
    )
    store.set_head(workspace_id, page_id, oid)
    with sqlite3.connect(db) as connection:
        connection.execute(
            "CREATE TABLE context_page (id TEXT, workspace_id TEXT, "
            "current_published_version_id TEXT)"
        )
        connection.execute(
            "CREATE TABLE context_page_version (id TEXT, workspace_id TEXT, "
            "page_id TEXT, commit_oid TEXT, content_format TEXT, format_version INT, "
            "media_type TEXT, encoding TEXT, content_byte_size INT, body_md TEXT, "
            "content_hash TEXT NOT NULL, "
            "version_status TEXT NOT NULL DEFAULT 'published_snapshot')"
        )
        connection.execute(
            "INSERT INTO context_page VALUES (?, ?, ?)",
            (page_id.hex, workspace_id.hex, version_id.hex),
        )
        connection.execute(
            "INSERT INTO context_page_version "
            "(id, workspace_id, page_id, commit_oid, content_format, format_version, "
            "media_type, encoding, content_byte_size, body_md, content_hash) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                version_id.hex,
                workspace_id.hex,
                page_id.hex,
                oid,
                "markdown",
                1,
                "text/markdown",
                "utf-8",
                len(content),
                content.decode(),
                content_hash(content.decode()),
            ),
        )
    return store, workspace_id, page_id, oid


def test_db_path_from_url_variants():
    assert backup_service.db_path_from_url(
        "sqlite+pysqlite:////var/lib/dtxwiki/dtxwiki.sqlite"
    ) == Path("/var/lib/dtxwiki/dtxwiki.sqlite")
    assert backup_service.db_path_from_url("sqlite+pysqlite:///rel/x.sqlite") == Path(
        "rel/x.sqlite"
    )
    assert backup_service.db_path_from_url("postgresql+pg8000://h/db") is None
    assert backup_service.db_path_from_url("sqlite+pysqlite:///:memory:") is None


def test_create_backup_captures_db_secrets_and_manifest(tmp_path):
    base = tmp_path / "data"
    base.mkdir()
    db = base / "dtxwiki.sqlite"
    _make_db(db, 3)
    jwt = tmp_path / "jwt.pem"
    jwt.write_text("KEYDATA", encoding="utf-8")
    (base / "session_secret").write_text("S3CR3T", encoding="utf-8")
    env_file = tmp_path / "dtxwiki.env"
    env_file.write_text("DTXWIKI_APP_ENV=production\n", encoding="utf-8")

    settings = _settings_for(db, jwt)
    backup_dir = backup_service.create_backup(
        settings,
        version="0.1.0",
        alembic_revision="abc123",
        install_method="venv",
        data_dir=base,
        env_file=env_file,
    )

    manifest = backup_service.read_manifest(backup_dir)
    assert manifest["dtxwiki_version"] == "0.1.0"
    assert manifest["alembic_revision"] == "abc123"
    assert manifest["install_method"] == "venv"
    assert manifest["includes_db"] is True
    assert manifest["includes_user_files"] is False
    names = {entry["name"] for entry in manifest["files"]}
    assert {"dtxwiki.sqlite", "jwt.pem", "session_secret", "dtxwiki.env"} <= names
    for entry in manifest["files"]:
        assert len(entry["sha256"]) == 64
        assert entry["bytes"] >= 0
    assert (backup_dir / "dtxwiki.sqlite").exists()


def test_create_backup_normalizes_wal_source_to_standalone_checkpoint(tmp_path):
    base = tmp_path / "data"
    base.mkdir()
    db = base / "dtxwiki.sqlite"
    writer = sqlite3.connect(db)
    writer.execute("PRAGMA journal_mode=WAL")
    writer.execute("PRAGMA wal_autocheckpoint=0")
    writer.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT NOT NULL)")
    writer.execute("INSERT INTO t VALUES (1, 'latest-in-wal')")
    writer.commit()
    jwt = tmp_path / "jwt.pem"
    jwt.write_text("KEYDATA", encoding="utf-8")

    try:
        backup_dir = backup_service.create_backup(
            _settings_for(db, jwt), version="0.1.0", data_dir=base
        )
    finally:
        writer.close()

    checkpoint = backup_dir / backup_service.DB_BACKUP_NAME
    manifest = backup_service.read_manifest(backup_dir)
    assert manifest["database_snapshot_method"] == ("sqlite3_backup_delete_journal")
    with sqlite3.connect(checkpoint) as connection:
        assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
        assert connection.execute("SELECT v FROM t").fetchone()[0] == "latest-in-wal"
    assert checkpoint.read_bytes()[18:20] == b"\x01\x01"
    assert not Path(f"{checkpoint}-wal").exists()
    assert not Path(f"{checkpoint}-shm").exists()


def test_create_backup_non_sqlite_marks_db_absent(tmp_path):
    base = tmp_path / "data"
    base.mkdir()
    jwt = tmp_path / "jwt.pem"
    jwt.write_text("KEYDATA", encoding="utf-8")
    (base / "llm-credential-keyring.json").write_text("KEYRING", encoding="utf-8")
    settings = Settings(
        database_url="postgresql+pg8000://user:pass@localhost/db",
        oauth_jwt_private_key_path=str(jwt),
        app_env="development",
    )
    backup_dir = backup_service.create_backup(settings, version="0.1.0", data_dir=base)
    manifest = backup_service.read_manifest(backup_dir)
    assert manifest["includes_db"] is False
    assert manifest["checkpoint_kind"] == "secrets_only"
    assert manifest["checkpoint_complete"] is False
    assert manifest["includes_library_blobs"] is False
    assert not (backup_dir / "dtxwiki.sqlite").exists()
    names = {e["name"] for e in manifest["files"]}
    assert "jwt.pem" in names  # secrets are still captured
    assert "llm-credential-keyring.json" in names
    backup_service.verify_backup_integrity(backup_dir)


def test_backup_then_restore_recovers_db_and_secret(tmp_path, monkeypatch):
    base = tmp_path / "data"
    base.mkdir()
    db = base / "dtxwiki.sqlite"
    _make_db(db, 3)
    jwt = tmp_path / "jwt.pem"
    jwt.write_text("ORIGINAL", encoding="utf-8")
    settings = _settings_for(db, jwt)
    keyring = base / "llm-credential-keyring.json"
    keyring.write_text("ORIGINAL KEYRING", encoding="utf-8")
    # The backed-up env names the JWT path and data directory and leaves the
    # keyring at its data-dir default, as `dtxwiki setup production` writes it.
    env_file = tmp_path / "dtxwiki.env"
    storage_env = (
        f"DTXWIKI_DATA_DIR={base}\nDTXWIKI_DATABASE_URL={settings.database_url}\n"
    )
    original_env = f'{storage_env}DTXWIKI_OAUTH_JWT_PRIVATE_KEY_PATH="{jwt}"\n'
    env_file.write_text(original_env, encoding="utf-8")

    backup_dir = backup_service.create_backup(
        settings, version="0.1.0", data_dir=base, env_file=env_file
    )
    # A pre-Git schema-2 checkpoint restores normally and retires newer Git data.
    manifest = backup_service.read_manifest(backup_dir)
    manifest["schema"] = 2
    manifest.pop("includes_context_repositories")
    manifest.pop("context_repository_checkpoint")
    backup_service.write_manifest(backup_dir, manifest)
    repositories = base / "repositories"
    repositories.mkdir()
    (repositories / "newer-data").write_bytes(b"retired by the older DB restore")

    # Mutate live state after the backup: the data directory moved, so the
    # backed-up env would read files the restore never wrote.
    # Budget exception (two rows): an explicit move and a missing live env
    # exercise different inputs. Missing env must use defaults; skipping the
    # check in that case previously let a mismatched restore through.
    # These rows verify restore_backup itself leaves the DB, keys and env
    # untouched, while the rollback test covers the earlier check.
    _make_db(db, 5)  # now 8 rows
    assert _row_count(db) == 8
    jwt.unlink()
    keyring.unlink()
    moved = (
        f"DTXWIKI_DATA_DIR={tmp_path / 'secret-moved'}\n"
        f"DTXWIKI_DATABASE_URL={settings.database_url}\n"
    )
    for live_env in (moved, None):
        if live_env is None:
            env_file.unlink()
        else:
            env_file.write_text(live_env, encoding="utf-8")
        with pytest.raises(
            backup_service.BackupPathsChangedError, match="storage paths changed"
        ) as changed:
            backup_service.restore_backup(
                backup_dir, settings, data_dir=base, env_file=env_file
            )
        # Names only: a database URL or path can carry a secret.
        assert "secret" not in str(changed.value)
        assert _row_count(db) == 8 and not jwt.exists()
        if live_env is None:
            assert not env_file.exists()
        else:
            assert env_file.read_text(encoding="utf-8") == live_env

    moved_jwt = tmp_path / "current-jwt.pem"
    moved_keyring = tmp_path / "current-keyring.json"
    moved_jwt.write_text("CURRENT JWT", encoding="utf-8")
    moved_keyring.write_text("CURRENT KEYRING", encoding="utf-8")
    env_file.write_text(
        f"{storage_env}DTXWIKI_OAUTH_JWT_PRIVATE_KEY_PATH={moved_jwt}\n"
        f"DTXWIKI_LLM_CREDENTIAL_KEYRING_FILE={moved_keyring}\n",
        encoding="utf-8",
    )
    live_settings = settings.model_copy(
        update={
            "oauth_jwt_private_key_path": str(moved_jwt),
            "llm_credential_keyring_file": str(moved_keyring),
        }
    )
    ownership_calls = []
    monkeypatch.setattr(
        backup_service,
        "set_key_ownership",
        lambda path, group, **_kw: ownership_calls.append((path, group)),
    )
    backup_service.restore_backup(
        backup_dir, live_settings, data_dir=base, env_file=env_file
    )

    assert _row_count(db) == 3
    assert jwt.read_text(encoding="utf-8") == "ORIGINAL"
    assert keyring.read_text(encoding="utf-8") == "ORIGINAL KEYRING"
    assert moved_jwt.read_text(encoding="utf-8") == "CURRENT JWT"
    assert moved_keyring.read_text(encoding="utf-8") == "CURRENT KEYRING"
    assert env_file.read_text(encoding="utf-8") == original_env
    assert ownership_calls == [
        (jwt, "dtxwiki"),
        (keyring, "dtxwiki"),
    ]
    assert not repositories.exists()

    # A failed Git migration can leave orphan objects after its SQL changes
    # roll back. Schema-3 capture still validates that copied bare layout.
    from backend.context_versions.adapters.git_libgit2 import GitSnapshotStore
    from backend.context_versions.domain import ContentPayload

    legacy_git = GitSnapshotStore(repositories)
    workspace_id = uuid4()
    legacy_git.commit(
        workspace_id=workspace_id,
        page_id=uuid4(),
        version_id=uuid4(),
        created_at=datetime(2026, 11, 10, tzinfo=UTC),
        payload=ContentPayload(b"candidate before the SQL migration rolled back"),
        parents=[],
    )
    old_schema_checkpoint = backup_service.create_backup(settings, data_dir=base)
    copied_repository = (
        old_schema_checkpoint / "files" / "repositories" / f"{workspace_id}.git"
    )
    (copied_repository / "refs").rename(copied_repository / ".missing-refs")
    with pytest.raises(
        backup_service.BackupIntegrityError,
        match="Git checkpoint reference validation failed",
    ):
        backup_service.verify_backup_integrity(old_schema_checkpoint)


def test_restore_reapplies_jwt_key_ownership(tmp_path, monkeypatch):
    # #2: restore runs as root, so it must re-grant the service-group read perm
    # on the JWT key (root:dtxwiki 0640) or the systemd service crash-loops.
    base = tmp_path / "data"
    base.mkdir()
    db = base / "dtxwiki.sqlite"
    _make_db(db, 1)
    jwt = tmp_path / "jwt.pem"
    jwt.write_text("ORIGINAL", encoding="utf-8")
    settings = _settings_for(db, jwt)
    backup_dir = backup_service.create_backup(settings, version="0.1.0", data_dir=base)

    calls = []
    monkeypatch.setattr(
        backup_service,
        "set_key_ownership",
        lambda path, group, **k: calls.append((path, group)),
    )
    backup_service.restore_backup(backup_dir, settings, data_dir=base)

    assert calls == [(jwt, "dtxwiki")]


def test_restore_clears_stale_wal_sidecars(tmp_path):
    base = tmp_path / "data"
    base.mkdir()
    db = base / "dtxwiki.sqlite"
    _make_db(db, 1)
    jwt = tmp_path / "jwt.pem"
    jwt.write_text("K", encoding="utf-8")
    settings = _settings_for(db, jwt)
    backup_dir = backup_service.create_backup(settings, data_dir=base)

    # Simulate stale WAL/SHM sidecars left next to the live DB.
    (base / "dtxwiki.sqlite-wal").write_text("stale", encoding="utf-8")
    (base / "dtxwiki.sqlite-shm").write_text("stale", encoding="utf-8")

    backup_service.restore_backup(backup_dir, settings, data_dir=base)

    assert not (base / "dtxwiki.sqlite-wal").exists()
    assert not (base / "dtxwiki.sqlite-shm").exists()


def _write_backup(base: Path, version: str, created_utc: str) -> Path:
    # dir names must be filesystem-safe (no ':'); created_utc with ':' lives only
    # inside the manifest (real create_backup uses a colon-free %Y%m%dT%H%M%SZ).
    safe = created_utc.replace(":", "").replace("-", "")
    backup_dir = base / "backups" / f"{version}-{safe}"
    backup_dir.mkdir(parents=True)
    backup_service.write_manifest(
        backup_dir,
        {
            "schema": 1,
            "dtxwiki_version": version,
            "created_utc": created_utc,
            "files": [],
        },
    )
    return backup_dir


def test_list_backups_newest_first(tmp_path):
    base = tmp_path / "data"
    _write_backup(base, "0.1.0", "2026-06-01T00:00:00Z")
    _write_backup(base, "0.2.0", "2026-06-03T00:00:00Z")
    _write_backup(base, "0.1.5", "2026-06-02T00:00:00Z")
    infos = backup_service.list_backups(base)
    versions = [info.manifest["dtxwiki_version"] for info in infos]
    assert versions == ["0.2.0", "0.1.5", "0.1.0"]


def test_prune_keeps_newest_n_plus_per_version(tmp_path):
    base = tmp_path / "data"
    newest = _write_backup(base, "0.3.0", "2026-06-05T00:00:00Z")
    mid = _write_backup(base, "0.3.0", "2026-06-04T00:00:00Z")
    oldest_v3 = _write_backup(base, "0.3.0", "2026-06-03T00:00:00Z")
    older_version = _write_backup(base, "0.2.0", "2026-06-02T00:00:00Z")

    removed = backup_service.prune_backups(base, keep=1)

    # keep=1 keeps the newest (0.3.0@06-05); per-version insurance additionally
    # keeps the latest 0.2.0 backup even though it is beyond keep.
    remaining = {info.path.name for info in backup_service.list_backups(base)}
    assert newest.name in remaining
    assert older_version.name in remaining
    # the two older 0.3.0 backups are beyond keep AND not the per-version-latest.
    removed_names = {p.name for p in removed}
    assert mid.name in removed_names
    assert oldest_v3.name in removed_names


def test_session_secret_captured_from_settings_value(tmp_path):
    base = tmp_path / "data"
    base.mkdir()
    db = base / "dtxwiki.sqlite"
    _make_db(db, 1)
    jwt = tmp_path / "jwt.pem"
    jwt.write_text("K", encoding="utf-8")
    settings = Settings(
        database_url=f"sqlite+pysqlite:///{db.as_posix()}",
        oauth_jwt_private_key_path=str(jwt),
        session_secret="a-real-production-secret",
        app_env="development",
    )
    backup_dir = backup_service.create_backup(settings, version="0.1.0", data_dir=base)
    secret_file = backup_dir / "session_secret"
    assert secret_file.exists()
    assert secret_file.read_text(encoding="utf-8") == "a-real-production-secret"
    names = {e["name"] for e in backup_service.read_manifest(backup_dir)["files"]}
    assert "session_secret" in names


def test_dev_session_secret_not_captured(tmp_path):
    base = tmp_path / "data"
    base.mkdir()
    db = base / "dtxwiki.sqlite"
    _make_db(db, 1)
    jwt = tmp_path / "jwt.pem"
    jwt.write_text("K", encoding="utf-8")
    settings = _settings_for(db, jwt)  # session_secret unset -> dev fallback
    backup_dir = backup_service.create_backup(settings, data_dir=base)
    assert not (backup_dir / "session_secret").exists()


def test_verify_backup_integrity_detects_tamper(tmp_path):
    import pytest

    base = tmp_path / "data"
    base.mkdir()
    db = base / "dtxwiki.sqlite"
    _make_db(db, 1)
    jwt = tmp_path / "jwt.pem"
    jwt.write_text("K", encoding="utf-8")
    backup_dir = backup_service.create_backup(_settings_for(db, jwt), data_dir=base)
    backup_service.verify_backup_integrity(backup_dir)  # clean -> no raise
    (backup_dir / "dtxwiki.sqlite").write_bytes(b"tampered")
    with pytest.raises(backup_service.BackupIntegrityError):
        backup_service.verify_backup_integrity(backup_dir)


def test_restore_refuses_corrupt_backup(tmp_path):
    import pytest

    base = tmp_path / "data"
    base.mkdir()
    db = base / "dtxwiki.sqlite"
    _make_db(db, 1)
    jwt = tmp_path / "jwt.pem"
    jwt.write_text("K", encoding="utf-8")
    settings = _settings_for(db, jwt)
    backup_dir = backup_service.create_backup(settings, data_dir=base)
    (backup_dir / "dtxwiki.sqlite").write_bytes(b"x")
    with pytest.raises(backup_service.BackupIntegrityError):
        backup_service.restore_backup(backup_dir, settings, data_dir=base)


def test_manifest_index_url_is_redacted(tmp_path):
    base = tmp_path / "data"
    base.mkdir()
    db = base / "dtxwiki.sqlite"
    _make_db(db, 1)
    jwt = tmp_path / "jwt.pem"
    jwt.write_text("K", encoding="utf-8")
    backup_dir = backup_service.create_backup(
        _settings_for(db, jwt),
        data_dir=base,
        index_url="https://user:t0ken@pypi.internal/simple",
    )
    manifest = backup_service.read_manifest(backup_dir)
    assert manifest["index_url"] == "https://user:****@pypi.internal/simple"
    assert "t0ken" not in (backup_dir / "manifest.json").read_text(encoding="utf-8")


def test_manifest_index_url_none_stays_none(tmp_path):
    base = tmp_path / "data"
    base.mkdir()
    db = base / "dtxwiki.sqlite"
    _make_db(db, 1)
    jwt = tmp_path / "jwt.pem"
    jwt.write_text("K", encoding="utf-8")
    backup_dir = backup_service.create_backup(_settings_for(db, jwt), data_dir=base)
    assert backup_service.read_manifest(backup_dir)["index_url"] is None


def test_backup_artifacts_are_owner_only(tmp_path):
    # The SQLite copy carries password/token hashes — it must get the same 0600
    # as the sibling secrets, and the backup dirs must be owner-only.
    import sys

    import pytest

    if sys.platform == "win32":
        pytest.skip("POSIX permission bits are a no-op on Windows")
    base = tmp_path / "data"
    base.mkdir()
    db = base / "dtxwiki.sqlite"
    _make_db(db, 1)
    jwt = tmp_path / "jwt.pem"
    jwt.write_text("K", encoding="utf-8")
    backup_dir = backup_service.create_backup(_settings_for(db, jwt), data_dir=base)

    assert ((backup_dir / "dtxwiki.sqlite").stat().st_mode & 0o777) == 0o600
    assert ((backup_dir / "manifest.json").stat().st_mode & 0o777) == 0o600
    assert (backup_dir.stat().st_mode & 0o777) == 0o700
    assert ((base / "backups").stat().st_mode & 0o777) == 0o700


def test_include_files_recorded_in_manifest(tmp_path):
    base = tmp_path / "data"
    base.mkdir()
    db = base / "dtxwiki.sqlite"
    _make_db(db, 1)
    jwt = tmp_path / "jwt.pem"
    jwt.write_text("K", encoding="utf-8")
    (base / "uploads").mkdir()
    (base / "uploads" / "a.png").write_bytes(b"img")
    settings = _settings_for(db, jwt)
    backup_dir = backup_service.create_backup(
        settings, data_dir=base, include_files=True
    )
    manifest = backup_service.read_manifest(backup_dir)
    assert manifest["includes_user_files"] is True
    names = {e["name"] for e in manifest["files"]}
    assert "files/uploads/a.png" in names
    backup_service.verify_backup_integrity(backup_dir)  # user-file entries verify


def test_include_files_restored(tmp_path):
    # Codex #44: an include_files backup must be RESTORABLE, not just recorded.
    base = tmp_path / "data"
    base.mkdir()
    db = base / "dtxwiki.sqlite"
    _make_db(db, 1)
    jwt = tmp_path / "jwt.pem"
    jwt.write_text("K", encoding="utf-8")
    (base / "uploads").mkdir()
    (base / "uploads" / "a.png").write_bytes(b"img")
    (base / "library").mkdir()
    (base / "library" / "doc.txt").write_text("hello", encoding="utf-8")
    settings = _settings_for(db, jwt)
    backup_dir = backup_service.create_backup(
        settings, data_dir=base, include_files=True
    )

    # Mutate/delete the live user files after the backup.
    import shutil as _shutil

    _shutil.rmtree(base / "uploads")
    (base / "library" / "doc.txt").write_text("CHANGED", encoding="utf-8")

    backup_service.restore_backup(backup_dir, settings, data_dir=base)

    assert (base / "uploads" / "a.png").read_bytes() == b"img"
    assert (base / "library" / "doc.txt").read_text(encoding="utf-8") == "hello"


def test_default_backup_checkpoints_configured_library_and_restores_it(tmp_path):
    from backend.context_versions.adapters.git_libgit2 import GitSnapshotStore
    from backend.context_versions.domain import ContentDescriptor, ContentPayload
    from backend.utils.content_hash import content_hash

    base = tmp_path / "data"
    base.mkdir()
    db = base / "dtxwiki.sqlite"
    _make_db(db, 1)
    jwt = tmp_path / "jwt.pem"
    jwt.write_text("K", encoding="utf-8")
    library_root = tmp_path / "external-library"
    blob, storage_key = _add_library_blob(db, library_root, b"source-payload")
    staging = library_root / "staging" / "abandoned.stage"
    staging.parent.mkdir(parents=True)
    staging.write_bytes(b"ephemeral")
    settings = _settings_for(db, jwt, library_root=library_root)
    historical_body = b"# Exact\r\ncontent  \r\n"
    git, workspace_id, page_id, historical_oid = _add_context_snapshot(
        db, base / "repositories", historical_body
    )
    current_id = uuid4()
    current_body = b"# Current\r\ncontent  \r\n"
    oid = git.commit(
        workspace_id=workspace_id,
        page_id=page_id,
        version_id=current_id,
        created_at=datetime(2026, 11, 10, tzinfo=UTC),
        payload=ContentPayload(current_body),
        parents=[historical_oid],
    )
    git.set_head(workspace_id, page_id, oid)
    with sqlite3.connect(db) as connection:
        historical_id = connection.execute(
            "SELECT id FROM context_page_version"
        ).fetchone()[0]
        connection.execute(
            "UPDATE context_page_version "
            "SET version_status='superseded_snapshot', body_md=NULL"
        )
        connection.execute(
            "INSERT INTO context_page_version "
            "(id, workspace_id, page_id, commit_oid, content_format, format_version, "
            "media_type, encoding, content_byte_size, body_md, content_hash) "
            "VALUES (?, ?, ?, ?, 'markdown', 1, 'text/markdown', 'utf-8', ?, ?, ?)",
            (
                current_id.hex,
                workspace_id.hex,
                page_id.hex,
                oid,
                len(current_body),
                current_body.decode(),
                content_hash(current_body.decode()),
            ),
        )
        connection.execute(
            "UPDATE context_page SET current_published_version_id=?",
            (current_id.hex,),
        )
    # SQL can roll back after Git creates objects and before any ref is set.
    # That workspace's empty refs directory still belongs to the checkpoint.
    orphan_workspace_id, orphan_page_id = uuid4(), uuid4()
    orphan_body = b"unreferenced publication candidate"
    orphan_oid = git.commit(
        workspace_id=orphan_workspace_id,
        page_id=orphan_page_id,
        version_id=uuid4(),
        created_at=datetime(2026, 11, 9, tzinfo=UTC),
        payload=ContentPayload(orphan_body),
        parents=[],
    )
    locks = base / "repositories" / ".locks"
    locks.mkdir(exist_ok=True)
    (locks / "ignored.lock").write_bytes(b"not checkpoint data")
    repository = git.repository_path(workspace_id)
    abandoned_pack = repository / ".pack-stage-leftover" / "pack"
    abandoned_pack.mkdir(parents=True)
    (abandoned_pack / "unfinished.pack").write_bytes(b"not a completed Git pack")
    (repository / ".operator-note").write_bytes(b"ordinary hidden file")

    # A post-Git snapshot with a lost mapping is corruption, not an empty
    # repository checkpoint. Refuse it before producing a full backup.
    with sqlite3.connect(db) as connection:
        connection.execute(
            "UPDATE context_page_version SET commit_oid=NULL WHERE id=?",
            (current_id.hex,),
        )
    with pytest.raises(
        backup_service.BackupIntegrityError, match="state or published pointer"
    ):
        backup_service.create_backup(settings, data_dir=base)
    with sqlite3.connect(db) as connection:
        connection.execute(
            "UPDATE context_page_version SET commit_oid=? WHERE id=?",
            (oid, current_id.hex),
        )

    # With no SQL body to compare, a historical mapping still binds the
    # normalized hash and the commit's version UUID to that exact row.
    with sqlite3.connect(db) as connection:
        connection.execute(
            "UPDATE context_page_version SET content_hash=? WHERE id=?",
            ("0" * 64, historical_id),
        )
    with pytest.raises(backup_service.BackupIntegrityError, match="hash differs"):
        backup_service.create_backup(settings, data_dir=base)
    with sqlite3.connect(db) as connection:
        connection.execute(
            "UPDATE context_page_version SET content_hash=?, commit_oid=? WHERE id=?",
            (content_hash(historical_body.decode()), oid, historical_id),
        )
    with pytest.raises(
        backup_service.BackupIntegrityError, match="reference validation failed"
    ):
        backup_service.create_backup(settings, data_dir=base)
    with sqlite3.connect(db) as connection:
        connection.execute(
            "UPDATE context_page_version SET commit_oid=? WHERE id=?",
            (historical_oid, historical_id),
        )

    first = backup_service.create_backup(settings, data_dir=base)
    second = backup_service.create_backup(settings, data_dir=base)
    first_manifest = backup_service.read_manifest(first)
    second_manifest = backup_service.read_manifest(second)

    assert first_manifest["schema"] == 3
    assert first_manifest["checkpoint_kind"] == "full"
    assert first_manifest["checkpoint_complete"] is True
    assert first_manifest["includes_library_blobs"] is True
    assert first_manifest["includes_context_repositories"] is True
    assert first_manifest["includes_user_files"] is False
    entry_name = f"files/library/blobs/{storage_key}"
    assert entry_name in {entry["name"] for entry in first_manifest["files"]}
    assert not (first / "files" / "library" / "staging").exists()
    assert not (first / "files" / "repositories" / ".locks").exists()
    repository_copy = first / "files" / "repositories" / repository.name
    assert not (repository_copy / ".pack-stage-leftover").exists()
    assert (repository_copy / ".operator-note").read_bytes() == b"ordinary hidden file"
    assert not any(
        ".pack-stage-leftover" in entry["name"] for entry in first_manifest["files"]
    )
    checkpoint_git = GitSnapshotStore(first / "files" / "repositories")
    assert checkpoint_git.list_heads(orphan_workspace_id) == {}
    assert (
        checkpoint_git.read(
            workspace_id=orphan_workspace_id,
            page_id=orphan_page_id,
            commit_oid=orphan_oid,
            descriptor=ContentDescriptor(),
        )
        == orphan_body
    )
    assert (
        first_manifest["library_checkpoint"]["tree_sha256"]
        == second_manifest["library_checkpoint"]["tree_sha256"]
    )

    blob.write_bytes(b"live-mutated")
    extra = library_root / "blobs" / "orphan"
    extra.write_bytes(b"not-in-checkpoint")
    with git.management_guard(workspace_id):
        git.purge_workspace(workspace_id)
    backup_service.restore_backup(first, settings, data_dir=base)

    assert blob.read_bytes() == b"source-payload"
    assert not extra.exists()
    assert not staging.exists()
    assert git.list_heads(workspace_id) == {page_id: oid}
    assert (
        git.read(
            workspace_id=workspace_id,
            page_id=page_id,
            commit_oid=oid,
            descriptor=ContentDescriptor(),
        )
        == current_body
    )
    assert (
        git.read(
            workspace_id=workspace_id,
            page_id=page_id,
            commit_oid=historical_oid,
            descriptor=ContentDescriptor(),
        )
        == historical_body
    )
    with sqlite3.connect(db) as connection:
        assert connection.execute(
            "SELECT body_md, content_hash FROM context_page_version WHERE id=?",
            (historical_id,),
        ).fetchone() == (None, content_hash(historical_body.decode()))
    assert git.list_heads(orphan_workspace_id) == {}
    assert (
        git.read(
            workspace_id=orphan_workspace_id,
            page_id=orphan_page_id,
            commit_oid=orphan_oid,
            descriptor=ContentDescriptor(),
        )
        == orphan_body
    )
    git.commit(
        workspace_id=orphan_workspace_id,
        page_id=orphan_page_id,
        version_id=uuid4(),
        created_at=datetime(2026, 11, 10, tzinfo=UTC),
        payload=ContentPayload(b"next candidate after restore"),
        parents=[orphan_oid],
    )

    # With no mapped snapshots, structural verification must still open each
    # copied repository. Removing an empty directory changes no file checksum.
    git.set_head(workspace_id, page_id, None)
    with sqlite3.connect(db) as connection:
        connection.execute("UPDATE context_page SET current_published_version_id=NULL")
        connection.execute(
            "UPDATE context_page_version SET body_md=? WHERE id=?",
            (historical_body.decode(), historical_id),
        )
        connection.execute(
            "UPDATE context_page_version SET version_status='draft', "
            "commit_oid=NULL, content_byte_size=NULL"
        )
    unmapped = backup_service.create_backup(settings, data_dir=base)
    unexpected = unmapped / "files" / "repositories" / "unexpected_empty"
    unexpected.mkdir()
    with pytest.raises(
        backup_service.BackupIntegrityError, match="unexpected Git repository entry"
    ):
        backup_service.verify_backup_integrity(unmapped)
    unexpected.rmdir()
    copied_orphan = unmapped / "files" / "repositories" / f"{orphan_workspace_id}.git"
    (copied_orphan / "refs").rename(copied_orphan / ".missing-refs")
    with pytest.raises(
        backup_service.BackupIntegrityError,
        match="Git checkpoint reference validation failed",
    ):
        backup_service.verify_backup_integrity(unmapped)


def test_create_backup_rejects_db_reference_to_missing_source_blob(tmp_path):
    import pytest

    base = tmp_path / "data"
    base.mkdir()
    db = base / "dtxwiki.sqlite"
    _make_db(db, 1)
    jwt = tmp_path / "jwt.pem"
    jwt.write_text("K", encoding="utf-8")
    library_root = tmp_path / "library"
    library_root.mkdir()
    content = b"missing"
    sha256 = hashlib.sha256(content).hexdigest()
    storage_key = f"sha256/{sha256[:2]}/{sha256[2:4]}/{sha256}"
    connection = sqlite3.connect(str(db))
    try:
        connection.execute(
            "CREATE TABLE library_blob "
            "(sha256 TEXT NOT NULL, byte_size INTEGER NOT NULL, "
            "storage_key TEXT NOT NULL)"
        )
        connection.execute(
            "INSERT INTO library_blob VALUES (?, ?, ?)",
            (sha256, len(content), storage_key),
        )
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(backup_service.BackupIntegrityError, match="missing blob"):
        backup_service.create_backup(
            _settings_for(db, jwt, library_root=library_root), data_dir=base
        )

    assert list((base / "backups").iterdir()) == []


def test_create_backup_rejects_context_media_reference_to_missing_blob(tmp_path):
    import pytest

    base = tmp_path / "data"
    base.mkdir()
    db = base / "dtxwiki.sqlite"
    _make_db(db, 1)
    jwt = tmp_path / "jwt.pem"
    jwt.write_text("K", encoding="utf-8")
    library_root = tmp_path / "library"
    library_root.mkdir()
    content = b"missing-context-media"
    sha256 = hashlib.sha256(content).hexdigest()
    workspace_id = "00000000-0000-0000-0000-000000000001"
    blob_id = "00000000-0000-0000-0000-000000000002"
    storage_key = f"media/{workspace_id}/{blob_id}/1/{sha256}"
    connection = sqlite3.connect(str(db))
    try:
        connection.executescript(
            "CREATE TABLE stored_blob ("
            "workspace_id TEXT NOT NULL, id TEXT NOT NULL, sha256 TEXT NOT NULL);"
            "CREATE TABLE blob_incarnation ("
            "workspace_id TEXT NOT NULL, blob_id TEXT NOT NULL, "
            "blob_epoch INTEGER NOT NULL, byte_size INTEGER NOT NULL, "
            "storage_key TEXT NOT NULL);"
            "CREATE TABLE context_media_asset ("
            "workspace_id TEXT NOT NULL, blob_id TEXT NOT NULL, "
            "blob_epoch INTEGER NOT NULL);"
        )
        connection.execute(
            "INSERT INTO stored_blob VALUES (?, ?, ?)",
            (workspace_id, blob_id, sha256),
        )
        connection.execute(
            "INSERT INTO blob_incarnation VALUES (?, ?, ?, ?, ?)",
            (workspace_id, blob_id, 1, len(content), storage_key),
        )
        connection.execute(
            "INSERT INTO context_media_asset VALUES (?, ?, ?)",
            (workspace_id, blob_id, 1),
        )
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(backup_service.BackupIntegrityError, match="missing blob"):
        backup_service.create_backup(
            _settings_for(db, jwt, library_root=library_root), data_dir=base
        )

    assert list((base / "backups").iterdir()) == []


def test_create_backup_rejects_library_artifact_reference_to_missing_blob(tmp_path):
    """A-1: conversion- and preview-stage artifacts share one physical table
    now, so this single fixture (previously a separate
    library_preview_artifact table) covers the invariant for both stages."""
    import pytest

    base = tmp_path / "data"
    base.mkdir()
    db = base / "dtxwiki.sqlite"
    _make_db(db, 1)
    jwt = tmp_path / "jwt.pem"
    jwt.write_text("K", encoding="utf-8")
    library_root = tmp_path / "library"
    library_root.mkdir()
    content = b"missing-library-artifact"
    sha256 = hashlib.sha256(content).hexdigest()
    workspace_id = "00000000-0000-0000-0000-000000000001"
    blob_id = "00000000-0000-0000-0000-000000000002"
    storage_key = f"media/{workspace_id}/{blob_id}/1/{sha256}"
    connection = sqlite3.connect(str(db))
    try:
        connection.executescript(
            "CREATE TABLE stored_blob ("
            "workspace_id TEXT NOT NULL, id TEXT NOT NULL, sha256 TEXT NOT NULL);"
            "CREATE TABLE blob_incarnation ("
            "workspace_id TEXT NOT NULL, blob_id TEXT NOT NULL, "
            "blob_epoch INTEGER NOT NULL, byte_size INTEGER NOT NULL, "
            "storage_key TEXT NOT NULL);"
            "CREATE TABLE library_artifact ("
            "blob_workspace_id TEXT NOT NULL, blob_id TEXT NOT NULL, "
            "blob_epoch INTEGER NOT NULL);"
        )
        connection.execute(
            "INSERT INTO stored_blob VALUES (?, ?, ?)",
            (workspace_id, blob_id, sha256),
        )
        connection.execute(
            "INSERT INTO blob_incarnation VALUES (?, ?, ?, ?, ?)",
            (workspace_id, blob_id, 1, len(content), storage_key),
        )
        connection.execute(
            "INSERT INTO library_artifact VALUES (?, ?, ?)",
            (workspace_id, blob_id, 1),
        )
        connection.commit()
    finally:
        connection.close()

    with pytest.raises(backup_service.BackupIntegrityError, match="missing blob"):
        backup_service.create_backup(
            _settings_for(db, jwt, library_root=library_root), data_dir=base
        )

    assert list((base / "backups").iterdir()) == []


def test_verify_rejects_manifest_traversal_and_duplicate_paths(tmp_path):
    import pytest

    base = tmp_path / "data"
    base.mkdir()
    db = base / "dtxwiki.sqlite"
    _make_db(db, 1)
    jwt = tmp_path / "jwt.pem"
    jwt.write_text("K", encoding="utf-8")
    backup_dir = backup_service.create_backup(_settings_for(db, jwt), data_dir=base)
    manifest = backup_service.read_manifest(backup_dir)
    manifest["files"][0]["name"] = "../outside.sqlite"
    backup_service.write_manifest(backup_dir, manifest)

    with pytest.raises(backup_service.BackupIntegrityError, match="unsafe"):
        backup_service.verify_backup_integrity(backup_dir)

    manifest["files"][0]["name"] = "dtxwiki.sqlite"
    manifest["files"].append(dict(manifest["files"][0]))
    backup_service.write_manifest(backup_dir, manifest)
    with pytest.raises(backup_service.BackupIntegrityError, match="duplicate"):
        backup_service.verify_backup_integrity(backup_dir)


def test_verify_rejects_link_in_library_checkpoint(tmp_path):
    import pytest

    base = tmp_path / "data"
    base.mkdir()
    db = base / "dtxwiki.sqlite"
    _make_db(db, 1)
    jwt = tmp_path / "jwt.pem"
    jwt.write_text("K", encoding="utf-8")
    library_root = tmp_path / "library"
    _, storage_key = _add_library_blob(db, library_root, b"payload")
    settings = _settings_for(db, jwt, library_root=library_root)
    backup_dir = backup_service.create_backup(settings, data_dir=base)
    member = backup_dir / "files" / "library" / "blobs" / Path(storage_key)
    external = tmp_path / "external"
    external.write_bytes(b"payload")
    member.unlink()
    try:
        os.symlink(external, member)
    except OSError as exc:
        pytest.skip(f"symlink creation unavailable: {exc}")

    with pytest.raises(backup_service.BackupIntegrityError, match="link or reparse"):
        backup_service.verify_backup_integrity(backup_dir)


def test_restore_refuses_partial_library_checkpoint_before_cutover(tmp_path):
    import pytest

    base = tmp_path / "data"
    base.mkdir()
    db = base / "dtxwiki.sqlite"
    _make_db(db, 1)
    jwt = tmp_path / "jwt.pem"
    jwt.write_text("K", encoding="utf-8")
    library_root = tmp_path / "library"
    blob, _ = _add_library_blob(db, library_root, b"checkpoint")
    settings = _settings_for(db, jwt, library_root=library_root)
    backup_dir = backup_service.create_backup(settings, data_dir=base)
    backed_blob = next((backup_dir / "files" / "library").rglob(blob.name))
    backed_blob.unlink()
    blob.write_bytes(b"live-state")
    _make_db(db, 1)

    with pytest.raises(backup_service.BackupIntegrityError):
        backup_service.restore_backup(backup_dir, settings, data_dir=base)

    assert blob.read_bytes() == b"live-state"
    assert _row_count(db) == 2


def test_full_restore_rolls_back_library_when_db_cutover_fails(tmp_path, monkeypatch):
    import pytest

    base = tmp_path / "data"
    base.mkdir()
    db = base / "dtxwiki.sqlite"
    _make_db(db, 1)
    jwt = tmp_path / "jwt.pem"
    jwt.write_text("K", encoding="utf-8")
    library_root = tmp_path / "library"
    blob, _ = _add_library_blob(db, library_root, b"checkpoint")
    settings = _settings_for(db, jwt, library_root=library_root)
    git, workspace_id, _, _ = _add_context_snapshot(
        db, base / "repositories", b"checkpoint Git body"
    )
    backup_dir = backup_service.create_backup(settings, data_dir=base)
    extra = git.repository_path(workspace_id) / "live-state"
    extra.write_bytes(b"survives failed restore")
    blob.write_bytes(b"live-state")
    _make_db(db, 1)

    real_replace = backup_service.os.replace

    def fail_db_install(source, destination):
        source_path = Path(source)
        destination_path = Path(destination)
        if (
            source_path.name.startswith(f".{db.name}.restore-new-")
            and destination_path == db
        ):
            raise OSError("injected DB cutover failure")
        return real_replace(source, destination)

    monkeypatch.setattr(backup_service.os, "replace", fail_db_install)
    with pytest.raises(
        backup_service.BackupIntegrityError, match="prior state recovered"
    ):
        backup_service.restore_backup(backup_dir, settings, data_dir=base)

    assert blob.read_bytes() == b"live-state"
    assert _row_count(db) == 2
    assert extra.read_bytes() == b"survives failed restore"
    assert not list(tmp_path.rglob("*.restore-new-*"))
    assert not list(tmp_path.rglob("*.restore-old-*"))


def test_restore_rejects_manifest_claiming_partial_full_checkpoint(tmp_path):
    import pytest

    base = tmp_path / "data"
    base.mkdir()
    db = base / "dtxwiki.sqlite"
    _make_db(db, 1)
    jwt = tmp_path / "jwt.pem"
    jwt.write_text("K", encoding="utf-8")
    settings = _settings_for(db, jwt)
    backup_dir = backup_service.create_backup(settings, data_dir=base)
    manifest = backup_service.read_manifest(backup_dir)
    manifest["checkpoint_complete"] = False
    backup_service.write_manifest(backup_dir, manifest)
    _make_db(db, 1)

    with pytest.raises(backup_service.BackupIntegrityError, match="partial"):
        backup_service.restore_backup(backup_dir, settings, data_dir=base)

    assert _row_count(db) == 2


def test_list_backups_ignores_incomplete_staging_directory(tmp_path):
    base = tmp_path / "data"
    incomplete = base / "backups" / ".0.1.0.incomplete-test"
    incomplete.mkdir(parents=True)
    backup_service.write_manifest(
        incomplete,
        {
            "schema": 1,
            "dtxwiki_version": "0.1.0",
            "created_utc": "2026-08-04T00:00:00Z",
            "files": [],
        },
    )
    assert backup_service.list_backups(base) == []


def test_backup_rejects_library_root_overlapping_backups(tmp_path):
    import pytest

    base = tmp_path / "data"
    base.mkdir()
    db = base / "dtxwiki.sqlite"
    _make_db(db, 1)
    jwt = tmp_path / "jwt.pem"
    jwt.write_text("K", encoding="utf-8")

    with pytest.raises(backup_service.BackupIntegrityError, match="overlap"):
        backup_service.create_backup(
            _settings_for(db, jwt, library_root=base), data_dir=base
        )


def test_backup_enforces_per_blob_checkpoint_bound(tmp_path, monkeypatch):
    import pytest

    base = tmp_path / "data"
    base.mkdir()
    db = base / "dtxwiki.sqlite"
    _make_db(db, 1)
    jwt = tmp_path / "jwt.pem"
    jwt.write_text("K", encoding="utf-8")
    library_root = tmp_path / "library"
    _add_library_blob(db, library_root, b"too-large")
    monkeypatch.setattr(backup_service, "MAX_CHECKPOINT_FILE_BYTES", 2)

    with pytest.raises(backup_service.BackupIntegrityError, match="size limit"):
        backup_service.create_backup(
            _settings_for(db, jwt, library_root=library_root), data_dir=base
        )

    assert list((base / "backups").iterdir()) == []
