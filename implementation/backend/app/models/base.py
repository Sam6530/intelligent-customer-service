"""SQLAlchemy DeclarativeBase 与通用主键/时间辅助函数。"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """V0 所有数据表的统一声明基类。"""


def utc_now() -> datetime:
    """返回无时区信息的 UTC 时间，与 MySQL DATETIME 和成员 C 约定一致。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def new_id(prefix: str = "") -> str:
    """生成仅包含字母、数字和下划线的字符串 ID，兼容前端路由规则。"""
    return f"{prefix}{uuid.uuid4().hex}"
