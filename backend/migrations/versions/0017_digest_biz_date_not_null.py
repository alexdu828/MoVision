"""digest biz_date NOT NULL (low-priority hardening batch)

Revision ID: 0017
Revises: 0016

biz_date 是 UNIQUE(period_type, biz_date, plan_id) 判重键，但列此前可空：
NULL 不参与唯一约束，任何绕过流水线直插的路径都会让判重静默失效。
两条写入路径（digest/plan 流水线）恒赋值，0011 已回填历史行；
本迁移把模型侧 nullable=False 落到库层。

downgrade 还原可空。
"""
from alembic import op
import sqlalchemy as sa

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None

T = "patrol_digest_reports"


def upgrade() -> None:
    # 兜底：极端情况下残留 NULL 行按 date_start 回填（0011 已回填过，此处幂等）
    conn = op.get_bind()
    conn.execute(sa.text(
        f"UPDATE public.{T} SET biz_date = date_start::date WHERE biz_date IS NULL"))
    op.alter_column(T, "biz_date", existing_type=sa.Date(), nullable=False, schema="public")


def downgrade() -> None:
    op.alter_column(T, "biz_date", existing_type=sa.Date(), nullable=True, schema="public")