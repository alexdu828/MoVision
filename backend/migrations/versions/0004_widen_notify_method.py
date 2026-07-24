"""加宽 notify_method 字段以支持多渠道（逗号分隔）"""

revision = "0004"
down_revision = "0003"

from alembic import op
import sqlalchemy as sa


def upgrade():
    op.alter_column(
        "patrol_schedule_jobs",
        "notify_method",
        type_=sa.String(60),
        existing_type=sa.String(20),
        schema="public",
    )
    op.alter_column(
        "patrol_periodic_reports",
        "notify_method",
        type_=sa.String(60),
        existing_type=sa.String(20),
        schema="public",
    )


def downgrade():
    op.alter_column(
        "patrol_schedule_jobs",
        "notify_method",
        type_=sa.String(20),
        existing_type=sa.String(60),
        schema="public",
    )
    op.alter_column(
        "patrol_periodic_reports",
        "notify_method",
        type_=sa.String(20),
        existing_type=sa.String(60),
        schema="public",
    )
