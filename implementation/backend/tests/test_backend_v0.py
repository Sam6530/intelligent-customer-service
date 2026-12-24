"""成员 B 独立后端自测（使用测试替身代替尚未合入的成员 C 身份依赖与成员 D 问答服务）。

注意：本测试验证 B 负责的 Alembic 迁移、幂等初始化、健康检查、共享表结构、
业务接口、权限归属、引用校验、事务回滚与重启读回；不等同于 A/B/C/D 真实联调。
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import Request
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from app.business.deps import get_ai_service, get_current_user, verify_csrf
from app.core.database import get_session_factory, reset_engine
from app.core.errors import AppError
from app.main import create_app
from app.models.base import utc_now
from app.models.conversation import Conversation, ConversationTurn
from app.models.identity import User, UserSession
from app.models.knowledge import KnowledgeChunk, KnowledgeDocument
from app.scripts.seed_synthetic_data import (
    SEED_CHUNK_EXCERPT,
    SEED_CHUNK_ID,
    SEED_KNOWLEDGE_ID,
    SEED_KNOWLEDGE_SOURCE,
    SEED_KNOWLEDGE_TITLE,
    SEED_USERNAME,
    seed_synthetic_data,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _fake_hash_password(password: str) -> str:
    return f"test-hash${password}"


class StubAIService:
    """成员 D 问答服务的测试替身，仅用于 B 独立自测。"""

    def __init__(self, handler=None) -> None:
        self.calls: list[dict[str, Any]] = []
        self._handler = handler

    def generate_answer(self, req: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(req)
        if self._handler is not None:
            return self._handler(req)

        question = req["question"]
        chunks = req["chunks"]
        if "校园卡" in question and "补办" in question:
            for chunk in chunks:
                if "校园卡" in chunk["excerpt"] and "补办" in chunk["excerpt"]:
                    return {
                        "request_id": req["request_id"],
                        "status": "ANSWERED",
                        "answer": chunk["excerpt"],
                        "citations": [dict(chunk)],
                    }
        return {
            "request_id": req["request_id"],
            "status": "NO_EVIDENCE",
            "answer": "暂无相关依据",
            "citations": [],
        }


def _run_alembic_upgrade(db_url: str) -> None:
    env = os.environ.copy()
    env["DATABASE_URL"] = db_url
    completed = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, (
        f"alembic upgrade head failed:\nSTDOUT:\n{completed.stdout}\nSTDERR:\n{completed.stderr}"
    )


@pytest.fixture()
def isolated_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """通过真实 Alembic 迁移构建独立空库，模拟空库启动与重启读回。"""
    db_file = tmp_path / "v0_backend_test.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    reset_engine()
    _run_alembic_upgrade(db_url)

    session_factory = get_session_factory()
    with session_factory() as db:
        seed_synthetic_data(
            db,
            seed_password="TestPassword#2026",
            password_hasher=_fake_hash_password,
        )
        alice = db.execute(
            select(User).where(User.username == SEED_USERNAME)
        ).scalar_one()
        bob = User(
            username="student_bob",
            display_name="Bob",
            password_hash=_fake_hash_password("BobPassword#2026"),
        )
        db.add(bob)
        db.commit()
        alice_id, bob_id = alice.id, bob.id

    yield {
        "db_url": db_url,
        "db_file": db_file,
        "alice_id": alice_id,
        "bob_id": bob_id,
    }
    reset_engine()


def _build_test_client(ai_service: StubAIService) -> tuple[TestClient, Any]:
    """构建带测试替身鉴权与 CSRF 的 TestClient，用请求头 X-Test-User / X-CSRF-Token 驱动。"""
    app = create_app()

    def _stub_current_user(request: Request) -> User:
        username = request.headers.get("X-Test-User")
        if not username:
            raise AppError(401, "AUTH_REQUIRED", "请先登录")
        with get_session_factory()() as db:
            user = db.execute(
                select(User).where(User.username == username)
            ).scalar_one_or_none()
        if user is None:
            raise AppError(401, "AUTH_REQUIRED", "请先登录")
        return user

    def _stub_verify_csrf(request: Request) -> bool:
        if request.headers.get("X-CSRF-Token") != "valid-csrf-token":
            raise AppError(403, "CSRF_INVALID", "CSRF 校验失败")
        return True

    app.dependency_overrides[get_current_user] = _stub_current_user
    app.dependency_overrides[verify_csrf] = _stub_verify_csrf
    app.dependency_overrides[get_ai_service] = lambda: ai_service
    return TestClient(app), app


def test_seed_idempotency_and_password_preservation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """空库迁移后初始化两次：不重复插入，且绝不重置已有用户密码。"""
    db_file = tmp_path / "seed_test.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    reset_engine()
    _run_alembic_upgrade(db_url)

    session_factory = get_session_factory()
    with session_factory() as db:
        with pytest.raises(ValueError):
            seed_synthetic_data(db, seed_password="", password_hasher=_fake_hash_password)
        with pytest.raises(ValueError):
            seed_synthetic_data(
                db,
                seed_password="CHANGE_ME_BEFORE_RUN",
                password_hasher=_fake_hash_password,
            )

        first = seed_synthetic_data(
            db,
            seed_password="InitialPassword#1",
            password_hasher=_fake_hash_password,
        )
        assert first == {
            "user_created": True,
            "document_created": True,
            "chunk_created": True,
        }

        second = seed_synthetic_data(
            db,
            seed_password="ChangedPassword#2",
            password_hasher=_fake_hash_password,
        )
        assert second == {
            "user_created": False,
            "document_created": False,
            "chunk_created": False,
        }

        user_count = db.execute(select(func.count(User.id))).scalar_one()
        doc_count = db.execute(select(func.count(KnowledgeDocument.id))).scalar_one()
        chunk_count = db.execute(select(func.count(KnowledgeChunk.id))).scalar_one()
        assert user_count == 1
        assert doc_count == 1
        assert chunk_count == 1

        alice = db.execute(
            select(User).where(User.username == SEED_USERNAME)
        ).scalar_one()
        assert alice.password_hash == _fake_hash_password("InitialPassword#1")

    reset_engine()


def test_shared_user_session_model_compatible_with_role_c(isolated_db) -> None:
    """核验 UserSession 允许不传 id（由模型自动生成）且支持匿名与登录态会话。"""
    with get_session_factory()() as db:
        anon = UserSession(
            session_token_hash="a" * 64,
            csrf_token="b" * 64,
            user_id=None,
            expires_at=utc_now() + timedelta(hours=2),
            revoked_at=None,
        )
        db.add(anon)
        db.commit()
        assert isinstance(anon.id, str) and len(anon.id) > 0

        authed = UserSession(
            session_token_hash="c" * 64,
            csrf_token="d" * 64,
            user_id=isolated_db["alice_id"],
            expires_at=utc_now() + timedelta(hours=2),
            revoked_at=None,
        )
        db.add(authed)
        db.commit()
        assert authed.user_id == isolated_db["alice_id"]


def test_health_ok_and_failure_hides_dsn(
    isolated_db, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """健康检查正常返回 200 ok；数据库异常时返回 database_ready=false 且不泄露连接串。"""
    client = TestClient(create_app())
    ok_resp = client.get("/api/health")
    assert ok_resp.status_code == 200
    assert ok_resp.json() == {"status": "ok", "database_ready": True}

    secret_pw = "SUPER_SECRET_DB_PASS_987654"
    monkeypatch.setenv(
        "DATABASE_URL",
        f"mysql+pymysql://root:{secret_pw}@127.0.0.1:1/nonexistent_db?charset=utf8mb4",
    )
    reset_engine()

    with caplog.at_level(logging.WARNING):
        fail_resp = client.get("/api/health")

    assert fail_resp.status_code == 503
    assert fail_resp.json() == {"status": "degraded", "database_ready": False}
    assert secret_pw not in fail_resp.text
    assert secret_pw not in caplog.text


def test_full_conversation_flow_idempotency_conflict_and_restart_readback(
    isolated_db,
) -> None:
    """验证创建会话、命中问答、无依据问答、重放防重、冲突 409、归属隔离及重启读回。"""
    ai = StubAIService()
    client, _ = _build_test_client(ai)
    alice_headers = {
        "X-Test-User": "student_alice",
        "X-CSRF-Token": "valid-csrf-token",
    }
    bob_headers = {
        "X-Test-User": "student_bob",
        "X-CSRF-Token": "valid-csrf-token",
    }

    # 未登录与缺 CSRF 拦截
    assert client.post("/api/conversations", json={}).status_code == 401
    assert (
        client.post(
            "/api/conversations",
            json={},
            headers={"X-Test-User": "student_alice"},
        ).status_code
        == 403
    )

    # 禁止从请求体伪造 user_id
    spoof = client.post(
        "/api/conversations",
        json={"user_id": isolated_db["bob_id"]},
        headers=alice_headers,
    )
    assert spoof.status_code == 422
    assert spoof.json()["error"]["code"] == "VALIDATION_ERROR"

    # 创建会话
    created = client.post("/api/conversations", json={}, headers=alice_headers)
    assert created.status_code == 201
    conv_body = created.json()
    conv_id = conv_body["id"]
    assert isinstance(conv_id, str) and conv_id
    assert isinstance(conv_body["title"], str) and conv_body["title"]

    # 第一轮：命中校园卡补办指南
    turn1_resp = client.post(
        f"/api/conversations/{conv_id}/messages",
        json={"request_id": "req-1", "question": "校园卡在哪里补办？"},
        headers=alice_headers,
    )
    assert turn1_resp.status_code == 200
    turn1 = turn1_resp.json()
    assert turn1["question"] == "校园卡在哪里补办？"
    assert turn1["status"] == "ANSWERED"
    assert turn1["answer"] == SEED_CHUNK_EXCERPT
    assert turn1["citations"] == [
        {
            "knowledge_id": SEED_KNOWLEDGE_ID,
            "version": 1,
            "chunk_id": SEED_CHUNK_ID,
            "title": SEED_KNOWLEDGE_TITLE,
            "source": SEED_KNOWLEDGE_SOURCE,
            "excerpt": SEED_CHUNK_EXCERPT,
        }
    ]
    assert len(ai.calls) == 1

    # 幂等重放：同用户同会话同 request_id 同问题 -> 返回原记录且不二次调用 D、不新增行
    replay_resp = client.post(
        f"/api/conversations/{conv_id}/messages",
        json={"request_id": "req-1", "question": "校园卡在哪里补办？"},
        headers=alice_headers,
    )
    assert replay_resp.status_code == 200
    assert replay_resp.json() == turn1
    assert len(ai.calls) == 1

    # 同 request_id 不同问题 -> 409 CONFLICT
    conflict_resp = client.post(
        f"/api/conversations/{conv_id}/messages",
        json={"request_id": "req-1", "question": "食堂几点关门？"},
        headers=alice_headers,
    )
    assert conflict_resp.status_code == 409
    assert conflict_resp.json()["error"]["code"] == "CONFLICT"

    # 第二轮：无关问题 -> 200 NO_EVIDENCE
    turn2_resp = client.post(
        f"/api/conversations/{conv_id}/messages",
        json={"request_id": "req-2", "question": "图书馆几点关门？"},
        headers=alice_headers,
    )
    assert turn2_resp.status_code == 200
    turn2 = turn2_resp.json()
    assert turn2["status"] == "NO_EVIDENCE"
    assert turn2["answer"] == "暂无相关依据"
    assert turn2["citations"] == []

    # 校验跨用户访问被拒绝（GET 与 POST 均为 403 FORBIDDEN）
    bob_get = client.get(
        f"/api/conversations/{conv_id}",
        headers={"X-Test-User": "student_bob"},
    )
    assert bob_get.status_code == 403
    assert bob_get.json()["error"]["code"] == "FORBIDDEN"

    bob_post = client.post(
        f"/api/conversations/{conv_id}/messages",
        json={"request_id": "req-bob", "question": "校园卡在哪里补办？"},
        headers=bob_headers,
    )
    assert bob_post.status_code == 403
    assert bob_post.json()["error"]["code"] == "FORBIDDEN"

    # 不存在的会话 -> 404 NOT_FOUND
    missing = client.get(
        "/api/conversations/conv_does_not_exist",
        headers={"X-Test-User": "student_alice"},
    )
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "NOT_FOUND"

    # 模拟重启后端（释放连接池并重建 FastAPI 应用）后读回会话详情
    reset_engine()
    restarted_client, _ = _build_test_client(StubAIService())
    detail_resp = restarted_client.get(
        f"/api/conversations/{conv_id}",
        headers={"X-Test-User": "student_alice"},
    )
    assert detail_resp.status_code == 200
    detail = detail_resp.json()
    assert detail["id"] == conv_id
    assert detail["title"] == conv_body["title"]
    assert detail["turns"] == [turn1, turn2]

    with get_session_factory()() as db:
        turn_count = db.execute(select(func.count(ConversationTurn.id))).scalar_one()
        assert turn_count == 2


def test_only_public_published_active_chunks_sent_to_ai(isolated_db) -> None:
    """只把公开、已发布、启用且版本一致的切片传给 D，过滤草稿、内部与停用切片。"""
    with get_session_factory()() as db:
        db.add_all(
            [
                KnowledgeDocument(
                    id="doc_private",
                    version=1,
                    title="内部流程",
                    source="内部",
                    visibility="INTERNAL",
                    status="PUBLISHED",
                ),
                KnowledgeDocument(
                    id="doc_draft",
                    version=1,
                    title="草稿指南",
                    source="草稿",
                    visibility="PUBLIC",
                    status="DRAFT",
                ),
            ]
        )
        db.flush()
        db.add_all(
            [
                KnowledgeChunk(
                    id="chunk_private",
                    knowledge_id="doc_private",
                    version=1,
                    chunk_index=0,
                    excerpt="内部资料不应传给学生问答。",
                    is_active=True,
                ),
                KnowledgeChunk(
                    id="chunk_draft",
                    knowledge_id="doc_draft",
                    version=1,
                    chunk_index=0,
                    excerpt="草稿资料不应传给学生问答。",
                    is_active=True,
                ),
                KnowledgeChunk(
                    id="card_inactive",
                    knowledge_id=SEED_KNOWLEDGE_ID,
                    version=1,
                    chunk_index=1,
                    excerpt="已停用的旧窗口说明。",
                    is_active=False,
                ),
                KnowledgeChunk(
                    id="card_old_version",
                    knowledge_id=SEED_KNOWLEDGE_ID,
                    version=99,
                    chunk_index=2,
                    excerpt="版本不一致的切片。",
                    is_active=True,
                ),
            ]
        )
        db.commit()

    ai = StubAIService()
    client, _ = _build_test_client(ai)
    headers = {"X-Test-User": "student_alice", "X-CSRF-Token": "valid-csrf-token"}
    conv_id = client.post("/api/conversations", json={}, headers=headers).json()["id"]

    resp = client.post(
        f"/api/conversations/{conv_id}/messages",
        json={"request_id": "req-filter", "question": "校园卡在哪里补办？"},
        headers=headers,
    )
    assert resp.status_code == 200
    assert len(ai.calls) == 1
    sent_chunk_ids = [c["chunk_id"] for c in ai.calls[0]["chunks"]]
    assert sent_chunk_ids == [SEED_CHUNK_ID]


def test_validation_errors_and_invalid_ai_citations_leave_no_partial_rows(
    isolated_db, monkeypatch: pytest.MonkeyPatch
) -> None:
    """非法输入、D 幻觉引用、D 抛错或提交失败时回滚，绝不留下半条记录。"""
    headers = {"X-Test-User": "student_alice", "X-CSRF-Token": "valid-csrf-token"}

    ai_ok = StubAIService()
    client, _ = _build_test_client(ai_ok)
    conv_id = client.post("/api/conversations", json={}, headers=headers).json()["id"]

    # 空白问题与超长问题 -> 422 VALIDATION_ERROR
    for bad_payload in (
        {"request_id": "req-empty", "question": "   "},
        {"request_id": "req-long", "question": "问" * 2001},
        {"request_id": "   ", "question": "校园卡在哪里补办？"},
    ):
        resp = client.post(
            f"/api/conversations/{conv_id}/messages",
            json=bad_payload,
            headers=headers,
        )
        assert resp.status_code == 422
        assert resp.json()["error"]["code"] == "VALIDATION_ERROR"

    # D 返回不在传入集合内的伪造引用 -> 502 AI_INVALID_RESPONSE，不写库
    def forged_citation(req: dict[str, Any]) -> dict[str, Any]:
        return {
            "request_id": req["request_id"],
            "status": "ANSWERED",
            "answer": "虚构窗口",
            "citations": [
                {
                    "knowledge_id": "forged_doc",
                    "version": 1,
                    "chunk_id": "forged_chunk",
                    "title": "虚构指南",
                    "source": "未知",
                    "excerpt": "虚构窗口",
                }
            ],
        }

    bad_client, _ = _build_test_client(StubAIService(handler=forged_citation))
    forged_resp = bad_client.post(
        f"/api/conversations/{conv_id}/messages",
        json={"request_id": "req-forged", "question": "校园卡在哪里补办？"},
        headers=headers,
    )
    assert forged_resp.status_code == 502
    assert forged_resp.json()["error"]["code"] == "AI_INVALID_RESPONSE"

    # D 返回 NO_EVIDENCE 但夹带引用 -> 502 AI_INVALID_RESPONSE
    def inconsistent_no_evidence(req: dict[str, Any]) -> dict[str, Any]:
        return {
            "request_id": req["request_id"],
            "status": "NO_EVIDENCE",
            "answer": "暂无相关依据",
            "citations": [dict(req["chunks"][0])],
        }

    bad_client2, _ = _build_test_client(StubAIService(handler=inconsistent_no_evidence))
    inconsistent_resp = bad_client2.post(
        f"/api/conversations/{conv_id}/messages",
        json={"request_id": "req-inconsistent", "question": "图书馆几点关门？"},
        headers=headers,
    )
    assert inconsistent_resp.status_code == 502

    # D 抛出异常 -> 502 AI_SERVICE_ERROR
    def raising_ai(_req: dict[str, Any]) -> dict[str, Any]:
        raise RuntimeError("boom")

    crash_client, _ = _build_test_client(StubAIService(handler=raising_ai))
    crash_resp = crash_client.post(
        f"/api/conversations/{conv_id}/messages",
        json={"request_id": "req-crash", "question": "校园卡在哪里补办？"},
        headers=headers,
    )
    assert crash_resp.status_code == 502
    assert crash_resp.json()["error"]["code"] == "AI_SERVICE_ERROR"

    # 数据库提交异常 -> 500 DATABASE_ERROR 并回滚
    from sqlalchemy.orm import Session

    orig_commit = Session.commit

    def fail_commit(self):
        raise SQLAlchemyError("simulated commit failure")

    monkeypatch.setattr(Session, "commit", fail_commit)
    db_err_resp = client.post(
        f"/api/conversations/{conv_id}/messages",
        json={"request_id": "req-dberr", "question": "校园卡在哪里补办？"},
        headers=headers,
    )
    monkeypatch.setattr(Session, "commit", orig_commit)
    assert db_err_resp.status_code == 500
    assert db_err_resp.json()["error"]["code"] == "DATABASE_ERROR"

    # 核对数据库中未留下任何半条记录
    with get_session_factory()() as db:
        turn_count = db.execute(select(func.count(ConversationTurn.id))).scalar_one()
        conv_count = db.execute(select(func.count(Conversation.id))).scalar_one()
        assert conv_count == 1
        assert turn_count == 0
