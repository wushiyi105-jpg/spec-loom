"""Execution leases, input fingerprints and idempotent saves

Revision ID: 0003_execution_gates
Revises: 0002_ai_standard
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0003_execution_gates"
down_revision = "0002_ai_standard"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "requirements",
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
    )
    op.add_column(
        "assistant_tasks",
        sa.Column("input_fingerprint", sa.Text(), nullable=False, server_default=""),
    )
    op.add_column(
        "assistant_tasks",
        sa.Column("requirement_revision", sa.Integer(), nullable=False, server_default="1"),
    )
    op.add_column(
        "assistant_tasks",
        sa.Column("execution_token", sa.Text(), nullable=False, server_default=""),
    )
    op.add_column(
        "assistant_tasks",
        sa.Column("lease_expires_at", sa.Text(), nullable=False, server_default=""),
    )
    op.add_column(
        "assistant_tasks",
        sa.Column("saved_spec_id", sa.Text(), nullable=False, server_default=""),
    )
    op.add_column(
        "assistant_tasks",
        sa.Column("saved_spec_version", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_table(
        "ai_config_meta",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("generation", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("updated_at", sa.Text(), nullable=False),
    )
    op.execute(
        sa.text(
            "INSERT INTO ai_config_meta(id, generation, updated_at) "
            "SELECT 1, COALESCE((SELECT MAX(version) FROM ai_config), 0), "
            "COALESCE((SELECT MAX(updated_at) FROM ai_config), '1970-01-01T00:00:00+00:00')"
        )
    )
    op.create_table(
        "assistant_saves",
        sa.Column("task_id", sa.Text(), primary_key=True),
        sa.Column("spec_id", sa.Text(), nullable=False),
        sa.Column("requirement_id", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("assistant_saves")
    op.drop_table("ai_config_meta")
    op.drop_column("assistant_tasks", "saved_spec_version")
    op.drop_column("assistant_tasks", "saved_spec_id")
    op.drop_column("assistant_tasks", "lease_expires_at")
    op.drop_column("assistant_tasks", "execution_token")
    op.drop_column("assistant_tasks", "requirement_revision")
    op.drop_column("assistant_tasks", "input_fingerprint")
    op.drop_column("requirements", "revision")
