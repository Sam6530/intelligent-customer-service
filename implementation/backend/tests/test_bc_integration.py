"""C authentication against B's migrated MySQL schema and real business routes."""

import secrets
import unittest
from importlib.util import find_spec

if not find_spec("app.main"):
    raise unittest.SkipTest("B+C 联调需要 main 的共享后端与测试库")

import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.core.database import short_transaction
from app.core.errors import AppError
from app.identity.deps import get_current_auth_detached, reverify_auth_in_tx
from app.models.identity import StaffTicketScope, UserRole
from app.scripts.seed_synthetic_data import seed_all


def test_seeded_staff_login_with_shared_cookie_and_header(app_instance, monkeypatch):
    password = secrets.token_urlsafe(24)
    for role in ("ADMIN", "STAFF", "STUDENT"):
        monkeypatch.setenv(f"SEED_{role}_PASSWORD", password)
    config = get_settings()
    seed_all()
    with TestClient(app_instance, base_url="https://testserver") as client:
        csrf = client.get("/api/auth/csrf").json()["csrf_token"]
        assert config.session_cookie_name in client.cookies
        login = client.post("/api/auth/login", headers={config.csrf_header_name: csrf},
                            json={"username": "staff_academic", "password": password})
        assert login.status_code == 200
        assert client.get("/api/staff/tickets?category=ACADEMIC").status_code == 200
        csrf = client.get("/api/auth/csrf").json()["csrf_token"]
        created = client.post("/api/conversations", headers={config.csrf_header_name: csrf}, json={"title": "选课"})
        assert created.status_code == 201


def register_and_login(client: TestClient, username: str):
    settings = get_settings()
    credentials = {"username": username, "password": secrets.token_urlsafe(24)}
    token = client.get("/api/auth/csrf").json()["csrf_token"]
    anonymous_cookie = client.cookies[settings.session_cookie_name]
    headers = {settings.csrf_header_name: token}
    registered = client.post(
        "/api/auth/register",
        json={**credentials, **({"display_name":"张零","student_number":"246002000"} if username in ("bc.student","bc.admin") else {"display_name":"张一","student_number":"246002001"})},
        headers=headers,
    )
    assert registered.status_code == 201
    assert registered.json() == {"ok": True}
    assert client.get("/api/conversations").status_code == 401

    login = client.post("/api/auth/login", json=credentials, headers=headers)
    assert login.status_code == 200
    assert login.json()["roles"] == ["student"]
    assert client.cookies[settings.session_cookie_name] != anonymous_cookie
    assert client.get("/api/auth/me").json() == login.json()
    new_token = client.get("/api/auth/csrf").json()["csrf_token"]
    assert new_token and new_token != token
    return login.json()["id"], {settings.csrf_header_name: new_token}, headers


def capture_auth(client: TestClient):
    """Use the same short-lived identity dependency as B's message endpoint."""
    name = get_settings().session_cookie_name
    cookie = f"{name}={client.cookies[name]}".encode("ascii")
    request = Request({"type": "http", "method": "GET", "headers": [(b"cookie", cookie)]})
    return get_current_auth_detached(request)


def test_c_cookie_and_csrf_protect_b_conversations(app_instance):
    client = TestClient(app_instance, base_url="https://testserver")
    with client:
        user_id, headers, old_headers = register_and_login(client, "bc.student")
        body = {"title": "借书手续"}
        path = "/api/conversations"
        rejected = client.post(path, json=body, headers=old_headers)
        assert rejected.status_code == 403
        assert rejected.json()["error"]["code"] == "CSRF_INVALID"
        assert client.get(path).json()["total"] == 0
        created = client.post(path, json=body, headers=headers)
        assert created.status_code == 201
        detail = f"{path}/{created.json()['id']}"
        assert client.get(detail).json()["title"] == body["title"]
        with TestClient(app_instance, base_url="https://testserver") as other:
            register_and_login(other, "bc.other")
            assert other.get(path).json()["total"] == 0
            assert other.get(detail).status_code == 403

        original = capture_auth(client)
        assert original.user_id == user_id and original.session_id
        name = get_settings().session_cookie_name
        saved_cookie = client.cookies[name]
        logged_out = client.post("/api/auth/logout", headers=headers)
        assert logged_out.status_code == 200 and logged_out.json() == {"ok": True}
        assert name not in client.cookies
        client.cookies.set(name, saved_cookie)
        replay = client.get(detail)
        assert replay.status_code == 401
        assert replay.json()["error"]["code"] == "SESSION_INVALID"
        with pytest.raises(AppError) as error, short_transaction() as db:
            reverify_auth_in_tx(db, original)
        assert (error.value.status_code, error.value.code) == (401, "SESSION_INVALID")


def test_c_role_changes_reach_b_routes_and_save_transaction(app_instance):
    with (
        TestClient(app_instance, base_url="https://testserver") as admin,
        TestClient(app_instance, base_url="https://testserver") as student,
    ):
        admin_id, headers, _ = register_and_login(admin, "bc.admin")
        user_id, _, _ = register_and_login(student, "bc.handler")
        # Seed only the first administrator and the business category, never a session.
        with short_transaction() as db:
            db.add(UserRole(user_id=admin_id, role_code="admin"))
            db.add(StaffTicketScope(user_id=user_id, scope_code="ACADEMIC"))
        assert admin.get("/api/admin/knowledge").status_code == 200
        tickets = "/api/staff/tickets?category=ACADEMIC"
        assert student.get(tickets).status_code == 403
        roles = f"/api/admin/users/{user_id}/roles"
        grant = admin.put(roles, headers=headers, json={"roles": ["student", "staff"]})
        assert grant.status_code == 204
        assert student.get(tickets).status_code == 200
        assert student.get("/api/staff/tickets?category=FINANCE").status_code == 403
        original = capture_auth(student)
        assert original.can_access_knowledge_scope("STAFF")
        assert original.can_handle_ticket_category("ACADEMIC")
        revoke = admin.put(roles, headers=headers, json={"roles": ["student"]})
        assert revoke.status_code == 204
        assert student.get(tickets).status_code == 403
        assert student.get("/api/auth/me").json()["roles"] == ["student"]
        with short_transaction() as db:
            refreshed = reverify_auth_in_tx(db, original)
        assert refreshed.session_id == original.session_id
        assert refreshed.roles == {"student"}
        assert not refreshed.can_access_knowledge_scope("STAFF")
        assert not refreshed.can_handle_ticket_category("ACADEMIC")
