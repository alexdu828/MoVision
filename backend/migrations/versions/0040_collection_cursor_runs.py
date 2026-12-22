"""巡检采集游标与采集日志

Revision ID: 0040
Revises: 0039
"""
from alembic import op
import sqlalchemy as sa

revision = "0040"
down_revision = "0039"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "patrol_collection_cursors",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("template_id", sa.Integer(),
                  sa.ForeignKey("public.patrol_inspection_templates.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("last_task_id", sa.Integer(), nullable=True),
        sa.Column("last_collected_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("template_id", name="uq_patrol_collection_cursors_template"),
        schema="public",
        comment="巡检采集游标",
    )
    op.create_table(
        "patrol_collection_runs",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("trigger_type", sa.String(20), nullable=False, server_default="scheduled"),
        sa.Column("mode", sa.String(20), nullable=False, server_default="incremental"),
        sa.Column("template_ids", sa.JSON(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="running"),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.Column("collected_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("skipped_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("task_ids", sa.JSON(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        schema="public",
        comment="巡检采集运行日志",
    )
    op.create_index("ix_patrol_collection_runs_started_at",
                    "patrol_collection_runs", ["started_at"], schema="public")


def downgrade() -> None:
    op.drop_index("ix_patrol_collection_runs_started_at",
                  table_name="patrol_collection_runs", schema="public")
    op.drop_table("patrol_collection_runs", schema="public")
    op.drop_table("patrol_collection_cursors", schema="public")
