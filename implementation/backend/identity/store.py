"""C's SQL adapter. B owns production models, schema creation and migrations."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from importlib.util import find_spec
from typing import Iterable

from sqlalchemy import (
    Connection, Engine, Integer, MetaData, delete, func, insert, inspect, select, update,
)
from sqlalchemy.exc import IntegrityError

if find_spec("app.models") and find_spec("app.models.identity"):
    from app.core.ids import new_opaque_id
    from app.identity.contracts import ALL_ROLES
    from app.models.identity import DispatchScope, StaffTicketScope, User, UserRole, UserSession

    users = User.__table__
    user_roles = UserRole.__table__
    dispatch = DispatchScope.__table__
    staff_scopes = StaffTicketScope.__table__
    sessions = UserSession.__table__
    # Limit test DDL to identity tables, with SQLite's required INTEGER row ID.
    metadata = MetaData()
    for table in (users, user_roles, staff_scopes, sessions, dispatch):
        demo_table = table.to_metadata(metadata)
        if table in (user_roles, staff_scopes):
            demo_table.c.id.type = table.c.id.type.with_variant(Integer, "sqlite")
else:
    from .demo_schema import ALL_ROLES, dispatch, metadata, new_opaque_id, sessions, staff_scopes, user_roles, users


def _utc(timestamp: int) -> datetime:
    return datetime.fromtimestamp(timestamp, timezone.utc)


class StudentAlreadyRegistered(Exception):
    pass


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
    active: bool = True
    categories: frozenset[str] = frozenset()


def _role_rows(user_id: str, roles: Iterable[str], granted_by: str | None = None) -> list[dict]:
    values = sorted(set(roles))
    if not values or not set(values) <= ALL_ROLES:
        raise ValueError("Invalid roles")
    return [{"user_id": user_id, "role_code": role, "granted_by": granted_by} for role in values]


class IdentityStore:
    def __init__(self, engine: Engine | None = None):
        self._engine = engine

    @property
    def engine(self) -> Engine:
        if self._engine is not None:
            return self._engine
        from app.core.database import get_engine

        return get_engine()

    def check_schema(self) -> None:
        """Check the shared schema without issuing DDL."""
        inspector = inspect(self.engine)
        missing = []
        for table in metadata.sorted_tables:
            if not inspector.has_table(table.name):
                missing.append(table.name)
                continue
            actual = {column["name"]: column for column in inspector.get_columns(table.name)}
            missing.extend(f"{table.name}.{name}" for name in table.c.keys() if name not in actual)
            if table.name == sessions.name and "user_id" in actual and not actual["user_id"]["nullable"]:
                raise ValueError("匿名 CSRF 需要 user_sessions.user_id 可空，请执行迁移 20261214_0002")
        if missing:
            raise ValueError("身份表缺少表或字段：" + "、".join(missing))

    def create_user(
        self, username: str, display_name: str, password_hash: str,
        roles: Iterable[str] = ("student",), *, student_number: str | None = None,
    ) -> str:
        user_id = new_opaque_id("usr")
        bindings = _role_rows(user_id, roles)
        try:
            with self.engine.begin() as conn:
                conn.execute(insert(users).values(
                    id=user_id, username=username, display_name=display_name, student_number=student_number,
                    password_hash=password_hash,
                ))
                conn.execute(insert(user_roles), bindings)
        except IntegrityError:
            with self.engine.connect() as conn:
                existing = conn.scalar(select(users.c.id).where(users.c.username == username))
                if not existing and student_number and conn.scalar(select(users.c.id).where(users.c.student_number == student_number)):
                    raise StudentAlreadyRegistered() from None
            if existing is not None:
                raise DuplicateLogin() from None
            raise
        return user_id

    def credentials(self, username: str) -> tuple[str, str] | None:
        with self.engine.connect() as conn:
            row = conn.execute(
                select(users.c.id, users.c.password_hash).where(users.c.username == username, users.c.is_active)
            ).first()
            return (row.id, row.password_hash) if row is not None else None

    def create_session(
        self, token_hash: str, csrf_token: str, user_id: str | None, expires_at: int,
    ) -> None:
        with self.engine.begin() as conn:
            conn.execute(insert(sessions).values(
                session_token_hash=token_hash, csrf_token=csrf_token, user_id=user_id, expires_at=_utc(expires_at),
            ))

    def get_session(self, token_hash: str, now: int) -> SessionRecord | None:
        with self.engine.connect() as conn:
            record = self.read_session(conn, token_hash, now)
        return record if record and record.active else None

    def read_session(self, conn: Connection, token_hash: str, now: int, *, lock=False) -> SessionRecord | None:
        source = (sessions.outerjoin(users, sessions.c.user_id == users.c.id)
                  .outerjoin(user_roles, users.c.id == user_roles.c.user_id)
                  .outerjoin(staff_scopes, users.c.id == staff_scopes.c.user_id))
        query = (
            select(sessions.c.user_id, sessions.c.csrf_token, users.c.display_name,
                   users.c.is_active, user_roles.c.role_code, staff_scopes.c.scope_code)
            .select_from(source)
            .where(sessions.c.session_token_hash == token_hash, sessions.c.expires_at > _utc(now),
                   sessions.c.revoked_at.is_(None))
            .order_by(user_roles.c.role_code)
        )
        if lock:
            query = query.with_for_update()
        rows = conn.execute(query).all()
        if not rows:
            return None
        first = rows[0]
        roles = tuple(sorted({row.role_code for row in rows if row.role_code in ALL_ROLES}))
        categories = frozenset(row.scope_code for row in rows if row.scope_code and "staff" in roles)
        active = first.user_id is None or bool(first.is_active and roles)
        return SessionRecord(first.user_id, first.display_name, roles, first.csrf_token, active, categories)

    def rotate_session(
        self, old_token_hash: str, new_token_hash: str, csrf_token: str, user_id: str,
        expires_at: int, now: int,
    ) -> bool:
        with self.engine.begin() as conn:
            consumed = conn.execute(update(sessions).where(
                sessions.c.session_token_hash == old_token_hash, sessions.c.expires_at > _utc(now),
                sessions.c.revoked_at.is_(None),
            ).values(revoked_at=_utc(now)))
            if consumed.rowcount != 1:
                return False
            conn.execute(insert(sessions).values(
                session_token_hash=new_token_hash, csrf_token=csrf_token, user_id=user_id, expires_at=_utc(expires_at),
            ))
            return True

    def delete_session(self, token_hash: str) -> None:
        with self.engine.begin() as conn:
            conn.execute(update(sessions).where(
                sessions.c.session_token_hash == token_hash, sessions.c.revoked_at.is_(None),
            ).values(revoked_at=datetime.now(timezone.utc)))

    def replace_roles(self, actor_id: str, target_id: str, roles: Iterable[str], handling=None, assignment=None) -> bool:
        with self.engine.begin() as conn:
            # InnoDB locks the admin membership set in a consistent order. SQLite
            # ignores FOR UPDATE, so acquire its writer lock before reading that set.
            if conn.dialect.name == "sqlite":
                conn.exec_driver_sql("BEGIN IMMEDIATE")
            admin_ids = set(conn.scalars(
                select(user_roles.c.user_id).join(users, users.c.id == user_roles.c.user_id)
                .where(user_roles.c.role_code == "admin", users.c.is_active)
                .order_by(user_roles.c.user_id).with_for_update()
            ))
            if actor_id not in admin_ids:
                raise ForbiddenRoleChange()
            target = conn.scalar(select(users.c.id).where(users.c.id == target_id).with_for_update())
            if target is None:
                return False
            # MySQL's default collation can match a differently cased ID.
            # Always store and compare the canonical value read from users.
            bindings = _role_rows(target, roles, granted_by=actor_id)
            if admin_ids == {target} and all(item["role_code"] != "admin" for item in bindings):
                raise LastAdmin()
            if not any(b["role_code"] == "staff" for b in bindings):
                if handling or assignment:
                    raise ValueError("staff role required")
                handling, assignment = [], []
            if handling is not None or assignment is not None:
                from .tickets import ALL_CAMPUS_CATEGORIES
                if handling is None or assignment is None:
                    raise ValueError("both scopes required")
                for codes in (handling, assignment):
                    if len(set(codes)) != len(codes) or (codes != ["*"] and not set(codes) <= ALL_CAMPUS_CATEGORIES):
                        raise ValueError("invalid scope")
                if "*" not in handling and not set(assignment) <= set(handling):
                    raise ValueError("dispatch outside handling")
                for table, codes in ((staff_scopes, handling), (dispatch, assignment)):
                    conn.execute(delete(table).where(table.c.user_id == target))
                    for code in codes:
                        conn.execute(insert(table).values(user_id=target, scope_code=code))
            conn.execute(delete(user_roles).where(user_roles.c.user_id == target))
            conn.execute(insert(user_roles), bindings)
            return True

    def list_users(self, page: int, page_size: int) -> tuple[list[dict], int]:
        # Page the user IDs before joining roles, so multirole users occupy one slot.
        batch = (
            select(users.c.id, users.c.display_name).order_by(users.c.id)
            .limit(page_size).offset((page - 1) * page_size).subquery()
        )
        query = (
            select(batch.c.id, batch.c.display_name, user_roles.c.role_code)
            .select_from(batch.outerjoin(user_roles, batch.c.id == user_roles.c.user_id))
            .order_by(batch.c.id, user_roles.c.role_code)
        )
        with self.engine.connect() as conn:
            total = conn.scalar(select(func.count()).select_from(users))
            result = {}
            for row in conn.execute(query):
                item = result.setdefault(row.id, {"id": row.id, "display_name": row.display_name, "roles": []})
                if row.role_code is not None:
                    item["roles"].append(row.role_code)
            for field, table in (("handling", staff_scopes), ("dispatch", dispatch)):
                for item in result.values():
                    item[field] = []
                for uid, code in conn.execute(select(table.c.user_id, table.c.scope_code)
                                              .where(table.c.user_id.in_(result)).order_by(table.c.scope_code)):
                    result[uid][field].append(code)
        return list(result.values()), total
