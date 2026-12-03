"""Add dynamic MCP server, tool policy, and skill policy tables.

Revision ID: 0002_uniagent_policies
Revises: 0001_uniagent
Create Date: 2026-12-03 09:35:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_uniagent_policies"
down_revision: str | Sequence[str] | None = "0001_uniagent"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _is_target_bind(name: str) -> bool:
    return name in ("", "uniagent")


def upgrade(name: str = "") -> None:
    if not _is_target_bind(name):
        return

    op.create_table(
        "uniagent_mcp_server",
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("transport", sa.String(length=32), nullable=False),
        sa.Column("command", sa.String(length=256), nullable=True),
        sa.Column("args", sa.JSON(), nullable=False),
        sa.Column("env", sa.JSON(), nullable=False),
        sa.Column("url", sa.String(length=512), nullable=True),
        sa.Column("headers", sa.JSON(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("name"),
    )

    op.create_table(
        "uniagent_tool_policy",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("scope_key", sa.String(length=256), nullable=False),
        sa.Column("tool_name", sa.String(length=128), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("require_approval", sa.Boolean(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("scope_key", "tool_name", name="uq_uniagent_tool_policy"),
    )
    op.create_index("ix_uniagent_tool_policy_scope", "uniagent_tool_policy", ["scope_key"])
    op.create_index("ix_uniagent_tool_policy_name", "uniagent_tool_policy", ["tool_name"])

    op.create_table(
        "uniagent_skill_policy",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("scope_key", sa.String(length=256), nullable=False),
        sa.Column("skill_name", sa.String(length=128), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("scope_key", "skill_name", name="uq_uniagent_skill_policy"),
    )
    op.create_index("ix_uniagent_skill_policy_scope", "uniagent_skill_policy", ["scope_key"])
    op.create_index("ix_uniagent_skill_policy_name", "uniagent_skill_policy", ["skill_name"])


def downgrade(name: str = "") -> None:
    if not _is_target_bind(name):
        return
    op.drop_table("uniagent_skill_policy")
    op.drop_table("uniagent_tool_policy")
    op.drop_table("uniagent_mcp_server")
