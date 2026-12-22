"""MCP 调用审计与可用率探针

Revision ID: 0041
Revises: 0040
"""
from alembic import op
import sqlalchemy as sa

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "patrol_mcp_call_logs",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("server", sa.String(100), nullable=False, server_default=""),
        sa.Column("tool", sa.String(200), nullable=False, server_default=""),
        sa.Column("scene", sa.String(50), nullable=False, server_default=""),
        sa.Column("arguments", sa.JSON(), nullable=True),
        sa.Column("success", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("operator", sa.String(100), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        schema="public",
        comment="MCP 工具调用审计日志",
    )
    op.create_index("ix_patrol_mcp_call_logs_created_at",
                    "patrol_mcp_call_logs", ["created_at"], schema="public")
    op.create_table(
        "patrol_availability_probes",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("target", sa.String(100), nullable=False, server_default="app"),
        sa.Column("success", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("latency_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        schema="public",
        comment="可用率自监控探针",
    )
    op.create_index("ix_patrol_availability_probes_created_at",
                    "patrol_availability_probes", ["created_at"], schema="public")


def downgrade() -> None:
    op.drop_index("ix_patrol_availability_probes_created_at",
                  table_name="patrol_availability_probes", schema="public")
    op.drop_table("patrol_availability_probes", schema="public")
    op.drop_index("ix_patrol_mcp_call_logs_created_at",
                  table_name="patrol_mcp_call_logs", schema="public")
    op.drop_table("patrol_mcp_call_logs", schema="public")
