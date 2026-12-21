"""业务画布节点尺寸与注释装饰组件

Revision ID: 0034
Revises: 0033

- patrol_biz_nodes 增加 width / height；旧节点默认 160×64，保持现有外观。
- patrol_biz_chains 增加 annotations JSON 列表；仅画布展示，不参与依赖传播与巡检。
"""
from alembic import op
import sqlalchemy as sa

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None

CHAINS = "patrol_biz_chains"
NODES = "patrol_biz_nodes"


def upgrade() -> None:
    op.add_column(
        NODES,
        sa.Column("width", sa.Float(), nullable=False, server_default="160",
                  comment="节点宽度"),
        schema="public",
    )
    op.add_column(
        NODES,
        sa.Column("height", sa.Float(), nullable=False, server_default="64",
                  comment="节点高度"),
        schema="public",
    )
    op.add_column(
        CHAINS,
        sa.Column("annotations", sa.JSON(), nullable=False, server_default="[]",
                  comment="画布注释/装饰组件列表（不参与依赖传播与巡检）"),
        schema="public",
    )


def downgrade() -> None:
    op.drop_column(CHAINS, "annotations", schema="public")
    op.drop_column(NODES, "height", schema="public")
    op.drop_column(NODES, "width", schema="public")
