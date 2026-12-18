"""unify business nodes on Zabbix host metrics and triggers

Revision ID: 0028
Revises: 0027

业务画布节点统一为「主机 + 监控项 + 健康触发器」：
- 新增 patrol_biz_nodes.metrics / triggers；
- 删除旧 node_type / template_ids / checks / app_items 列；
- 旧业务链定义不兼容，直接清理存量链/节点/边数据。
"""
from alembic import op
import sqlalchemy as sa

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None

T = "patrol_biz_nodes"


def upgrade() -> None:
    op.add_column(
        T,
        sa.Column("metrics", sa.JSON(), nullable=True,
                  comment="节点监控项 [{itemid,key_,name,unit}]"),
        schema="public",
    )
    op.add_column(
        T,
        sa.Column("triggers", sa.JSON(), nullable=True,
                  comment="健康触发器 [{triggerid,description,priority,itemids}]"),
        schema="public",
    )
    op.execute("DELETE FROM public.patrol_biz_edges")
    op.execute("DELETE FROM public.patrol_biz_nodes")
    op.execute("DELETE FROM public.patrol_biz_chains")
    op.drop_column(T, "app_items", schema="public")
    op.drop_column(T, "checks", schema="public")
    op.drop_column(T, "template_ids", schema="public")
    op.drop_column(T, "node_type", schema="public")


def downgrade() -> None:
    op.add_column(
        T,
        sa.Column("node_type", sa.String(20), nullable=False,
                  server_default="device", comment="device/application"),
        schema="public",
    )
    op.add_column(
        T,
        sa.Column("template_ids", sa.JSON(), nullable=True,
                  comment="设备节点关联模板（多选）"),
        schema="public",
    )
    op.add_column(
        T,
        sa.Column("checks", sa.JSON(), nullable=True,
                  comment="应用节点检查项列表"),
        schema="public",
    )
    op.add_column(
        T,
        sa.Column("app_items", sa.JSON(), nullable=True,
                  comment="应用节点监控项选择 [{itemid,key_,name}]"),
        schema="public",
    )
    op.drop_column(T, "triggers", schema="public")
    op.drop_column(T, "metrics", schema="public")
