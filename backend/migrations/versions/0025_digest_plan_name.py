"""digest report plan name snapshot

Revision ID: 0025
Revises: 0024

计划报告在生成时快照所属计划名称，计划删除后历史报告仍可展示原计划名。
存量数据回填：先取当前计划表名称；计划已删除的旧报告从 HTML <title>
（"{plan.name} · 任务日报" 等）解析计划名部分。
"""
from alembic import op
import sqlalchemy as sa

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None

T = "patrol_digest_reports"


def upgrade() -> None:
    op.add_column(T, sa.Column("plan_name", sa.String(200), nullable=True), schema="public")
    conn = op.get_bind()
    conn.execute(sa.text(
        f"""UPDATE public.{T} d
            SET plan_name = COALESCE(
                (SELECT p.name FROM public.patrol_report_plans p WHERE p.id = d.plan_id),
                NULLIF(split_part(substring(d.report_html FROM '<title>(.*?)</title>'), ' · ', 1), '')
            )
            WHERE d.plan_id > 0 AND (d.plan_name IS NULL OR d.plan_name = '')"""
    ))


def downgrade() -> None:
    op.drop_column(T, "plan_name", schema="public")
