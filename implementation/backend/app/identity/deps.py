from __future__ import annotations

import hashlib
import importlib
import secrets

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db, short_transaction
from app.core.errors import AppError
from app.core.time import ensure_utc, utc_now
from app.identity.contracts import (
    ANONYMOUS_AUTH_CONTEXT,
    ROLE_ADMIN,
    ROLE_STAFF,
    AuthContext,
    IdentityProviderProtocol,
)
from app.models.identity import StaffTicketScope, User, UserRole, UserSession

_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_custom_identity_provider: IdentityProviderProtocol | None = None


def set_identity_provider(provider: IdentityProviderProtocol | None) -> None:
    """供C模块或测试替身注入身份与CSRF解析实现。"""
    global _custom_identity_provider
    _custom_identity_provider = provider


def _try_load_c_provider() -> IdentityProviderProtocol | None:
    if _custom_identity_provider is not None:
        return _custom_identity_provider
    try:
        mod = importlib.import_module("app.identity.provider")
        factory = getattr(mod, "get_identity_provider", None)
        if callable(factory):
            return factory()  # type: ignore[no-any-return]
    except ModuleNotFoundError:
        return None
    return None


def hash_session_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


class DatabaseSessionIdentityProvider:
    """基于统一会话表（user_sessions / users / user_roles / staff_ticket_scopes）的默认会话、匿名CSRF与权限复查实现。"""

    def resolve_auth_context(
        self,
        request: Request,
        db: Session,
        *,
        require_authenticated: bool,
    ) -> AuthContext:
        settings = get_settings()
        raw_token = (request.cookies.get(settings.session_cookie_name) or "").strip()
        if not raw_token:
            if require_authenticated:
                raise AppError(
                    status_code=401,
                    code="AUTH_REQUIRED",
                    message="该操作需要登录后执行，请先登录",
                )
            return ANONYMOUS_AUTH_CONTEXT

        token_hash = hash_session_token(raw_token)
        session_row = db.scalar(
            select(UserSession).where(UserSession.session_token_hash == token_hash)
        )
        now = utc_now()
        if session_row is None or session_row.revoked_at is not None:
            if require_authenticated:
                raise AppError(
                    status_code=401,
                    code="SESSION_INVALID",
                    message="登录会话无效或已退出，请重新登录",
                )
            return ANONYMOUS_AUTH_CONTEXT

        expires_at = ensure_utc(session_row.expires_at)
        if expires_at is None or expires_at <= now:
            if require_authenticated:
                raise AppError(
                    status_code=401,
                    code="SESSION_EXPIRED",
                    message="登录会话已过期，请重新登录",
                )
            return ANONYMOUS_AUTH_CONTEXT

        # 支持 C 角色注册/登录前的匿名 CSRF 会话（user_sessions.user_id IS NULL）
        if session_row.user_id is None:
            if require_authenticated:
                raise AppError(
                    status_code=401,
                    code="AUTH_REQUIRED",
                    message="该操作需要登录后执行，请先登录",
                )
            return AuthContext(
                user_id=None,
                display_name=None,
                roles=frozenset(),
                staff_ticket_scopes=frozenset(),
                session_id=session_row.id,
                csrf_token=session_row.csrf_token,
            )

        user = db.get(User, session_row.user_id)
        if user is None:
            if require_authenticated:
                raise AppError(
                    status_code=401,
                    code="SESSION_INVALID",
                    message="会话关联账号不存在，请重新登录",
                )
            return ANONYMOUS_AUTH_CONTEXT

        if not user.is_active:
            raise AppError(
                status_code=403,
                code="ACCOUNT_DISABLED",
                message="当前账号已被停用，请联系管理员",
            )

        role_codes = frozenset(
            db.scalars(select(UserRole.role_code).where(UserRole.user_id == user.id)).all()
        )
        if not role_codes:
            if require_authenticated:
                raise AppError(
                    status_code=403,
                    code="ROLE_FORBIDDEN",
                    message="当前账号未分配任何有效角色权限",
                )
            return ANONYMOUS_AUTH_CONTEXT

        staff_scopes = frozenset(
            db.scalars(
                select(StaffTicketScope.scope_code).where(StaffTicketScope.user_id == user.id)
            ).all()
        )

        return AuthContext(
            user_id=user.id,
            display_name=user.display_name,
            roles=role_codes,
            staff_ticket_scopes=staff_scopes,
            session_id=session_row.id,
            csrf_token=session_row.csrf_token,
        )

    def verify_csrf(self, request: Request, auth_context: AuthContext) -> None:
        settings = get_settings()
        if not settings.enforce_csrf or request.method.upper() not in _MUTATING_METHODS:
            return
        header_token = (request.headers.get(settings.csrf_header_name) or "").strip()
        expected_token = auth_context.csrf_token or ""
        if not header_token or not expected_token or not secrets.compare_digest(
            header_token, expected_token
        ):
            raise AppError(
                status_code=403,
                code="CSRF_INVALID",
                message="CSRF安全令牌缺失或无效，请刷新后重试",
            )

    def reverify_auth_context(
        self,
        db: Session,
        auth_context: AuthContext,
    ) -> AuthContext:
        """在问答生成结束后的保存短事务内，重新读取并核验当前会话、账号激活状态与最新角色。"""
        if not auth_context.user_id:
            raise AppError(
                status_code=401,
                code="AUTH_REQUIRED",
                message="当前身份未登录，无法保存问答记录",
            )

        now = utc_now()
        if auth_context.session_id:
            session_row = db.get(UserSession, auth_context.session_id)
            if (
                session_row is None
                or session_row.revoked_at is not None
                or session_row.user_id != auth_context.user_id
            ):
                raise AppError(
                    status_code=401,
                    code="SESSION_INVALID",
                    message="回答生成期间登录会话已退出或失效，未保存回答，请重新登录",
                )
            expires_at = ensure_utc(session_row.expires_at)
            if expires_at is None or expires_at <= now:
                raise AppError(
                    status_code=401,
                    code="SESSION_EXPIRED",
                    message="回答生成期间登录会话已过期，未保存回答，请重新登录",
                )

        user = db.get(User, auth_context.user_id)
        if user is None:
            raise AppError(
                status_code=401,
                code="SESSION_INVALID",
                message="当前账号不存在或已被移除，无法保存问答记录",
            )
        if not user.is_active:
            raise AppError(
                status_code=403,
                code="ACCOUNT_DISABLED",
                message="回答生成期间当前账号已被停用，未保存回答",
            )

        role_codes = frozenset(
            db.scalars(select(UserRole.role_code).where(UserRole.user_id == user.id)).all()
        )
        if not role_codes:
            raise AppError(
                status_code=403,
                code="ROLE_FORBIDDEN",
                message="回答生成期间当前账号角色权限已被撤销，未保存回答",
            )

        staff_scopes = frozenset(
            db.scalars(
                select(StaffTicketScope.scope_code).where(StaffTicketScope.user_id == user.id)
            ).all()
        )
        return AuthContext(
            user_id=user.id,
            display_name=user.display_name,
            roles=role_codes,
            staff_ticket_scopes=staff_scopes,
            session_id=auth_context.session_id,
            csrf_token=auth_context.csrf_token,
        )


_default_provider = DatabaseSessionIdentityProvider()


def _active_provider() -> IdentityProviderProtocol:
    return _try_load_c_provider() or _default_provider


def reverify_auth_in_tx(db: Session, auth_context: AuthContext) -> AuthContext:
    """供保存事务调用的统一权限复查入口：优先委派给C注册的 provider.reverify_auth_context。"""
    provider = _active_provider()
    reverify_fn = getattr(provider, "reverify_auth_context", None)
    if callable(reverify_fn):
        return reverify_fn(db, auth_context)  # type: ignore[no-any-return]
    return _default_provider.reverify_auth_context(db, auth_context)


def get_optional_auth(
    request: Request,
    db: Session = Depends(get_db),
) -> AuthContext:
    """允许匿名访问（如 GET /api/knowledge），已登录时解析对应身份与知识可见范围。"""
    return _active_provider().resolve_auth_context(
        request,
        db,
        require_authenticated=False,
    )


def get_current_auth(
    request: Request,
    db: Session = Depends(get_db),
) -> AuthContext:
    """要求已登录身份，并在写操作自动执行CSRF验证。"""
    provider = _active_provider()
    ctx = provider.resolve_auth_context(request, db, require_authenticated=True)
    provider.verify_csrf(request, ctx)
    return ctx


def get_current_auth_detached(request: Request) -> AuthContext:
    """用于含外部AI慢调用的端点：用极短只读事务完成认证与CSRF校验后立即归还数据库连接。"""
    provider = _active_provider()
    with short_transaction() as db:
        ctx = provider.resolve_auth_context(request, db, require_authenticated=True)
    provider.verify_csrf(request, ctx)
    return ctx


def require_staff_or_admin(auth: AuthContext = Depends(get_current_auth)) -> AuthContext:
    """要求工作人员或管理员角色（具体工单分类授权范围仍须在业务层逐对象核查）。"""
    if not auth.has_any_role(ROLE_STAFF, ROLE_ADMIN):
        raise AppError(
            status_code=403,
            code="ROLE_FORBIDDEN",
            message="需要工作人员或管理员权限才能访问该接口",
        )
    return auth


def require_admin(auth: AuthContext = Depends(get_current_auth)) -> AuthContext:
    """要求管理员角色。"""
    if not auth.has_any_role(ROLE_ADMIN):
        raise AppError(
            status_code=403,
            code="ADMIN_REQUIRED",
            message="需要管理员权限才能执行该操作",
        )
    return auth
