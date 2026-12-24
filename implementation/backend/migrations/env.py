"""Alembic 迁移运行环境：统一从 app.core.config 读取 DATABASE_URL。"""
from __future__ import annotations

from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool

from app.core.config import get_database_url
from app.core.database import build_engine
from app.models import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _resolve_url() -> str:
    url = get_database_url() or config.get_main_option("sqlalchemy.url")
    if not url:
        raise RuntimeError(
            "未配置 DATABASE_URL。请复制 implementation/backend/.env.example 为 .env 或设置进程环境变量。"
        )
    return url


def run_migrations_offline() -> None:
    """离线模式生成 SQL。"""
    url = _resolve_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """在线模式执行数据库迁移。"""
    url = _resolve_url()
    connectable = build_engine(url)
    # 迁移场景无需跨进程持久连接池
    if hasattr(connectable, "pool") and isinstance(connectable.pool, pool.NullPool):
        pass
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()
    connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
