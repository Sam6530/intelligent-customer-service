"""HTTP contract tests backed by the identity adapter and a fresh database."""

import secrets
import time
import unittest
from http.cookies import SimpleCookie

from fastapi.testclient import TestClient
from identity_test_db import fresh_engine

from identity.app import create_app
from identity.security import Settings, digest_token, hash_password, new_token
from identity.store import IdentityStore, metadata


class IdentityHttpTests(unittest.TestCase):
    def setUp(self):
        self.engine = fresh_engine(self)
        metadata.create_all(self.engine)
        self.settings = Settings()
        self.app = create_app(engine=self.engine, settings=self.settings)
        self.store = IdentityStore(self.engine)
        self.client = self.new_browser()
        self.password = secrets.token_urlsafe(24)

    def new_browser(self):
        client = TestClient(self.app, base_url="https://testserver")
        self.addCleanup(client.close)
        return client

    def csrf(self, client):
        response = client.get("/api/auth/csrf")
        self.assertEqual(response.status_code, 200, response.text)
        return {"X-CSRF-Token": response.json()["csrf_token"]}

    def register(self, client, name):
        response = client.post(
            "/api/auth/register",
            headers=self.csrf(client),
            json={"username": name, "display_name": "张零", "student_number":"246002000", "password": self.password},
        )
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(response.json(), {"ok": True})
        return self.store.credentials(name)[0]

    def login(self, client, name):
        response = client.post(
            "/api/auth/login",
            headers=self.csrf(client),
            json={"username": name, "password": self.password},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assert_public_identity(response.json())
        return response.json()

    def assert_public_identity(self, data):
        for field in ("id", "display_name", "roles"):
            self.assertIn(field, data)
        for field in ("password", "password_hash", "token_hash", "session_token", "csrf_token"):
            self.assertNotIn(field, data)

    def assert_error(self, response, status, code=None):
        self.assertEqual(response.status_code, status, response.text)
        error = response.json()["error"]
        self.assertIsInstance(error["code"], str)
        self.assertTrue(error["code"])
        if code is not None:
            self.assertEqual(error["code"], code)
        self.assertRegex(error["message"], r"[\u4e00-\u9fff]")
        self.assertIsInstance(error["request_id"], str)
        self.assertTrue(error["request_id"].strip())
        self.assertNotIn(self.password, response.text)

    def test_registration_requires_matching_unused_student(self):
        def post(number, name, username):
            return self.client.post("/api/auth/register", headers=self.csrf(self.client),
                json=dict(student_number=number, display_name=name, username=username, password=self.password))
        self.assertEqual(post("246002000", "张一", "other").status_code, 422)
        self.assertEqual(post("246002000", "张零", "first").status_code, 201)
        self.assertEqual(post("246002000", "张零", "second").status_code, 409)

    def test_registration_keeps_browser_anonymous_and_rejects_duplicate(self):
        self.assert_error(self.client.get("/api/auth/me"), 401, "AUTH_REQUIRED")
        user_id = self.register(self.client, "student.one")
        self.assert_error(self.client.get("/api/auth/me"), 401, "AUTH_REQUIRED")
        response = self.client.post(
            "/api/auth/register",
            headers=self.csrf(self.client),
            json={"username": "student.one", "display_name": "张一", "student_number":"246002001", "password": self.password},
        )
        self.assert_error(response, 409, "LOGIN_NAME_TAKEN")
        self.assertEqual(self.login(self.client, "student.one"), {
            "id": user_id, "display_name": "张零", "roles": ["student"],
        })
        self.assertEqual(self.client.get("/api/auth/me").json()["display_name"], "张零")

    def test_routing_and_database_errors_share_error_contract(self):
        self.assert_error(self.client.get("/api/unknown"), 404, "NOT_FOUND")
        wrong_method = self.client.get("/api/auth/login")
        self.assert_error(wrong_method, 405, "METHOD_NOT_ALLOWED")
        self.assertIn("POST", wrong_method.headers["allow"])
        metadata.drop_all(self.engine)
        unavailable = self.client.get("/api/auth/csrf")
        self.assert_error(unavailable, 503, "IDENTITY_STORAGE_ERROR")
        self.assertEqual(unavailable.headers["x-request-id"], unavailable.json()["error"]["request_id"])

    def test_registration_rejects_unsolicited_roles_and_leaves_no_account(self):
        response = self.client.post(
            "/api/auth/register",
            headers=self.csrf(self.client),
            json={
                "username": "student.two", "student_number":"246002000",
                "display_name": "张零",
                "password": self.password,
                "roles": ["admin"],
            },
        )
        self.assert_error(response, 422)
        self.assertIsNone(self.store.credentials("student.two"))

    def test_wrong_password_and_unknown_login_have_the_same_public_failure(self):
        self.register(self.client, "student.three")
        failures = []
        for username in ("student.three", "missing.user"):
            response = self.client.post(
                "/api/auth/login",
                headers=self.csrf(self.client),
                json={"username": username, "password": self.password + "x"},
            )
            self.assert_error(response, 401, "INVALID_CREDENTIALS")
            failures.append(response.json()["error"]["message"])
        self.assertEqual(*failures)
        self.assert_error(self.client.get("/api/auth/me"), 401)

    def test_csrf_must_match_the_sending_browser(self):
        bootstrap = self.client.get("/api/auth/csrf")
        self.assertEqual(bootstrap.status_code, 200, bootstrap.text)
        self.assertIn("no-store", bootstrap.headers["cache-control"])
        cookie = SimpleCookie(bootstrap.headers["set-cookie"])[self.settings.cookie_name]
        self.assertTrue(cookie["httponly"])
        self.assertEqual(cookie["path"], "/api")
        self.assertEqual(cookie["samesite"].lower(), "lax")
        self.assertEqual(bool(cookie["secure"]), self.settings.cookie_secure)
        foreign = self.csrf(self.new_browser())
        for label, headers in (("missing", {}), ("invalid", {"X-CSRF-Token": "invalid"}), ("foreign", foreign)):
            with self.subTest(case=label):
                response = self.client.post(
                    "/api/auth/register",
                    headers=headers,
                    json={"username": "student.four", "display_name": "张零", "student_number":"246002000", "password": self.password},
                )
                self.assert_error(response, 403, "CSRF_INVALID")
        self.assertIsNone(self.store.credentials("student.four"))

    def test_login_rotates_session_and_logout_revokes_a_saved_cookie(self):
        user_id = self.register(self.client, "student.five")
        cookie_name = self.settings.cookie_name
        old_headers = self.csrf(self.client)
        anonymous_cookie = self.client.cookies.get(cookie_name)
        self.login(self.client, "student.five")
        signed_in_cookie = self.client.cookies.get(cookie_name)
        self.assertNotEqual(anonymous_cookie, signed_in_cookie)
        replay = self.new_browser()
        replay.cookies.set(cookie_name, anonymous_cookie)
        self.assert_error(replay.get("/api/auth/me"), 401)
        signed_in_headers = self.csrf(self.client)
        self.assertNotEqual(old_headers, signed_in_headers)
        self.assert_error(self.client.post("/api/auth/logout", headers=old_headers), 403, "CSRF_INVALID")
        self.assertEqual(self.client.get("/api/auth/me").json()["id"], user_id)
        logged_out = self.client.post("/api/auth/logout", headers=signed_in_headers)
        self.assertEqual(logged_out.status_code, 200, logged_out.text)
        self.assertEqual(logged_out.json(), {"ok": True})
        self.assertNotIn(cookie_name, self.client.cookies)
        self.assert_error(self.client.get("/api/auth/me"), 401)
        replay_after_logout = self.new_browser()
        replay_after_logout.cookies.set(cookie_name, signed_in_cookie)
        self.assert_error(replay_after_logout.get("/api/auth/me"), 401)

    def test_expired_session_cookie_cannot_authenticate(self):
        user_id = self.register(self.client, "student.six")
        expired_token = new_token()
        self.store.create_session(digest_token(expired_token), new_token(), user_id, int(time.time()) - 1)
        expired_browser = self.new_browser()
        expired_browser.cookies.set(self.settings.cookie_name, expired_token)
        self.assert_error(expired_browser.get("/api/auth/me"), 401, "SESSION_INVALID")

    def test_role_changes_reach_existing_sessions_and_gate_admin_writes(self):
        student_id = self.register(self.client, "student.seven")
        self.login(self.client, "student.seven")
        url = f"/api/admin/users/{student_id}/roles"
        self.assert_error(self.client.get("/api/admin/users"), 403, "FORBIDDEN")
        self.assert_error(
            self.client.put(url, headers=self.csrf(self.client), json={"roles": ["admin"]}),
            403,
            "FORBIDDEN",
        )
        self.store.create_user("test.admin", "测试管理员", hash_password(self.password), roles=("admin",))
        admin = self.new_browser()
        self.login(admin, "test.admin")
        self.assert_error(admin.put(url, json={"roles": ["admin"]}), 403, "CSRF_INVALID")
        for role in ("admin", "student"):
            changed = admin.put(url, headers=self.csrf(admin), json={"roles": [role]})
            self.assertEqual(changed.status_code, 204, changed.text)
            self.assertEqual(self.client.get("/api/auth/me").json()["roles"], [role])
            listed = self.client.get("/api/admin/users", params={"page": 1, "page_size": 1})
            if role == "admin":
                self.assertEqual(listed.status_code, 200, listed.text)
                page = listed.json()
                self.assertEqual((page["page"], page["page_size"], page["total"]), (1, 1, 2))
                self.assertEqual(len(page["items"]), 1)
                self.assert_public_identity(page["items"][0])
            else:
                self.assert_error(listed, 403, "FORBIDDEN")

    def test_admin_can_assign_multiple_roles_but_cannot_remove_last_admin(self):
        admin_id = self.store.create_user(
            "sole.admin", "测试管理员", hash_password(self.password), roles=("admin",)
        )
        self.login(self.client, "sole.admin")
        self.assertEqual(self.client.get("/api/admin/users?page_size=50").status_code, 200)
        self.assert_error(self.client.get("/api/admin/users?page_size=51"), 422)
        url = f"/api/admin/users/{admin_id}/roles"
        headers = self.csrf(self.client)
        self.assert_error(self.client.put(url, headers=headers, json={"roles": ["staff"]}), 409, "LAST_ADMIN")
        self.assertEqual(self.client.get("/api/auth/me").json()["roles"], ["admin"])
        changed = self.client.put(url, headers=headers, json={"roles": ["staff", "admin"]})
        self.assertEqual(changed.status_code, 204, changed.text)
        listed = self.client.get("/api/admin/users").json()
        self.assertEqual(listed["total"], 1)
        self.assertCountEqual(listed["items"][0]["roles"], ["staff", "admin"])


if __name__ == "__main__":
    unittest.main()
