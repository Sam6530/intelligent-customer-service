from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.ids import new_opaque_id
from app.core.time import utc_now
from app.models.base import MYSQL_TABLE_ARGS, Base, TZDateTime


class User(Base):
    """系统账号主表（B统一建模与迁移，C主责注册登录、密码散列、会话及角色治理逻辑）。"""

    __tablename__ = "users"
    __table_args__ = (MYSQL_TABLE_ARGS,)

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: new_opaque_id("usr"),
    )
    student_number: Mapped[str | None] = mapped_column(String(32), unique=True, nullable=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(100), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        TZDateTime(),
        nullable=False,
        default=utc_now,
        onupdate=utc_now,
    )

    roles: Mapped[list[UserRole]] = relationship(
        "UserRole",
        back_populates="user",
        foreign_keys="UserRole.user_id",
        cascade="all, delete-orphan",
    )
    staff_scopes: Mapped[list[StaffTicketScope]] = relationship(
        "StaffTicketScope",
        back_populates="user",
        cascade="all, delete-orphan",
    )


class UserRole(Base):
    """用户角色关联表：student / staff / admin。"""

    __tablename__ = "user_roles"
    __table_args__ = (
        UniqueConstraint("user_id", "role_code"),
        Index("ix_user_roles_role_code", "role_code"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    role_code: Mapped[str] = mapped_column(String(32), nullable=False)
    granted_by: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), nullable=False, default=utc_now)

    user: Mapped[User] = relationship("User", back_populates="roles", foreign_keys=[user_id])


class StaffTicketScope(Base):
    """工作人员授权处理的工单业务分类范围（如 ACADEMIC、DORM_LOGISTICS 等，或 '*' 表示全范围）。"""

    __tablename__ = "staff_ticket_scopes"
    __table_args__ = (
        UniqueConstraint("user_id", "scope_code"),
        Index("ix_staff_ticket_scopes_scope_code", "scope_code"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    scope_code: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), nullable=False, default=utc_now)

    user: Mapped[User] = relationship("User", back_populates="staff_scopes")


class UserSession(Base):
    """服务端会话与CSRF令牌表（C主责会话生命周期，user_id可为空以支持登录/注册前的匿名CSRF会话）。"""

    __tablename__ = "user_sessions"
    __table_args__ = (
        Index("ix_user_sessions_user_expires", "user_id", "expires_at"),
        MYSQL_TABLE_ARGS,
    )

    id: Mapped[str] = mapped_column(
        String(64),
        primary_key=True,
        default=lambda: new_opaque_id("ses"),
    )
    session_token_hash: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    csrf_token: Mapped[str] = mapped_column(String(128), nullable=False)
    user_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True,
    )
    expires_at: Mapped[datetime] = mapped_column(TZDateTime(), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(TZDateTime(), nullable=True)
    client_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), nullable=False, default=utc_now)
    last_seen_at: Mapped[datetime] = mapped_column(TZDateTime(), nullable=False, default=utc_now)


class DispatchScope(Base):
    __tablename__ = "ticket_dispatch_scopes"
    __table_args__ = MYSQL_TABLE_ARGS
    user_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    scope_code: Mapped[str] = mapped_column(String(64), primary_key=True)


class TicketRead(Base):
    __tablename__ = "ticket_reads"
    __table_args__ = MYSQL_TABLE_ARGS
    user_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    ticket_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    workspace: Mapped[str] = mapped_column(String(10), primary_key=True)
    event_id: Mapped[str] = mapped_column(String(36))
