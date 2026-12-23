"""AI 生成文件 Artifact 元数据表（阶段三）

Revision ID: 0045
Revises: 0044

- 新增 patrol_ai_artifacts：记录用户归属、分析/会话 ID、格式、大小、状态、
  受控存储相对路径、过期时间与安全预览内容；真实文件由后端写入受控目录。
"""
from alembic import op
import sqlalchemy as sa

revision = "0045"
down_revision = "0044"
branch_labels = None
depends_on = None

TABLE = "patrol_ai_artifacts"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", sa.String(40), primary_key=True, comment="Artifact 唯一 ID"),
        sa.Column("owner", sa.String(100), nullable=False, server_default="", comment="所属用户"),
        sa.Column("analysis_id", sa.String(64), nullable=False, server_default="", comment="所属分析 ID"),
        sa.Column("conversation_id", sa.String(64), nullable=False, server_default="", comment="所属追问会话 ID"),
        sa.Column("kind", sa.String(30), nullable=False, server_default="document", comment="document/spreadsheet/presentation"),
        sa.Column("format", sa.String(20), nullable=False, comment="md/html"),
        sa.Column("title", sa.String(200), nullable=False, server_default="", comment="文档标题"),
        sa.Column("filename", sa.String(200), nullable=False, comment="展示/下载文件名"),
        sa.Column("mime", sa.String(100), nullable=False, comment="MIME 类型"),
        sa.Column("size_bytes", sa.Integer(), nullable=False, server_default="0", comment="文件字节数"),
        sa.Column("status", sa.String(20), nullable=False, server_default="ready", comment="ready/expired/failed"),
        sa.Column("storage_path", sa.String(500), nullable=False, comment="受控存储根目录下的相对路径"),
        sa.Column("preview_json", sa.JSON(), nullable=False, server_default=sa.text("'{}'::json"), comment="安全预览内容"),
        sa.Column("warnings_json", sa.JSON(), nullable=False, server_default=sa.text("'[]'::json"), comment="生成警告列表"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now(), comment="创建时间"),
        sa.Column("expires_at", sa.DateTime(), nullable=True, comment="过期时间"),
        schema="public",
        comment="AI 生成文件元数据（受控存储目录）",
    )
    op.create_index("ix_patrol_ai_artifacts_owner", TABLE, ["owner"], unique=False, schema="public")
    op.create_index("ix_patrol_ai_artifacts_owner_created", TABLE, ["owner", "created_at"], unique=False, schema="public")
    op.create_index("ix_patrol_ai_artifacts_analysis", TABLE, ["analysis_id"], unique=False, schema="public")
    op.create_index("ix_patrol_ai_artifacts_created_at", TABLE, ["created_at"], unique=False, schema="public")
    op.create_index("ix_patrol_ai_artifacts_expires_at", TABLE, ["expires_at"], unique=False, schema="public")


def downgrade() -> None:
    op.drop_index("ix_patrol_ai_artifacts_expires_at", table_name=TABLE, schema="public")
    op.drop_index("ix_patrol_ai_artifacts_created_at", table_name=TABLE, schema="public")
    op.drop_index("ix_patrol_ai_artifacts_analysis", table_name=TABLE, schema="public")
    op.drop_index("ix_patrol_ai_artifacts_owner_created", table_name=TABLE, schema="public")
    op.drop_index("ix_patrol_ai_artifacts_owner", table_name=TABLE, schema="public")
    op.drop_table(TABLE, schema="public")
