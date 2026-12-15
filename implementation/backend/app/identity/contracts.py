from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Protocol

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

# 知识与工单统一业务分类编码（默认 GENERAL；工作人员授权表额外允许 '*' 表示全分类工作人员）
CAMPUS_CATEGORY_ACADEMIC = "ACADEMIC"
CAMPUS_CATEGORY_FINANCIAL_AID = "FINANCIAL_AID"
CAMPUS_CATEGORY_DORM_LOGISTICS = "DORM_LOGISTICS"
CAMPUS_CATEGORY_NETWORK_CARD = "NETWORK_CARD"
CAMPUS_CATEGORY_FINANCE = "FINANCE"
CAMPUS_CATEGORY_STUDENT_AFFAIRS = "STUDENT_AFFAIRS"
CAMPUS_CATEGORY_GENERAL = "GENERAL"

DEFAULT_CAMPUS_CATEGORY = CAMPUS_CATEGORY_GENERAL

CampusCategoryLiteral = Literal[
    "ACADEMIC",
    "FINANCIAL_AID",
    "DORM_LOGISTICS",
    "NETWORK_CARD",
    "FINANCE",
    "STUDENT_AFFAIRS",
    "GENERAL",
]

ALL_CAMPUS_CATEGORIES = frozenset(
    {
        CAMPUS_CATEGORY_ACADEMIC,
        CAMPUS_CATEGORY_FINANCIAL_AID,
        CAMPUS_CATEGORY_DORM_LOGISTICS,
        CAMPUS_CATEGORY_NETWORK_CARD,
        CAMPUS_CATEGORY_FINANCE,
        CAMPUS_CATEGORY_STUDENT_AFFAIRS,
        CAMPUS_CATEGORY_GENERAL,
    }
)
ALL_STAFF_TICKET_SCOPES = ALL_CAMPUS_CATEGORIES | frozenset({"*"})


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
        """
        检查当前工作人员或管理员是否被授权处理指定分类的工单：
        - admin 角色默认具备全分类授权（不依赖 staff_ticket_scopes 记录）；
        - staff 角色需在 staff_ticket_scopes 中具有对应 category，或具有 '*' 全分类工作人员授权。
        """
        if ROLE_ADMIN in self.roles:
            return True
        if ROLE_STAFF not in self.roles:
            return False
        return "*" in self.staff_ticket_scopes or category in self.staff_ticket_scopes


ANONYMOUS_AUTH_CONTEXT = AuthContext()


class IdentityProviderProtocol(Protocol):
    """C模块可注册实现的身份解析、CSRF校验与保存事务权限复查协议。"""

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

    def reverify_auth_context(
        self,
        db: Session,
        auth_context: AuthContext,
    ) -> AuthContext:
        """在AI慢调用完成后的保存短事务内，重新核验账号激活状态、当前会话有效性及最新角色与工单范围。"""
        ...
