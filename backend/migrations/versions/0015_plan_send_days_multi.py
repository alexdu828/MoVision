"""weekly/monthly plan send days: scalar -> JSON list (v1.6.0)

Revision ID: 0015
Revises: 0014

计划发送日多选改造：
- patrol_report_plans.day_of_week / day_of_month 由 INTEGER 改为 JSON 数组，
  支持「每周三、五都发」这类多发送日配置；
- 数据转换：存量单值 v → [v]（NULL → 默认 [0] / [1]）。

downgrade 反向取数组首元素还原标量。
"""
from alembic import op
import sqlalchemy as sa

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None

T = "patrol_report_plans"


def upgrade() -> None:
    op.add_column(T, sa.Column("dow_json", sa.JSON(), nullable=True), schema="public")
    op.add_column(T, sa.Column("dom_json", sa.JSON(), nullable=True), schema="public")
    conn = op.get_bind()
    conn.execute(sa.text(
        f"""UPDATE public.{T}
            SET dow_json = json_build_array(coalesce(day_of_week, 0)),
                dom_json = json_build_array(coalesce(day_of_month, 1))"""))
    op.drop_column(T, "day_of_week", schema="public")
    op.drop_column(T, "day_of_month", schema="public")
    op.alter_column(T, "dow_json", new_column_name="day_of_week",
                    nullable=False, schema="public")
    op.alter_column(T, "dom_json", new_column_name="day_of_month",
                    nullable=False, schema="public")


def downgrade() -> None:
    conn = op.get_bind()
    op.add_column(T, sa.Column("dow_int", sa.Integer(), nullable=True), schema="public")
    op.add_column(T, sa.Column("dom_int", sa.Integer(), nullable=True), schema="public")
    conn.execute(sa.text(
        f"""UPDATE public.{T}
            SET dow_int = coalesce((day_of_week->>0)::int, 0),
                dom_int = coalesce((day_of_month->>0)::int, 1)"""))
    op.drop_column(T, "day_of_week", schema="public")
    op.drop_column(T, "day_of_month", schema="public")
    op.alter_column(T, "dow_int", new_column_name="day_of_week", schema="public")
    op.alter_column(T, "dom_int", new_column_name="day_of_month", schema="public")
