"""FastAPI routes and reusable request dependencies for campus identity."""

import hmac
from time import time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from .access import Principal
from .errors import IdentityError
from .security import Settings, digest_token, hash_password, new_token, verify_password
from .store import DuplicateLogin, ForbiddenRoleChange, IdentityStore, LastAdmin, SessionRecord


LoginName = Annotated[
    str, StringConstraints(min_length=3, max_length=64, pattern=r"^[a-z0-9][a-z0-9._-]*$")
]
DisplayName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]
Role = Literal["student", "staff", "admin"]


class InputModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Registration(InputModel):
    login_name: LoginName
    display_name: DisplayName
    password: str = Field(min_length=8, max_length=128, repr=False, json_schema_extra={"writeOnly": True})


class Login(InputModel):
    login_name: LoginName
    password: str = Field(min_length=1, max_length=128, repr=False, json_schema_extra={"writeOnly": True})


class RoleChange(InputModel):
    roles: list[Role] = Field(min_length=1, max_length=3)

    @field_validator("roles")
    @classmethod
    def distinct_roles(cls, value: list[Role]) -> list[Role]:
        if len(value) != len(set(value)):
            raise ValueError("角色不能重复")
        return value


class UserView(BaseModel):
    id: str
    display_name: str
    roles: list[Role]


class UserPage(BaseModel):
    items: list[UserView]
    total: int
    page: int
    page_size: int


class CsrfView(BaseModel):
    csrf_token: str


class IdentityDependencies:
    """Use the same instance for C and B routes. Each request reads its session once."""

    def __init__(self, store: IdentityStore, settings: Settings):
        self.store = store
        self.settings = settings

    def session(self, request: Request) -> SessionRecord | None:
        if not hasattr(request.state, "identity_session"):
            cookie = request.cookies.get(self.settings.cookie_name)
            session = None
            if cookie and cookie.isascii():
                session = self.store.get_session(digest_token(cookie), int(time()))
            request.state.identity_session = session
        return request.state.identity_session

    def optional_user(self, request: Request) -> Principal | None:
        session = self.session(request)
        if session is None or session.user_id is None:
            return None
        return Principal(id=session.user_id, display_name=session.display_name, roles=frozenset(session.roles))

    def require_user(self, request: Request) -> Principal:
        user = self.optional_user(request)
        if user is None:
            raise IdentityError(401, "AUTH_REQUIRED", "请先登录或重新登录。")
        return user

    def require_admin(self, request: Request) -> Principal:
        user = self.require_user(request)
        if "admin" not in user.roles:
            raise IdentityError(403, "FORBIDDEN", "此操作需要管理员权限。")
        return user

    def verify_csrf(
        self,
        request: Request,
        csrf_token: Annotated[str | None, Header(alias="X-CSRF-Token")] = None,
    ) -> None:
        session = self.session(request)
        if (
            session is None or not csrf_token or not csrf_token.isascii()
            or not hmac.compare_digest(csrf_token, session.csrf_token)
        ):
            raise IdentityError(403, "CSRF_INVALID", "请求校验失败，请重新获取校验令牌。")


def create_identity_router(
    store: IdentityStore, settings: Settings, *, dependencies: IdentityDependencies | None = None
) -> APIRouter:
    auth = dependencies or IdentityDependencies(store, settings)
    router = APIRouter(prefix="/api", tags=["身份与治理"])

    def set_cookie(response: Response, token: str, ttl: int) -> None:
        response.set_cookie(
            settings.cookie_name, token, max_age=ttl, path="/api", httponly=True,
            secure=settings.cookie_secure, samesite="lax",
        )

    @router.get("/auth/csrf", response_model=CsrfView)
    def get_csrf(request: Request, response: Response):
        response.headers["Cache-Control"] = "no-store"
        session = auth.session(request)
        if session is not None:
            return {"csrf_token": session.csrf_token}
        token, csrf_token = new_token(), new_token()
        ttl = settings.anonymous_ttl_seconds
        store.create_session(digest_token(token), csrf_token, None, int(time()) + ttl)
        set_cookie(response, token, ttl)
        return {"csrf_token": csrf_token}

    @router.post(
        "/auth/register", status_code=201, response_model=UserView,
        dependencies=[Depends(auth.verify_csrf)],
    )
    def register(payload: Registration):
        try:
            user_id = store.create_user(payload.login_name, payload.display_name, hash_password(payload.password))
        except DuplicateLogin:
            raise IdentityError(409, "LOGIN_NAME_TAKEN", "该登录名已被使用。") from None
        return {"id": user_id, "display_name": payload.display_name, "roles": ["student"]}

    @router.post("/auth/login", response_model=UserView, dependencies=[Depends(auth.verify_csrf)])
    def login(payload: Login, request: Request, response: Response):
        credentials = store.credentials(payload.login_name)
        verified = verify_password(payload.password, credentials[1] if credentials else None)
        if not credentials or not verified:
            raise IdentityError(401, "INVALID_CREDENTIALS", "登录名或密码错误。")
        old_hash = digest_token(request.cookies[settings.cookie_name])
        token, csrf_token = new_token(), new_token()
        session_hash = digest_token(token)
        ttl = settings.session_ttl_seconds
        now = int(time())
        if not store.rotate_session(old_hash, session_hash, csrf_token, credentials[0], now + ttl, now):
            raise IdentityError(403, "CSRF_INVALID", "校验会话已失效，请重新获取校验令牌。")
        session = store.get_session(session_hash, now)
        if session is None:
            raise IdentityError(401, "AUTH_REQUIRED", "会话已失效，请重新登录。")
        response.headers["Cache-Control"] = "no-store"
        set_cookie(response, token, ttl)
        return {"id": session.user_id, "display_name": session.display_name, "roles": sorted(session.roles)}

    @router.get("/auth/me", response_model=UserView)
    def me(response: Response, user: Principal = Depends(auth.require_user)):
        response.headers["Cache-Control"] = "no-store"
        return {"id": user.id, "display_name": user.display_name, "roles": sorted(user.roles)}

    @router.post(
        "/auth/logout", status_code=status.HTTP_204_NO_CONTENT,
        dependencies=[Depends(auth.require_user), Depends(auth.verify_csrf)],
    )
    def logout(request: Request) -> Response:
        store.delete_session(digest_token(request.cookies[settings.cookie_name]))
        response = Response(status_code=status.HTTP_204_NO_CONTENT)
        response.delete_cookie(
            settings.cookie_name, path="/api", httponly=True,
            secure=settings.cookie_secure, samesite="lax",
        )
        return response

    @router.get("/admin/users", response_model=UserPage, dependencies=[Depends(auth.require_admin)])
    def users(
        response: Response, page: int = Query(1, ge=1, le=2_147_483_647),
        page_size: int = Query(20, ge=1, le=100),
    ):
        response.headers["Cache-Control"] = "no-store"
        items, total = store.list_users(page, page_size)
        return {"items": items, "total": total, "page": page, "page_size": page_size}

    @router.put("/admin/users/{id}/roles", status_code=status.HTTP_204_NO_CONTENT)
    def change_roles(
        id: str, payload: RoleChange, admin: Principal = Depends(auth.require_admin),
        _csrf: None = Depends(auth.verify_csrf),
    ) -> Response:
        try:
            found = store.replace_roles(admin.id, id, payload.roles)
        except ForbiddenRoleChange:
            raise IdentityError(403, "FORBIDDEN", "此操作需要管理员权限。") from None
        except LastAdmin:
            raise IdentityError(409, "LAST_ADMIN", "必须保留至少一名管理员。") from None
        if not found:
            raise IdentityError(404, "USER_NOT_FOUND", "找不到该用户。")
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    return router
