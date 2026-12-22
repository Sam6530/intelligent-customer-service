"""Minimal B integration in app/main.py (no additional /api prefix):

    from app.identity.router import install_identity
    install_identity(app)

Equivalent to registering identity_error_handler for IdentityError and
including router. Use either wiring method once, before the app starts.
"""
import logging
from datetime import timedelta

from fastapi import APIRouter, Depends, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, SecretStr
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.identity import User, UserSession
from .deps import (
    COOKIE, IdentityError, current_session, get_current_user,
    identity_error_handler, lock_for_revocation, utc_now, verify_csrf,
)
from .security import new_token, session_digest, verify_password

# Provisional fixed lifetime; refreshing a page does not extend it.
SESSION_LIFETIME = timedelta(hours=2)
logger = logging.getLogger(__name__)

# Keep validation in verify_csrf: automatic required Header validation would
# produce 422 on missing headers instead of the agreed 403 CSRF_INVALID.
CSRF_DOC = {"parameters": [{
    "in": "header", "name": "X-CSRF-Token", "required": True,
    "schema": {"type": "string"},
    "description": "使用当前会话的 CSRF 令牌，登录后重新获取。",
}]}


class IdentityRoute(APIRoute):
    """Prevent framework validation responses from echoing submitted credentials."""

    def get_route_handler(self):
        handle = super().get_route_handler()

        async def protected(request: Request) -> Response:
            try:
                response = await handle(request)
            except RequestValidationError:
                error = IdentityError(422, "VALIDATION_ERROR", "登录信息格式不正确")
                return await identity_error_handler(request, error)
            except IdentityError as error:
                return await identity_error_handler(request, error)
            except SQLAlchemyError:
                # Driver exceptions can contain bound session values.
                logger.error("身份服务存储操作失败")
                return Response(status_code=500, headers={"Cache-Control": "no-store"})
            response.headers["Cache-Control"] = "no-store"
            return response

        return protected


router = APIRouter(prefix="/api/auth", route_class=IdentityRoute)


def install_identity(app: FastAPI) -> None:
    """Apply the V0 error envelope to shared dependencies on business routes."""
    app.add_exception_handler(IdentityError, identity_error_handler)
    app.include_router(router)


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    username: str
    password: SecretStr


class Identity(BaseModel):
    id: str
    display_name: str
    roles: list[str]


def _identity(user: User) -> Identity:
    return Identity(id=str(user.id), display_name=user.display_name, roles=["student"])


def _commit(db: Session) -> None:
    try:
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        raise


def _issue(db: Session, response: Response, user: User | None) -> str:
    token, csrf = new_token(), new_token()
    db.add(UserSession(
        session_token_hash=session_digest(token), csrf_token=csrf,
        user_id=user.id if user is not None else None,
        expires_at=utc_now() + SESSION_LIFETIME, revoked_at=None,
    ))
    # On login this also commits revocation of the anonymous session atomically.
    _commit(db)
    response.set_cookie(COOKIE, token, httponly=True, samesite="lax", path="/")
    return csrf


@router.get("/csrf")
def csrf_token(
    response: Response, row: UserSession | None = Depends(current_session),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    csrf = row.csrf_token if row is not None else _issue(db, response, None)
    return {"csrf_token": csrf}


@router.post("/login", openapi_extra=CSRF_DOC, dependencies=[Depends(verify_csrf)])
def login(
    body: Login, request: Request, response: Response,
    db: Session = Depends(get_db),
) -> Identity:
    user = db.query(User).filter_by(username=body.username).one_or_none()
    valid = verify_password(body.password.get_secret_value(), user.password_hash if user else None)
    if not valid or user is None:
        raise IdentityError(401, "INVALID_CREDENTIALS", "账号或密码不正确")
    result = _identity(user)
    # Do not hold the session row lock during scrypt.
    row = lock_for_revocation(request, db)
    row.revoked_at = utc_now()
    _issue(db, response, user)
    return result


@router.get("/me")
def me(user: User = Depends(get_current_user)) -> Identity:
    return _identity(user)


@router.post(
    "/logout", openapi_extra=CSRF_DOC,
    dependencies=[Depends(get_current_user), Depends(verify_csrf)],
)
def logout(
    request: Request, response: Response, db: Session = Depends(get_db),
) -> dict[str, bool]:
    row = lock_for_revocation(request, db)
    row.revoked_at = utc_now()
    _commit(db)
    response.delete_cookie(COOKIE, path="/", httponly=True, samesite="lax")
    return {"ok": True}
