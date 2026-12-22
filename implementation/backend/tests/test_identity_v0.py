"""No database. Real C routes, in-memory substitutes for B's models and business API."""
import importlib
import secrets
import sys
import unittest
from copy import deepcopy
from datetime import timedelta
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

import httpx
from fastapi import Depends, FastAPI
from sqlalchemy.exc import SQLAlchemyError

from app.identity import security


class User(SimpleNamespace):
    pass


class UserSession(SimpleNamespace):
    pass


class Query:
    def __init__(self, rows, store):
        self.rows = rows
        self.store = store

    def filter_by(self, **fields):
        matches = [r for r in self.rows if all(getattr(r, k) == v for k, v in fields.items())]
        return Query(matches, self.store)

    def populate_existing(self):
        return self

    def with_for_update(self):
        self.store.lock_requests += 1
        return self  # No concurrency or database locking is simulated.

    def one_or_none(self):
        if not self.rows:
            return None
        row, = self.rows
        return row


class Store:
    def __init__(self, users):
        self.rows = {User: users, UserSession: []}
        self.committed = []
        self.lock_requests = 0
        self.rollbacks = 0

    def query(self, model):
        return Query(self.rows[model], self)

    def get(self, model, key):
        return self.query(model).filter_by(id=key).one_or_none()

    def add(self, row):
        row.id = len(self.rows[type(row)]) + 1
        self.rows[type(row)].append(row)

    def commit(self):
        self.committed = deepcopy(self.rows[UserSession])

    def rollback(self):
        self.rollbacks += 1
        self.rows[UserSession] = deepcopy(self.committed)


def get_db():
    raise AssertionError("tests must override get_db")


def load_identity():
    # Import under a private package so B's real modules are never imported or replaced permanently.
    import app.identity
    package = ModuleType("_identity_v0_test")
    package.__path__ = app.identity.__path__
    modules = {
        "_identity_v0_test": package,
        "_identity_v0_test.security": security,
        "app.core.database": SimpleNamespace(get_db=get_db),
        "app.models.identity": SimpleNamespace(User=User, UserSession=UserSession),
    }
    with patch.dict(sys.modules, modules):
        deps = importlib.import_module("_identity_v0_test.deps")
        router = importlib.import_module("_identity_v0_test.router")
    return deps, router


deps, routes = load_identity()
AUTH = "/api/auth/"
CSRF = "X-CSRF-Token"


class IdentityTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.password = secrets.token_urlsafe()
        cls.users = [
            User(id=i, username=name, display_name=name, password_hash=security.hash_password(cls.password))
            for i, name in enumerate(("student_alice", "student_bob"), 1)
        ]

    async def asyncSetUp(self):
        self.db = Store(self.users)
        self.app = FastAPI()
        routes.install_identity(self.app)
        self.app.dependency_overrides[get_db] = lambda: self.db
        self.client = self.new_client()
        self.turns = []

        # B substitute only: verify C supplies distinct users and rejects invalid writes.
        def owner(user=Depends(deps.get_current_user)):
            if user.id != self.users[0].id:
                raise deps.IdentityError(403, "FORBIDDEN", "无权访问")
            return user

        @self.app.get("/api/conversations/1")
        def read(user=Depends(owner)):
            return {"turns": self.turns}

        @self.app.post("/api/conversations/1/messages")
        def write(user=Depends(owner), checked=Depends(deps.verify_csrf)):
            self.turns.append("校园卡在哪里补办？")
            return {"ok": True}

    def new_client(self):
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://test")
        self.addAsyncCleanup(client.aclose)
        return client

    def error(self, response, status, code):
        self.assertEqual(response.status_code, status)
        self.assertEqual(response.json()["error"]["code"], code)
        self.assertNotIn(self.password, response.text)

    async def token(self, client):
        response = await client.get(AUTH + "csrf")
        self.assertEqual(response.status_code, 200)
        return response.json()["csrf_token"]

    def credentials(self, index=0):
        return {"username": self.users[index].username, "password": self.password}

    async def login(self, client, index=0):
        before = await self.token(client)
        result = await client.post(AUTH + "login", json=self.credentials(index), headers={CSRF: before})
        self.assertEqual(result.status_code, 200)
        expected = {"id": str(index + 1), "display_name": self.users[index].display_name,
                    "roles": ["student"]}
        self.assertEqual(result.json(), expected)
        self.assertEqual((await client.get(AUTH + "me")).json(), expected)
        after = await self.token(client)
        self.assertNotEqual(before, after)
        return after

    def test_password_format_and_salt(self):
        first, second = (user.password_hash for user in self.users)
        self.assertEqual(len(first), 107)
        self.assertNotEqual(first, second)
        self.assertTrue(security.verify_password(self.password, first))
        self.assertFalse(security.verify_password(self.password, "broken"))

    async def test_cookie_and_anonymous_reuse(self):
        response = await self.client.get(AUTH + "csrf")
        for flag in ("httponly", "samesite=lax", "path=/"):
            self.assertIn(flag, response.headers["set-cookie"].lower())
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.json()["csrf_token"], await self.token(self.client))
        row, = self.db.rows[UserSession]
        cookie = self.client.cookies[deps.COOKIE]
        self.assertNotIn(cookie, response.text)
        self.assertEqual(row.session_token_hash, security.session_digest(cookie))
        self.assertIsNone(row.user_id)
        self.error(await self.client.get(AUTH + "me"), 401, "AUTH_REQUIRED")

    async def test_bad_credentials_then_success(self):
        token = await self.token(self.client)
        for field in ("username", "password"):
            data = self.credentials()
            data[field] = secrets.token_hex()
            response = await self.client.post(AUTH + "login", json=data, headers={CSRF: token})
            self.error(response, 401, "INVALID_CREDENTIALS")
            self.error(await self.client.get(AUTH + "me"), 401, "AUTH_REQUIRED")
        await self.login(self.client)

    async def test_validation_does_not_echo_input(self):
        token = await self.token(self.client)
        response = await self.client.post(AUTH + "login", headers={CSRF: token},
                                          json={"username": [], "password": [self.password]})
        self.error(response, 422, "VALIDATION_ERROR")

    async def test_login_and_logout_reject_bad_csrf(self):
        await self.token(self.client)
        for endpoint in ("login", "logout"):
            for headers in ({}, {CSRF: "wrong"}):
                body = self.credentials() if endpoint == "login" else {}
                result = await self.client.post(AUTH + endpoint, json=body, headers=headers)
                self.error(result, 403, "CSRF_INVALID")
            me = await self.client.get(AUTH + "me")
            if endpoint == "login":
                self.error(me, 401, "AUTH_REQUIRED")
                await self.login(self.client)
            else:
                self.assertEqual(me.status_code, 200)

    async def test_rotation_and_logout_replay(self):
        old_csrf = await self.token(self.client)
        old = self.client.cookies[deps.COOKIE]
        token = await self.login(self.client)
        current = self.client.cookies[deps.COOKIE]
        self.assertNotEqual(old, current)
        replay = self.new_client()
        replay.cookies.set(deps.COOKIE, old)
        self.error(await replay.get(AUTH + "me"), 401, "AUTH_REQUIRED")
        path = "/api/conversations/1"
        bad = await self.client.post(path + "/messages", headers={CSRF: old_csrf})
        self.error(bad, 403, "CSRF_INVALID")
        self.assertEqual(self.turns, [])
        result = await self.client.post(AUTH + "logout", json={}, headers={CSRF: token})
        self.assertEqual(result.json(), {"ok": True})
        self.assertNotIn(deps.COOKIE, self.client.cookies)
        replay.cookies.set(deps.COOKIE, current)
        self.error(await replay.get(path), 401, "AUTH_REQUIRED")
        self.error(await self.client.get(AUTH + "me"), 401, "AUTH_REQUIRED")

    async def test_expired_session(self):
        token = await self.login(self.client)
        self.db.rows[UserSession][-1].expires_at = deps.utc_now() - timedelta(seconds=1)
        self.error(await self.client.get(AUTH + "me"), 401, "AUTH_REQUIRED")
        self.assertNotEqual(token, await self.token(self.client))
        self.error(await self.client.get(AUTH + "me"), 401, "AUTH_REQUIRED")

    async def test_reused_anonymous_session_cannot_login_again(self):
        before = await self.token(self.client)
        other = self.new_client()
        other.cookies.set(deps.COOKIE, self.client.cookies[deps.COOKIE])
        await self.login(self.client)
        result = await other.post(AUTH + "login", json=self.credentials(), headers={CSRF: before})
        self.error(result, 403, "CSRF_INVALID")
        self.assertEqual(len(self.db.rows[UserSession]), 2)

    async def test_duplicate_csrf_is_rejected(self):
        token = await self.token(self.client)
        result = await self.client.post(
            AUTH + "login", json=self.credentials(), headers=[(CSRF, token), (CSRF, token)]
        )
        self.error(result, 403, "CSRF_INVALID")
        self.error(await self.client.get(AUTH + "me"), 401, "AUTH_REQUIRED")

    async def test_logged_out_write_does_not_add_turns(self):
        token = await self.login(self.client)
        replay = self.new_client()
        replay.cookies.set(deps.COOKIE, self.client.cookies[deps.COOKIE])
        await self.client.post(AUTH + "logout", headers={CSRF: token}, json={})
        result = await replay.post("/api/conversations/1/messages", headers={CSRF: token})
        self.error(result, 401, "AUTH_REQUIRED")
        self.assertEqual(self.turns, [])

    async def test_two_clients_with_stub_owner_check(self):
        path = "/api/conversations/1"
        alice = await self.login(self.client)
        bob_client = self.new_client()
        bob = await self.login(bob_client, 1)
        wrong = await self.client.post(path + "/messages", headers={CSRF: bob})
        self.error(wrong, 403, "CSRF_INVALID")
        self.assertEqual(self.turns, [])
        ok = await self.client.post(path + "/messages", headers={CSRF: alice})
        self.assertEqual(ok.status_code, 200)
        self.error(await bob_client.get(path), 403, "FORBIDDEN")
        denied = await bob_client.post(path + "/messages", headers={CSRF: bob})
        self.error(denied, 403, "FORBIDDEN")
        self.assertEqual((await self.client.get(path)).json()["turns"], ["校园卡在哪里补办？"])

    async def test_install_identity_on_business_routes(self):
        path = "/api/conversations/1"
        self.error(await self.client.get(path), 401, "AUTH_REQUIRED")
        await self.login(self.client)
        self.error(await self.client.post(path + "/messages"), 403, "CSRF_INVALID")
        self.assertEqual(self.turns, [])

    async def test_router_only_preserves_status_without_global_handler(self):
        app = FastAPI()
        app.include_router(routes.router)
        app.dependency_overrides[get_db] = lambda: self.db

        @app.get("/protected")
        def protected(user=Depends(deps.get_current_user)):
            return {"id": user.id}

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            self.error(await client.get(AUTH + "me"), 401, "AUTH_REQUIRED")
            # Default FastAPI envelope until B installs the common handler.
            response = await client.get("/protected")
            self.assertEqual(response.status_code, 401)
            self.assertEqual(response.json()["detail"]["code"], "AUTH_REQUIRED")

    def test_openapi_csrf_header(self):
        paths = self.app.openapi()["paths"]
        for name in ("login", "logout"):
            parameters = paths[AUTH + name]["post"]["parameters"]
            header, = [p for p in parameters if p["name"] == CSRF and p["in"] == "header"]
            self.assertTrue(header["required"])
            self.assertEqual(header["schema"]["type"], "string")

    async def test_empty_credentials_are_rejected(self):
        token = await self.token(self.client)
        for field in ("username", "password"):
            data = self.credentials()
            data[field] = ""
            result = await self.client.post(AUTH + "login", json=data, headers={CSRF: token})
            self.error(result, 401, "INVALID_CREDENTIALS")
        self.assertEqual(self.db.lock_requests, 0)

    async def test_malformed_cookie(self):
        for value in ("bad", "!" * 64, "a" * 65):
            response = await self.client.get(AUTH + "me", headers={"Cookie": f"{deps.COOKIE}={value}"})
            self.error(response, 401, "AUTH_REQUIRED")

    async def test_session_revoked_during_password_check(self):
        token = await self.token(self.client)

        def revoke_while_checking(*args):
            self.assertEqual(self.db.lock_requests, 0)
            self.db.rows[UserSession][0].revoked_at = deps.utc_now()
            return True

        with patch.object(routes, "verify_password", side_effect=revoke_while_checking):
            response = await self.client.post(
                AUTH + "login", headers={CSRF: token}, json=self.credentials()
            )
        self.error(response, 403, "CSRF_INVALID")
        self.assertEqual(self.db.lock_requests, 1)
        self.assertNotIn("set-cookie", response.headers)
        self.assertEqual(len(self.db.rows[UserSession]), 1)

    async def test_only_rotation_and_logout_request_locks(self):
        token = await self.login(self.client)
        await self.client.get("/api/conversations/1")
        denied = await self.client.post(AUTH + "logout", headers={CSRF: "wrong"}, json={})
        self.error(denied, 403, "CSRF_INVALID")
        self.assertEqual(self.db.lock_requests, 1)
        await self.client.post(AUTH + "logout", headers={CSRF: token}, json={})
        self.assertEqual(self.db.lock_requests, 2)

    async def test_auth_flow_logs_omit_secrets(self):
        with self.assertLogs("httpx", level="INFO") as http_logs:
            with self.assertNoLogs("_identity_v0_test", level="DEBUG"):
                before = await self.token(self.client)
                old_cookie = self.client.cookies[deps.COOKIE]
                token = await self.login(self.client)
                cookie = self.client.cookies[deps.COOKIE]
                result = await self.client.post(AUTH + "logout", headers={CSRF: token}, json={})
                self.assertEqual(result.status_code, 200)
        for value in (self.password, before, old_cookie, token, cookie):
            self.assertNotIn(value, str(http_logs.output))

    async def failed_commit(self, method, endpoint, **kwargs):
        marker = secrets.token_urlsafe()
        failure = SQLAlchemyError(f"driver parameters: {marker}")
        with self.assertLogs(routes.logger, level="ERROR") as logs:
            with patch.object(self.db, "commit", side_effect=failure):
                result = await self.client.request(method, AUTH + endpoint, **kwargs)
        self.assertEqual(result.status_code, 500)
        self.assertEqual(result.headers["cache-control"], "no-store")
        self.assertNotIn("set-cookie", result.headers)
        self.assertEqual(self.db.rollbacks, 1)
        for sensitive in (marker, self.password, *self.client.cookies.values(),
                          *(s.csrf_token for s in self.db.rows[UserSession])):
            self.assertNotIn(sensitive, result.text + str(logs.output))

    async def test_anonymous_commit_failure(self):
        await self.failed_commit("GET", "csrf")
        self.assertEqual(self.db.rows[UserSession], [])

    async def test_login_commit_failure(self):
        token = await self.token(self.client)
        await self.failed_commit("POST", "login", headers={CSRF: token}, json=self.credentials())
        self.assertEqual(await self.token(self.client), token)
        self.error(await self.client.get(AUTH + "me"), 401, "AUTH_REQUIRED")
        self.assertEqual(len(self.db.rows[UserSession]), 1)

    async def test_logout_commit_failure(self):
        token = await self.login(self.client)
        await self.failed_commit("POST", "logout", headers={CSRF: token}, json={})
        self.assertEqual((await self.client.get(AUTH + "me")).status_code, 200)
        self.assertEqual(await self.token(self.client), token)
