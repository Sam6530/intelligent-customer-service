"""SQLAlchemy 2.0 数据库连接、会话依赖与健康探测。"""
from __future__ import annotations

import logging
from collections.abc import Generator
from threading import Lock

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_database_url
from app.core.errors import AppError

logger = logging.getLogger(__name__)

_lock = Lock()
_cached_url: str | None = None
_cached_engine: Engine | None = None
_cached_session_factory: sessionmaker[Session] | None = None


class DatabaseNotConfiguredError(RuntimeError):
    """未配置 DATABASE_URL 时抛出，不输出敏感连接细节。"""


def build_engine(database_url: str) -> Engine:
    """按给定的数据库 URL 创建 SQLAlchemy Engine。"""
    kwargs: dict[str, object] = {
        "pool_pre_ping": True,
        "future": True,
    }
    if database_url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    else:
        kwargs["pool_recycle"] = 1800
    return create_engine(database_url, **kwargs)


def get_engine() -> Engine:
    """获取当前 DATABASE_URL 对应的缓存 Engine；若 URL 变更则自动重建。"""
    global _cached_url, _cached_engine, _cached_session_factory

    database_url = get_database_url()
    if not database_url:
        raise DatabaseNotConfiguredError("未配置 DATABASE_URL 环境变量")

    with _lock:
        if _cached_engine is None or _cached_url != database_url:
            if _cached_engine is not None:
                _cached_engine.dispose()
            _cached_engine = build_engine(database_url)
            _cached_session_factory = sessionmaker(
                bind=_cached_engine,
                autoflush=False,
                autocommit=False,
                expire_on_commit=False,
            )
            _cached_url = database_url
        return _cached_engine


def get_session_factory() -> sessionmaker[Session]:
    """获取当前配置对应的 sessionmaker。"""
    get_engine()
    assert _cached_session_factory is not None
    return _cached_session_factory


def reset_engine() -> None:
    """释放并清理当前缓存的 Engine（供测试或重启检查使用）。"""
    global _cached_url, _cached_engine, _cached_session_factory
    with _lock:
        if _cached_engine is not None:
            _cached_engine.dispose()
        _cached_url = None
        _cached_engine = None
        _cached_session_factory = None


def get_db() -> Generator[Session, None, None]:
    """FastAPI 共享数据库会话依赖（供 B 与 C 共同导入）。"""
    try:
        session_factory = get_session_factory()
    except DatabaseNotConfiguredError as exc:
        logger.error("数据库未配置，无法创建会话")
        raise AppError(503, "DATABASE_UNAVAILABLE", "数据库服务暂不可用") from exc

    db = session_factory()
    try:
        yield db
    finally:
        db.close()


def check_database_ready(db: Session | None = None) -> bool:
    """真实执行 SELECT 1 检查数据库连通性；失败时返回 False 且不泄露连接串。"""
    try:
        if db is not None:
            result = db.execute(text("SELECT 1")).scalar()
            return result == 1
        engine = get_engine()
        with engine.connect() as conn:
            result = conn.execute(text("SELECT 1")).scalar()
            return result == 1
    except Exception:
        # 故意不记录原始异常文本，防止驱动错误中附带连接串或口令。
        logger.warning("数据库健康检查 SELECT 1 失败")
        return False
