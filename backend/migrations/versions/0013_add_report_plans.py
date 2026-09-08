"""add report plans (汇总分析计划 v1.5.0)

Revision ID: 0013
Revises: 0012

汇总分析计划改造 P1（纯新增，无破坏性操作，可随时回退）：
- 新建 patrol_report_plans（计划 = 模板组 + 周期/发送时刻 + 收件人）。
- patrol_digest_reports 加 plan_id（0=全局综合报告，>0=计划报告，双轨共表），
  判重唯一键由 (period_type, biz_date) 升级为 (period_type, biz_date, plan_id)。
- patrol_schedule_jobs 加 plan_id（计划自动维护的执行任务归属标记，NULL=手工/存量）。

废弃列/表的 DROP（子日报表、notify_*/report_* 列、suggestion_detail_json）
放在代码侧引用清除完成后由 0014 执行，保证每一步主干可运行。
"""
from alembic import op
import sqlalchemy as sa

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. 计划表
    op.create_table(
        "patrol_report_plans",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(200), nullable=False, comment="计划名称"),
        sa.Column("description", sa.Text(), server_default="", comment="描述"),
        sa.Column("template_ids", sa.JSON(), nullable=False,
                  comment="关联巡检模板ID列表"),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), comment="是否启用"),
        sa.Column("period_type", sa.String(20), nullable=False, server_default="daily",
                  comment="daily/weekly/monthly"),
        sa.Column("send_time", sa.String(5), nullable=False, server_default="18:30",
                  comment="发送时刻 HH:MM"),
        sa.Column("day_of_week", sa.Integer(), server_default="0",
                  comment="weekly：周几发送 0~6（0=周一）"),
        sa.Column("day_of_month", sa.Integer(), server_default="1",
                  comment="monthly：几号发送 1~28"),
        sa.Column("exec_lead_minutes", sa.Integer(), server_default="60",
                  comment="执行提前量（分钟）"),
        sa.Column("notify_method", sa.String(60), server_default="",
                  comment="通知渠道，逗号分隔 email/wechat/dingtalk"),
        sa.Column("notify_target", sa.String(500), server_default="",
                  comment="收件人"),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        schema="public",
        comment="汇总分析计划",
    )

    # 2. 综合报告双轨：plan_id（0=全局）+ 判重键升级
    op.add_column(
        "patrol_digest_reports",
        sa.Column("plan_id", sa.Integer(), nullable=False, server_default="0",
                  comment="0=全局综合报告；>0=patrol_report_plans.id 计划报告"),
        schema="public",
    )
    op.create_index("ix_patrol_digest_reports_plan_id", "patrol_digest_reports",
                    ["plan_id"], schema="public")
    op.drop_constraint("uq_patrol_digest_reports_period_biz_date",
                       "patrol_digest_reports", type_="unique", schema="public")
    op.create_unique_constraint(
        "uq_patrol_digest_reports_period_biz_plan", "patrol_digest_reports",
        ["period_type", "biz_date", "plan_id"], schema="public",
    )

    # 3. 执行任务归属计划（可空：手工/存量任务）
    op.add_column(
        "patrol_schedule_jobs",
        sa.Column("plan_id", sa.Integer(), nullable=True,
                  comment="所属汇总分析计划（NULL=手工/存量任务）"),
        schema="public",
    )
    # 注意：当前 alembic 版本的 op.create_foreign_key 不接受 schema kwarg，
    # 源表已带 public 限定上下文即可；勿再加 schema="public"。
    op.create_foreign_key(
        "fk_patrol_schedule_jobs_plan", "patrol_schedule_jobs",
        "patrol_report_plans", ["plan_id"], ["id"],
    )
    op.create_index("ix_patrol_schedule_jobs_plan_id", "patrol_schedule_jobs",
                    ["plan_id"], schema="public")


def downgrade() -> None:
    op.drop_index("ix_patrol_schedule_jobs_plan_id", table_name="patrol_schedule_jobs", schema="public")
    op.drop_constraint("fk_patrol_schedule_jobs_plan", "patrol_schedule_jobs",
                       type_="foreignkey", schema="public")
    op.drop_column("patrol_schedule_jobs", "plan_id", schema="public")

    op.drop_constraint("uq_patrol_digest_reports_period_biz_plan",
                       "patrol_digest_reports", type_="unique", schema="public")
    op.create_unique_constraint("uq_patrol_digest_reports_period_biz_date",
                                "patrol_digest_reports", ["period_type", "biz_date"], schema="public")
    op.drop_index("ix_patrol_digest_reports_plan_id", table_name="patrol_digest_reports", schema="public")
    op.drop_column("patrol_digest_reports", "plan_id", schema="public")

    op.drop_table("patrol_report_plans", schema="public")
