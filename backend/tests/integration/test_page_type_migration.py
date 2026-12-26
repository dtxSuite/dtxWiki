import os
from uuid import uuid4

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config

from backend.app.bootstrap import resolve_alembic_ini, resolve_migrations_dir
from backend.tests.utils.migration_paths import configure_test_repositories
from backend.tests.utils.postgres import drop_reflected_postgres_metadata

_PARENT = "a73ab6a2ef86"
_REVISION = "07e771bac1ce"


@pytest.mark.release_migration
@pytest.mark.parametrize(
    "dialect",
    ["sqlite", pytest.param("postgresql", marks=pytest.mark.xdist_group("postgres"))],
)
def test_page_type_rule_migration_traversal(tmp_path, dialect):
    url = (
        f"sqlite+pysqlite:///{tmp_path / 'page-types.sqlite'}"
        if dialect == "sqlite"
        else os.getenv("DTXWIKI_POSTGRES_MIGRATION_TEST_DATABASE_URL")
    )
    if not url or not url.startswith(dialect):
        pytest.skip("requires a dedicated PostgreSQL migration test database")
    engine = sa.create_engine(url)
    assert not sa.inspect(engine).get_table_names()
    config = Config(str(resolve_alembic_ini()))
    config.set_main_option("script_location", str(resolve_migrations_dir()))
    config.set_main_option("sqlalchemy.url", url)
    configure_test_repositories(config)
    page_id, workspace_id = uuid4(), uuid4()

    def shape():
        inspector = sa.inspect(engine)
        return (
            {index["name"] for index in inspector.get_indexes("context_page")},
            {key["name"] for key in inspector.get_foreign_keys("context_page")},
            {rule["name"] for rule in inspector.get_check_constraints("context_page")},
        )

    def set_type(value):
        with engine.begin() as connection:
            connection.execute(
                sa.text("UPDATE context_page SET page_type = :value"), {"value": value}
            )

    try:
        command.upgrade(config, _PARENT)
        before = shape()
        with engine.begin() as connection:
            connection.execute(
                sa.text(
                    "INSERT INTO workspace (id, slug, title, name, goal, "
                    "default_language, library_policy, write_policy, "
                    "citation_policy, agent_injection_policy, review_policy, "
                    "lint_policy, auto_fix_enabled, visibility, join_policy, "
                    "created_by_actor_id, owner_actor_id, updated_at, created_at, "
                    "directory_title_key) VALUES (:id, 'types', 'Types', 'Types', "
                    "'fixture', 'en', '{}', '{}', '{}', '{}', '{}', '{}', false, "
                    "'private', 'invite_only', :id, :id, CURRENT_TIMESTAMP, "
                    "CURRENT_TIMESTAMP, 'types')"
                ).bindparams(sa.bindparam("id", workspace_id, type_=sa.Uuid()))
            )
            connection.execute(
                sa.text(
                    "INSERT INTO context_page (id, workspace_id, slug, title, "
                    "page_type, tags, aliases, lifecycle_status, is_public, "
                    "stale_candidate, created_at, updated_at) VALUES (:id, "
                    ":workspace_id, 'kept', 'Kept', 'guide', '[]', '[]', 'draft', "
                    "false, false, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
                ).bindparams(
                    sa.bindparam("id", page_id, type_=sa.Uuid()),
                    sa.bindparam("workspace_id", workspace_id, type_=sa.Uuid()),
                )
            )
        with pytest.raises(sa.exc.DBAPIError):
            set_type("Metric")

        command.upgrade(config, _REVISION)
        assert shape() == (
            before[0],
            before[1],
            before[2] - {"context_page_page_type_check"},
        )
        with engine.connect() as connection:
            assert connection.scalar(sa.text("SELECT page_type FROM context_page")) == (
                "guide"
            )
        set_type("Metric")
        with pytest.raises(RuntimeError, match="Restore the backup"):
            command.downgrade(config, _PARENT)

        set_type("guide")
        command.downgrade(config, _PARENT)
        assert shape() == before
        command.upgrade(config, _REVISION)
        set_type("Metric")
    finally:
        if dialect == "postgresql":
            drop_reflected_postgres_metadata(engine)
        engine.dispose()
