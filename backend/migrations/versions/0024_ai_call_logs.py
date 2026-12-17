"""AI 调用日志与 Token 用量

Revision ID: 0024
Revises: 0023

P1：patrol_ai_call_logs —— 记录每次 AI 调用的模型、Token 用量、耗时与降级原因，
配合月度额度预警与设置页展示。
"""
from alembic import op
import sqlalchemy as sa

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None

T = "patrol_ai_call_logs"


def upgrade() -> None:
    op.create_table(
        T,
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("scene", sa.String(50), nullable=False, server_default=""),
        sa.Column("model", sa.String(120), nullable=False, server_default=""),
        sa.Column("success", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("prompt_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("completion_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("duration_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("degrade_reason", sa.String(500), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(), nullable=True),
        schema="public",
    )
    op.create_index(f"ix_{T}_created_at", T, ["created_at"], schema="public")


def downgrade() -> None:
    op.drop_index(f"ix_{T}_created_at", table_name=T, schema="public")
    op.drop_table(T, schema="public")
