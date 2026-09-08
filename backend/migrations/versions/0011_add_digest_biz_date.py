"""add digest biz_date and unique constraint (period_type, biz_date)

Revision ID: 0011
Revises: 0010
Create Date: 2026-08-31

修复综合报告重复生成缺陷：
原判重依据 `created_at >= 当天0点`，而 created_at 是**落库时刻**。
综合日报由日终 23:55 调度触发，若 AI 分析耗时跨过零点，落库时刻进入次日，
导致：① 当天日报被判定为「不存在」而重复生成一份（数据窗口相同）；
② 次日 23:55 调度时反而命中这份跨零点记录，直接跳过 → 次日日报丢失。

改为按**业务日期** biz_date 判重，由流水线启动时确定、不随落库时刻漂移：
- daily  = date_end.date()（触发日）
- weekly/monthly = date_start.date()（周期起始日，天然每周期唯一）
并在库层面加 UNIQUE(period_type, biz_date) 兜底，即使应用层判重被绕过也不会产生重复。

升级顺序（重要）：加列 → 回填历史数据 → 去重 → 加唯一约束。
若历史数据中已存在同 (period_type, biz_date) 的重复行，需先保留 id 最大的一条再建约束，
否则 create_unique_constraint 会因重复值失败。
"""
from alembic import op
import sqlalchemy as sa

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None

TABLE = "patrol_digest_reports"


def upgrade() -> None:
    # 1. 新增业务日期列（可空，便于先加列再回填）
    op.add_column(
        TABLE,
        sa.Column("biz_date", sa.Date(), nullable=True,
                  comment="业务日期：daily=统计截止日，weekly/monthly=周期起始日"),
        schema="public",
    )
    op.create_index("ix_patrol_digest_reports_biz_date", TABLE, ["biz_date"], schema="public")

    conn = op.get_bind()

    # 2. 回填历史数据
    conn.execute(sa.text(
        f"""
        UPDATE public.{TABLE}
        SET biz_date = CASE
            WHEN period_type = 'daily' THEN date_end::date
            ELSE date_start::date
        END
        WHERE biz_date IS NULL
        """
    ))

    # 3. 去重：同一 (period_type, biz_date) 仅保留 id 最大的一条（最新的综合报告）
    conn.execute(sa.text(
        f"""
        DELETE FROM public.{TABLE} a
        USING public.{TABLE} b
        WHERE a.period_type = b.period_type
          AND a.biz_date = b.biz_date
          AND a.id < b.id
        """
    ))

    # 4. 加唯一约束（此时已无重复值）
    op.create_unique_constraint(
        "uq_patrol_digest_reports_period_biz_date",
        TABLE,
        ["period_type", "biz_date"],
        schema="public",
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_patrol_digest_reports_period_biz_date",
        TABLE,
        schema="public",
        type_="unique",
    )
    op.drop_index("ix_patrol_digest_reports_biz_date", table_name=TABLE, schema="public")
    op.drop_column(TABLE, "biz_date", schema="public")
