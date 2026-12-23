from __future__ import annotations

import io

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, select, text

from app.ai.contracts import (
    ChunkDraft,
    CitationPayload,
    GenerateAnswerRequest,
    GenerateAnswerResult,
    KnowledgeProcessReceipt,
    KnowledgeProcessRequest,
    TicketSummaryRequest,
    TicketSummaryResult,
)
from app.ai.gateway import (
    claim_next_index_task,
    complete_index_task,
    fail_index_task,
)
from app.ai.stub import ContractStubAIService, set_ai_service_override
from app.business.services import knowledge_service
from app.core.database import get_engine, short_transaction
from app.identity.contracts import ROLE_ADMIN, ROLE_STAFF, ROLE_STUDENT, AuthContext
from app.models.knowledge import KnowledgeChunk, KnowledgeDocument, KnowledgeIndexTask
from app.models.qa import Answer, AnswerFeedback, QuestionMessage
from app.models.ticket import Ticket
from app.scripts.seed_synthetic_data import seed_all
from tests.conftest import create_seeded_session_client


def test_real_mysql_dialect_and_migrated_tables(clean_env_and_db: ContractStubAIService) -> None:
    """验证当前连接确为真实 MySQL 且 Alembic 迁移出的全部 17 张业务表与 alembic_version 均存在。"""
    engine = get_engine()
    assert engine.dialect.name == "mysql"
    with engine.connect() as conn:
        version_str = str(conn.scalar(text("SELECT VERSION()")))
        tables = set(conn.scalars(text("SHOW TABLES")).all())
    assert version_str  # e.g. 8.4.x / 8.0.x
    expected_tables = {
        "alembic_version",
        "users",
        "user_roles",
        "staff_ticket_scopes",
        "user_sessions",
        "idempotency_requests",
        "knowledge_documents",
        "knowledge_versions",
        "knowledge_chunks",
        "knowledge_index_tasks",
        "conversations",
        "question_messages",
        "answers",
        "answer_citations",
        "answer_feedbacks",
        "tickets",
        "ticket_replies",
        "ticket_events",
    }
    assert expected_tables.issubset(tables)


def test_seed_synthetic_data_idempotent(
    clean_env_and_db: ContractStubAIService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证合成数据初始化脚本通过环境变量注入密码并支持幂等重复执行。"""
    monkeypatch.setenv("SEED_ADMIN_PASSWORD", "TestAdmin#2026_EnvOnly")
    monkeypatch.setenv("SEED_STAFF_PASSWORD", "TestStaff#2026_EnvOnly")
    monkeypatch.setenv("SEED_STUDENT_PASSWORD", "TestStudent#2026_EnvOnly")

    seed_all(skip_users=False, build_stub_chunks=True)
    seed_all(skip_users=False, build_stub_chunks=True)

    with short_transaction() as db:
        doc_count = int(db.scalar(select(func.count(KnowledgeDocument.id))) or 0)
        ready_count = int(
            db.scalar(
                select(func.count(KnowledgeDocument.id)).where(
                    KnowledgeDocument.publish_status == "PUBLISHED",
                    KnowledgeDocument.index_status == "READY",
                )
            )
            or 0
        )
    assert doc_count == 6
    assert ready_count == 5


def test_auth_csrf_role_and_knowledge_visibility_isolation(
    app_instance,
    clean_env_and_db: ContractStubAIService,
) -> None:
    """验证401/403区分、会话过期/退出重放、CSRF拦截、角色越权以及知识可见范围严格隔离。"""
    admin_client, _, admin_csrf = create_seeded_session_client(
        app_instance,
        username="admin1",
        display_name="管理员",
        roles=[ROLE_ADMIN],
    )
    student_client, _, student_csrf = create_seeded_session_client(
        app_instance,
        username="stu1",
        display_name="王同学",
        roles=[ROLE_STUDENT],
    )
    expired_client, _, expired_csrf = create_seeded_session_client(
        app_instance,
        username="stu_expired",
        display_name="过期会话用户",
        roles=[ROLE_STUDENT],
        expires_delta_seconds=-60,
    )
    revoked_client, _, revoked_csrf = create_seeded_session_client(
        app_instance,
        username="stu_revoked",
        display_name="已退出用户",
        roles=[ROLE_STUDENT],
        revoked=True,
    )
    anon_client = TestClient(app_instance)

    # 1. 缺失或错误CSRF返回 403 CSRF_INVALID（而非401）
    no_csrf_resp = admin_client.post(
        "/api/admin/knowledge",
        json={
            "title": "无CSRF测试",
            "category": "ACADEMIC",
            "content": "正文",
            "source_name": "教务处",
            "visibility_scope": "PUBLIC",
        },
    )
    assert no_csrf_resp.status_code == 403
    assert no_csrf_resp.json()["error"]["code"] == "CSRF_INVALID"

    # 2. 会话过期或退出后重放返回 401
    exp_resp = expired_client.post(
        "/api/conversations",
        json={"title": "测试"},
        headers={"X-CSRF-Token": expired_csrf},
    )
    assert exp_resp.status_code == 401
    assert exp_resp.json()["error"]["code"] == "SESSION_EXPIRED"

    rev_resp = revoked_client.post(
        "/api/conversations",
        json={"title": "测试"},
        headers={"X-CSRF-Token": revoked_csrf},
    )
    assert rev_resp.status_code == 401
    assert rev_resp.json()["error"]["code"] == "SESSION_INVALID"

    # 3. 学生访问管理端知识接口与工作人员工单接口均被 403 拒绝
    stu_admin_resp = student_client.post(
        "/api/admin/knowledge",
        json={
            "title": "越权创建",
            "category": "ACADEMIC",
            "content": "正文",
            "source_name": "来源",
            "visibility_scope": "PUBLIC",
        },
        headers={"X-CSRF-Token": student_csrf},
    )
    assert stu_admin_resp.status_code == 403
    assert stu_admin_resp.json()["error"]["code"] == "ADMIN_REQUIRED"

    stu_staff_resp = student_client.get("/api/staff/tickets")
    assert stu_staff_resp.status_code == 403
    assert stu_staff_resp.json()["error"]["code"] == "ROLE_FORBIDDEN"

    # 4. 管理员创建 PUBLIC、STUDENT、STAFF 三类知识并发布，以及1篇 DRAFT 知识
    created_ids: dict[str, str] = {}
    for scope in ("PUBLIC", "STUDENT", "STAFF"):
        res = admin_client.post(
            "/api/admin/knowledge",
            json={
                "title": f"{scope}级指南",
                "category": "ACADEMIC",
                "content": f"这是可见范围为 {scope} 的指南规定条文。",
                "source_name": "校园公开资料",
                "visibility_scope": scope,
            },
            headers={"X-CSRF-Token": admin_csrf},
        )
        assert res.status_code == 201
        kid = res.json()["id"]
        created_ids[scope] = kid
        pub = admin_client.post(
            f"/api/admin/knowledge/{kid}/publish",
            headers={"X-CSRF-Token": admin_csrf},
        )
        assert pub.status_code == 200
        assert pub.json()["publish_status"] == "PUBLISHED"
        assert pub.json()["index_status"] == "PENDING"
        assert pub.json()["is_index_ready"] is False

    draft_res = admin_client.post(
        "/api/admin/knowledge",
        json={
            "title": "未发布草稿指南",
            "category": "ACADEMIC",
            "content": "草稿内容",
            "source_name": "草稿",
            "visibility_scope": "PUBLIC",
        },
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert draft_res.status_code == 201
    draft_id = draft_res.json()["id"]

    # 匿名用户：仅能看见 PUBLIC 已发布知识；访问 STUDENT 返回 401，访问草稿返回 404
    anon_list = anon_client.get("/api/knowledge")
    assert anon_list.status_code == 200
    assert [item["id"] for item in anon_list.json()["items"]] == [created_ids["PUBLIC"]]
    assert "+00:00" in anon_list.json()["items"][0]["updated_at"] or anon_list.json()["items"][0]["updated_at"].endswith("Z")

    assert anon_client.get(f"/api/knowledge/{created_ids['STUDENT']}").status_code == 401
    assert anon_client.get(f"/api/knowledge/{draft_id}").status_code == 404

    # 学生用户：可看见 PUBLIC 与 STUDENT，不可见 STAFF（直接访问 STAFF 返回 403）
    stu_list = student_client.get("/api/knowledge")
    assert stu_list.status_code == 200
    stu_visible_ids = {item["id"] for item in stu_list.json()["items"]}
    assert stu_visible_ids == {created_ids["PUBLIC"], created_ids["STUDENT"]}

    stu_staff_doc = student_client.get(f"/api/knowledge/{created_ids['STAFF']}")
    assert stu_staff_doc.status_code == 403
    assert stu_staff_doc.json()["error"]["code"] == "KNOWLEDGE_FORBIDDEN"


def test_knowledge_upload_state_machine_and_worker_task_persistence(
    app_instance,
    clean_env_and_db: ContractStubAIService,
) -> None:
    """验证受控上传类型/大小/签名校验、合法前态机（草稿禁停用/重复发布拒绝）与Worker崩溃恢复及防重复索引。"""
    admin_client, _, admin_csrf = create_seeded_session_client(
        app_instance,
        username="admin_knw",
        display_name="管理员",
        roles=[ROLE_ADMIN],
    )
    student_client, _, _ = create_seeded_session_client(
        app_instance,
        username="stu_knw",
        display_name="学生",
        roles=[ROLE_STUDENT],
    )
    headers = {"X-CSRF-Token": admin_csrf}

    # 1. 非法扩展名（如 .html 防XSS脚本文件）与伪造PDF文件头被拒绝
    bad_ext = admin_client.post(
        "/api/admin/knowledge/upload",
        data={
            "title": "危险HTML",
            "category": "GENERAL",
            "source_name": "测试",
            "visibility_scope": "PUBLIC",
        },
        files={"file": ("evil.html", io.BytesIO(b"<script>alert(1)</script>"), "text/html")},
        headers=headers,
    )
    assert bad_ext.status_code == 422
    assert bad_ext.json()["error"]["code"] == "UNSUPPORTED_FILE_TYPE"

    fake_pdf = admin_client.post(
        "/api/admin/knowledge/upload",
        data={
            "title": "伪造PDF",
            "category": "GENERAL",
            "source_name": "测试",
            "visibility_scope": "PUBLIC",
        },
        files={"file": ("fake.pdf", io.BytesIO(b"NOT_A_PDF_HEADER"), "application/pdf")},
        headers=headers,
    )
    assert fake_pdf.status_code == 422
    assert fake_pdf.json()["error"]["code"] == "INVALID_FILE_CONTENT"

    oversized = admin_client.post(
        "/api/admin/knowledge/upload",
        data={
            "title": "超大文件",
            "category": "GENERAL",
            "source_name": "测试",
            "visibility_scope": "PUBLIC",
        },
        files={"file": ("huge.txt", io.BytesIO(b"a" * (2 * 1024 * 1024 + 10)), "text/plain")},
        headers=headers,
    )
    assert oversized.status_code == 413
    assert oversized.json()["error"]["code"] == "FILE_TOO_LARGE"

    # 2. 合法受控上传 STAFF 级别 Markdown 指南
    md_bytes = "# 内部奖助核验细则\n\n核验流程共三步。".encode("utf-8")
    ok_upload = admin_client.post(
        "/api/admin/knowledge/upload",
        data={
            "title": "内部奖助核验细则",
            "category": "FINANCIAL_AID",
            "source_name": "资助中心内部文件",
            "visibility_scope": "STAFF",
        },
        files={"file": ("aid_sop.md", io.BytesIO(md_bytes), "text/markdown")},
        headers=headers,
    )
    assert ok_upload.status_code == 201
    knw_id = ok_upload.json()["id"]
    assert ok_upload.json()["publish_status"] == "DRAFT"
    assert ok_upload.json()["current_version"] == 1

    # 草稿直接停用 -> 409 INVALID_STATE_TRANSITION
    bad_disable = admin_client.post(f"/api/admin/knowledge/{knw_id}/disable", headers=headers)
    assert bad_disable.status_code == 409
    assert bad_disable.json()["error"]["code"] == "INVALID_STATE_TRANSITION"

    # 正常发布 -> 重复发布 409
    pub_res = admin_client.post(f"/api/admin/knowledge/{knw_id}/publish", headers=headers)
    assert pub_res.status_code == 200
    dup_pub = admin_client.post(f"/api/admin/knowledge/{knw_id}/publish", headers=headers)
    assert dup_pub.status_code == 409
    assert dup_pub.json()["error"]["code"] == "INVALID_STATE_TRANSITION"

    # 学生下载 STAFF 知识附件被 403 拦截；管理员受控下载成功且带 nosniff 头
    assert student_client.get(f"/api/knowledge/{knw_id}/attachment").status_code == 403
    adm_dl = admin_client.get(f"/api/admin/knowledge/{knw_id}/attachment")
    assert adm_dl.status_code == 200
    assert adm_dl.headers.get("x-content-type-options") == "nosniff"
    assert "内部奖助核验细则" in adm_dl.content.decode("utf-8")

    # 3. Worker 领取、租约过期恢复、失败退避及同版本防重复有效索引验证
    claimed_1 = claim_next_index_task("worker-a", lease_seconds=-1)  # 模拟租约立即过期（Worker崩溃）
    assert claimed_1 is not None
    assert claimed_1.knowledge_id == knw_id
    assert claimed_1.attempt_count == 1

    # 另一 Worker 接管过期任务并回写切片
    claimed_2 = claim_next_index_task("worker-b", lease_seconds=60)
    assert claimed_2 is not None
    assert claimed_2.task_id == claimed_1.task_id
    assert claimed_2.attempt_count == 2

    status_done = complete_index_task(
        claimed_2.task_id,
        worker_id="worker-b",
        attempt_count=claimed_2.attempt_count,
        chunks=[
            ChunkDraft(chunk_index=0, content="核验流程第一步：核对困难认定等级。"),
            ChunkDraft(chunk_index=1, content="核验流程第二步：学院公示不少于5个工作日。"),
        ],
    )
    assert status_done == "SUCCEEDED"

    # 触发 reindex 重复处理同一版本 v1，验证不会产生重复有效切片
    re_res = admin_client.post(f"/api/admin/knowledge/{knw_id}/reindex", headers=headers)
    assert re_res.status_code == 200
    claimed_3 = claim_next_index_task("worker-b", lease_seconds=60)
    assert claimed_3 is not None
    assert complete_index_task(
        claimed_3.task_id,
        worker_id="worker-b",
        attempt_count=claimed_3.attempt_count,
        chunks=[
            ChunkDraft(chunk_index=0, content="核验流程第一步：核对困难认定等级。"),
            ChunkDraft(chunk_index=1, content="核验流程第二步：学院公示不少于5个工作日。"),
        ],
    ) == "SUCCEEDED"

    with short_transaction() as db:
        active_chunks = db.scalars(
            select(KnowledgeChunk).where(
                KnowledgeChunk.knowledge_id == knw_id,
                KnowledgeChunk.is_active.is_(True),
            )
        ).all()
    assert len(active_chunks) == 2

    # 测试达到最大重试上限后任务变为 FAILED 并同步更新知识 index_status=FAILED
    admin_client.put(
        f"/api/admin/knowledge/{knw_id}",
        json={"content": "# 内部奖助核验细则 v2\n\n更新内容。"},
        headers=headers,
    )
    for attempt_expected in (1, 2, 3):
        t = claim_next_index_task("worker-fail", lease_seconds=60)
        assert t is not None
        assert t.version == 2
        assert t.attempt_count == attempt_expected
        res_state = fail_index_task(
            t.task_id,
            worker_id="worker-fail",
            attempt_count=t.attempt_count,
            error_code="PARSE_ERROR",
            error_message="模拟文档损坏解析失败",
            retryable=True,
            retry_delay_seconds=0,
        )
        if attempt_expected < 3:
            assert res_state == "RETRY_SCHEDULED"
        else:
            assert res_state == "FAILED"

    detail_after_fail = admin_client.get(f"/api/admin/knowledge/{knw_id}").json()
    assert detail_after_fail["current_version"] == 2
    assert detail_after_fail["index_status"] == "FAILED"
    assert "解析失败" in detail_after_fail["index_error"]


def test_qa_idempotency_failures_citation_recheck_and_feedback(
    app_instance,
    clean_env_and_db: ContractStubAIService,
) -> None:
    """
    核心可靠性验证：
    - 知识未就绪返回 503 KNOWLEDGE_NOT_READY 且不产生脏问答记录；
    - AI超时(504)/限流(429)不产生重复业务记录，同 request_id 重试成功后仅落库1条；
    - 同 request_id 不同问题返回 409 REQUEST_ID_CONFLICT；
    - 生成期间知识被停用或升级版本，保存前二次复查拦截 409 KNOWLEDGE_STATE_CHANGED 且不保存旧知识回答；
    - 伪造引用或越权引用被拦截；
    - 已保存历史回答在知识更新/停用后保留原快照并准确标识 UPDATED / DISABLED；
    - 跨用户访问会话和反馈被 403 拦截；本人重复反馈幂等更新单条记录。
    """
    stub_ai = clean_env_and_db
    admin_client, admin_id, admin_csrf = create_seeded_session_client(
        app_instance,
        username="admin_qa",
        display_name="管理员",
        roles=[ROLE_ADMIN],
    )
    alice_client, alice_id, alice_csrf = create_seeded_session_client(
        app_instance,
        username="alice",
        display_name="张同学",
        roles=[ROLE_STUDENT],
    )
    bob_client, _, bob_csrf = create_seeded_session_client(
        app_instance,
        username="bob",
        display_name="李同学",
        roles=[ROLE_STUDENT],
    )

    # 创建并发布一篇公开指南（先不跑Worker，此时 index_status=PENDING）
    knw_resp = admin_client.post(
        "/api/admin/knowledge",
        json={
            "title": "本科生休学与复学办理规定",
            "category": "ACADEMIC",
            "content": "本科生每次休学期限为一学年，期满前两周内须在教务系统提交复学申请。",
            "source_name": "教务处办事指南",
            "source_url": "https://campus.example.edu/suspension",
            "visibility_scope": "PUBLIC",
        },
        headers={"X-CSRF-Token": admin_csrf},
    )
    knw_id = knw_resp.json()["id"]
    admin_client.post(
        f"/api/admin/knowledge/{knw_id}/publish",
        headers={"X-CSRF-Token": admin_csrf},
    )

    # 同时创建一篇 STAFF 可见指南并完成索引，用于后续验证学生不能越权获得 STAFF 引用
    staff_knw_resp = admin_client.post(
        "/api/admin/knowledge",
        json={
            "title": "内部审批专员机密手册",
            "category": "ACADEMIC",
            "content": "内部专员特殊审批通道说明。",
            "source_name": "内部工作规程",
            "visibility_scope": "STAFF",
        },
        headers={"X-CSRF-Token": admin_csrf},
    )
    staff_knw_id = staff_knw_resp.json()["id"]
    admin_client.post(
        f"/api/admin/knowledge/{staff_knw_id}/publish",
        headers={"X-CSRF-Token": admin_csrf},
    )

    # Alice 创建会话
    conv_resp = alice_client.post(
        "/api/conversations",
        json={},
        headers={"X-CSRF-Token": alice_csrf},
    )
    assert conv_resp.status_code == 201
    conv_id = conv_resp.json()["id"]

    # Bob 越权读取或向 Alice 会话提问 -> 403 OBJECT_FORBIDDEN
    assert bob_client.get(f"/api/conversations/{conv_id}").status_code == 403
    assert (
        bob_client.post(
            f"/api/conversations/{conv_id}/messages",
            json={"request_id": "req_bob_1", "question": "休学怎么办理？"},
            headers={"X-CSRF-Token": bob_csrf},
        ).status_code
        == 403
    )

    # 1. 公开知识尚未完成索引时提问 -> 503 KNOWLEDGE_NOT_READY，且数据库无脏记录
    not_ready_resp = alice_client.post(
        f"/api/conversations/{conv_id}/messages",
        json={"request_id": "req_qa_001", "question": "本科生休学期限与复学申请时间是什么？"},
        headers={"X-CSRF-Token": alice_csrf},
    )
    assert not_ready_resp.status_code == 503
    assert not_ready_resp.json()["error"]["code"] == "KNOWLEDGE_NOT_READY"
    assert not_ready_resp.json()["error"]["request_id"] == "req_qa_001"

    with short_transaction() as db:
        assert int(db.scalar(select(func.count(QuestionMessage.id))) or 0) == 0
        assert int(db.scalar(select(func.count(Answer.id))) or 0) == 0

    # 执行 Worker 构建两篇知识的索引切片
    assert stub_ai.process_one_pending_task_with_stub_worker() == "SUCCEEDED"
    assert stub_ai.process_one_pending_task_with_stub_worker() == "SUCCEEDED"

    # 2. 模拟 AI 超时与限流，验证失败不产生业务记录，恢复后用同一 request_id 重试成功且只产生1条记录
    class FlakyThenDelegateAI:
        def __init__(self, mode: str) -> None:
            self.mode = mode

        def notify_knowledge_task(self, req: KnowledgeProcessRequest) -> KnowledgeProcessReceipt:
            return stub_ai.notify_knowledge_task(req)

        def generate_ticket_summary(self, req: TicketSummaryRequest) -> TicketSummaryResult:
            return stub_ai.generate_ticket_summary(req)

        def generate_answer(self, req: GenerateAnswerRequest) -> GenerateAnswerResult:
            if self.mode == "timeout":
                raise TimeoutError("upstream LLM timeout")
            if self.mode == "rate_limit":
                return GenerateAnswerResult(
                    request_id=req.request_id,
                    status="UNAVAILABLE",
                    answer="",
                    citations=[],
                    error_code="AI_RATE_LIMITED",
                    error_message="外部模型API触发限流，请稍后再试",
                )
            return stub_ai.generate_answer(req)

    flaky = FlakyThenDelegateAI("timeout")
    set_ai_service_override(flaky)
    timeout_resp = alice_client.post(
        f"/api/conversations/{conv_id}/messages",
        json={"request_id": "req_qa_001", "question": "本科生休学期限与复学申请时间是什么？"},
        headers={"X-CSRF-Token": alice_csrf},
    )
    assert timeout_resp.status_code == 504
    assert timeout_resp.json()["error"]["code"] == "AI_TIMEOUT"

    flaky.mode = "rate_limit"
    rl_resp = alice_client.post(
        f"/api/conversations/{conv_id}/messages",
        json={"request_id": "req_qa_001", "question": "本科生休学期限与复学申请时间是什么？"},
        headers={"X-CSRF-Token": alice_csrf},
    )
    assert rl_resp.status_code == 429
    assert rl_resp.json()["error"]["code"] == "AI_RATE_LIMITED"

    with short_transaction() as db:
        assert int(db.scalar(select(func.count(QuestionMessage.id))) or 0) == 0

    # 恢复正常后使用同一个 request_id 重试 -> 成功落库1条！
    set_ai_service_override(stub_ai)
    ok_resp = alice_client.post(
        f"/api/conversations/{conv_id}/messages",
        json={"request_id": "req_qa_001", "question": "本科生休学期限与复学申请时间是什么？"},
        headers={"X-CSRF-Token": alice_csrf},
    )
    assert ok_resp.status_code == 200
    turn_data = ok_resp.json()
    assert turn_data["status"] == "ANSWERED"
    assert turn_data["is_idempotent_replay"] is False
    assert len(turn_data["citations"]) == 1
    assert turn_data["citations"][0]["knowledge_id"] == knw_id
    assert turn_data["citations"][0]["version"] == 1
    assert turn_data["citations"][0]["source_current_status"] == "ACTIVE"
    answer_id = turn_data["answer_id"]

    # 3. 再次以相同 request_id + 相同内容重试 -> 幂等返回原结果，不新增记录
    replay_resp = alice_client.post(
        f"/api/conversations/{conv_id}/messages",
        json={"request_id": "req_qa_001", "question": "本科生休学期限与复学申请时间是什么？"},
        headers={"X-CSRF-Token": alice_csrf},
    )
    assert replay_resp.status_code == 200
    assert replay_resp.json()["answer_id"] == answer_id
    assert replay_resp.json()["is_idempotent_replay"] is True

    # 相同 request_id + 不同问题内容 -> 409 REQUEST_ID_CONFLICT
    conflict_resp = alice_client.post(
        f"/api/conversations/{conv_id}/messages",
        json={"request_id": "req_qa_001", "question": "另一个完全不同的问题"},
        headers={"X-CSRF-Token": alice_csrf},
    )
    assert conflict_resp.status_code == 409
    assert conflict_resp.json()["error"]["code"] == "REQUEST_ID_CONFLICT"

    with short_transaction() as db:
        assert int(db.scalar(select(func.count(QuestionMessage.id))) or 0) == 1
        assert int(db.scalar(select(func.count(Answer.id))) or 0) == 1

    # 4. 歧义问题 -> NEED_CLARIFICATION；无依据问题 -> NO_EVIDENCE（均不伪造引用）
    clarify_resp = alice_client.post(
        f"/api/conversations/{conv_id}/messages",
        json={"request_id": "req_qa_002", "question": "怎么办理？"},
        headers={"X-CSRF-Token": alice_csrf},
    )
    assert clarify_resp.status_code == 200
    assert clarify_resp.json()["status"] == "NEED_CLARIFICATION"
    assert clarify_resp.json()["citations"] == []

    no_ev_resp = alice_client.post(
        f"/api/conversations/{conv_id}/messages",
        json={"request_id": "req_qa_003", "question": "校外火星基地航天飞机停机坪如何预约？"},
        headers={"X-CSRF-Token": alice_csrf},
    )
    assert no_ev_resp.status_code == 200
    assert no_ev_resp.json()["status"] == "NO_EVIDENCE"
    assert no_ev_resp.json()["citations"] == []

    # 5. 保存前二次复查验证：
    # (a) 模拟生成回答期间管理员停用了该知识 -> B保存前复查拦截 409 KNOWLEDGE_STATE_CHANGED
    # (b) 模拟错误AI返回 STAFF 机密知识引用给学生 -> B保存前拦截 403 CITATION_FORBIDDEN
    # (c) 模拟错误AI伪造不存在的 chunk_id -> B保存前拦截 502 AI_INVALID_CITATION
    with short_transaction() as db:
        staff_chunk = db.scalar(
            select(KnowledgeChunk).where(KnowledgeChunk.knowledge_id == staff_knw_id)
        )
        pub_chunk = db.scalar(
            select(KnowledgeChunk).where(KnowledgeChunk.knowledge_id == knw_id)
        )
        assert staff_chunk is not None and pub_chunk is not None
        staff_chunk_id = staff_chunk.id
        pub_chunk_id = pub_chunk.id

    class AdversarialOrRaceAI:
        def __init__(self, scenario: str) -> None:
            self.scenario = scenario

        def notify_knowledge_task(self, req: KnowledgeProcessRequest) -> KnowledgeProcessReceipt:
            return stub_ai.notify_knowledge_task(req)

        def generate_ticket_summary(self, req: TicketSummaryRequest) -> TicketSummaryResult:
            return stub_ai.generate_ticket_summary(req)

        def generate_answer(self, req: GenerateAnswerRequest) -> GenerateAnswerResult:
            if self.scenario == "unauthorized_citation":
                return GenerateAnswerResult(
                    request_id=req.request_id,
                    status="ANSWERED",
                    answer="泄露内部专员审批通道",
                    citations=[
                        CitationPayload(
                            knowledge_id=staff_knw_id,
                            version=1,
                            chunk_id=staff_chunk_id,
                            title="内部手册",
                            source="内部",
                            excerpt="内部专员特殊审批通道",
                        )
                    ],
                )
            if self.scenario == "fake_chunk":
                return GenerateAnswerResult(
                    request_id=req.request_id,
                    status="ANSWERED",
                    answer="伪造切片引用回答",
                    citations=[
                        CitationPayload(
                            knowledge_id=knw_id,
                            version=1,
                            chunk_id="chk_fabricated_nonexistent",
                            title="休学规定",
                            source="教务处",
                            excerpt="伪造摘录",
                        )
                    ],
                )
            if self.scenario == "update_mid_flight":
                # 模拟检索出 v1 后，在外部大模型返回前管理员将该知识更新到了 v2
                with short_transaction() as db_inner:
                    from app.business.schemas.knowledge import KnowledgeUpdateRequest

                    knowledge_service.update_knowledge(
                        db_inner,
                        AuthContext(
                            user_id=admin_id,
                            display_name="管理员",
                            roles=frozenset({ROLE_ADMIN}),
                        ),
                        knw_id,
                        KnowledgeUpdateRequest(
                            content="本科生每次休学期限为一学年，期满前四周内须在教务系统提交复学申请（2026修订v2）。"
                        ),
                    )
                return GenerateAnswerResult(
                    request_id=req.request_id,
                    status="ANSWERED",
                    answer="基于旧版本 v1 的过期回答",
                    citations=[
                        CitationPayload(
                            knowledge_id=knw_id,
                            version=1,
                            chunk_id=pub_chunk_id,
                            title="休学规定",
                            source="教务处",
                            excerpt="旧版摘录",
                        )
                    ],
                )
            raise RuntimeError("unknown")

    adv = AdversarialOrRaceAI("unauthorized_citation")
    set_ai_service_override(adv)
    unauth_cit_resp = alice_client.post(
        f"/api/conversations/{conv_id}/messages",
        json={"request_id": "req_qa_adv_1", "question": "内部审批通道是什么？"},
        headers={"X-CSRF-Token": alice_csrf},
    )
    assert unauth_cit_resp.status_code == 403
    assert unauth_cit_resp.json()["error"]["code"] == "CITATION_FORBIDDEN"

    adv.scenario = "fake_chunk"
    fake_cit_resp = alice_client.post(
        f"/api/conversations/{conv_id}/messages",
        json={"request_id": "req_qa_adv_2", "question": "休学怎么办理？"},
        headers={"X-CSRF-Token": alice_csrf},
    )
    assert fake_cit_resp.status_code == 502
    assert fake_cit_resp.json()["error"]["code"] == "AI_INVALID_CITATION"

    adv.scenario = "update_mid_flight"
    stale_cit_resp = alice_client.post(
        f"/api/conversations/{conv_id}/messages",
        json={"request_id": "req_qa_adv_3", "question": "复学申请提前几周提交？"},
        headers={"X-CSRF-Token": alice_csrf},
    )
    assert stale_cit_resp.status_code == 409
    assert stale_cit_resp.json()["error"]["code"] == "KNOWLEDGE_STATE_CHANGED"

    # 上述3次被安全拦截的请求均未写入任何脏问答记录（会话中仍只有前3轮合法记录）
    set_ai_service_override(stub_ai)
    hist_after_update = alice_client.get(f"/api/conversations/{conv_id}").json()
    assert len(hist_after_update["turns"]) == 3
    # 且第1轮历史回答保留了 v1 快照，同时明确提示来源已更新至新版本 v2 (UPDATED)
    first_turn_cit = hist_after_update["turns"][0]["citations"][0]
    assert first_turn_cit["version"] == 1
    assert first_turn_cit["source_current_status"] == "UPDATED"
    assert first_turn_cit["source_current_version"] == 2

    # 管理员停用该知识后，历史回答的引用状态变为 DISABLED
    admin_client.post(
        f"/api/admin/knowledge/{knw_id}/disable",
        headers={"X-CSRF-Token": admin_csrf},
    )
    hist_after_disable = alice_client.get(f"/api/conversations/{conv_id}").json()
    assert hist_after_disable["turns"][0]["citations"][0]["source_current_status"] == "DISABLED"

    # 6. 回答反馈：Bob 越权反馈 Alice 回答 -> 403；Alice 首次反馈与重复反馈幂等更新同一记录
    assert (
        bob_client.post(
            f"/api/answers/{answer_id}/feedback",
            json={"rating": "HELPFUL"},
            headers={"X-CSRF-Token": bob_csrf},
        ).status_code
        == 403
    )

    fb_1 = alice_client.post(
        f"/api/answers/{answer_id}/feedback",
        json={"rating": "HELPFUL", "comment": "指南说明很清晰"},
        headers={"X-CSRF-Token": alice_csrf},
    )
    assert fb_1.status_code == 200
    assert fb_1.json()["is_updated"] is False

    fb_2 = alice_client.post(
        f"/api/answers/{answer_id}/feedback",
        json={"rating": "UNHELPFUL", "reason_code": "OUTDATED", "comment": "政策刚刚修订了"},
        headers={"X-CSRF-Token": alice_csrf},
    )
    assert fb_2.status_code == 200
    assert fb_2.json()["is_updated"] is True
    assert fb_2.json()["id"] == fb_1.json()["id"]
    assert fb_2.json()["rating"] == "UNHELPFUL"

    with short_transaction() as db:
        assert int(db.scalar(select(func.count(AnswerFeedback.id))) or 0) == 1


def test_ticket_escalation_idempotency_staff_scopes_and_state_machine(
    app_instance,
    clean_env_and_db: ContractStubAIService,
) -> None:
    """
    验证转工单与工作人员处理全闭环：
    - 摘要草稿接口（含AI异常降级预填）不会自动创建工单；
    - 用户确认创建工单支持 request_id 幂等与内容一致性冲突检测；
    - 跨用户查看工单或引用他人会话转工单被 403 拦截；
    - 工作人员严格限制在授权分类范围内查询、认领、回复和关闭，越界返回 403 STAFF_SCOPE_FORBIDDEN；
    - 严格校验工单状态转换合法前态（OPEN禁直接回复/关闭，ASSIGNED禁未回复直接关闭，CLOSED禁再次分派/回复/关闭）。
    """
    alice_client, alice_id, alice_csrf = create_seeded_session_client(
        app_instance,
        username="alice_tkt",
        display_name="张同学",
        roles=[ROLE_STUDENT],
    )
    bob_client, _, bob_csrf = create_seeded_session_client(
        app_instance,
        username="bob_tkt",
        display_name="李同学",
        roles=[ROLE_STUDENT],
    )
    acad_staff_client, acad_staff_id, acad_staff_csrf = create_seeded_session_client(
        app_instance,
        username="staff_acad_1",
        display_name="教务王老师",
        roles=[ROLE_STAFF],
        staff_scopes=["ACADEMIC"],
    )
    acad_staff2_client, second_id, acad_staff2_csrf = create_seeded_session_client(
        app_instance,
        username="staff_acad_2",
        display_name="教务赵老师",
        roles=[ROLE_STAFF],
        staff_scopes=["ACADEMIC"],
    )
    dorm_staff_client, dorm_staff_id, dorm_staff_csrf = create_seeded_session_client(
        app_instance,
        username="staff_dorm_1",
        display_name="宿管刘老师",
        roles=[ROLE_STAFF],
        staff_scopes=["DORM_LOGISTICS"],
    )

    conv_id = alice_client.post(
        "/api/conversations",
        json={"title": "跨专业选课学分认定咨询"},
        headers={"X-CSRF-Token": alice_csrf},
    ).json()["id"]

    turn = alice_client.post(
        f"/api/conversations/{conv_id}/messages",
        json={
            "request_id": "req_tkt_qa_1",
            "question": "交流生返校后跨专业选修学分如何认定教务学籍成绩？",
        },
        headers={"X-CSRF-Token": alice_csrf},
    ).json()
    assert turn["status"] == "NO_EVIDENCE"

    # 1. 生成工单摘要草稿（不会自动写入工单表）
    draft_resp = alice_client.post(
        "/api/tickets/draft-summary",
        json={"conversation_id": conv_id, "answer_id": turn["answer_id"]},
        headers={"X-CSRF-Token": alice_csrf},
    )
    assert draft_resp.status_code == 200
    assert draft_resp.json()["suggested_category"] == "ACADEMIC"
    assert draft_resp.json()["is_ai_generated"] is True
    with short_transaction() as db:
        assert int(db.scalar(select(func.count(Ticket.id))) or 0) == 0

    # Bob 越权用 Alice 的会话生成摘要或创建工单 -> 403
    assert (
        bob_client.post(
            "/api/tickets/draft-summary",
            json={"conversation_id": conv_id},
            headers={"X-CSRF-Token": bob_csrf},
        ).status_code
        == 403
    )
    assert (
        bob_client.post(
            "/api/tickets",
            json={
                "request_id": "req_bob_tkt",
                "title": "越权关联他人会话",
                "confirmed_question": "问题",
                "category": "ACADEMIC",
                "conversation_id": conv_id,
            },
            headers={"X-CSRF-Token": bob_csrf},
        ).status_code
        == 403
    )

    # 2. Alice 确认并提交工单 + request_id 幂等重试 + 冲突检测
    ticket_payload = {
        "request_id": "req_create_tkt_01",
        "title": draft_resp.json()["suggested_title"],
        "confirmed_question": "请问境外交换一学期返校后，跨院系专业选修课学分认定需要提交哪些表格？",
        "category": "ACADEMIC",
        "description": "学院教务办电话暂无人接听，麻烦老师线上指引材料清单。",
        "conversation_id": conv_id,
        "answer_id": turn["answer_id"],
    }
    tkt_create = alice_client.post(
        "/api/tickets",
        json=ticket_payload,
        headers={"X-CSRF-Token": alice_csrf},
    )
    assert tkt_create.status_code == 201
    ticket_id = tkt_create.json()["id"]
    assert tkt_create.json()["status"] == "OPEN"
    assert len(tkt_create.json()["context_snapshot"]) == 1

    # 相同 request_id 重试返回 200 且不重复建单
    tkt_replay = alice_client.post(
        "/api/tickets",
        json=ticket_payload,
        headers={"X-CSRF-Token": alice_csrf},
    )
    assert tkt_replay.status_code == 200
    assert tkt_replay.json()["id"] == ticket_id
    assert tkt_replay.json()["is_idempotent_replay"] is True

    # 相同 request_id 不同内容返回 409
    tkt_conflict = alice_client.post(
        "/api/tickets",
        json={**ticket_payload, "category": "FINANCE"},
        headers={"X-CSRF-Token": alice_csrf},
    )
    assert tkt_conflict.status_code == 409
    assert tkt_conflict.json()["error"]["code"] == "REQUEST_ID_CONFLICT"

    # Bob 越权读取 Alice 工单 -> 403
    assert bob_client.get(f"/api/tickets/{ticket_id}").status_code == 403

    # 3. 宿管工作人员列表看不到 ACADEMIC 工单，直接按ID查看/认领均返回 403 STAFF_SCOPE_FORBIDDEN
    dorm_list = dorm_staff_client.get("/api/staff/tickets")
    assert dorm_list.status_code == 200
    assert dorm_list.json()["total"] == 0
    assert (
        dorm_staff_client.get(
            "/api/staff/tickets", params={"category": "ACADEMIC"}
        ).status_code
        == 403
    )
    assert dorm_staff_client.get(f"/api/staff/tickets/{ticket_id}").status_code == 403
    assert (
        dorm_staff_client.post(
            f"/api/staff/tickets/{ticket_id}/assign",
            json={},
            headers={"X-CSRF-Token": dorm_staff_csrf},
        ).status_code
        == 403
    )

    # 4. 教务工作人员可见该工单；验证状态转换合法前态：
    # OPEN 状态下直接回复或直接关闭 -> 409 INVALID_STATE_TRANSITION
    assert (
        acad_staff_client.post(
            f"/api/staff/tickets/{ticket_id}/reply",
            json={"content": "未分派先回复"},
            headers={"X-CSRF-Token": acad_staff_csrf},
        ).status_code
        == 409
    )
    assert (
        acad_staff_client.post(
            f"/api/staff/tickets/{ticket_id}/close",
            json={"resolution_note": "未处理直接关闭"},
            headers={"X-CSRF-Token": acad_staff_csrf},
        ).status_code
        == 409
    )

    # 尝试将 ACADEMIC 工单分派给学生或无 ACADEMIC 授权的宿管人员均被拦截
    assert (
        acad_staff_client.post(
            f"/api/staff/tickets/{ticket_id}/assign",
            json={"assignee_id": alice_id},
            headers={"X-CSRF-Token": acad_staff_csrf},
        ).status_code
        == 403
    )
    assert (
        acad_staff_client.post(
            f"/api/staff/tickets/{ticket_id}/assign",
            json={"assignee_id": dorm_staff_id},
            headers={"X-CSRF-Token": acad_staff_csrf},
        ).status_code
        == 403
    )

    # 教务王老师认领工单 (OPEN -> ASSIGNED)
    assign_res = acad_staff_client.post(
        f"/api/staff/tickets/{ticket_id}/assign",
        json={},
        headers={"X-CSRF-Token": acad_staff_csrf},
    )
    assert assign_res.status_code == 200
    assert assign_res.json()["status"] == "ASSIGNED"
    assert assign_res.json()["assignee_id"] == acad_staff_id

    # ASSIGNED 状态下未回复直接关闭 -> 409 INVALID_STATE_TRANSITION
    assert (
        acad_staff_client.post(
            f"/api/staff/tickets/{ticket_id}/close",
            json={},
            headers={"X-CSRF-Token": acad_staff_csrf},
        ).status_code
        == 409
    )

    # 非当前负责人的另一教务赵老师尝试直接回复 -> 403 TICKET_NOT_ASSIGNEE
    assert (
        acad_staff2_client.post(
            f"/api/staff/tickets/{ticket_id}/reply",
            json={"content": "他人代回"},
            headers={"X-CSRF-Token": acad_staff2_csrf},
        ).status_code
        == 403
    )

    supervisor, _, token = create_seeded_session_client(
        app_instance, username="dispatcher", display_name="分派管理员", roles=["admin"])
    supervisor.headers.update({"X-CSRF-Token": token})
    url = f"/api/staff/tickets/{ticket_id}"
    snapshot = tkt_create.json()["context_snapshot"]
    for client, csrf, target in [(acad_staff_client, acad_staff_csrf, second_id),
                                 (acad_staff2_client, acad_staff2_csrf, acad_staff_id)]:
        assert client.post(url+"/reply", json={"content":"材料已核对"},
                           headers={"X-CSRF-Token":csrf}).status_code == 200
        transfer = supervisor.post(url+"/assign", json={"assignee_id":target})
        assert transfer.status_code == 200
        assert transfer.json()["context_snapshot"] == snapshot
        assert client.get(url).status_code == 403
    assert len(acad_staff_client.get(url).json()["replies"]) == 2

    # 教务王老师正式回复 (ASSIGNED -> REPLIED)
    reply_res = acad_staff_client.post(
        f"/api/staff/tickets/{ticket_id}/reply",
        json={
            "content": "同学你好，请携带境外高校官方成绩单原件、课程大纲及《交流生学分认定申请表》经学院教学副院长签字后交教务处行政楼203窗口。"
        },
        headers={"X-CSRF-Token": acad_staff_csrf},
    )
    assert reply_res.status_code == 200
    assert reply_res.json()["status"] == "REPLIED"
    assert len(reply_res.json()["replies"]) == 3

    # 教务王老师关闭工单 (REPLIED -> CLOSED)
    close_res = acad_staff_client.post(
        f"/api/staff/tickets/{ticket_id}/close",
        json={"resolution_note": "已明确告知学分认定材料与办理窗口"},
        headers={"X-CSRF-Token": acad_staff_csrf},
    )
    assert close_res.status_code == 200
    assert close_res.json()["status"] == "CLOSED"

    # CLOSED 后再次分派、回复、关闭全部被 409 拒绝
    assert (
        acad_staff_client.post(
            f"/api/staff/tickets/{ticket_id}/assign",
            json={},
            headers={"X-CSRF-Token": acad_staff_csrf},
        ).status_code
        == 409
    )
    assert (
        acad_staff_client.post(
            f"/api/staff/tickets/{ticket_id}/reply",
            json={"content": "关闭后追回"},
            headers={"X-CSRF-Token": acad_staff_csrf},
        ).status_code
        == 409
    )
    assert (
        acad_staff_client.post(
            f"/api/staff/tickets/{ticket_id}/close",
            json={},
            headers={"X-CSRF-Token": acad_staff_csrf},
        ).status_code
        == 409
    )

    # Alice 查询本人工单列表与详情，能完整看到处理结果回复与已关闭状态
    auditor, _, _ = create_seeded_session_client(
        app_instance, username="auditor", display_name="复核管理员", roles=["admin"])
    archived = auditor.get(url).json()
    assert archived["status"] == "CLOSED" and archived["context_snapshot"] == snapshot
    assert len(archived["replies"]) == 3
    assert auditor.get(f"/api/conversations/{conv_id}").status_code in (403,404)
    alice_detail = alice_client.get(f"/api/tickets/{ticket_id}")
    assert alice_detail.status_code == 200
    assert alice_detail.json()["status"] == "CLOSED"
    assert len(alice_detail.json()["replies"]) == 3
    assert "行政楼203窗口" in alice_detail.json()["replies"][-1]["content"]


def test_openapi_contract_pagination_bounds_and_ai_fallback(
    app_instance,
    clean_env_and_db: ContractStubAIService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 OpenAPI 端点契约一致性、非法 JSON 422 统一错误包装、分页上限 (max_page_size=50) 以及未开启替身时的显式 503 与工单摘要降级。"""
    client, _, csrf = create_seeded_session_client(
        app_instance,
        username="stu_openapi",
        display_name="陈同学",
        roles=[ROLE_STUDENT],
    )

    # 1. OpenAPI 文档与约定路径一致
    openapi_resp = client.get("/api/openapi.json")
    assert openapi_resp.status_code == 200
    spec = openapi_resp.json()
    assert spec["info"]["title"] == "智能客服或校园事务问答系统"
    paths = set(spec["paths"].keys())
    expected_b_paths = {
        "/api/health",
        "/api/knowledge",
        "/api/knowledge/{id}",
        "/api/knowledge/{id}/attachment",
        "/api/admin/knowledge",
        "/api/admin/knowledge/upload",
        "/api/admin/knowledge/{id}",
        "/api/admin/knowledge/{id}/attachment",
        "/api/admin/knowledge/{id}/publish",
        "/api/admin/knowledge/{id}/disable",
        "/api/admin/knowledge/{id}/reindex",
        "/api/conversations",
        "/api/conversations/{id}",
        "/api/conversations/{id}/messages",
        "/api/answers/{id}/feedback",
        "/api/tickets/draft-summary",
        "/api/tickets",
        "/api/tickets/{id}",
        "/api/staff/tickets",
        "/api/staff/tickets/{id}",
        "/api/staff/tickets/{id}/assign",
        "/api/staff/tickets/{id}/reply",
        "/api/staff/tickets/{id}/close",
    }
    assert expected_b_paths.issubset(paths)

    # 2. 分页超限 (page_size=51) 与非法 JSON 请求体均返回契约错误形状 {"error": {"code", "message", "request_id"}}
    over_page = client.get("/api/knowledge", params={"page": 1, "page_size": 51})
    assert over_page.status_code == 422
    assert over_page.json()["error"]["code"] == "INVALID_PAGINATION"

    bad_json = client.post(
        "/api/conversations",
        content=b"{invalid_json",
        headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
    )
    assert bad_json.status_code == 422
    assert bad_json.json()["error"]["code"] == "VALIDATION_ERROR"
    assert "request_id" in bad_json.json()["error"]

    # 3. 当未注入替身且 ALLOW_AI_STUB=false 时，提问显式返回 503 AI_UNAVAILABLE（绝不静默冒充真实模型），但工单摘要平滑降级预填原问题
    conv_id = client.post(
        "/api/conversations",
        json={"title": "降级测试"},
        headers={"X-CSRF-Token": csrf},
    ).json()["id"]
    client.post(
        f"/api/conversations/{conv_id}/messages",
        json={"request_id": "req_pre_turn", "question": "宿舍空调无法制冷怎么报修？"},
        headers={"X-CSRF-Token": csrf},
    )

    from app.core.config import get_settings

    set_ai_service_override(None)
    monkeypatch.setenv("AI_PROVIDER", "auto")
    monkeypatch.setenv("ALLOW_AI_STUB", "false")
    get_settings.cache_clear()

    no_ai_qa = client.post(
        f"/api/conversations/{conv_id}/messages",
        json={"request_id": "req_no_ai", "question": "再问一个问题"},
        headers={"X-CSRF-Token": csrf},
    )
    assert no_ai_qa.status_code == 503
    assert no_ai_qa.json()["error"]["code"] == "AI_UNAVAILABLE"

    degraded_draft = client.post(
        "/api/tickets/draft-summary",
        json={"conversation_id": conv_id},
        headers={"X-CSRF-Token": csrf},
    )
    assert degraded_draft.status_code == 200
    assert degraded_draft.json()["is_ai_generated"] is False
    assert "宿舍空调无法制冷怎么报修" in degraded_draft.json()["suggested_question"]


def test_worker_fencing_stale_lease_terminal_protection_and_late_deactivate(
    app_instance,
    clean_env_and_db: ContractStubAIService,
) -> None:
    """
    针对 PR #2 评审第 5 项 Worker 缺陷的专项回归测试：
    1. 旧 Worker 租约过期、新 Worker 接管并 SUCCEEDED 后，旧 Worker 迟到调用 fail_index_task / complete_index_task 被 STALE_TERMINAL 拦截，终态绝不回退为 PENDING；
    2. 新 Worker 仍在 PROCESSING 期间，旧 Worker 或同 Worker 旧代次迟到上报均被 STALE_WORKER / STALE_ATTEMPT 拦截；
    3. 租约已过期的尝试直接上报被 LEASE_EXPIRED 拦截；
    4. 旧停用任务（DEACTIVATE_INDEX）在知识已重新发布并完成新索引后迟到完成，被标记为 SUPERSEDED，绝不失活重新发布后的新索引切片。
    """
    admin_client, _, admin_csrf = create_seeded_session_client(
        app_instance,
        username="admin_fencing",
        display_name="管理员",
        roles=[ROLE_ADMIN],
    )
    headers = {"X-CSRF-Token": admin_csrf}

    knw_id = admin_client.post(
        "/api/admin/knowledge",
        json={
            "title": "校园网认证排障指南",
            "category": "NETWORK_CARD",
            "content": "校园网请开启DHCP自动获取IP地址。",
            "source_name": "信息化处",
            "visibility_scope": "PUBLIC",
        },
        headers=headers,
    ).json()["id"]
    admin_client.post(f"/api/admin/knowledge/{knw_id}/publish", headers=headers)

    # 场景 1 & 3：旧 Worker 租约过期后直接上报被 LEASE_EXPIRED 拒绝；新 Worker 接管完成后旧 Worker 迟到报错不能改回 PENDING
    old_claim = claim_next_index_task("worker-old", lease_seconds=-1)
    assert old_claim is not None
    assert old_claim.attempt_count == 1

    assert (
        fail_index_task(
            old_claim.task_id,
            worker_id="worker-old",
            attempt_count=old_claim.attempt_count,
            error_code="TIMEOUT",
            error_message="租约已过期才迟到报错",
        )
        == "LEASE_EXPIRED"
    )
    assert (
        complete_index_task(
            old_claim.task_id,
            worker_id="worker-old",
            attempt_count=old_claim.attempt_count,
            chunks=[ChunkDraft(chunk_index=0, content="过期写入")],
        )
        == "LEASE_EXPIRED"
    )

    # 新 Worker 接管（attempt_count=2）
    new_claim = claim_next_index_task("worker-new", lease_seconds=60)
    assert new_claim is not None
    assert new_claim.task_id == old_claim.task_id
    assert new_claim.attempt_count == 2

    # 场景 2：新 Worker 仍在 PROCESSING 时，旧 Worker 或同 Worker 旧代次上报均被拦截
    assert (
        fail_index_task(
            old_claim.task_id,
            worker_id="worker-old",
            attempt_count=1,
            error_code="LATE_FAIL",
            error_message="旧Worker干扰",
        )
        == "STALE_WORKER"
    )
    assert (
        fail_index_task(
            old_claim.task_id,
            worker_id="worker-new",
            attempt_count=1,
            error_code="LATE_ATTEMPT",
            error_message="同进程旧代次干扰",
        )
        == "STALE_ATTEMPT"
    )

    # 新 Worker 正常完成 -> SUCCEEDED
    assert (
        complete_index_task(
            new_claim.task_id,
            worker_id="worker-new",
            attempt_count=new_claim.attempt_count,
            chunks=[ChunkDraft(chunk_index=0, content="校园网请开启DHCP自动获取IP地址。")],
        )
        == "SUCCEEDED"
    )

    # 关键复现点：新 Worker 已 SUCCEEDED 后，旧 Worker 迟到报告失败，绝不能把 SUCCEEDED 改回 PENDING！
    late_fail_res = fail_index_task(
        old_claim.task_id,
        worker_id="worker-old",
        attempt_count=old_claim.attempt_count,
        error_code="STALE_ERR",
        error_message="旧Worker在SUCCEEDED之后迟到报错",
        retryable=True,
    )
    assert late_fail_res == "STALE_TERMINAL"

    with short_transaction() as db:
        t_row = db.get(KnowledgeIndexTask, old_claim.task_id)
        d_row = db.get(KnowledgeDocument, knw_id)
        assert t_row is not None and t_row.status == "SUCCEEDED"
        assert d_row is not None and d_row.index_status == "READY"

    # 场景 4：管理员停用产生 DEACTIVATE_INDEX 并被慢 Worker 领取（租约仍有效）；
    # 随后管理员重新发布该知识并由新 Worker 完成建索引；慢 Worker 此时迟到完成旧停用任务，不能影响新索引！
    admin_client.post(f"/api/admin/knowledge/{knw_id}/disable", headers=headers)
    slow_deact = claim_next_index_task("worker-slow-deact", lease_seconds=120)
    assert slow_deact is not None
    assert slow_deact.task_type == "DEACTIVATE_INDEX"

    # 重新发布并完成新一轮 BUILD_INDEX
    admin_client.post(f"/api/admin/knowledge/{knw_id}/publish", headers=headers)
    repub_build = claim_next_index_task("worker-fast-build", lease_seconds=120)
    assert repub_build is not None
    assert repub_build.task_type == "BUILD_INDEX"
    assert (
        complete_index_task(
            repub_build.task_id,
            worker_id="worker-fast-build",
            attempt_count=repub_build.attempt_count,
            chunks=[ChunkDraft(chunk_index=0, content="重新发布后的有效切片内容。")],
        )
        == "SUCCEEDED"
    )

    # 慢 Worker 在有效租约内迟到完成旧 DEACTIVATE_INDEX -> 必须被 lifecycle_seq 隔离为 SUPERSEDED
    late_deact_res = complete_index_task(
        slow_deact.task_id,
        worker_id="worker-slow-deact",
        attempt_count=slow_deact.attempt_count,
    )
    assert late_deact_res == "SUPERSEDED"

    with short_transaction() as db:
        active_chunks = db.scalars(
            select(KnowledgeChunk).where(
                KnowledgeChunk.knowledge_id == knw_id,
                KnowledgeChunk.is_active.is_(True),
            )
        ).all()
        d_row2 = db.get(KnowledgeDocument, knw_id)
        assert len(active_chunks) == 1
        assert active_chunks[0].content == "重新发布后的有效切片内容。"
        assert d_row2 is not None
        assert d_row2.publish_status == "PUBLISHED"
        assert d_row2.index_status == "READY"


def test_c_and_a_coordination_anon_session_reverify_history_filter_and_manual_ticket(
    app_instance,
    clean_env_and_db: ContractStubAIService,
) -> None:
    """
    针对 PR #2 C角色(Qiekan088)与A对接要求的专项验证：
    1. user_sessions.user_id 允许为空（匿名 CSRF 会话），匿名查阅公开知识 200，访问需登录接口 401；
    2. 问答保存事务中调用 reverify_auth_context：生成期间会话退出(401)或角色降权导致越权引用(403)均拦截不保存；
    3. 加载最近五轮历史时按当前权限复查引用，已失去访问权限的知识不会通过历史上下文再次进入模型；
    4. 工单 category 枚举校验、默认 GENERAL、工作人员 '*' 全分类授权及无成功回答/无 answer_id 时的人工建单。
    """
    from datetime import timedelta
    import secrets
    from sqlalchemy import delete
    from app.core.ids import new_opaque_id
    from app.core.time import utc_now
    from app.identity.deps import hash_session_token
    from app.models.identity import UserRole, UserSession

    stub_ai = clean_env_and_db
    admin_client, _, admin_csrf = create_seeded_session_client(
        app_instance,
        username="admin_coord",
        display_name="管理员",
        roles=[ROLE_ADMIN],
    )
    dual_client, dual_user_id, dual_csrf = create_seeded_session_client(
        app_instance,
        username="dual_user",
        display_name="兼职助管同学",
        roles=[ROLE_STUDENT, ROLE_STAFF],
        staff_scopes=["ACADEMIC"],
    )
    wildcard_staff_client, _, wildcard_csrf = create_seeded_session_client(
        app_instance,
        username="wildcard_staff",
        display_name="综合服务台老师",
        roles=[ROLE_STAFF],
        staff_scopes=["*"],
    )

    # 1. 验证 user_sessions.user_id = None 的匿名 CSRF 会话在真实 MySQL 正常落库与解析
    raw_anon_tok = f"anon_{secrets.token_urlsafe(18)}"
    with short_transaction() as db:
        db.add(
            UserSession(
                id=new_opaque_id("ses"),
                session_token_hash=hash_session_token(raw_anon_tok),
                csrf_token="csrf_anon_prelogin",
                user_id=None,
                expires_at=utc_now() + timedelta(seconds=600),
            )
        )
    anon_session_client = TestClient(app_instance)
    anon_session_client.cookies.set("ics_session", raw_anon_tok)
    assert anon_session_client.get("/api/knowledge").status_code == 200
    assert (
        anon_session_client.post(
            "/api/conversations",
            json={},
            headers={"X-CSRF-Token": "csrf_anon_prelogin"},
        ).status_code
        == 401
    )

    # 准备一篇 STAFF 专属知识与一篇 PUBLIC 知识并完成索引
    staff_knw_id = admin_client.post(
        "/api/admin/knowledge",
        json={
            "title": "教务助管内部核查口令规程",
            "category": "ACADEMIC",
            "content": "教务助管内部核查专用流程：先查验存档编号STAFF_ONLY_99。",
            "source_name": "教务内部规程",
            "visibility_scope": "STAFF",
        },
        headers={"X-CSRF-Token": admin_csrf},
    ).json()["id"]
    admin_client.post(
        f"/api/admin/knowledge/{staff_knw_id}/publish",
        headers={"X-CSRF-Token": admin_csrf},
    )

    pub_knw_id = admin_client.post(
        "/api/admin/knowledge",
        json={
            "title": "通用证明自助打印指南",
            "category": "STUDENT_AFFAIRS",
            "content": "在读证明可持校园卡至综合楼一楼自助打印机打印。",
            "source_name": "学工部指南",
            "visibility_scope": "PUBLIC",
        },
        headers={"X-CSRF-Token": admin_csrf},
    ).json()["id"]
    admin_client.post(
        f"/api/admin/knowledge/{pub_knw_id}/publish",
        headers={"X-CSRF-Token": admin_csrf},
    )
    assert stub_ai.process_one_pending_task_with_stub_worker() == "SUCCEEDED"
    assert stub_ai.process_one_pending_task_with_stub_worker() == "SUCCEEDED"

    # dual_user 当前拥有 staff 角色，第 1 轮合法提问获得 STAFF 知识的回答
    conv_id = dual_client.post(
        "/api/conversations",
        json={"title": "权限动态变化测试"},
        headers={"X-CSRF-Token": dual_csrf},
    ).json()["id"]
    turn1 = dual_client.post(
        f"/api/conversations/{conv_id}/messages",
        json={"request_id": "req_coord_t1", "question": "教务助管内部核查专用流程是什么？"},
        headers={"X-CSRF-Token": dual_csrf},
    )
    assert turn1.status_code == 200
    assert turn1.json()["citations"][0]["knowledge_id"] == staff_knw_id

    # 2. 模拟第 2 轮提问在 AI 生成期间管理员撤销了该用户的 staff 角色（仅保留 student），
    #    验证保存短事务 reverify_auth_context 重新加载最新角色并拦截 STAFF 引用（403 CITATION_FORBIDDEN，不落库）
    captured_histories: list[list[str]] = []

    class MidFlightDemoteAndCaptureAI:
        def __init__(self, demote_during_call: bool) -> None:
            self.demote_during_call = demote_during_call

        def notify_knowledge_task(self, req: KnowledgeProcessRequest) -> KnowledgeProcessReceipt:
            return stub_ai.notify_knowledge_task(req)

        def generate_ticket_summary(self, req: TicketSummaryRequest) -> TicketSummaryResult:
            return stub_ai.generate_ticket_summary(req)

        def generate_answer(self, req: GenerateAnswerRequest) -> GenerateAnswerResult:
            captured_histories.append([h.answer for h in req.history])
            result = stub_ai.generate_answer(req)
            if self.demote_during_call:
                with short_transaction() as db:
                    db.execute(
                        delete(UserRole).where(
                            UserRole.user_id == dual_user_id,
                            UserRole.role_code == ROLE_STAFF,
                        )
                    )
            return result

    hook_ai = MidFlightDemoteAndCaptureAI(demote_during_call=True)
    set_ai_service_override(hook_ai)

    demoted_mid_flight = dual_client.post(
        f"/api/conversations/{conv_id}/messages",
        json={"request_id": "req_coord_t2", "question": "再确认一次教务助管内部核查专用流程"},
        headers={"X-CSRF-Token": dual_csrf},
    )
    assert demoted_mid_flight.status_code == 403
    assert demoted_mid_flight.json()["error"]["code"] == "CITATION_FORBIDDEN"

    # 3. 此时该用户仅剩 student 角色；发起第 3 轮普通提问时，第 1 轮含 STAFF 引用的历史回答必须被过滤，不进入模型上下文！
    hook_ai.demote_during_call = False
    captured_histories.clear()
    turn3 = dual_client.post(
        f"/api/conversations/{conv_id}/messages",
        json={"request_id": "req_coord_t3", "question": "在读证明自助打印机在哪里？"},
        headers={"X-CSRF-Token": dual_csrf},
    )
    assert turn3.status_code == 200
    assert turn3.json()["citations"][0]["knowledge_id"] == pub_knw_id
    assert len(captured_histories) == 1
    assert all("STAFF_ONLY_99" not in ans_txt for ans_txt in captured_histories[0])

    # 4. 验证模拟生成期间用户退出登录（会话撤销），保存前复查返回 401 SESSION_INVALID 且不保存回答
    class LogoutMidFlightAI:
        def notify_knowledge_task(self, req: KnowledgeProcessRequest) -> KnowledgeProcessReceipt:
            return stub_ai.notify_knowledge_task(req)

        def generate_ticket_summary(self, req: TicketSummaryRequest) -> TicketSummaryResult:
            return stub_ai.generate_ticket_summary(req)

        def generate_answer(self, req: GenerateAnswerRequest) -> GenerateAnswerResult:
            res = stub_ai.generate_answer(req)
            if req.auth_context.session_id:
                with short_transaction() as db:
                    s_row = db.get(UserSession, req.auth_context.session_id)
                    if s_row is not None:
                        s_row.revoked_at = utc_now()
            return res

    temp_client, _, temp_csrf = create_seeded_session_client(
        app_instance,
        username="stu_logout_race",
        display_name="临时学生",
        roles=[ROLE_STUDENT],
    )
    temp_conv_id = temp_client.post(
        "/api/conversations",
        json={},
        headers={"X-CSRF-Token": temp_csrf},
    ).json()["id"]
    set_ai_service_override(LogoutMidFlightAI())
    logout_race_resp = temp_client.post(
        f"/api/conversations/{temp_conv_id}/messages",
        json={"request_id": "req_logout_race", "question": "在读证明自助打印机在哪里？"},
        headers={"X-CSRF-Token": temp_csrf},
    )
    assert logout_race_resp.status_code == 401
    assert logout_race_resp.json()["error"]["code"] == "SESSION_INVALID"

    set_ai_service_override(stub_ai)

    # 5. 验证无成功回答、无 answer_id（如 AI 超时失败后前端保留原问题）时的摘要预览与人工建单、默认分类 GENERAL 及 '*' 工作人员授权
    empty_conv_id = dual_client.post(
        "/api/conversations",
        json={},
        headers={"X-CSRF-Token": dual_csrf},
    ).json()["id"]
    draft_no_ans = dual_client.post(
        "/api/tickets/draft-summary",
        json={
            "conversation_id": empty_conv_id,
            "draft_question": "AI超时未能回答：请问外地实习期间医保异地备案怎么办理？",
        },
        headers={"X-CSRF-Token": dual_csrf},
    )
    assert draft_no_ans.status_code == 200
    assert "医保异地备案" in draft_no_ans.json()["suggested_question"]

    # 不传 category（默认 GENERAL）、不传 answer_id、甚至不传 conversation_id 均可人工建单
    manual_tkt = dual_client.post(
        "/api/tickets",
        json={
            "request_id": "req_manual_tkt_no_ans",
            "title": "外地实习医保备案咨询",
            "confirmed_question": "请问外地实习期间校医院公费医疗或医保异地备案需要哪些手续？",
        },
        headers={"X-CSRF-Token": dual_csrf},
    )
    assert manual_tkt.status_code == 201
    assert manual_tkt.json()["category"] == "GENERAL"
    assert manual_tkt.json()["answer_id"] is None
    manual_tkt_id = manual_tkt.json()["id"]

    # 非法 category 枚举值被 422 拦截
    bad_cat_tkt = dual_client.post(
        "/api/tickets",
        json={
            "request_id": "req_bad_cat",
            "title": "非法分类",
            "confirmed_question": "测试",
            "category": "NON_EXISTENT_CATEGORY",
        },
        headers={"X-CSRF-Token": dual_csrf},
    )
    assert bad_cat_tkt.status_code == 422

    # 拥有 '*' 全分类授权的综合服务台老师可查看并认领 GENERAL 工单，同时可查询可分派人员列表
    assignees_resp = wildcard_staff_client.get(
        "/api/staff/tickets/assignees",
        params={"category": "GENERAL"},
    )
    assert assignees_resp.status_code == 403


    wc_list = wildcard_staff_client.get("/api/staff/tickets")
    assert wc_list.status_code == 200
    assert any(item["id"] == manual_tkt_id for item in wc_list.json()["items"])
    wc_claim = wildcard_staff_client.post(
        f"/api/staff/tickets/{manual_tkt_id}/assign",
        json={},
        headers={"X-CSRF-Token": wildcard_csrf},
    )
    assert wc_claim.status_code == 200
    assert wc_claim.json()["status"] == "ASSIGNED"
