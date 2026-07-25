"""P2/F2: InspectionTask 与 PeriodicReportTask 新增 ai_overview 列（报告真 AI 整段概览）。

可空新增列，零停机，无数据回填。对应 ai/overview 的落库字段。
"""

revision = "0006"
down_revision = "0005"

from alembic import op
import sqlalchemy as sa


def upgrade():
    op.add_column(
        "patrol_inspection_tasks",
        sa.Column("ai_overview", sa.Text(), nullable=True),
        schema="public",
    )
    op.add_column(
        "patrol_periodic_report_tasks",
        sa.Column("ai_overview", sa.Text(), nullable=True),
        schema="public",
    )


def downgrade():
    op.drop_column("patrol_periodic_report_tasks", "ai_overview", schema="public")
    op.drop_column("patrol_inspection_tasks", "ai_overview", schema="public")
