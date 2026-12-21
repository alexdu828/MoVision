"""计划日报明细附件配置 + 业务链报告明细任务快照

Revision ID: 0032
Revises: 0031

- patrol_report_plans.attach_detail_excel：日报邮件是否附带明细 Excel（默认附带，
  周/月报不附带；计划级可关闭）。
- patrol_digest_reports.detail_task_id：业务链计划报告对应的业务巡检任务 ID，
  用于按需导出同一份明细工作簿，不依赖重新猜测任务。
"""
from alembic import op
import sqlalchemy as sa

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None

PLANS = "patrol_report_plans"
DIGESTS = "patrol_digest_reports"


def upgrade() -> None:
    op.add_column(
        PLANS,
        sa.Column("attach_detail_excel", sa.Boolean(), nullable=False,
                  server_default=sa.true(),
                  comment="日报邮件是否附带明细 Excel（周/月报不附带）"),
        schema="public",
    )
    op.add_column(
        DIGESTS,
        sa.Column("detail_task_id", sa.Integer(), nullable=True,
                  comment="业务链计划报告对应的业务巡检任务ID（明细导出/附件复用）"),
        schema="public",
    )


def downgrade() -> None:
    op.drop_column(DIGESTS, "detail_task_id", schema="public")
    op.drop_column(PLANS, "attach_detail_excel", schema="public")
