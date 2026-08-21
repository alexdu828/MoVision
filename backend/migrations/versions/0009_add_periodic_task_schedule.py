"""周期报告实例增加 schedule_job_id 和 template_id 列。

用于按巡检计划/模板过滤巡检数据，确保每个巡检计划的周期报告
只包含该计划关联模板的巡检任务，不会混入其他模板的数据。
"""

revision = "0009"
down_revision = "0008"

from alembic import op
import sqlalchemy as sa


def upgrade():
    op.add_column(
        "patrol_periodic_report_tasks",
        sa.Column("schedule_job_id", sa.Integer(), nullable=True, comment="触发生成此报告的调度任务ID"),
        schema="public",
    )
    op.add_column(
        "patrol_periodic_report_tasks",
        sa.Column("template_id", sa.Integer(), nullable=True, comment="关联模板ID（用于按模板过滤巡检数据）"),
        schema="public",
    )
    op.create_foreign_key(
        "fk_periodic_task_schedule", "patrol_periodic_report_tasks", "patrol_schedule_jobs",
        ["schedule_job_id"], ["id"], source_schema="public", referent_schema="public",
    )
    op.create_foreign_key(
        "fk_periodic_task_template", "patrol_periodic_report_tasks", "patrol_inspection_templates",
        ["template_id"], ["id"], source_schema="public", referent_schema="public",
    )


def downgrade():
    op.drop_constraint("fk_periodic_task_template", "patrol_periodic_report_tasks", schema="public", type_="foreignkey")
    op.drop_constraint("fk_periodic_task_schedule", "patrol_periodic_report_tasks", schema="public", type_="foreignkey")
    op.drop_column("patrol_periodic_report_tasks", "template_id", schema="public")
    op.drop_column("patrol_periodic_report_tasks", "schedule_job_id", schema="public")
