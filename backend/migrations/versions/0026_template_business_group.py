"""template business group

Revision ID: 0026
Revises: 0025

巡检模板增加业务组字段，用于模板列表展示与编辑时选择/新建业务组。
存量模板默认为空字符串，编辑时需补充业务组。
"""
from alembic import op
import sqlalchemy as sa

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None

T = "patrol_inspection_templates"


def upgrade() -> None:
    op.add_column(
        T,
        sa.Column("business_group", sa.String(100), nullable=False,
                  server_default="", comment="业务组"),
        schema="public",
    )


def downgrade() -> None:
    op.drop_column(T, "business_group", schema="public")
