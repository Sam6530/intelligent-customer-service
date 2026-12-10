from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from fastapi import Request
from sqlalchemy.orm import Session

ROLE_STUDENT = "student"
ROLE_STAFF = "staff"
ROLE_ADMIN = "admin"
ALL_ROLES = frozenset({ROLE_STUDENT, ROLE_STAFF, ROLE_ADMIN})

VISIBILITY_PUBLIC = "PUBLIC"
VISIBILITY_AUTHENTICATED = "AUTHENTICATED"
VISIBILITY_STUDENT = "STUDENT"
VISIBILITY_STAFF = "STAFF"
VISIBILITY_ADMIN = "ADMIN"
ALL_VISIBILITY_SCOPES = frozenset(
    {
        VISIBILITY_PUBLIC,
        VISIBILITY_AUTHENTICATED,
        VISIBILITY_STUDENT,
        VISIBILITY_STAFF,
        VISIBILITY_ADMIN,
    }
)


@dataclass(frozen=True)
class AuthContext:
    """跨模块传递的统一认证授权上下文（不含密码散列、会话原文令牌或密钥）。"""

    user_id: str | None = None
    display_name: str | None = None
    roles: frozenset[str] = field(default_factory=frozenset)
    staff_ticket_scopes: frozenset[str] = field(default_factory=frozenset)
    session_id: str | None = None
    csrf_token: str | None = None

    @property
    def is_authenticated(self) -> bool:
        return self.user_id is not None

    def has_any_role(self, *expected_roles: str) -> bool:
        return any(role in self.roles for role in expected_roles)

    def allowed_knowledge_scopes(self) -> frozenset[str]:
        """根据当前身份计算检索与查阅前允许使用的知识可见范围。"""
        if not self.is_authenticated:
            return frozenset({VISIBILITY_PUBLIC})
        allowed = {VISIBILITY_PUBLIC, VISIBILITY_AUTHENTICATED}
        if ROLE_STUDENT in self.roles:
            allowed.add(VISIBILITY_STUDENT)
        if ROLE_STAFF in self.roles:
            # 工作人员可查阅学生公开/事务指南及工作人员内部规程，但不可看仅管理员资料
            allowed.update({VISIBILITY_STUDENT, VISIBILITY_STAFF})
        if ROLE_ADMIN in self.roles:
            allowed.update({VISIBILITY_STUDENT, VISIBILITY_STAFF, VISIBILITY_ADMIN})
        return frozenset(allowed)

    def can_access_knowledge_scope(self, scope: str) -> bool:
        return scope in self.allowed_knowledge_scopes()

    def can_handle_ticket_category(self, category: str) -> bool:
        """检查当前工作人员或管理员是否被授权处理指定分类的工单。"""
        if ROLE_ADMIN in self.roles:
            return True
        if ROLE_STAFF not in self.roles:
            return False
        return "*" in self.staff_ticket_scopes or category in self.staff_ticket_scopes


ANONYMOUS_AUTH_CONTEXT = AuthContext()


class IdentityProviderProtocol(Protocol):
    """C模块可注册实现的身份解析器协议。"""

    def resolve_auth_context(
        self,
        request: Request,
        db: Session,
        *,
        require_authenticated: bool,
    ) -> AuthContext:
        ...

    def verify_csrf(self, request: Request, auth_context: AuthContext) -> None:
        ...
