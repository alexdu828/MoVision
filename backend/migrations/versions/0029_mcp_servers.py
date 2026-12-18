"""MCP 服务配置表

Revision ID: 0029
Revises: 0028

设置页可视化维护 MCP 服务（stdio / HTTP streamable / SSE），敏感 headers/env 加密存储。
"""
from alembic import op
import sqlalchemy as sa

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None

T = "patrol_mcp_servers"


def upgrade() -> None:
    op.create_table(
        T,
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("description", sa.String(500), nullable=False, server_default=""),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("transport", sa.String(20), nullable=False, server_default="stdio"),
        sa.Column("command", sa.String(1000), nullable=False, server_default=""),
        sa.Column("args", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("url", sa.String(2000), nullable=False, server_default=""),
        sa.Column("headers_enc", sa.Text(), nullable=False, server_default=""),
        sa.Column("env_enc", sa.Text(), nullable=False, server_default=""),
        sa.Column("timeout", sa.Integer(), nullable=False, server_default="30"),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("name", name="uq_patrol_mcp_servers_name"),
        schema="public",
    )


def downgrade() -> None:
    op.drop_table(T, schema="public")
