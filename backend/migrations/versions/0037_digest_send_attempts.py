"""报告投递尝试明细

Revision ID: 0037
Revises: 0036
"""
from alembic import op
import sqlalchemy as sa

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "patrol_digest_reports",
        sa.Column("send_attempts", sa.JSON(), nullable=True,
                  comment="投递尝试明细 [{attempt, at, sent, failed}]"),
        schema="public",
    )


def downgrade() -> None:
    op.drop_column("patrol_digest_reports", "send_attempts", schema="public")
