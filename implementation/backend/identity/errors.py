from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException
from importlib.util import find_spec

if find_spec("app.core") and find_spec("app.core.errors"):
    from app.core.errors import AppError
else:
    AppError = Exception


class IdentityError(AppError):
    def __init__(self, status_code: int, code: str, message: str):
        if AppError is Exception:
            super().__init__(message)
            self.status_code = status_code
            self.code = code
            self.message = message
        else:
            super().__init__(status_code=status_code, code=code, message=message)


def install_identity_handlers(app: FastAPI):
    """For the C standalone app. B can implement the same envelope centrally."""
    @app.middleware("http")
    async def add_request_id(request: Request, call_next):
        request.state.request_id = uuid4().hex
        try:
            response = await call_next(request)
        except Exception:
            # Do not send raw exception text or SQL parameters to clients or access logs.
            response = await identity_error(request, IdentityError(500, "INTERNAL_ERROR", "服务发生错误"))
        response.headers["X-Request-ID"] = request.state.request_id
        return response

    @app.exception_handler(IdentityError)
    async def identity_error(request: Request, exc: IdentityError):
        return JSONResponse(
            {"error": {"code": exc.code, "message": exc.message,
                       "request_id": request.state.request_id}},
            status_code=exc.status_code, headers={"Cache-Control": "no-store"},
        )

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError):
        # Pydantic errors can contain the original input, including passwords.
        return await identity_error(request, IdentityError(422, "INVALID_REQUEST", "请求字段或格式不正确"))

    @app.exception_handler(SQLAlchemyError)
    async def storage_error(request: Request, exc: SQLAlchemyError):
        return await identity_error(request, IdentityError(503, "IDENTITY_STORAGE_ERROR", "身份数据暂不可用"))

    @app.exception_handler(HTTPException)
    async def routing_error(request: Request, exc: HTTPException):
        code, message = {
            404: ("NOT_FOUND", "接口不存在"),
            405: ("METHOD_NOT_ALLOWED", "接口不支持此请求方式"),
        }.get(exc.status_code, ("HTTP_ERROR", "请求失败"))
        response = await identity_error(request, IdentityError(exc.status_code, code, message))
        if exc.headers:
            response.headers.update(exc.headers)
        return response
