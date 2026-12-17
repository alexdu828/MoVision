"""任务归属 plan_id + 综合报告调度 DB 行

Revision ID: 0023
Revises: 0022

P1：
- patrol_inspection_tasks.plan_id：任务归属汇总分析计划（M10），并按
  schedule_job_id 回填存量任务；
- patrol_schedule_jobs.kind（inspection / digest_weekly / digest_monthly）且
  template_id 放开可空，让全局综合报告调度拥有可观测的 DB 行（M12）。
"""
from alembic import op
import sqlalchemy as sa

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None

T = "patrol_inspection_tasks"
J = "patrol_schedule_jobs"
P = "patrol_report_plans"


def upgrade() -> None:
    op.add_column(T, sa.Column("plan_id", sa.Integer(), nullable=True,
                               comment="归属汇总分析计划（M10）"), schema="public")
    op.create_foreign_key("fk_patrol_inspection_tasks_plan_id", T, P,
                          ["plan_id"], ["id"], ondelete="SET NULL",
                          source_schema="public", referent_schema="public")
    op.create_index("ix_patrol_inspection_tasks_plan_id", T, ["plan_id"], schema="public")
    op.execute(f"""
        UPDATE public.{T} t
        SET plan_id = j.plan_id
        FROM public.{J} j
        WHERE t.schedule_job_id = j.id
          AND t.plan_id IS NULL
          AND j.plan_id IS NOT NULL
    """)

    op.add_column(J, sa.Column("kind", sa.String(30), nullable=False,
                               server_default="inspection",
                               comment="调度类型: inspection / digest_weekly / digest_monthly"),
                  schema="public")
    op.alter_column(J, "template_id", nullable=True, schema="public")


def downgrade() -> None:
    op.alter_column(J, "template_id", nullable=False, schema="public")
    op.drop_column(J, "kind", schema="public")
    op.drop_index("ix_patrol_inspection_tasks_plan_id", table_name=T, schema="public")
    op.drop_constraint("fk_patrol_inspection_tasks_plan_id", T, type_="foreignkey", schema="public")
    op.drop_column(T, "plan_id", schema="public")
