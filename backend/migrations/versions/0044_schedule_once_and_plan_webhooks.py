"""单次调度时间与计划级 Webhook 目标

Revision ID: 0044
Revises: 0043

- patrol_schedule_jobs 增加 run_at：单次调度（once）执行时间。
- patrol_report_plans 增加 wechat_webhook / dingtalk_webhook：计划级群机器人目标，
  为空时回退全局通知配置。
"""
from alembic import op
import sqlalchemy as sa

revision = "0044"
down_revision = "0043"
branch_labels = None
depends_on = None

JOBS = "patrol_schedule_jobs"
PLANS = "patrol_report_plans"


def upgrade() -> None:
    op.add_column(
        JOBS,
        sa.Column("run_at", sa.DateTime(), nullable=True,
                  comment="单次执行时间（once 类型时使用）"),
        schema="public",
    )
    op.add_column(
        PLANS,
        sa.Column("wechat_webhook", sa.String(500), nullable=False, server_default="",
                  comment="计划级企业微信 Webhook；空=回退全局配置"),
        schema="public",
    )
    op.add_column(
        PLANS,
        sa.Column("dingtalk_webhook", sa.String(500), nullable=False, server_default="",
                  comment="计划级钉钉 Webhook；空=回退全局配置"),
        schema="public",
    )


def downgrade() -> None:
    op.drop_column(PLANS, "dingtalk_webhook", schema="public")
    op.drop_column(PLANS, "wechat_webhook", schema="public")
    op.drop_column(JOBS, "run_at", schema="public")
