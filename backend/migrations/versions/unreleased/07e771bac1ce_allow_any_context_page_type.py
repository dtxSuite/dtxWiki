"""Allow any Context page type.

Revision ID: 07e771bac1ce
Revises: a73ab6a2ef86
Create Date: 2026-12-24 17:05:25.762891
"""

import sqlalchemy as sa
from alembic import context, op

revision = "07e771bac1ce"
down_revision = "a73ab6a2ef86"
branch_labels = None
depends_on = None

_RULE = "context_page_page_type_check"
_FIXED_TYPES = (
    "overview",
    "source",
    "entity",
    "concept",
    "synthesis",
    "comparison",
    "decision",
    "contradiction",
    "query",
    "guide",
)


def upgrade() -> None:
    with op.batch_alter_table("context_page") as batch:
        batch.drop_constraint(_RULE, type_="check")


def downgrade() -> None:
    _assert_downgrade_safe()
    allowed = ", ".join(f"'{value}'" for value in _FIXED_TYPES)
    with op.batch_alter_table("context_page") as batch:
        batch.create_check_constraint(_RULE, f"page_type IN ({allowed})")


def _assert_downgrade_safe() -> None:
    """The older application cannot read any other type, in a page or a version."""
    if context.is_offline_mode():
        raise RuntimeError("Downgrading 07e771bac1ce requires an online database")
    page = sa.table("context_page", sa.column("page_type", sa.Text()))
    version = sa.table(
        "context_page_version", sa.column("page_metadata", sa.JSON(none_as_null=True))
    )
    version_type = version.c.page_metadata["page_type"].as_string()
    connection = op.get_bind()
    for table, column in ((page, page.c.page_type), (version, version_type)):
        if connection.scalar(
            sa.select(sa.literal(1))
            .select_from(table)
            .where(column.not_in(_FIXED_TYPES))
            .limit(1)
        ):
            raise RuntimeError(
                "Cannot downgrade: Context pages or versions use page types the "
                "older schema does not allow. Restore the backup taken before "
                "the upgrade."
            )
