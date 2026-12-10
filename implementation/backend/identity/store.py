"""C's SQL adapter. B owns production models, schema creation and migrations."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable
from uuid import uuid4

from sqlalchemy import (
    BigInteger, CheckConstraint, Column, Engine, ForeignKey, Index, MetaData,
    String, Table, delete, func, insert, select,
)
from sqlalchemy.exc import IntegrityError


metadata = MetaData()
users = Table(
    "identity_users", metadata,
    Column("id", String(32), primary_key=True),
    Column("login_name", String(128), unique=True, nullable=False),
    Column("display_name", String(128), nullable=False),
    Column("password_hash", String(512), nullable=False),
    mysql_engine="InnoDB",
)
user_roles = Table(
    "identity_user_roles", metadata,
    Column("user_id", ForeignKey(users.c.id, ondelete="CASCADE"), primary_key=True),
    Column("role", String(16), primary_key=True),
    CheckConstraint("role IN ('student', 'staff', 'admin')", name="ck_identity_role"),
    Index("ix_identity_role_user", "role", "user_id"),
    mysql_engine="InnoDB",
)
sessions = Table(
    "identity_sessions", metadata,
    Column("token_hash", String(64), primary_key=True),
    Column("csrf_token", String(128), nullable=False),
    Column("user_id", ForeignKey(users.c.id, ondelete="CASCADE"), nullable=True),
    Column("expires_at", BigInteger, index=True, nullable=False),
    mysql_engine="InnoDB",
)


class DuplicateLogin(Exception):
    """The normalized login name is already registered."""


class ForbiddenRoleChange(Exception):
    """The actor no longer has permission to change roles."""


class LastAdmin(Exception):
    """Removing this role would leave the system without an administrator."""


@dataclass(frozen=True)
class SessionRecord:
    user_id: str | None
    display_name: str | None
    roles: tuple[str, ...]
    csrf_token: str = field(repr=False)


def _role_rows(user_id: str, roles: Iterable[str]) -> list[dict[str, str]]:
    values = sorted(set(roles))
    if not values or not set(values) <= {"student", "staff", "admin"}:
        raise ValueError("Invalid roles")
    return [{"user_id": user_id, "role": role} for role in values]


class IdentityStore:
    def __init__(self, engine: Engine):
        self.engine = engine

    def create_user(
        self, login_name: str, display_name: str, password_hash: str,
        roles: Iterable[str] = ("student",),
    ) -> str:
        user_id = uuid4().hex
        bindings = _role_rows(user_id, roles)
        try:
            with self.engine.begin() as conn:
                conn.execute(insert(users).values(
                    id=user_id, login_name=login_name, display_name=display_name,
                    password_hash=password_hash,
                ))
                conn.execute(insert(user_roles), bindings)
        except IntegrityError:
            with self.engine.connect() as conn:
                existing = conn.scalar(select(users.c.id).where(users.c.login_name == login_name))
            if existing is not None:
                raise DuplicateLogin() from None
            raise
        return user_id

    def credentials(self, login_name: str) -> tuple[str, str] | None:
        with self.engine.connect() as conn:
            row = conn.execute(
                select(users.c.id, users.c.password_hash).where(users.c.login_name == login_name)
            ).first()
            return (row.id, row.password_hash) if row is not None else None

    def create_session(
        self, token_hash: str, csrf_token: str, user_id: str | None, expires_at: int,
    ) -> None:
        with self.engine.begin() as conn:
            conn.execute(insert(sessions).values(
                token_hash=token_hash, csrf_token=csrf_token, user_id=user_id, expires_at=expires_at,
            ))

    def get_session(self, token_hash: str, now: int) -> SessionRecord | None:
        # One statement gives the session and roles from the same read snapshot.
        source = sessions.outerjoin(users, sessions.c.user_id == users.c.id).outerjoin(
            user_roles, users.c.id == user_roles.c.user_id,
        )
        query = (
            select(sessions.c.user_id, sessions.c.csrf_token, users.c.display_name, user_roles.c.role)
            .select_from(source)
            .where(sessions.c.token_hash == token_hash, sessions.c.expires_at > now)
            .order_by(user_roles.c.role)
        )
        with self.engine.connect() as conn:
            rows = conn.execute(query).all()
        if not rows:
            return None
        first = rows[0]
        roles = tuple(row.role for row in rows if row.role is not None)
        if first.user_id is not None and not roles:
            return None
        return SessionRecord(first.user_id, first.display_name, roles, first.csrf_token)

    def rotate_session(
        self, old_token_hash: str, new_token_hash: str, csrf_token: str, user_id: str,
        expires_at: int, now: int,
    ) -> bool:
        with self.engine.begin() as conn:
            consumed = conn.execute(delete(sessions).where(
                sessions.c.token_hash == old_token_hash, sessions.c.expires_at > now,
            ))
            if consumed.rowcount != 1:
                return False
            conn.execute(insert(sessions).values(
                token_hash=new_token_hash, csrf_token=csrf_token, user_id=user_id, expires_at=expires_at,
            ))
            return True

    def delete_session(self, token_hash: str) -> None:
        with self.engine.begin() as conn:
            conn.execute(delete(sessions).where(sessions.c.token_hash == token_hash))

    def replace_roles(self, actor_id: str, target_id: str, roles: Iterable[str]) -> bool:
        bindings = _role_rows(target_id, roles)
        with self.engine.begin() as conn:
            # InnoDB locks the admin membership set in a consistent order. SQLite
            # ignores FOR UPDATE, so acquire its writer lock before reading that set.
            if conn.dialect.name == "sqlite":
                conn.exec_driver_sql("BEGIN IMMEDIATE")
            admin_ids = set(conn.scalars(
                select(user_roles.c.user_id).where(user_roles.c.role == "admin")
                .order_by(user_roles.c.user_id).with_for_update()
            ))
            if actor_id not in admin_ids:
                raise ForbiddenRoleChange()
            if admin_ids == {target_id} and all(item["role"] != "admin" for item in bindings):
                raise LastAdmin()
            target = conn.scalar(select(users.c.id).where(users.c.id == target_id).with_for_update())
            if target is None:
                return False
            conn.execute(delete(user_roles).where(user_roles.c.user_id == target_id))
            conn.execute(insert(user_roles), bindings)
            return True

    def list_users(self, page: int, page_size: int) -> tuple[list[dict], int]:
        # Page the user IDs before joining roles, so multirole users occupy one slot.
        batch = (
            select(users.c.id, users.c.display_name).order_by(users.c.id)
            .limit(page_size).offset((page - 1) * page_size).subquery()
        )
        query = (
            select(batch.c.id, batch.c.display_name, user_roles.c.role)
            .select_from(batch.outerjoin(user_roles, batch.c.id == user_roles.c.user_id))
            .order_by(batch.c.id, user_roles.c.role)
        )
        with self.engine.connect() as conn:
            total = conn.scalar(select(func.count()).select_from(users))
            result = {}
            for row in conn.execute(query):
                item = result.setdefault(row.id, {"id": row.id, "display_name": row.display_name, "roles": []})
                if row.role is not None:
                    item["roles"].append(row.role)
        return list(result.values()), total
