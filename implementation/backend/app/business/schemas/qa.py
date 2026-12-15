from __future__ import annotations

from datetime import datetime
import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator

PersistedAnswerStatusLiteral = Literal["ANSWERED", "NEED_CLARIFICATION", "NO_EVIDENCE"]
CitationCurrentStatusLiteral = Literal["ACTIVE", "UPDATED", "DISABLED", "UNAVAILABLE"]
FeedbackRatingLiteral = Literal["HELPFUL", "UNHELPFUL"]

_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")


class ConversationCreateRequest(BaseModel):
    title: str | None = Field(default=None, max_length=200)


class ConversationSummaryResponse(BaseModel):
    id: str
    title: str
    turn_count: int = 0
    created_at: datetime
    updated_at: datetime


class CitationResponse(BaseModel):
    knowledge_id: str
    version: int
    chunk_id: str
    title: str
    source: str
    excerpt: str
    source_current_status: CitationCurrentStatusLiteral = Field(
        ...,
        description="历史引用对应知识的当前状态：ACTIVE/UPDATED/DISABLED/UNAVAILABLE",
    )
    source_current_status_label: str = Field(..., description="来源当前状态的中文说明")
    source_current_version: int | None = None


class FeedbackResponse(BaseModel):
    id: str
    answer_id: str
    rating: FeedbackRatingLiteral
    reason_code: str | None = None
    comment: str | None = None
    is_updated: bool = False
    created_at: datetime
    updated_at: datetime


class QATurnResponse(BaseModel):
    """单轮问答响应：顶层直接对齐契约字段 request_id / status / answer / citations，并附带 answer_id 供反馈与转工单使用。"""

    request_id: str
    conversation_id: str
    question_id: str
    answer_id: str
    sequence_no: int
    question: str
    status: PersistedAnswerStatusLiteral
    status_label: str
    answer: str
    citations: list[CitationResponse] = Field(default_factory=list)
    latency_ms: int
    feedback: FeedbackResponse | None = None
    question_created_at: datetime
    answer_created_at: datetime
    is_idempotent_replay: bool = False


class ConversationDetailResponse(BaseModel):
    id: str
    title: str
    created_at: datetime
    updated_at: datetime
    turns: list[QATurnResponse] = Field(default_factory=list)


class AskQuestionRequest(BaseModel):
    request_id: str = Field(..., min_length=1, max_length=64)
    question: str = Field(..., min_length=1, max_length=2000)

    @field_validator("request_id")
    @classmethod
    def _validate_request_id(cls, value: str) -> str:
        stripped = value.strip()
        if not _REQUEST_ID_RE.match(stripped):
            raise ValueError("request_id 仅允许字母、数字及 . _ : - 且长度不超过 64")
        return stripped

    @field_validator("question")
    @classmethod
    def _validate_question(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("提问内容不能为空")
        return stripped


class FeedbackSubmitRequest(BaseModel):
    rating: FeedbackRatingLiteral
    reason_code: str | None = Field(default=None, max_length=64)
    comment: str | None = Field(default=None, max_length=500)

    @field_validator("reason_code", "comment")
    @classmethod
    def _strip_optional(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None
