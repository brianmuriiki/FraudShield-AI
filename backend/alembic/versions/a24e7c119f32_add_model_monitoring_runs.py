"""add persisted model drift monitoring windows

Revision ID: a24e7c119f32
Revises: 9ac41f2b7d31
Create Date: 2026-11-28
"""
from alembic import op
import sqlalchemy as sa


revision = "a24e7c119f32"
down_revision = "9ac41f2b7d31"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "model_monitoring_runs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("window_number", sa.Integer(), nullable=False),
        sa.Column("reference_id", sa.String(length=128), nullable=True),
        sa.Column("window_start_transaction_id", sa.Integer(), nullable=True),
        sa.Column("window_end_transaction_id", sa.Integer(), nullable=True),
        sa.Column("sample_size", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("feature_drift_json", sa.Text(), nullable=False),
        sa.Column("prediction_drift_json", sa.Text(), nullable=False),
        sa.Column("performance_json", sa.Text(), nullable=False),
        sa.Column("window_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("window_ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["window_start_transaction_id"], ["transactions.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["window_end_transaction_id"], ["transactions.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("window_end_transaction_id", name="uq_monitoring_window_end"),
    )
    op.create_index("ix_model_monitoring_runs_window_number", "model_monitoring_runs", ["window_number"])
    op.create_index("ix_model_monitoring_runs_status", "model_monitoring_runs", ["status"])
    op.create_index("ix_model_monitoring_runs_created_at", "model_monitoring_runs", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_model_monitoring_runs_created_at", table_name="model_monitoring_runs")
    op.drop_index("ix_model_monitoring_runs_status", table_name="model_monitoring_runs")
    op.drop_index("ix_model_monitoring_runs_window_number", table_name="model_monitoring_runs")
    op.drop_table("model_monitoring_runs")
