"""V0 咨询会话与单轮问答 HTTP 请求/响应模型。"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, field_validator

MAX_QUESTION_LENGTH = 2000
MAX_REQUEST_ID_LENGTH = 128


class CreateConversationRequest(BaseModel):
    """创建咨询会话输入：V0 仅接受空对象 {}，禁止传入 user_id 等多余字段。"""

    model_config = ConfigDict(extra="forbid")


class ConversationCreatedResponse(BaseModel):
    id: str
    title: str


class SendMessageRequest(BaseModel):
    """提问请求：严格校验 request_id 与 question，禁止从请求体传入用户身份。"""

    model_config = ConfigDict(extra="forbid")

    request_id: str
    question: str

    @field_validator("request_id")
    @classmethod
    def validate_request_id(cls, value: str) -> str:
        if not isinstance(value, str):
            raise ValueError("request_id 必须为字符串")
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("request_id 不能为空")
        if len(cleaned) > MAX_REQUEST_ID_LENGTH:
            raise ValueError(f"request_id 长度不能超过 {MAX_REQUEST_ID_LENGTH}")
        return cleaned

    @field_validator("question")
    @classmethod
    def validate_question(cls, value: str) -> str:
        if not isinstance(value, str):
            raise ValueError("问题必须为字符串")
        if len(value) > MAX_QUESTION_LENGTH:
            raise ValueError(f"问题长度不能超过 {MAX_QUESTION_LENGTH} 字")
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("问题不能为空")
        if len(cleaned) > MAX_QUESTION_LENGTH:
            raise ValueError(f"问题长度不能超过 {MAX_QUESTION_LENGTH} 字")
        return cleaned


class CitationOut(BaseModel):
    knowledge_id: str
    version: int
    chunk_id: str
    title: str
    source: str
    excerpt: str


class TurnResponse(BaseModel):
    question_id: str
    answer_id: str
    question: str
    status: Literal["ANSWERED", "NO_EVIDENCE"]
    answer: str
    citations: list[CitationOut]


class ConversationDetailResponse(BaseModel):
    id: str
    title: str
    turns: list[TurnResponse]
