"""业务路由对成员 C 身份依赖与成员 D 问答服务的统一接入点。"""
from __future__ import annotations

from typing import Any

from fastapi import Request

from app.core.errors import AppError

try:
    from app.identity.deps import (  # type: ignore[import-not-found]
        get_current_user as _real_get_current_user,
        verify_csrf as _real_verify_csrf,
    )

    IDENTITY_DEPS_READY = True
except ModuleNotFoundError as exc:
    if exc.name not in ("app.identity", "app.identity.deps"):
        raise
    IDENTITY_DEPS_READY = False
    _real_get_current_user = None
    _real_verify_csrf = None


def _missing_current_user(_request: Request) -> Any:
    raise AppError(
        503,
        "IDENTITY_NOT_READY",
        "身份模块尚未合入，请先合并成员 C 的代码后再发起真实请求",
    )


def _missing_verify_csrf(_request: Request) -> Any:
    raise AppError(
        503,
        "IDENTITY_NOT_READY",
        "身份模块尚未合入，请先合并成员 C 的代码后再发起写入请求",
    )


# 成员 C 合入后直接使用真实的 get_current_user 与 verify_csrf；
# 未合入前拒绝所有未覆盖的业务访问，绝不伪造登录态。
get_current_user = (
    _real_get_current_user if IDENTITY_DEPS_READY else _missing_current_user
)
verify_csrf = _real_verify_csrf if IDENTITY_DEPS_READY else _missing_verify_csrf


def get_ai_service() -> Any:
    """获取成员 D 提供的真实离线规则问答服务。"""
    try:
        from app.ai.service import get_real_ai_service  # type: ignore[import-not-found]
    except ModuleNotFoundError as exc:
        if exc.name not in ("app.ai", "app.ai.service"):
            raise
        raise AppError(
            503,
            "AI_NOT_READY",
            "问答模块尚未合入，请先合并成员 D 的代码后再发起提问",
        ) from exc
    return get_real_ai_service()
