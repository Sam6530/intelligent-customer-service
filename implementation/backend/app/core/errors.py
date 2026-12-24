"""V0 统一错误类型与响应封装。"""
from __future__ import annotations

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse


class AppError(Exception):
    """业务层统一受控异常，映射为契约规定的 {"error": {"code", "message"}}。"""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status_code = status_code
        self.code = code
        self.message = message
        merged_headers = {"Cache-Control": "no-store"}
        if headers:
            merged_headers.update(headers)
        self.headers = merged_headers
        super().__init__(message)


async def app_error_handler(_request: Request, exc: AppError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": {"code": exc.code, "message": exc.message}},
        headers=exc.headers,
    )


async def validation_error_handler(
    _request: Request, exc: RequestValidationError
) -> JSONResponse:
    message = "请求参数格式不正确"
    errors = exc.errors()
    if errors:
        first = errors[0]
        msg = first.get("msg")
        if isinstance(msg, str) and msg:
            # 去除 Pydantic v2 "Value error, " 前缀，保持简洁可读，不回显用户输入值。
            prefix = "Value error, "
            message = msg[len(prefix):] if msg.startswith(prefix) else msg
    return JSONResponse(
        status_code=422,
        content={"error": {"code": "VALIDATION_ERROR", "message": message}},
        headers={"Cache-Control": "no-store"},
    )
