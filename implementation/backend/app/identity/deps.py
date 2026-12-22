"""Shared dependencies. B checks conversation ownership after authentication.

For writes use user: User = Depends(get_current_user) followed by
_checked: UserSession = Depends(verify_csrf). Both reuse the same session lookup.
"""
import secrets
from datetime import datetime, timezone

from fastapi import Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.identity import User, UserSession
from .security import session_digest

COOKIE = "v0_session"


def utc_now() -> datetime:
    # MySQL DATETIME stores naive UTC in the proposed V0 contract.
    return datetime.now(timezone.utc).replace(tzinfo=None)


class IdentityError(HTTPException):
    """Keep HTTP status even if the host omits the contract error handler."""

    def __init__(self, status: int, code: str, message: str):
        self.status = status
        self.code = code
        self.message = message
        super().__init__(
            status_code=status, detail={"code": code, "message": message},
            headers={"Cache-Control": "no-store"},
        )


async def identity_error_handler(request: Request, exc: IdentityError) -> JSONResponse:
    return JSONResponse(
        {"error": exc.detail}, status_code=exc.status_code, headers=exc.headers,
    )


def _lookup(request: Request, db: Session, *, lock: bool) -> UserSession | None:
    token = request.cookies.get(COOKIE, "")
    if len(token) != 64 or not token.isascii():
        return None
    query = db.query(UserSession).filter_by(session_token_hash=session_digest(token))
    if lock:
        # Refresh the earlier read even if the ORM has cached this row.
        query = query.populate_existing().with_for_update()
    row = query.one_or_none()
    if row is None or row.revoked_at is not None:
        return None
    expiry = row.expires_at
    if expiry.tzinfo is not None:
        expiry = expiry.astimezone(timezone.utc).replace(tzinfo=None)
    return row if expiry > utc_now() else None


def current_session(request: Request, db: Session = Depends(get_db)) -> UserSession | None:
    return _lookup(request, db, lock=False)


def get_current_user(
    row: UserSession | None = Depends(current_session),
    db: Session = Depends(get_db),
) -> User:
    if row is not None and row.user_id is not None:
        user = db.get(User, row.user_id)
        if user is not None:
            return user
    raise IdentityError(401, "AUTH_REQUIRED", "请先登录")


def verify_csrf(
    request: Request, row: UserSession | None = Depends(current_session),
) -> UserSession:
    values = request.headers.getlist("X-CSRF-Token")
    if (
        row is None
        or len(values) != 1
        or not values[0].isascii()
        or not values[0]
        or not secrets.compare_digest(values[0], row.csrf_token)
    ):
        raise IdentityError(403, "CSRF_INVALID", "请求校验失败，请重新获取校验信息")
    return row


def lock_for_revocation(request: Request, db: Session) -> UserSession:
    """Recheck the session after locking, immediately before rotation or logout."""
    return verify_csrf(request, _lookup(request, db, lock=True))
