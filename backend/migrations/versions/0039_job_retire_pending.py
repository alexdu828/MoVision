"""调度任务旧执行任务单周期退场标记

Revision ID: 0039
Revises: 0038
"""
from alembic import op
import sqlalchemy as sa

revision = "0039"
down_revision = "0038"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "patrol_schedule_jobs",
        sa.Column("retire_pending", sa.Boolean(), nullable=False,
                  server_default=sa.text("false"),
                  comment="旧执行任务：再运行一个周期后自动停用"),
        schema="public",
    )


def downgrade() -> None:
    op.drop_column("patrol_schedule_jobs", "retire_pending", schema="public")
