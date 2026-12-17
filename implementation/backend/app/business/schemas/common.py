from __future__ import annotations

from typing import Generic, TypeVar

from pydantic import BaseModel, Field

from app.core.config import get_settings
from app.core.errors import AppError

T = TypeVar("T")


class ErrorDetailSchema(BaseModel):
    code: str = Field(..., description="稳定业务错误码")
    message: str = Field(..., description="面向前端展示的中文错误说明")
    request_id: str = Field(..., description="请求追踪标识")


class ErrorEnvelopeSchema(BaseModel):
    error: ErrorDetailSchema


class PageResponse(BaseModel, Generic[T]):
    items: list[T]
    total: int = Field(..., ge=0)
    page: int = Field(..., ge=1)
    page_size: int = Field(..., ge=1)


def validate_pagination(page: int, page_size: int) -> tuple[int, int, int]:
    """统一校验分页参数并返回 (page, page_size, offset)。"""
    settings = get_settings()
    if page < 1:
        raise AppError(
            status_code=422,
            code="INVALID_PAGINATION",
            message="分页页码 page 必须大于或等于 1",
        )
    if page_size < 1 or page_size > settings.max_page_size:
        raise AppError(
            status_code=422,
            code="INVALID_PAGINATION",
            message=f"每页条数 page_size 必须在 1 到 {settings.max_page_size} 之间",
        )
    offset = (page - 1) * page_size
    return page, page_size, offset
