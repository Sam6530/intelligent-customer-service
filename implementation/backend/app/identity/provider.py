"""C extension of the shared database provider used by B's business routes."""

from fastapi import Request
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import AppError
from app.identity.contracts import AuthContext
from app.identity.deps import DatabaseSessionIdentityProvider
from app.models.identity import User, UserSession


class IdentityProvider(DatabaseSessionIdentityProvider):
    def verify_csrf(self, request: Request, auth_context: AuthContext) -> None:
        settings = get_settings()
        token = request.headers.get(settings.csrf_header_name, "")
        if settings.enforce_csrf and request.method in {"POST", "PUT", "PATCH", "DELETE"} and not token.isascii():
            raise AppError(status_code=403, code="CSRF_INVALID", message="请求校验失败，请重新获取校验令牌。")
        super().verify_csrf(request, auth_context)

    def reverify_auth_context(self, db: Session, auth_context: AuthContext) -> AuthContext:
        # Refresh cached ORM objects and hold locks only in the short save transaction.
        if auth_context.session_id:
            db.get(UserSession, auth_context.session_id, populate_existing=True, with_for_update=True)
        if auth_context.user_id:
            db.get(User, auth_context.user_id, populate_existing=True, with_for_update=True)
        return super().reverify_auth_context(db, auth_context)


_provider = IdentityProvider()


def get_identity_provider() -> IdentityProvider:
    return _provider
