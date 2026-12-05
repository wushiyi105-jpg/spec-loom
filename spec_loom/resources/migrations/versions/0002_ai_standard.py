"""BYOK configuration, assistant tasks, settings and raw response audit

Revision ID: 0002_ai_standard
Revises: 0001_initial
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0002_ai_standard"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ai_config",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("base_url", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("key_ciphertext", sa.Text(), nullable=False),
        sa.Column("key_last4", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("updated_at", sa.Text(), nullable=False),
    )
    op.create_table(
        "assistant_tasks",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("requirement_id", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("mode", sa.Text(), nullable=False, server_default="model"),
        sa.Column("config_version", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("config_fingerprint", sa.Text(), nullable=False, server_default=""),
        sa.Column("scope_json", sa.Text(), nullable=False),
        sa.Column("result_json", sa.Text()),
        sa.Column("trace_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("calls_used", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("budget_calls", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("cancel_requested", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
    )
    op.create_index("idx_assistant_tasks_requirement", "assistant_tasks", ["requirement_id", "created_at"])
    op.create_table(
        "app_settings",
        sa.Column("key", sa.Text(), primary_key=True),
        sa.Column("value", sa.Text(), nullable=False, server_default=""),
        sa.Column("updated_at", sa.Text(), nullable=False),
    )
    op.create_table(
        "raw_model_responses",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("task_id", sa.Text(), nullable=False),
        sa.Column("step", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
    )
    op.create_index("idx_raw_model_task", "raw_model_responses", ["task_id", "step"], unique=False)


def downgrade() -> None:
    op.drop_index("idx_raw_model_task", table_name="raw_model_responses")
    op.drop_table("raw_model_responses")
    op.drop_table("app_settings")
    op.drop_index("idx_assistant_tasks_requirement", table_name="assistant_tasks")
    op.drop_table("assistant_tasks")
    op.drop_table("ai_config")
