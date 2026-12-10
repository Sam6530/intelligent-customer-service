from __future__ import annotations

from datetime import datetime
import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator

TicketStatusLiteral = Literal["OPEN", "ASSIGNED", "REPLIED", "CLOSED"]
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")


class TicketContextTurnSnapshot(BaseModel):
    question_id: str
    answer_id: str | None = None
    question: str
    answer: str | None = None
    answer_status: str | None = None
    citation_titles: list[str] = Field(default_factory=list)


class TicketDraftSummaryRequest(BaseModel):
    conversation_id: str = Field(..., min_length=1, max_length=36)
    answer_id: str | None = Field(default=None, max_length=36)


class TicketDraftSummaryResponse(BaseModel):
    conversation_id: str
    answer_id: str | None = None
    suggested_title: str
    suggested_question: str
    suggested_category: str
    context_preview: list[TicketContextTurnSnapshot] = Field(default_factory=list)
    is_ai_generated: bool
    notice: str | None = None


class TicketCreateRequest(BaseModel):
    request_id: str = Field(..., min_length=1, max_length=64)
    title: str = Field(..., min_length=1, max_length=200)
    confirmed_question: str = Field(..., min_length=1, max_length=4000)
    category: str = Field(..., min_length=1, max_length=64)
    description: str | None = Field(default=None, max_length=4000)
    conversation_id: str | None = Field(default=None, max_length=36)
    answer_id: str | None = Field(default=None, max_length=36)

    @field_validator("request_id")
    @classmethod
    def _validate_request_id(cls, value: str) -> str:
        stripped = value.strip()
        if not _REQUEST_ID_RE.match(stripped):
            raise ValueError("request_id 仅允许字母、数字及 . _ : - 且长度不超过 64")
        return stripped

    @field_validator("title", "confirmed_question", "category")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("字段不能为空白字符")
        return stripped


class TicketReplyItemResponse(BaseModel):
    id: str
    author_id: str
    author_display_name: str
    author_role: str
    content: str
    created_at: datetime


class TicketEventItemResponse(BaseModel):
    id: str
    actor_id: str
    actor_display_name: str
    event_type: str
    from_status: str | None
    to_status: str
    created_at: datetime


class TicketSummaryResponse(BaseModel):
    id: str
    title: str
    confirmed_question: str
    category: str
    status: TicketStatusLiteral
    status_label: str
    user_id: str
    submitter_display_name: str
    assignee_id: str | None
    assignee_display_name: str | None
    conversation_id: str | None
    answer_id: str | None
    assigned_at: datetime | None
    replied_at: datetime | None
    closed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class TicketDetailResponse(TicketSummaryResponse):
    description: str | None = None
    resolution_note: str | None = None
    context_snapshot: list[TicketContextTurnSnapshot] = Field(default_factory=list)
    replies: list[TicketReplyItemResponse] = Field(default_factory=list)
    events: list[TicketEventItemResponse] = Field(default_factory=list)
    is_idempotent_replay: bool = False


class StaffTicketAssignRequest(BaseModel):
    assignee_id: str | None = Field(
        default=None,
        max_length=36,
        description="为空时默认认领给当前登录工作人员本人；指定他人时校验目标人员角色与分类授权范围",
    )


class StaffTicketReplyRequest(BaseModel):
    content: str = Field(..., min_length=1, max_length=4000)

    @field_validator("content")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("回复内容不能为空")
        return stripped


class StaffTicketCloseRequest(BaseModel):
    resolution_note: str | None = Field(default=None, max_length=2000)
