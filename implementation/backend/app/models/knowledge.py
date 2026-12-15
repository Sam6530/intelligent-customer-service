from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.ids import new_opaque_id
from app.core.time import utc_now
from app.models.base import MYSQL_TABLE_ARGS, Base, MediumText, TZDateTime


class KnowledgeDocument(Base):
    """知识主表：B持有权威正文、版本、发布状态与索引就绪状态。"""

    __tablename__ = "knowledge_documents"
    __table_args__ = (
        Index(
            "ix_knowledge_pub_vis_cat",
            "publish_status",
            "visibility_scope",
            "category",
        ),
        Index("ix_knowledge_index_status", "index_status"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: new_opaque_id("knw"),
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    summary: Mapped[str | None] = mapped_column(String(500), nullable=True)
    content: Mapped[str] = mapped_column(MediumText, nullable=False)
    source_name: Mapped[str] = mapped_column(String(200), nullable=False)
    source_url: Mapped[str | None] = mapped_column(String(500), nullable=True)

    attachment_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    attachment_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    attachment_mime: Mapped[str | None] = mapped_column(String(120), nullable=True)
    attachment_size: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    attachment_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)

    # PUBLIC / AUTHENTICATED / STUDENT / STAFF / ADMIN
    visibility_scope: Mapped[str] = mapped_column(String(32), nullable=False, default="PUBLIC")
    # DRAFT / PUBLISHED / DISABLED
    publish_status: Mapped[str] = mapped_column(String(32), nullable=False, default="DRAFT")
    current_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    # 每次发布、停用、改版或重触发索引递增，用于隔离迟到的旧后台任务
    lifecycle_seq: Mapped[int] = mapped_column(Integer, nullable=False, default=1)

    # PENDING / PROCESSING / READY / FAILED
    index_status: Mapped[str] = mapped_column(String(32), nullable=False, default="PENDING")
    indexed_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    index_error: Mapped[str | None] = mapped_column(String(500), nullable=True)

    created_by: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    updated_by: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    published_at: Mapped[datetime | None] = mapped_column(TZDateTime(), nullable=True)
    disabled_at: Mapped[datetime | None] = mapped_column(TZDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        TZDateTime(),
        nullable=False,
        default=utc_now,
        onupdate=utc_now,
    )

    versions: Mapped[list[KnowledgeVersion]] = relationship(
        "KnowledgeVersion",
        back_populates="document",
        cascade="all, delete-orphan",
        order_by="KnowledgeVersion.version.desc()",
    )


class KnowledgeVersion(Base):
    """知识不可变版本快照表：用于D解析指定版本与B复查历史引用版本。"""

    __tablename__ = "knowledge_versions"
    __table_args__ = (
        UniqueConstraint("knowledge_id", "version"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: new_opaque_id("kv"),
    )
    knowledge_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("knowledge_documents.id", ondelete="CASCADE"),
        nullable=False,
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    summary: Mapped[str | None] = mapped_column(String(500), nullable=True)
    content: Mapped[str] = mapped_column(MediumText, nullable=False)
    source_name: Mapped[str] = mapped_column(String(200), nullable=False)
    source_url: Mapped[str | None] = mapped_column(String(500), nullable=True)

    attachment_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    attachment_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    attachment_mime: Mapped[str | None] = mapped_column(String(120), nullable=True)
    attachment_size: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    attachment_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)

    visibility_scope: Mapped[str] = mapped_column(String(32), nullable=False)
    created_by: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), nullable=False, default=utc_now)

    document: Mapped[KnowledgeDocument] = relationship("KnowledgeDocument", back_populates="versions")


class KnowledgeChunk(Base):
    """知识派生切片表：B统一建模迁移，D写入与检索；唯一键防止同版本重复建出重复有效索引。"""

    __tablename__ = "knowledge_chunks"
    __table_args__ = (
        UniqueConstraint("knowledge_id", "version", "chunk_index"),
        Index("ix_knowledge_chunks_active", "knowledge_id", "version", "is_active"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: new_opaque_id("chk"),
    )
    knowledge_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("knowledge_documents.id", ondelete="CASCADE"),
        nullable=False,
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    section_title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    content: Mapped[str] = mapped_column(MediumText, nullable=False)
    char_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    embedding_json: Mapped[str | None] = mapped_column(MediumText, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), nullable=False, default=utc_now)


class KnowledgeIndexTask(Base):
    """知识解析与索引后台任务表：支持Worker租约领取、有限重试、崩溃恢复及同版本幂等合并。"""

    __tablename__ = "knowledge_index_tasks"
    __table_args__ = (
        Index("ix_index_tasks_poll", "status", "next_run_at", "lease_expires_at"),
        Index("ix_index_tasks_knw_ver", "knowledge_id", "version", "task_type"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: new_opaque_id("tsk"),
    )
    # BUILD_INDEX / DEACTIVATE_INDEX
    task_type: Mapped[str] = mapped_column(String(32), nullable=False)
    knowledge_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("knowledge_documents.id", ondelete="CASCADE"),
        nullable=False,
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    lifecycle_seq: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    visibility_scope: Mapped[str] = mapped_column(String(32), nullable=False)
    dedup_key: Mapped[str] = mapped_column(String(128), nullable=False)

    # PENDING / PROCESSING / SUCCEEDED / FAILED / SUPERSEDED
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="PENDING")
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)

    worker_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(TZDateTime(), nullable=True)
    next_run_at: Mapped[datetime] = mapped_column(TZDateTime(), nullable=False, default=utc_now)

    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(String(500), nullable=True)

    started_at: Mapped[datetime | None] = mapped_column(TZDateTime(), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(TZDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        TZDateTime(),
        nullable=False,
        default=utc_now,
        onupdate=utc_now,
    )
