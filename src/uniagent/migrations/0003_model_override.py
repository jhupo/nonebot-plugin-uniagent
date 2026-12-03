"""Add runtime model override table.

Revision ID: 0003_uniagent_model
Revises: 0002_uniagent_policies
Create Date: 2026-12-03 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003_uniagent_model"
down_revision: str | Sequence[str] | None = "0002_uniagent_policies"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _is_target_bind(name: str) -> bool:
    return name in ("", "uniagent")


def upgrade(name: str = "") -> None:
    if not _is_target_bind(name):
        return
    op.create_table(
        "uniagent_model_override",
        sa.Column("scope_key", sa.String(length=256), nullable=False),
        sa.Column("model_name", sa.String(length=256), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("scope_key"),
    )


def downgrade(name: str = "") -> None:
    if not _is_target_bind(name):
        return
    op.drop_table("uniagent_model_override")
