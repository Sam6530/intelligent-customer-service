from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.identity.contracts import CampusCategoryLiteral, DEFAULT_CAMPUS_CATEGORY

VisibilityScopeLiteral = Literal["PUBLIC", "AUTHENTICATED", "STUDENT", "STAFF", "ADMIN"]
PublishStatusLiteral = Literal["DRAFT", "PUBLISHED", "DISABLED"]
IndexStatusLiteral = Literal["PENDING", "PROCESSING", "READY", "FAILED"]


class KnowledgeAttachmentMeta(BaseModel):
    filename: str
    mime_type: str
    size_bytes: int
    sha256: str
    download_url: str


class KnowledgePublicSummary(BaseModel):
    id: str
    title: str
    category: CampusCategoryLiteral
    summary: str | None
    source_name: str
    source_url: str | None
    visibility_scope: VisibilityScopeLiteral
    version: int
    index_status: IndexStatusLiteral
    is_index_ready: bool
    has_attachment: bool
    published_at: datetime | None
    updated_at: datetime


class KnowledgePublicDetail(KnowledgePublicSummary):
    content: str
    attachment: KnowledgeAttachmentMeta | None = None


class KnowledgeVersionBrief(BaseModel):
    version: int
    title: str
    category: CampusCategoryLiteral
    visibility_scope: VisibilityScopeLiteral
    has_attachment: bool
    created_by: str | None
    created_at: datetime


class IndexTaskBrief(BaseModel):
    task_id: str
    task_type: str
    version: int
    status: str
    attempt_count: int
    max_attempts: int
    error_code: str | None
    error_message: str | None
    created_at: datetime
    updated_at: datetime


class KnowledgeAdminSummary(BaseModel):
    id: str
    title: str
    category: CampusCategoryLiteral
    summary: str | None
    source_name: str
    source_url: str | None
    visibility_scope: VisibilityScopeLiteral
    publish_status: PublishStatusLiteral
    current_version: int
    index_status: IndexStatusLiteral
    indexed_version: int | None
    is_index_ready: bool
    index_error: str | None
    has_attachment: bool
    created_by: str | None
    updated_by: str | None
    published_at: datetime | None
    disabled_at: datetime | None
    created_at: datetime
    updated_at: datetime


class KnowledgeAdminDetail(KnowledgeAdminSummary):
    content: str
    attachment: KnowledgeAttachmentMeta | None = None
    versions: list[KnowledgeVersionBrief] = Field(default_factory=list)
    latest_task: IndexTaskBrief | None = None


class KnowledgeCreateRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    category: CampusCategoryLiteral = Field(default=DEFAULT_CAMPUS_CATEGORY)
    summary: str | None = Field(default=None, max_length=500)
    content: str = Field(..., min_length=1, max_length=200_000)
    source_name: str = Field(..., min_length=1, max_length=200)
    source_url: str | None = Field(default=None, max_length=500)
    visibility_scope: VisibilityScopeLiteral = "PUBLIC"

    @field_validator("title", "content", "source_name")
    @classmethod
    def _must_not_be_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("字段内容不能为空白字符")
        return stripped

    @field_validator("source_url")
    @classmethod
    def _validate_safe_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            return None
        if not (stripped.startswith("http://") or stripped.startswith("https://")):
            raise ValueError("来源链接 source_url 仅允许 http:// 或 https:// 协议")
        return stripped


class KnowledgeUpdateRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    category: CampusCategoryLiteral | None = None
    summary: str | None = Field(default=None, max_length=500)
    content: str | None = Field(default=None, min_length=1, max_length=200_000)
    source_name: str | None = Field(default=None, min_length=1, max_length=200)
    source_url: str | None = Field(default=None, max_length=500)
    visibility_scope: VisibilityScopeLiteral | None = None

    @field_validator("title", "content", "source_name")
    @classmethod
    def _optional_not_blank(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("更新字段若提供则不能为空白字符")
        return stripped

    @field_validator("source_url")
    @classmethod
    def _validate_safe_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            return None
        if not (stripped.startswith("http://") or stripped.startswith("https://")):
            raise ValueError("来源链接 source_url 仅允许 http:// 或 https:// 协议")
        return stripped
