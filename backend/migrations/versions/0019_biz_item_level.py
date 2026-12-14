"""business chain item-level model: 应用节点监控项选择 + 边监控项级关联

Revision ID: 0019
Revises: 0018

模型修正（用户反馈：应用节点应是 Zabbix 主机上应用相关监控项，而非自由逻辑实体）：
- patrol_biz_nodes.app_items：应用节点监控项选择 [{itemid,key_,name}]，
  应用节点与设备节点同样锚定真实主机（host_id 语义扩展）
- patrol_biz_edges.item_links：监控项级关联 [{source_key,target_key}]，
  target 项故障传导至 source 项；空=节点级整体关联（兼容 P1 已有边）

纯增量列，无数据风险；旧 checks 列保留兼容。
"""
from alembic import op
import sqlalchemy as sa

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("patrol_biz_nodes",
                  sa.Column("app_items", sa.JSON(), nullable=True,
                            comment="应用节点监控项选择 [{itemid,key_,name}]"),
                  schema="public")
    op.add_column("patrol_biz_edges",
                  sa.Column("item_links", sa.JSON(), nullable=True,
                            comment="监控项级关联 [{source_key,target_key}]；空=节点级"),
                  schema="public")


def downgrade() -> None:
    op.drop_column("patrol_biz_edges", "item_links", schema="public")
    op.drop_column("patrol_biz_nodes", "app_items", schema="public")