from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.core.errors import AppError

_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None


def get_engine() -> Engine:
    global _engine
    if _engine is not None:
        return _engine
    settings = get_settings()
    if not settings.database_url:
        raise AppError(
            status_code=500,
            code="DATABASE_NOT_CONFIGURED",
            message="后端未配置 DATABASE_URL 环境变量",
        )
    connect_args: dict[str, object] = {}
    engine_kwargs: dict[str, object] = {
        "echo": settings.db_echo,
        "pool_pre_ping": True,
        "future": True,
    }
    if settings.database_url.startswith("mysql"):
        connect_args["charset"] = "utf8mb4"
        engine_kwargs["pool_size"] = settings.db_pool_size
        engine_kwargs["max_overflow"] = settings.db_max_overflow
        engine_kwargs["pool_recycle"] = settings.db_pool_recycle
        engine_kwargs["isolation_level"] = "READ COMMITTED"

    _engine = create_engine(settings.database_url, connect_args=connect_args, **engine_kwargs)
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    global _session_factory
    if _session_factory is None:
        _session_factory = sessionmaker(
            bind=get_engine(),
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
        )
    return _session_factory


def reset_db_engine() -> None:
    """在测试切换 DATABASE_URL 时重置连接池。"""
    global _engine, _session_factory
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _session_factory = None


def get_db() -> Generator[Session, None, None]:
    """普通短请求FastAPI数据库会话依赖（不在含外部AI慢调用的端点直接持锁跨越外部调用）。"""
    factory = get_session_factory()
    session = factory()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@contextmanager
def short_transaction(factory: sessionmaker[Session] | None = None) -> Generator[Session, None, None]:
    """短事务上下文管理器：自动提交并在退出时立即释放连接回连接池。"""
    sf = factory or get_session_factory()
    session = sf()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
