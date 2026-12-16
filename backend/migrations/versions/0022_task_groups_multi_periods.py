"""任务分组 + 汇总周期多选

Revision ID: 0022
Revises: 0021

v1.11.0：
- 新建 patrol_plan_groups：任务分组（纯组织概念，与执行/报告无关）
- patrol_report_plans.group_id：所属分组 FK SET NULL（删组仅置空任务归属，
  且路由层拒绝删除有任务的组——409 守卫）
- patrol_report_plans.periods：汇总周期多选 JSON
  [{"type": "daily|weekly|monthly", "send_time": "HH:MM", "days": [...]}]，
  由旧单选列 period_type/send_time/day_of_week/day_of_month 回填后删除四旧列。
  注意：downgrade 只能恢复每个任务的第一个周期，多选数据会丢失。
"""
from alembic import op
import sqlalchemy as sa

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None

T = "patrol_report_plans"
G = "patrol_plan_groups"


def upgrade() -> None:
    op.create_table(
        G,
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(100), nullable=False, unique=True, comment="分组名称（唯一）"),
        sa.Column("description", sa.Text(), nullable=True, comment="分组描述"),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        schema="public",
        comment="任务分组（组织概念）",
    )
    op.add_column(T, sa.Column("group_id", sa.Integer(), nullable=True,
                               comment="所属任务分组ID（NULL=未分组）"), schema="public")
    op.create_foreign_key("fk_patrol_report_plans_group_id", T, G,
                          ["group_id"], ["id"], ondelete="SET NULL",
                          source_schema="public", referent_schema="public")
    op.create_index("ix_patrol_report_plans_group_id", T, ["group_id"], schema="public")
    # 周期多选：先加可空列 → 由旧单选列回填 → SET NOT NULL → 删旧四列
    op.add_column(T, sa.Column("periods", sa.JSON(), nullable=True,
                               comment="汇总周期多选 [{type,send_time,days}]"), schema="public")
    op.execute(f"""
        UPDATE public.{T}
        SET periods = jsonb_build_array(
                jsonb_build_object(
                    'type', period_type,
                    'send_time', send_time,
                    'days', CASE period_type
                                WHEN 'weekly'  THEN day_of_week::jsonb
                                WHEN 'monthly' THEN day_of_month::jsonb
                                ELSE '[]'::jsonb
                            END
                )
            )::json
        WHERE periods IS NULL
    """)
    op.alter_column(T, "periods", nullable=False, schema="public")
    op.drop_column(T, "day_of_month", schema="public")
    op.drop_column(T, "day_of_week", schema="public")
    op.drop_column(T, "send_time", schema="public")
    op.drop_column(T, "period_type", schema="public")


def downgrade() -> None:
    op.add_column(T, sa.Column("period_type", sa.String(20), nullable=True,
                               server_default="daily"), schema="public")
    op.add_column(T, sa.Column("send_time", sa.String(5), nullable=True,
                               server_default="18:30"), schema="public")
    op.add_column(T, sa.Column("day_of_week", sa.JSON(), nullable=True), schema="public")
    op.add_column(T, sa.Column("day_of_month", sa.JSON(), nullable=True), schema="public")
    # 仅恢复第一个周期（多选数据丢失，见模块 docstring）
    op.execute(f"""
        UPDATE public.{T}
        SET period_type = COALESCE(periods->0->>'type', 'daily'),
            send_time   = COALESCE(periods->0->>'send_time', '18:30'),
            day_of_week = CASE WHEN periods->0->>'type' = 'weekly'
                               THEN COALESCE(periods->0->'days', '[0]'::jsonb)
                               ELSE '[0]'::jsonb END,
            day_of_month = CASE WHEN periods->0->>'type' = 'monthly'
                                THEN COALESCE(periods->0->'days', '[1]'::jsonb)
                                ELSE '[1]'::jsonb END
        WHERE periods IS NOT NULL
    """)
    op.drop_column(T, "periods", schema="public")
    op.drop_index("ix_patrol_report_plans_group_id", table_name=T, schema="public")
    op.drop_constraint("fk_patrol_report_plans_group_id", T, type_="foreignkey", schema="public")
    op.drop_column(T, "group_id", schema="public")
    op.drop_table(G, schema="public")
