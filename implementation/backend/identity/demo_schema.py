"""Minimal SQL Core fixtures for running C alone, without the shared app or Alembic."""

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, MetaData, String, Table, UniqueConstraint

ALL_ROLES = frozenset({"student", "staff", "admin"})
metadata = MetaData()


def new_opaque_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:24]}"


def timestamp(name: str) -> Column:
    return Column(name, DateTime, nullable=False, default=lambda: datetime.now(timezone.utc))


users = Table(
    "users", metadata,
    Column("id", String(36), primary_key=True),
    Column("student_number", String(32), unique=True),
    Column("username", String(64), nullable=False, unique=True),
    Column("display_name", String(100), nullable=False),
    Column("password_hash", String(255), nullable=False),
    Column("is_active", Boolean, nullable=False, default=True),
    timestamp("created_at"), timestamp("updated_at"),
)
user_roles = Table(
    "user_roles", metadata,
    Column("id", Integer, primary_key=True),
    Column("user_id", ForeignKey(users.c.id), nullable=False),
    Column("role_code", String(32), nullable=False),
    Column("granted_by", ForeignKey(users.c.id)),
    timestamp("created_at"), UniqueConstraint("user_id", "role_code"),
)
staff_scopes = Table(
    "staff_ticket_scopes", metadata,
    Column("id", Integer, primary_key=True),
    Column("user_id", ForeignKey(users.c.id), nullable=False),
    Column("scope_code", String(64), nullable=False),
    timestamp("created_at"), UniqueConstraint("user_id", "scope_code"),
)
sessions = Table(
    "user_sessions", metadata,
    Column("id", String(64), primary_key=True, default=lambda: new_opaque_id("ses")),
    Column("session_token_hash", String(128), nullable=False, unique=True),
    Column("csrf_token", String(128), nullable=False),
    Column("user_id", ForeignKey(users.c.id)),
    Column("expires_at", DateTime, nullable=False),
    Column("revoked_at", DateTime),
    timestamp("created_at"), timestamp("last_seen_at"),
)

dispatch = Table(
    "ticket_dispatch_scopes", metadata,
    Column("user_id", String(36), primary_key=True),
    Column("scope_code", String(64), primary_key=True),
)
