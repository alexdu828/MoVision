"""五维评分明细与结果维度追溯

Revision ID: 0036
Revises: 0035
"""
from alembic import op
import sqlalchemy as sa

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "patrol_inspection_tasks",
        sa.Column("score_detail", sa.JSON(), nullable=True,
                  comment="五维评分明细、覆盖率、强制降级原因"),
        schema="public",
    )
    op.add_column(
        "patrol_inspection_results",
        sa.Column("dimension", sa.String(length=20), nullable=True,
                  comment="评分维度: availability/performance/capacity/hardware/alert"),
        schema="public",
    )
    op.add_column(
        "patrol_inspection_results",
        sa.Column("deduction", sa.Float(), nullable=True, comment="该结果扣分"),
        schema="public",
    )


def downgrade() -> None:
    op.drop_column("patrol_inspection_results", "deduction", schema="public")
    op.drop_column("patrol_inspection_results", "dimension", schema="public")
    op.drop_column("patrol_inspection_tasks", "score_detail", schema="public")
