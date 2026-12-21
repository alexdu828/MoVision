"""业务画布主机群组节点与自定义图标库

Revision ID: 0033
Revises: 0032

- patrol_biz_nodes 增加 target_type / host_group_id / host_group_name / icon；
  旧节点默认 target_type='host'、icon=''，保持单主机行为兼容。
- 新增 patrol_biz_icons 全局共享自定义图标表（图片二进制 + 元数据）。
"""
from alembic import op
import sqlalchemy as sa

revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None

NODES = "patrol_biz_nodes"
ICONS = "patrol_biz_icons"


def upgrade() -> None:
    op.add_column(
        NODES,
        sa.Column("target_type", sa.String(length=20), nullable=False,
                  server_default="host", comment="目标类型：host 单主机 / host_group 主机群组"),
        schema="public",
    )
    op.add_column(
        NODES,
        sa.Column("host_group_id", sa.Integer(), nullable=True,
                  comment="目标主机群组 ID（群组节点）"),
        schema="public",
    )
    op.add_column(
        NODES,
        sa.Column("host_group_name", sa.String(length=200), nullable=False,
                  server_default="", comment="主机群组名快照"),
        schema="public",
    )
    op.add_column(
        NODES,
        sa.Column("icon", sa.String(length=100), nullable=False,
                  server_default="", comment="节点图标引用：preset:<key> / custom:<id> / 空"),
        schema="public",
    )
    op.create_table(
        ICONS,
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(length=100), nullable=False, server_default="",
                  comment="图标名称"),
        sa.Column("mime", sa.String(length=50), nullable=False, comment="图片 MIME"),
        sa.Column("size", sa.Integer(), nullable=False, server_default="0",
                  comment="图片字节数"),
        sa.Column("data", sa.LargeBinary(), nullable=False, comment="图片二进制内容"),
        sa.Column("created_by", sa.String(length=100), nullable=False, server_default="",
                  comment="上传人"),
        sa.Column("created_at", sa.DateTime(), nullable=True, comment="上传时间"),
        schema="public",
        comment="业务画布自定义图标",
    )


def downgrade() -> None:
    op.drop_table(ICONS, schema="public")
    op.drop_column(NODES, "icon", schema="public")
    op.drop_column(NODES, "host_group_name", schema="public")
    op.drop_column(NODES, "host_group_id", schema="public")
    op.drop_column(NODES, "target_type", schema="public")
