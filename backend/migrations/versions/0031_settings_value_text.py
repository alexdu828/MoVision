"""patrol_settings.value 改为 TEXT（支持 Logo 的 base64 data URL）

Revision ID: 0031
Revises: 0029

历史 0001 迁移把 patrol_settings.value 建为 VARCHAR(500)，而 ORM 模型早已改为 Text。
在 PostgreSQL 上上传 Logo 写入 base64 data URL 会触发
"value too long for type character varying(500)" 的 500 错误；本迁移补齐列类型。
"""
from alembic import op
import sqlalchemy as sa

revision = "0031"
down_revision = "0029"
branch_labels = None
depends_on = None

T = "patrol_settings"


def upgrade() -> None:
    op.alter_column(
        T,
        "value",
        existing_type=sa.String(length=500),
        type_=sa.Text(),
        schema="public",
    )


def downgrade() -> None:
    # 降级会截断超长 Logo；保留前 500 字符以兼容旧版列定义
    op.alter_column(
        T,
        "value",
        existing_type=sa.Text(),
        type_=sa.String(length=500),
        schema="public",
        postgresql_using="left(value, 500)",
    )
