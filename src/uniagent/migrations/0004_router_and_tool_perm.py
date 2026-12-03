"""Add tool perm_node, mounted agent routing tables, and unified resource bindings.

Revision ID: 0004_uniagent_router
Revises: 0003_uniagent_model
Create Date: 2026-12-03 15:10:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_uniagent_router"
down_revision: str | Sequence[str] | None = "0003_uniagent_model"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _is_target_bind(name: str) -> bool:
    return name in ("", "uniagent")


def upgrade(name: str = "") -> None:
    if not _is_target_bind(name):
        return

    with op.batch_alter_table("uniagent_tool_policy") as batch_op:
        batch_op.add_column(sa.Column("perm_node", sa.String(length=128), nullable=True))

    op.drop_table("uniagent_skill_policy")

    op.create_table(
        "uniagent_binding",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("resource_kind", sa.String(length=16), nullable=False),
        sa.Column("resource_name", sa.String(length=128), nullable=False),
        sa.Column("target_agent", sa.String(length=64), nullable=False),
        sa.Column("scope_key", sa.String(length=256), nullable=False),
        sa.Column("perm_node", sa.String(length=128), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "resource_kind",
            "resource_name",
            "target_agent",
            "scope_key",
            name="uq_uniagent_binding",
        ),
    )
    op.create_index("ix_uniagent_binding_kind", "uniagent_binding", ["resource_kind"])
    op.create_index("ix_uniagent_binding_name", "uniagent_binding", ["resource_name"])
    op.create_index("ix_uniagent_binding_target", "uniagent_binding", ["target_agent"])
    op.create_index("ix_uniagent_binding_scope", "uniagent_binding", ["scope_key"])

    op.create_table(
        "uniagent_agent_policy",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("scope_key", sa.String(length=256), nullable=False),
        sa.Column("agent_key", sa.String(length=64), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("scope_key", "agent_key", name="uq_uniagent_agent_policy"),
    )
    op.create_index("ix_uniagent_agent_policy_scope", "uniagent_agent_policy", ["scope_key"])
    op.create_index("ix_uniagent_agent_policy_key", "uniagent_agent_policy", ["agent_key"])

    op.create_table(
        "uniagent_scene_route",
        sa.Column("session_key", sa.String(length=256), nullable=False),
        sa.Column("agent_key", sa.String(length=64), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("session_key"),
    )


def downgrade(name: str = "") -> None:
    if not _is_target_bind(name):
        return
    op.drop_table("uniagent_scene_route")
    op.drop_table("uniagent_agent_policy")
    op.drop_table("uniagent_binding")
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
    with op.batch_alter_table("uniagent_tool_policy") as batch_op:
        batch_op.drop_column("perm_node")
