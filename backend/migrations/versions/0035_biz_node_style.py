"""业务画布节点框颜色样式

Revision ID: 0035
Revises: 0034

- patrol_biz_nodes 增加 style JSON {fill, stroke}；空 = 默认（卡片背景/按健康状态边框）。
  仅视觉配置，不参与依赖传播与巡检。
"""
from alembic import op
import sqlalchemy as sa

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None

NODES = "patrol_biz_nodes"


def upgrade() -> None:
    op.add_column(
        NODES,
        sa.Column("style", sa.JSON(), nullable=True,
                  comment="节点框样式 {fill, stroke}；空=默认"),
        schema="public",
    )


def downgrade() -> None:
    op.drop_column(NODES, "style", schema="public")
