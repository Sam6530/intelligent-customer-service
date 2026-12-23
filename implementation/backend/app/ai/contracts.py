from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol

from app.identity.contracts import AuthContext

AIResultStatus = Literal["ANSWERED", "NEED_CLARIFICATION", "NO_EVIDENCE", "UNAVAILABLE"]
IndexTaskType = Literal["BUILD_INDEX", "DEACTIVATE_INDEX"]


@dataclass(frozen=True)
class KnowledgeProcessRequest:
    """B -> D：知识发布、更新或停用后通知D处理索引。"""

    task_id: str
    task_type: IndexTaskType
    knowledge_id: str
    version: int
    visibility_scope: str
    attachment_path: str | None = None
    has_inline_content: bool = True


@dataclass(frozen=True)
class KnowledgeProcessReceipt:
    task_id: str
    status: str  # PENDING / PROCESSING / SUCCEEDED


@dataclass(frozen=True)
class AuthorizedKnowledgeSnapshot:
    """D -> B：读取及复查后确认当前有效且获授权的知识版本快照。"""

    knowledge_id: str
    version: int
    title: str
    category: str
    source_name: str
    source_url: str | None
    visibility_scope: str
    publish_status: str
    index_status: str
    content: str
    attachment_full_path: str | None = None

    @property
    def formatted_source(self) -> str:
        if self.source_url:
            return f"{self.source_name} ({self.source_url})"
        return self.source_name


@dataclass(frozen=True)
class RetrievableChunkRecord:
    """经检索前权限与有效状态过滤后的可用知识切片。"""

    chunk_id: str
    knowledge_id: str
    version: int
    chunk_index: int
    section_title: str | None
    content: str
    embedding_json: str | None
    title: str
    category: str
    source_name: str
    source_url: str | None
    visibility_scope: str

    @property
    def formatted_source(self) -> str:
        if self.source_url:
            return f"{self.source_name} ({self.source_url})"
        return self.source_name


@dataclass(frozen=True)
class ConversationTurnContext:
    """传入D的有限已授权对话历史轮次。"""

    question: str
    answer: str
    status: str


@dataclass(frozen=True)
class CitationPayload:
    """契约规定的单条回答引用结构。"""

    knowledge_id: str
    version: int
    chunk_id: str
    title: str
    source: str
    excerpt: str


@dataclass(frozen=True)
class GenerateAnswerRequest:
    """B -> D：生成带来源回答的内部调用输入。"""

    request_id: str
    question: str
    history: list[ConversationTurnContext]
    auth_context: AuthContext
    timeout_seconds: float
    summary: str = ""


@dataclass(frozen=True)
class GenerateAnswerResult:
    """D -> B：AI回答输出（D不直接写用户问答业务表）。"""

    request_id: str
    status: AIResultStatus
    answer: str
    citations: list[CitationPayload] = field(default_factory=list)
    latency_ms: int = 0
    error_code: str | None = None
    error_message: str | None = None


@dataclass(frozen=True)
class TicketSummaryRequest:
    """B -> D：生成供用户确认的工单摘要草稿输入。"""

    request_id: str
    conversation_id: str
    focus_answer_id: str | None
    turns: list[ConversationTurnContext]
    auth_context: AuthContext
    timeout_seconds: float


@dataclass(frozen=True)
class TicketSummaryResult:
    """D -> B：建议的工单标题、问题摘要及推荐分类（经用户确认后才由B创建正式工单）。"""

    title: str
    question_summary: str
    suggested_category: str | None = None
    latency_ms: int = 0


@dataclass(frozen=True)
class ChunkDraft:
    """D解析切分后交给B任务持久化原语原子落库的切片数据。"""

    chunk_index: int
    content: str
    section_title: str | None = None
    embedding_json: str | None = None


@dataclass(frozen=True)
class ClaimedIndexTask:
    """Worker从数据库任务表领取到的单条任务（含用于防旧尝试覆盖的 worker_id、attempt_count、lease_expires_at 与 lifecycle_seq）。"""

    task_id: str
    task_type: IndexTaskType
    knowledge_id: str
    version: int
    lifecycle_seq: int
    visibility_scope: str
    worker_id: str
    attempt_count: int
    max_attempts: int
    lease_expires_at: datetime


@dataclass(frozen=True)
class WorkerKnowledgeInput:
    """Worker解析指定知识版本时读取的权威输入快照。"""

    knowledge_id: str
    version: int
    title: str
    category: str
    content: str
    source_name: str
    source_url: str | None
    visibility_scope: str
    publish_status: str
    current_version: int
    attachment_full_path: str | None
    attachment_name: str | None
    attachment_mime: str | None


class AIServiceProtocol(Protocol):
    """B调用D的统一Python内部模块接口。"""

    def notify_knowledge_task(self, req: KnowledgeProcessRequest) -> KnowledgeProcessReceipt:
        ...

    def generate_answer(self, req: GenerateAnswerRequest) -> GenerateAnswerResult:
        ...

    def generate_ticket_summary(self, req: TicketSummaryRequest) -> TicketSummaryResult:
        ...
