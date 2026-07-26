"""方向B：本地账号认证。

patrol_users 增加本地密码认证相关列（password_hash / password_version /
must_change_password / is_active / updated_at），并新建 patrol_audit_logs 审计表。

password_hash 为 NOT NULL：采用三步迁移（先可空+server_default 占位 → 回填存量行 →
改 NOT NULL），避免存量库直接加 NOT NULL 列失败。存量行填不可用占位哈希
'scrypt$disabled'，登录被拒并提示由管理员重置。
"""

revision = "0007"
down_revision = "0006"

from alembic import op
import sqlalchemy as sa

_DISABLED = "scrypt$disabled"


def upgrade():
    # 1) 其余列：带 server_default，可安全直接加（存量行自动取默认值）
    op.add_column(
        "patrol_users",
        sa.Column("password_version", sa.Integer(), server_default="0", nullable=False),
        schema="public",
    )
    op.add_column(
        "patrol_users",
        sa.Column("must_change_password", sa.Boolean(), server_default=sa.false(), nullable=False),
        schema="public",
    )
    op.add_column(
        "patrol_users",
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        schema="public",
    )
    op.add_column(
        "patrol_users",
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=True),
        schema="public",
    )

    # 2) password_hash：先以可空 + server_default 占位建列，再回填存量行
    op.add_column(
        "patrol_users",
        sa.Column("password_hash", sa.String(255), server_default=_DISABLED, nullable=True),
        schema="public",
    )
    op.execute(
        f"UPDATE public.patrol_users SET password_hash = '{_DISABLED}' "
        f"WHERE password_hash IS NULL"
    )

    # 3) 改为 NOT NULL 并去掉 server_default（后续由应用层显式写入）
    op.alter_column(
        "patrol_users", "password_hash",
        existing_type=sa.String(255),
        nullable=False,
        server_default=None,
        schema="public",
    )

    # 审计日志表
    op.create_table(
        "patrol_audit_logs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("action", sa.String(50), nullable=False),
        sa.Column("operator", sa.String(100), server_default="", nullable=False),
        sa.Column("target", sa.String(100), server_default=""),
        sa.Column("detail", sa.String(500), server_default=""),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id"),
        schema="public",
        comment="审计日志",
    )


def downgrade():
    op.drop_table("patrol_audit_logs", schema="public")
    op.drop_column("patrol_users", "password_hash", schema="public")
    op.drop_column("patrol_users", "updated_at", schema="public")
    op.drop_column("patrol_users", "is_active", schema="public")
    op.drop_column("patrol_users", "must_change_password", schema="public")
    op.drop_column("patrol_users", "password_version", schema="public")
