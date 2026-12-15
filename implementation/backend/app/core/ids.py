from __future__ import annotations

import uuid


def new_opaque_id(prefix: str) -> str:
    """生成带稳定前缀的不透明字符串ID，避免暴露内部自增整数或账号名。"""
    return f"{prefix}_{uuid.uuid4().hex[:24]}"
