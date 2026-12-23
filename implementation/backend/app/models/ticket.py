from __future__ import annotations

from datetime import datetime

from sqlalchemy import ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.ids import new_opaque_id
from app.core.time import utc_now
from app.models.base import MYSQL_TABLE_ARGS, Base, MediumText, TZDateTime


class Ticket(Base):
    """未解决问题转人工工单主表：status 为 OPEN -> ASSIGNED -> REPLIED -> CLOSED。"""

    __tablename__ = "tickets"
    __table_args__ = (
        UniqueConstraint("user_id", "request_id"),
        Index("ix_tickets_user_created", "user_id", "created_at"),
        Index("ix_tickets_cat_status_updated", "category", "status", "updated_at"),
        Index("ix_tickets_assignee_status", "assignee_id", "status"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: new_opaque_id("tkt"),
    )
    user_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    request_id: Mapped[str] = mapped_column(String(64), nullable=False)
    conversation_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("conversations.id", ondelete="SET NULL"),
        nullable=True,
    )
    answer_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("answers.id", ondelete="SET NULL"),
        nullable=True,
    )

    title: Mapped[str] = mapped_column(String(200), nullable=False)
    confirmed_question: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    context_snapshot_json: Mapped[str] = mapped_column(MediumText, nullable=False, default="[]")

    # OPEN / ASSIGNED / REPLIED / CLOSED
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="OPEN")
    assignee_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    assigned_at: Mapped[datetime | None] = mapped_column(TZDateTime(), nullable=True)
    replied_at: Mapped[datetime | None] = mapped_column(TZDateTime(), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(TZDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        TZDateTime(),
        nullable=False,
        default=utc_now,
        onupdate=utc_now,
    )

    replies: Mapped[list[TicketReply]] = relationship(
        "TicketReply",
        back_populates="ticket",
        cascade="all, delete-orphan",
        order_by="TicketReply.created_at.asc()",
    )
    events: Mapped[list[TicketEvent]] = relationship(
        "TicketEvent",
        back_populates="ticket",
        cascade="all, delete-orphan",
        order_by="(TicketEvent.created_at.asc(), TicketEvent.id.asc())",
    )


class TicketReply(Base):
    """工作人员工单回复记录表。"""

    __tablename__ = "ticket_replies"
    __table_args__ = (
        Index("ix_ticket_replies_ticket_created", "ticket_id", "created_at"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: new_opaque_id("trp"),
    )
    ticket_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("tickets.id", ondelete="CASCADE"),
        nullable=False,
    )
    author_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    author_role: Mapped[str] = mapped_column(String(32), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), nullable=False, default=utc_now)

    ticket: Mapped[Ticket] = relationship("Ticket", back_populates="replies")


class TicketEvent(Base):
    """工单状态流转记录表（CREATED / ASSIGNED / REPLIED / CLOSED）。"""

    __tablename__ = "ticket_events"
    __table_args__ = (
        Index("ix_ticket_events_ticket_created", "ticket_id", "created_at"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: new_opaque_id("tev"),
    )
    ticket_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("tickets.id", ondelete="CASCADE"),
        nullable=False,
    )
    actor_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    to_status: Mapped[str] = mapped_column(String(32), nullable=False)
    detail_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), nullable=False, default=utc_now)

    ticket: Mapped[Ticket] = relationship("Ticket", back_populates="events")
