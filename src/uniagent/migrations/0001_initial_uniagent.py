"""Initial schema for nonebot-plugin-uniagent.

Revision ID: 0001_uniagent
Revises:
Create Date: 2026-12-03 00:20:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001_uniagent"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = ("uniagent",)
depends_on: str | Sequence[str] | None = None


def _is_target_bind(name: str) -> bool:
    return name in ("", "uniagent")


def upgrade(name: str = "") -> None:
    if not _is_target_bind(name):
        return

    op.create_table(
        "uniagent_approval",
        sa.Column("approval_id", sa.String(length=32), nullable=False),
        sa.Column("session_key", sa.String(length=256), nullable=False),
        sa.Column("agent_name", sa.String(length=128), nullable=False),
        sa.Column("resumable_key", sa.String(length=128), nullable=False),
        sa.Column("requester_id", sa.String(length=128), nullable=False),
        sa.Column("item_kind", sa.String(length=16), nullable=False),
        sa.Column("tool_name", sa.String(length=128), nullable=False),
        sa.Column("tool_args", sa.JSON(), nullable=False),
        sa.Column("run_state_json", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("decided_by", sa.String(length=128), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("approval_id"),
    )
    op.create_index("ix_uniagent_approval_session", "uniagent_approval", ["session_key"])
    op.create_index("ix_uniagent_approval_status", "uniagent_approval", ["status"])

    op.create_table(
        "uniagent_sandbox_state",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("session_key", sa.String(length=256), nullable=False),
        sa.Column("agent_name", sa.String(length=128), nullable=False),
        sa.Column("session_state_json", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("session_key"),
    )
    op.create_index("ix_uniagent_sandbox_session", "uniagent_sandbox_state", ["session_key"])


def downgrade(name: str = "") -> None:
    if not _is_target_bind(name):
        return
    op.drop_table("uniagent_sandbox_state")
    op.drop_table("uniagent_approval")
