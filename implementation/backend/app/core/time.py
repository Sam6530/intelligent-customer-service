from __future__ import annotations

from datetime import datetime, timezone


def utc_now() -> datetime:
    """返回带UTC时区的当前时间（ISO 8601序列化带+00:00）。"""
    return datetime.now(timezone.utc)


def ensure_utc(dt: datetime | None) -> datetime | None:
    """确保datetime带有UTC时区信息。"""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)
