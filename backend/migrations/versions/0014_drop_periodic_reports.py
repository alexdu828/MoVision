"""drop periodic report tasks & deprecated columns (v1.5.0 P4)

Revision ID: 0014
Revises: 0013

汇总分析计划改造收尾（无存量兼容，干净切换）：
- DROP patrol_periodic_report_tasks：子日报体系废除，全局/计划报告均直聚 InspectionTask。
- DROP patrol_schedule_jobs.notify_method/notify_target/report_period/
  report_day_of_week/report_day_of_month：报告与通知职责上移至 patrol_report_plans；
  执行期通知仅存「失败一行提醒」（走计划渠道，开关 exec_fail_notify）。
- DROP patrol_inspection_tasks.ai_overview：单次报告全面去 AI（决策③），
  AI 分析唯一出口为综合/计划报告（DigestReport.ai_overview 保留）。
  历史建议表 patrol_inspection_suggestions 保留只读（issue_service 展示历史建议），
  不再写入；可在后续版本评估删除。

downgrade 仅恢复结构（空值/默认），不恢复数据。
"""
from alembic import op
import sqlalchemy as sa

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None

JOB_DROP_COLS = ["notify_method", "notify_target", "report_period",
                 "report_day_of_week", "report_day_of_month"]


def upgrade() -> None:
    op.drop_table("patrol_periodic_report_tasks", schema="public")
    for col in JOB_DROP_COLS:
        op.drop_column("patrol_schedule_jobs", col, schema="public")
    op.drop_column("patrol_inspection_tasks", "ai_overview", schema="public")


def downgrade() -> None:
    op.add_column("patrol_inspection_tasks",
                  sa.Column("ai_overview", sa.Text(), nullable=True), schema="public")
    job_defaults = {
        "notify_method": ("varchar(60)", ""),
        "notify_target": ("varchar(500)", ""),
        "report_period": ("varchar(20)", "daily"),
        "report_day_of_week": ("integer", "0"),
        "report_day_of_month": ("integer", "1"),
    }
    for col, (typ, default) in job_defaults.items():
        op.add_column("patrol_schedule_jobs",
                      sa.Column(col, sa.text(typ), server_default=default), schema="public")
    op.create_table(
        "patrol_periodic_report_tasks",
        sa.Column("id", sa.Integer(), autoincrement=True, primary_key=True),
        sa.Column("schedule_job_id", sa.Integer(), nullable=True),
        sa.Column("template_id", sa.Integer(), nullable=True),
        sa.Column("period_type", sa.String(20), server_default="daily"),
        sa.Column("date_start", sa.DateTime(), nullable=False),
        sa.Column("date_end", sa.DateTime(), nullable=False),
        sa.Column("avg_score", sa.Float(), nullable=True),
        sa.Column("total_tasks", sa.Integer(), server_default="0"),
        sa.Column("total_hosts", sa.Integer(), server_default="0"),
        sa.Column("total_issues", sa.Integer(), server_default="0"),
        sa.Column("recovered_count", sa.Integer(), server_default="0"),
        sa.Column("prev_avg_score", sa.Float(), nullable=True),
        sa.Column("score_delta", sa.Float(), nullable=True),
        sa.Column("summary_json", sa.JSON(), nullable=True),
        sa.Column("ai_overview", sa.Text(), nullable=True),
        sa.Column("html_content", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        schema="public",
    )
