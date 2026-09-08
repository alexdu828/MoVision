"""add category_json to digest reports

Revision ID: 0012
Revises: 0011
"""
from alembic import op
import sqlalchemy as sa

revision = '0012'
down_revision = '0011'


def upgrade():
    op.add_column(
        'patrol_digest_reports',
        sa.Column('category_json', sa.JSON, nullable=True,
                  comment='分类分析数据 {infra:{...}, service:{...}, capacity:{...}}'),
        schema='public',
    )


def downgrade():
    op.drop_column('patrol_digest_reports', 'category_json', schema='public')
