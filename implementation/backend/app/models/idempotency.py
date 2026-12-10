from __future__ import annotations

from datetime import datetime

from sqlalchemy import ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.ids import new_opaque_id
from app.core.time import utc_now
from app.models.base import MYSQL_TABLE_ARGS, Base, TZDateTime


class IdempotencyRequest(Base):
    """请求幂等账本表：按 (user_id, operation_scope, request_id) 保证重试幂等、冲突检测与失败恢复。"""

    __tablename__ = "idempotency_requests"
    __table_args__ = (
        UniqueConstraint("user_id", "operation_scope", "request_id"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: new_opaque_id("idm"),
    )
    user_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    # QA_MESSAGE / TICKET_CREATE
    operation_scope: Mapped[str] = mapped_column(String(32), nullable=False)
    request_id: Mapped[str] = mapped_column(String(64), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    target_id: Mapped[str | None] = mapped_column(String(36), nullable=True)

    # IN_PROGRESS / SUCCEEDED / FAILED_RETRYABLE
    state: Mapped[str] = mapped_column(String(32), nullable=False, default="IN_PROGRESS")
    result_resource_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    last_error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_error_message: Mapped[str | None] = mapped_column(String(500), nullable=True)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    locked_until: Mapped[datetime | None] = mapped_column(TZDateTime(), nullable=True)

    created_at: Mapped[datetime] = mapped_column(TZDateTime(), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        TZDateTime(),
        nullable=False,
        default=utc_now,
        onupdate=utc_now,
    )
