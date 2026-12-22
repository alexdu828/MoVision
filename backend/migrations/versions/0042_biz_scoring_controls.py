"""业务链节点评分与传播开关

Revision ID: 0042
Revises: 0041

- patrol_biz_nodes 增加 score_enabled / propagate_enabled / weight；
  默认参与评分、参与传播、权重 1，保持旧链行为不变。
"""
from alembic import op
import sqlalchemy as sa

revision = "0042"
down_revision = "0041"
branch_labels = None
depends_on = None

NODES = "patrol_biz_nodes"


def upgrade() -> None:
    op.add_column(
        NODES,
        sa.Column("score_enabled", sa.Boolean(), nullable=False, server_default="true",
                  comment="是否参与服务分加权平均；关闭后仍参与传播与链状态"),
        schema="public",
    )
    op.add_column(
        NODES,
        sa.Column("propagate_enabled", sa.Boolean(), nullable=False, server_default="true",
                  comment="是否参与依赖故障传播与链状态；关闭后仅展示自身状态"),
        schema="public",
    )
    op.add_column(
        NODES,
        sa.Column("weight", sa.Float(), nullable=False, server_default="1",
                  comment="节点评分权重（>=0；0 等同不参与评分）"),
        schema="public",
    )


def downgrade() -> None:
    op.drop_column(NODES, "weight", schema="public")
    op.drop_column(NODES, "propagate_enabled", schema="public")
    op.drop_column(NODES, "score_enabled", schema="public")
