from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.ids import new_opaque_id
from app.core.time import utc_now
from app.models.base import MYSQL_TABLE_ARGS, Base, MediumText, TZDateTime


class Conversation(Base):
    """用户问答会话表（严格仅限本人访问）。"""

    __tablename__ = "conversations"
    __table_args__ = (
        Index("ix_memory_pending","memory_pending","updated_at"),
        Index("ix_conversations_user_updated", "user_id", "updated_at"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: new_opaque_id("conv"),
    )
    user_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    memory_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    memory_until: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    memory_revision: Mapped[int] = mapped_column(Integer, server_default="0", nullable=False)
    memory_pending: Mapped[bool] = mapped_column(Boolean, server_default="1", nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        TZDateTime(),
        nullable=False,
        default=utc_now,
        onupdate=utc_now,
    )

    questions: Mapped[list[QuestionMessage]] = relationship(
        "QuestionMessage",
        back_populates="conversation",
        cascade="all, delete-orphan",
        order_by="QuestionMessage.sequence_no.asc()",
    )


class QuestionMessage(Base):
    """用户提问消息表。"""

    __tablename__ = "question_messages"
    __table_args__ = (
        UniqueConstraint("conversation_id", "request_id"),
        Index("ix_question_messages_conv_seq", "conversation_id", "sequence_no"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: new_opaque_id("qst"),
    )
    conversation_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    request_id: Mapped[str] = mapped_column(String(64), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    sequence_no: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), nullable=False, default=utc_now)

    conversation: Mapped[Conversation] = relationship("Conversation", back_populates="questions")
    answer: Mapped[Answer | None] = relationship(
        "Answer",
        back_populates="question",
        uselist=False,
        cascade="all, delete-orphan",
    )


class Answer(Base):
    """系统回答记录表：status为 ANSWERED / NEED_CLARIFICATION / NO_EVIDENCE。"""

    __tablename__ = "answers"
    __table_args__ = (
        Index("ix_answers_conv_created", "conversation_id", "created_at"),
        Index("ix_answers_user_created", "user_id", "created_at"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: new_opaque_id("ans"),
    )
    conversation_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False,
    )
    question_message_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("question_messages.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    user_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    request_id: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    content: Mapped[str] = mapped_column(MediumText, nullable=False)
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), nullable=False, default=utc_now)

    question: Mapped[QuestionMessage] = relationship("QuestionMessage", back_populates="answer")
    citations: Mapped[list[AnswerCitation]] = relationship(
        "AnswerCitation",
        back_populates="answer",
        cascade="all, delete-orphan",
        order_by="AnswerCitation.citation_order.asc()",
    )
    feedback: Mapped[AnswerFeedback | None] = relationship(
        "AnswerFeedback",
        back_populates="answer",
        uselist=False,
        cascade="all, delete-orphan",
    )


class AnswerCitation(Base):
    """回答引用快照表：保留生成回答时的知识版本与摘录，读取历史时联合主表说明来源当前状态。"""

    __tablename__ = "answer_citations"
    __table_args__ = (
        UniqueConstraint("answer_id", "citation_order"),
        Index("ix_answer_citations_knowledge", "knowledge_id", "version"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: new_opaque_id("cit"),
    )
    answer_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("answers.id", ondelete="CASCADE"),
        nullable=False,
    )
    citation_order: Mapped[int] = mapped_column(Integer, nullable=False)
    knowledge_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("knowledge_documents.id", ondelete="RESTRICT"),
        nullable=False,
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    chunk_id: Mapped[str] = mapped_column(String(36), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    source: Mapped[str] = mapped_column(String(500), nullable=False)
    excerpt: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), nullable=False, default=utc_now)

    answer: Mapped[Answer] = relationship("Answer", back_populates="citations")


class AnswerFeedback(Base):
    """用户对本人回答的反馈表：唯一约束 (answer_id, user_id)，重复提交幂等覆盖更新而非产生多条记录。"""

    __tablename__ = "answer_feedbacks"
    __table_args__ = (
        UniqueConstraint("answer_id", "user_id"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: new_opaque_id("fbk"),
    )
    answer_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("answers.id", ondelete="CASCADE"),
        nullable=False,
    )
    user_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    # HELPFUL / UNHELPFUL
    rating: Mapped[str] = mapped_column(String(32), nullable=False)
    reason_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    comment: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        TZDateTime(),
        nullable=False,
        default=utc_now,
        onupdate=utc_now,
    )

    answer: Mapped[Answer] = relationship("Answer", back_populates="feedback")
