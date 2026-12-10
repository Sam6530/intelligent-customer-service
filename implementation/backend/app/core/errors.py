from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.ids import new_opaque_id
from app.core.logging import get_current_request_id

logger = logging.getLogger("ics.errors")


class AppError(Exception):
    """统一业务与权限异常，序列化为契约规定的错误JSON结构。"""

    def __init__(
        self,
        *,
        status_code: int,
        code: str,
        message: str,
        request_id: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.request_id = request_id


def _resolve_request_id(request: Request, explicit_request_id: str | None = None) -> str:
    if explicit_request_id:
        return explicit_request_id
    state_rid = getattr(request.state, "request_id", None)
    if state_rid:
        return str(state_rid)
    ctx_rid = get_current_request_id()
    if ctx_rid and ctx_rid != "-":
        return ctx_rid
    return new_opaque_id("req")


def error_payload(code: str, message: str, request_id: str) -> dict[str, Any]:
    return {
        "error": {
            "code": code,
            "message": message,
            "request_id": request_id,
        }
    }


_HTTP_STATUS_DEFAULTS: dict[int, tuple[str, str]] = {
    400: ("BAD_REQUEST", "请求格式或参数不正确"),
    401: ("UNAUTHORIZED", "未登录或会话已失效，请重新登录"),
    403: ("FORBIDDEN", "当前账号无权执行该操作"),
    404: ("NOT_FOUND", "请求的资源不存在"),
    405: ("METHOD_NOT_ALLOWED", "不支持该HTTP请求方法"),
    409: ("CONFLICT", "请求与当前资源状态冲突"),
    413: ("FILE_TOO_LARGE", "上传文件大小超出限制"),
    422: ("VALIDATION_ERROR", "请求参数校验未通过"),
    429: ("RATE_LIMITED", "请求过于频繁，请稍后重试"),
    503: ("SERVICE_UNAVAILABLE", "服务暂时不可用，请稍后重试"),
    504: ("UPSTREAM_TIMEOUT", "服务处理超时，请稍后重试"),
}


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        rid = _resolve_request_id(request, exc.request_id)
        return JSONResponse(
            status_code=exc.status_code,
            content=error_payload(exc.code, exc.message, rid),
            headers={"X-Request-ID": rid},
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        rid = _resolve_request_id(request)
        default_code, default_msg = _HTTP_STATUS_DEFAULTS.get(
            exc.status_code, ("HTTP_ERROR", "请求处理失败")
        )
        if isinstance(exc.detail, dict) and "code" in exc.detail and "message" in exc.detail:
            code = str(exc.detail["code"])
            message = str(exc.detail["message"])
        elif isinstance(exc.detail, str) and exc.detail.strip():
            # 避免直接暴露FastAPI默认英文提示，若是英文Not Found等则用默认中文
            ascii_only = all(ord(ch) < 128 for ch in exc.detail)
            code = default_code
            message = default_msg if ascii_only else exc.detail
        else:
            code, message = default_code, default_msg
        return JSONResponse(
            status_code=exc.status_code,
            content=error_payload(code, message, rid),
            headers={"X-Request-ID": rid},
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        rid = _resolve_request_id(request)
        parts: list[str] = []
        for err in exc.errors()[:5]:
            loc = ".".join(str(x) for x in err.get("loc", []) if x != "body")
            err_type = err.get("type", "")
            msg = err.get("msg", "格式有误")
            if err_type == "missing":
                parts.append(f"缺少必填项 {loc or '请求体'}")
            elif "string_too_short" in err_type:
                parts.append(f"字段 {loc} 不能为空或长度不足")
            elif "string_too_long" in err_type:
                parts.append(f"字段 {loc} 超出最大长度限制")
            elif "greater_than" in err_type or "less_than" in err_type:
                parts.append(f"字段 {loc} 数值超出允许范围")
            elif "json_invalid" in err_type:
                parts.append("请求体不是合法的JSON格式")
            else:
                parts.append(f"{loc}: {msg}" if loc else str(msg))
        detail_text = "；".join(parts) if parts else "请求参数不符合要求"
        return JSONResponse(
            status_code=422,
            content=error_payload("VALIDATION_ERROR", f"请求参数校验未通过：{detail_text}", rid),
            headers={"X-Request-ID": rid},
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        rid = _resolve_request_id(request)
        logger.exception("未捕获异常 path=%s error_type=%s", request.url.path, type(exc).__name__)
        return JSONResponse(
            status_code=500,
            content=error_payload("INTERNAL_ERROR", "服务器内部处理异常，请稍后重试", rid),
            headers={"X-Request-ID": rid},
        )
