"""biz chain version

Revision ID: 0027
Revises: 0026

业务链整体保存增加乐观锁版本，避免多人并发编辑时静默互相覆盖。
存量业务链默认版本为 1。
"""
from alembic import op
import sqlalchemy as sa

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None

T = "patrol_biz_chains"


def upgrade() -> None:
    op.add_column(
        T,
        sa.Column("version", sa.Integer(), nullable=False,
                  server_default="1", comment="乐观锁版本（每次整体保存 +1）"),
        schema="public",
    )


def downgrade() -> None:
    op.drop_column(T, "version", schema="public")
