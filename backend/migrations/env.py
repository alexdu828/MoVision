"""Alembic 迁移配置"""

import os
import sys
from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

# 添加项目根目录到 Python 路径
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.database import Base
from app.models.models import *  # noqa: F401, F403 — 确保所有模型被导入

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def get_database_url() -> str:
    """数据库地址优先取 PATROL_DB_* 环境变量（与运行时 app.config 一致），
    未设置时回退到 alembic.ini 的 sqlalchemy.url（本地无 env 开发场景）。

    这样改 PG 密码/库名只需改 .env 的 POSTGRES_PASSWORD（→ PATROL_DB_PASSWORD），
    无需再手动同步 alembic.ini；且不依赖 JWT 等无关配置，迁移命令更稳健。
    """
    host = os.getenv("PATROL_DB_HOST")
    if host:
        from urllib.parse import quote_plus
        user = os.getenv("PATROL_DB_USER", "zabbix")
        password = os.getenv("PATROL_DB_PASSWORD", "zabbix")
        port = os.getenv("PATROL_DB_PORT", "5432")
        name = os.getenv("PATROL_DB_NAME", "zabbix")
        return f"postgresql://{user}:{quote_plus(password)}@{host}:{port}/{name}"
    return config.get_main_option("sqlalchemy.url")


def run_migrations_offline() -> None:
    """离线模式运行迁移"""
    url = get_database_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """在线模式运行迁移"""
    from sqlalchemy import create_engine
    connectable = create_engine(get_database_url(), poolclass=pool.NullPool)
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
