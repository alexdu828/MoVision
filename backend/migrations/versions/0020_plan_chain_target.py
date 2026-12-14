"""report plan chain target: 巡检计划支持业务链对象

Revision ID: 0020
Revises: 0019

巡检计划双轨对象 + 业务巡检任务/结果归属：
- ReportPlan.target_type='templates'（默认，存量兼容）/ 'chain' + chain_id
- InspectionTask.scope='device'（默认）/ 'business' + chain_id
- InspectionResult.node_id：业务巡检结果归属链节点

外键均 ON DELETE SET NULL：删链保留计划/任务/结果历史（与删模板同哲学）。
纯增量列，存量数据默认值行为不变。
"""
from alembic import op
import sqlalchemy as sa

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None

T = "patrol_report_plans"


def upgrade() -> None:
    op.add_column(T, sa.Column("target_type", sa.String(20), nullable=False,
                               server_default="templates", comment="templates/chain"),
                  schema="public")
    op.add_column(T, sa.Column("chain_id", sa.Integer(), nullable=True,
                               comment="业务链ID（target_type=chain）"), schema="public")
    op.create_foreign_key(
        "fk_patrol_report_plans_chain", T, "patrol_biz_chains",
        ["chain_id"], ["id"], ondelete="SET NULL",
        source_schema="public", referent_schema="public",
    )
    # 业务巡检任务归属
    op.add_column("patrol_inspection_tasks",
                  sa.Column("scope", sa.String(20), nullable=False,
                            server_default="device", comment="device/business"),
                  schema="public")
    op.add_column("patrol_inspection_tasks",
                  sa.Column("chain_id", sa.Integer(), nullable=True, comment="业务链ID"),
                  schema="public")
    op.create_foreign_key(
        "fk_patrol_inspection_tasks_chain", "patrol_inspection_tasks", "patrol_biz_chains",
        ["chain_id"], ["id"], ondelete="SET NULL",
        source_schema="public", referent_schema="public",
    )
    # 业务巡检结果节点归属
    op.add_column("patrol_inspection_results",
                  sa.Column("node_id", sa.Integer(), nullable=True, comment="业务链节点ID"),
                  schema="public")
    op.create_foreign_key(
        "fk_patrol_inspection_results_node", "patrol_inspection_results", "patrol_biz_nodes",
        ["node_id"], ["id"], ondelete="SET NULL",
        source_schema="public", referent_schema="public",
    )


def downgrade() -> None:
    op.drop_constraint("fk_patrol_inspection_results_node", "patrol_inspection_results",
                       type_="foreignkey", schema="public")
    op.drop_column("patrol_inspection_results", "node_id", schema="public")
    op.drop_constraint("fk_patrol_inspection_tasks_chain", "patrol_inspection_tasks",
                       type_="foreignkey", schema="public")
    op.drop_column("patrol_inspection_tasks", "chain_id", schema="public")
    op.drop_column("patrol_inspection_tasks", "scope", schema="public")
    op.drop_constraint("fk_patrol_report_plans_chain", T, type_="foreignkey", schema="public")
    op.drop_column(T, "chain_id", schema="public")
    op.drop_column(T, "target_type", schema="public")