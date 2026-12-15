"""business edge ports and line style: 四向连接点 + 线型/线条样式持久化

Revision ID: 0021
Revises: 0020

画布交互增强（纯视觉层，传播引擎不受影响）：
- patrol_biz_edges.source_side / target_side：连接点边 top/right/bottom/left；
  空 = 前端按节点相对位置自动选边（兼容存量边）
- patrol_biz_edges.style：线条样式 JSON {shape: line|curve, color, width, dash}；
  空 = 默认（强依赖灰实线 / 弱依赖灰虚线 / 选中蓝加粗）

纯增量列，无数据风险。
"""
from alembic import op
import sqlalchemy as sa

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None

T = "patrol_biz_edges"


def upgrade() -> None:
    op.add_column(T, sa.Column("source_side", sa.String(10), nullable=True,
                               comment="源连接点边 top/right/bottom/left；空=自动"),
                  schema="public")
    op.add_column(T, sa.Column("target_side", sa.String(10), nullable=True,
                               comment="目标连接点边 top/right/bottom/left；空=自动"),
                  schema="public")
    op.add_column(T, sa.Column("style", sa.JSON(), nullable=True,
                               comment="线条样式 {shape,color,width,dash}；空=默认"),
                  schema="public")


def downgrade() -> None:
    op.drop_column(T, "style", schema="public")
    op.drop_column(T, "target_side", schema="public")
    op.drop_column(T, "source_side", schema="public")