"""add digest reports and sub-report html snapshot

Revision ID: 0010
Revises: 0009
Create Date: 2026-08-21

报告体系重构（废弃旧的逐计划周期报告逻辑）：
1. 新增 patrol_digest_reports：综合报告实例（日报/周报/月报）。
   - daily：汇总当天所有子报告统计，AI 综合分析后合并发送一封邮件（子日报作 HTML 附件）；
   - weekly/monthly：汇总周期内所有 daily 综合报告，AI 做总体分析 + 详细趋势分析。
2. patrol_periodic_report_tasks 新增 html_content：子报告 HTML 快照（附件/下载来源）。
3. 废弃 patrol_periodic_reports 配置表（从未接入定时调度，仅手动生成）：
   先解除子报告表 config_id 外键并删列，再删表。旧配置数据随表移除（升级前已有 patrol_* 备份）。
"""
from alembic import op
import sqlalchemy as sa

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. 综合报告实例表
    op.create_table(
        "patrol_digest_reports",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("period_type", sa.String(length=20), nullable=True, comment="daily/weekly/monthly"),
        sa.Column("date_start", sa.DateTime(), nullable=False, comment="统计起始"),
        sa.Column("date_end", sa.DateTime(), nullable=False, comment="统计截止"),
        sa.Column("child_ids", sa.JSON(), nullable=True, comment="纳入的子报告ID列表"),
        sa.Column("total_reports", sa.Integer(), nullable=True, server_default="0", comment="纳入的子报告数量"),
        sa.Column("total_hosts", sa.Integer(), nullable=True, server_default="0", comment="主机总数"),
        sa.Column("total_issues", sa.Integer(), nullable=True, server_default="0", comment="问题总数"),
        sa.Column("overall_avg_score", sa.Float(), nullable=True, comment="综合平均得分"),
        sa.Column("trend_json", sa.JSON(), nullable=True, comment="逐日趋势序列"),
        sa.Column("ai_overview", sa.Text(), nullable=True, comment="综合AI分析（HTML片段）"),
        sa.Column("report_html", sa.Text(), nullable=True, comment="完整综合报告HTML"),
        sa.Column("status", sa.String(length=20), nullable=True, server_default="success", comment="状态"),
        sa.Column("notify_snapshot", sa.JSON(), nullable=True, comment="本次实际收件人快照"),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        schema="public",
        comment="综合报告实例（日报/周报/月报）",
    )
    op.create_index("ix_patrol_digest_reports_period_type", "patrol_digest_reports", ["period_type"], schema="public")
    op.create_index("ix_patrol_digest_reports_date_end", "patrol_digest_reports", ["date_end"], schema="public")

    # 2. 子报告 HTML 快照列
    op.add_column(
        "patrol_periodic_report_tasks",
        sa.Column("html_content", sa.Text(), nullable=True, comment="子报告HTML快照"),
        schema="public",
    )

    # 3. 废弃旧周期报告配置表：先解除 FK 与 config_id 列，再删表
    conn = op.get_bind()
    fk_name = conn.execute(sa.text(
        """
        SELECT tc.constraint_name
        FROM information_schema.table_constraints tc
        WHERE tc.table_schema = 'public'
          AND tc.table_name = 'patrol_periodic_report_tasks'
          AND tc.constraint_type = 'FOREIGN KEY'
          AND tc.constraint_name LIKE '%config_id%'
        LIMIT 1
        """
    )).scalar()
    if fk_name:
        op.drop_constraint(fk_name, "patrol_periodic_report_tasks", schema="public", type_="foreignkey")
    has_config_id = conn.execute(sa.text(
        """
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public'
          AND table_name = 'patrol_periodic_report_tasks'
          AND column_name = 'config_id'
        """
    )).scalar()
    if has_config_id:
        op.drop_column("patrol_periodic_report_tasks", "config_id", schema="public")

    has_legacy_table = conn.execute(sa.text(
        """
        SELECT 1 FROM information_schema.tables
        WHERE table_schema = 'public' AND table_name = 'patrol_periodic_reports'
        """
    )).scalar()
    if has_legacy_table:
        op.drop_table("patrol_periodic_reports", schema="public")


def downgrade() -> None:
    # 恢复旧配置表结构（与 0008 创建时一致）
    op.create_table(
        "patrol_periodic_reports",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("period", sa.String(length=20), nullable=True, server_default="daily"),
        sa.Column("plan_ids", sa.JSON(), nullable=False),
        sa.Column("cron_expression", sa.String(length=100), nullable=True, server_default="0 8 * * *"),
        sa.Column("compare_enabled", sa.Boolean(), nullable=True, server_default=sa.text("true")),
        sa.Column("notify_method", sa.String(length=60), nullable=True, server_default=""),
        sa.Column("notify_target", sa.String(length=500), nullable=True, server_default=""),
        sa.Column("enabled", sa.Boolean(), nullable=True, server_default=sa.text("true")),
        sa.Column("last_run_at", sa.DateTime(), nullable=True),
        sa.Column("next_run_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        schema="public",
    )
    op.add_column(
        "patrol_periodic_report_tasks",
        sa.Column("config_id", sa.Integer(), nullable=True),
        schema="public",
    )
    op.create_foreign_key(
        "patrol_periodic_report_tasks_config_id_fkey",
        "patrol_periodic_report_tasks", "patrol_periodic_reports",
        ["config_id"], ["id"],
        source_schema="public", referent_schema="public",
    )
    op.drop_column("patrol_periodic_report_tasks", "html_content", schema="public")
    op.drop_index("ix_patrol_digest_reports_date_end", table_name="patrol_digest_reports", schema="public")
    op.drop_index("ix_patrol_digest_reports_period_type", table_name="patrol_digest_reports", schema="public")
    op.drop_table("patrol_digest_reports", schema="public")
