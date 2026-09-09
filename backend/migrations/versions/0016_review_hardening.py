"""review hardening batch (v1.9.1): retain history on template delete + perf index + stale settings cleanup

Revision ID: 0016
Revises: 0015

三项（评审修复批次）：
1. patrol_inspection_tasks.template_id：NOT NULL → NULL，外键 ON DELETE CASCADE → SET NULL，
   删除模板不再级联清空全部历史任务/结果（历史展示依赖冗余的 template_name 快照）；
2. 新建复合索引 (status, finished_at)：周/月报逐日直聚与任务列表按状态+完成时间过滤；
3. 清理 v1.9.0 下线键残留：删除 SystemSetting.digest_daily_time（全局日报调度已下线）。

downgrade 还原：删索引、恢复列 NOT NULL、外键改回 CASCADE（保留该模板外键显式命名）。
"""
from alembic import op
import sqlalchemy as sa

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None

T = "patrol_inspection_tasks"
FK_NAME = "fk_patrol_inspection_tasks_template"


def _template_fk_name(conn) -> str:
    """从 PG 目录查出指向模板表的任务外键实际名（早期迁移未命名，避免猜名）。"""
    row = conn.execute(sa.text(
        f"""SELECT c.conname
            FROM pg_constraint c
            JOIN pg_class t ON c.conrelid = t.oid
            JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = ANY(c.conkey)
            WHERE t.relname = '{T}' AND a.attname = 'template_id' AND c.contype = 'f'"""
    )).first()
    if not row:
        raise RuntimeError(f"{T}.template_id 外键未找到，迁移中止（请人工核查）")
    return row[0]


def upgrade() -> None:
    conn = op.get_bind()
    old_fk = _template_fk_name(conn)
    op.drop_constraint(old_fk, T, type_="foreignkey", schema="public")
    op.create_foreign_key(
        FK_NAME, T, "patrol_inspection_templates", ["template_id"], ["id"],
        ondelete="SET NULL", source_schema="public", referent_schema="public",
    )
    op.alter_column(T, "template_id", existing_type=sa.Integer(), nullable=True, schema="public")
    op.create_index("ix_patrol_tasks_status_finished", T, ["status", "finished_at"], schema="public")
    # v1.9.0 下线键残留清理（幂等：不存在即无操作）
    conn.execute(sa.text(
        "DELETE FROM public.patrol_settings WHERE key = 'digest_daily_time'"))


def downgrade() -> None:
    op.drop_index("ix_patrol_tasks_status_finished", table_name=T, schema="public")
    op.alter_column(T, "template_id", existing_type=sa.Integer(), nullable=False, schema="public")
    op.drop_constraint(FK_NAME, T, type_="foreignkey", schema="public")
    op.create_foreign_key(
        "fk_patrol_inspection_tasks_template_cascade", T, "patrol_inspection_templates",
        ["template_id"], ["id"], ondelete="CASCADE",
        source_schema="public", referent_schema="public",
    )
