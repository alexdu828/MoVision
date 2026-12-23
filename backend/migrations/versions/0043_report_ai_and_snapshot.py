"""单次巡检 AI 概览与周期报告 JSON 快照

Revision ID: 0043
Revises: 0042

- patrol_inspection_tasks 增加 ai_overview：单次巡检报告 AI 概览/静态兜底。
- patrol_digest_reports 增加 report_json：周期/计划报告生成时固化的 JSON 导出快照。
"""
from alembic import op
import sqlalchemy as sa

revision = "0043"
down_revision = "0042"
branch_labels = None
depends_on = None

TASKS = "patrol_inspection_tasks"
DIGESTS = "patrol_digest_reports"


def upgrade() -> None:
    op.add_column(
        TASKS,
        sa.Column("ai_overview", sa.Text(), nullable=True,
                  comment="单次巡检 AI 概览（HTML片段；失败时静态汇总）"),
        schema="public",
    )
    op.add_column(
        DIGESTS,
        sa.Column("report_json", sa.JSON(), nullable=True,
                  comment="周期/计划报告 JSON 导出快照（生成时固化）"),
        schema="public",
    )


def downgrade() -> None:
    op.drop_column(DIGESTS, "report_json", schema="public")
    op.drop_column(TASKS, "ai_overview", schema="public")
