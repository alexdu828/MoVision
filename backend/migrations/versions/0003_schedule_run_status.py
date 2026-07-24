"""schedule_jobs 增加上次执行结果字段"""

revision = "0003"
down_revision = "0002"

from alembic import op
import sqlalchemy as sa


def upgrade():
    op.add_column(
        "patrol_schedule_jobs",
        sa.Column("last_run_status", sa.String(20), nullable=True),
        schema="public",
    )
    op.add_column(
        "patrol_schedule_jobs",
        sa.Column("last_run_error", sa.Text(), nullable=True),
        schema="public",
    )


def downgrade():
    op.drop_column("patrol_schedule_jobs", "last_run_error", schema="public")
    op.drop_column("patrol_schedule_jobs", "last_run_status", schema="public")
