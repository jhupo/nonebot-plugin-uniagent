"""Add persisted per-session file store table.

Revision ID: 0005_uniagent_files
Revises: 0004_uniagent_router
Create Date: 2026-12-07 11:15:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005_uniagent_files"
down_revision: str | Sequence[str] | None = "0004_uniagent_router"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _is_target_bind(name: str) -> bool:
    return name in ("", "uniagent")


def upgrade(name: str = "") -> None:
    if not _is_target_bind(name):
        return

    op.create_table(
        "uniagent_file",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("session_key", sa.String(length=256), nullable=False),
        sa.Column("name", sa.String(length=256), nullable=False),
        sa.Column("mime_type", sa.String(length=128), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("storage_path", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_uniagent_file_session_key", "uniagent_file", ["session_key"])


def downgrade(name: str = "") -> None:
    if not _is_target_bind(name):
        return
    op.drop_index("ix_uniagent_file_session_key", table_name="uniagent_file")
    op.drop_table("uniagent_file")
