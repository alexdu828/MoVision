"""趋势风险分析结果表

Revision ID: 0038
Revises: 0037
"""
from alembic import op
import sqlalchemy as sa

revision = "0038"
down_revision = "0037"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "patrol_trend_risks",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("task_id", sa.Integer(), sa.ForeignKey("public.patrol_inspection_tasks.id", ondelete="SET NULL"), nullable=True),
        sa.Column("template_id", sa.Integer(), nullable=True),
        sa.Column("template_name", sa.String(length=200), nullable=True),
        sa.Column("host_id", sa.Integer(), nullable=True),
        sa.Column("host_name", sa.String(length=200), nullable=True),
        sa.Column("host_ip", sa.String(length=50), nullable=True),
        sa.Column("check_type", sa.String(length=50), nullable=True),
        sa.Column("check_name", sa.String(length=200), nullable=True),
        sa.Column("item_id", sa.Integer(), nullable=True),
        sa.Column("item_key", sa.String(length=512), nullable=True),
        sa.Column("instance", sa.String(length=200), nullable=True),
        sa.Column("trend_type", sa.String(length=50), nullable=True),
        sa.Column("trend_label", sa.String(length=100), nullable=True),
        sa.Column("risk_level", sa.String(length=20), nullable=True),
        sa.Column("current_value", sa.Float(), nullable=True),
        sa.Column("threshold", sa.Float(), nullable=True),
        sa.Column("forecast_value", sa.Float(), nullable=True),
        sa.Column("timeleft_days", sa.Float(), nullable=True),
        sa.Column("source", sa.String(length=30), nullable=True),
        sa.Column("algorithm", sa.String(length=50), nullable=True),
        sa.Column("native_function", sa.String(length=50), nullable=True),
        sa.Column("fallback_reason", sa.Text(), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("backtest_mape", sa.Float(), nullable=True),
        sa.Column("data_points", sa.Integer(), nullable=True),
        sa.Column("quality", sa.JSON(), nullable=True),
        sa.Column("details", sa.JSON(), nullable=True),
        sa.Column("detected_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        schema="public",
        comment="趋势风险分析结果",
    )
    op.create_index("ix_patrol_trend_risks_task_id", "patrol_trend_risks", ["task_id"], schema="public")
    op.create_index("ix_patrol_trend_risks_host_id", "patrol_trend_risks", ["host_id"], schema="public")
    op.create_index("ix_patrol_trend_risks_trend_type", "patrol_trend_risks", ["trend_type"], schema="public")


def downgrade() -> None:
    op.drop_table("patrol_trend_risks", schema="public")
