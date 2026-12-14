"""business chains: 业务链定义三表（业务视图 P1）

Revision ID: 0018
Revises: 0017

业务链 = 业务服务的可自定义依赖图：
- patrol_biz_chains：链（业务服务）定义，root_node_ids 为服务状态取值的根节点
- patrol_biz_nodes：节点（device 绑定主机+多选模板 / application 绑定检查项）
- patrol_biz_edges：有向依赖边（source 依赖 target），strong/weak 强弱依赖

纯定义层，不影响设备巡检；状态由渲染时从巡检结果现算（不落库）。
downgrade 按 FK 依赖序删表。
"""
from alembic import op
import sqlalchemy as sa

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "patrol_biz_chains",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("name", sa.String(200), nullable=False, comment="业务服务名"),
        sa.Column("description", sa.String(500), server_default="", comment="业务描述"),
        sa.Column("critical", sa.Boolean(), server_default=sa.text("false"), comment="核心业务标记"),
        sa.Column("root_node_ids", sa.JSON(), nullable=True, comment="根节点 id 列表"),
        sa.Column("sort_order", sa.Integer(), server_default="0", comment="展示顺序"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id"),
        schema="public",
        comment="业务链定义",
    )
    op.create_table(
        "patrol_biz_nodes",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("chain_id", sa.Integer(), nullable=False, comment="所属业务链"),
        sa.Column("name", sa.String(200), nullable=False, comment="节点名"),
        sa.Column("node_type", sa.String(20), server_default="device", comment="device/application"),
        sa.Column("host_id", sa.Integer(), nullable=True, comment="设备节点绑定主机 ID"),
        sa.Column("host_name", sa.String(200), server_default="", comment="主机名快照"),
        sa.Column("template_ids", sa.JSON(), nullable=True, comment="设备节点关联模板（多选）"),
        sa.Column("checks", sa.JSON(), nullable=True, comment="应用节点检查项列表"),
        sa.Column("pos_x", sa.Float(), server_default="0", comment="画布坐标 X"),
        sa.Column("pos_y", sa.Float(), server_default="0", comment="画布坐标 Y"),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["chain_id"], ["public.patrol_biz_chains.id"], ondelete="CASCADE"),
        schema="public",
        comment="业务链节点",
    )
    op.create_table(
        "patrol_biz_edges",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("chain_id", sa.Integer(), nullable=False, comment="所属业务链"),
        sa.Column("source_id", sa.Integer(), nullable=False, comment="依赖方节点"),
        sa.Column("target_id", sa.Integer(), nullable=False, comment="被依赖方节点"),
        sa.Column("strength", sa.String(10), server_default="strong", comment="strong/weak"),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["chain_id"], ["public.patrol_biz_chains.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_id"], ["public.patrol_biz_nodes.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["target_id"], ["public.patrol_biz_nodes.id"], ondelete="CASCADE"),
        schema="public",
        comment="业务链依赖边",
    )
    op.create_index("ix_patrol_biz_nodes_chain", "patrol_biz_nodes", ["chain_id"], schema="public")
    op.create_index("ix_patrol_biz_edges_chain", "patrol_biz_edges", ["chain_id"], schema="public")


def downgrade() -> None:
    op.drop_index("ix_patrol_biz_edges_chain", table_name="patrol_biz_edges", schema="public")
    op.drop_index("ix_patrol_biz_nodes_chain", table_name="patrol_biz_nodes", schema="public")
    op.drop_table("patrol_biz_edges", schema="public")
    op.drop_table("patrol_biz_nodes", schema="public")
    op.drop_table("patrol_biz_chains", schema="public")