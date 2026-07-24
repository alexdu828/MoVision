"""patrol_users 角色表"""

revision = "0002"
down_revision = "0001"

from alembic import op
import sqlalchemy as sa


def upgrade():
    op.create_table(
        "patrol_users",
        sa.Column("username", sa.String(100), nullable=False),
        sa.Column("role", sa.String(20), server_default="viewer", nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("username"),
        schema="public",
        comment="用户角色",
    )


def downgrade():
    op.drop_table("patrol_users", schema="public")
