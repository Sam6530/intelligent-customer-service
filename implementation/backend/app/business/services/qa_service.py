from __future__ import annotations

from datetime import timedelta
import hashlib
import json

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.ai.contracts import ConversationTurnContext, GenerateAnswerRequest, GenerateAnswerResult
from app.ai.gateway import verify_chunk_belongs_to_snapshot
from app.ai.stub import get_ai_service
from app.business.schemas.common import PageResponse, validate_pagination
from app.business.schemas.qa import (
    AskQuestionRequest,
    CitationCurrentStatusLiteral,
    CitationResponse,
    ConversationCreateRequest,
    ConversationDetailResponse,
    ConversationSummaryResponse,
    FeedbackResponse,
    FeedbackSubmitRequest,
    PersistedAnswerStatusLiteral,
    QATurnResponse,
)
from app.core.config import get_settings
from app.core.database import short_transaction
from app.core.errors import AppError
from app.core.ids import new_opaque_id
from app.core.time import ensure_utc, utc_now
from app.identity.contracts import AuthContext
from app.identity.deps import reverify_auth_in_tx
from app.models.idempotency import IdempotencyRequest
from app.models.knowledge import KnowledgeDocument
from app.models.qa import (
    Answer,
    AnswerCitation,
    AnswerFeedback,
    Conversation,
    QuestionMessage,
)

DEFAULT_CONVERSATION_TITLE = "校园事务咨询"

_ANSWER_STATUS_LABELS: dict[str, str] = {
    "ANSWERED": "已依据有效指南回答",
    "NEED_CLARIFICATION": "需补充具体信息",
    "NO_EVIDENCE": "当前指南依据不足",
}


def _compute_qa_request_hash(conversation_id: str, question: str) -> str:
    canonical = json.dumps(
        {"conversation_id": conversation_id, "question": question.strip()},
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _is_historical_answer_permitted_for_context(
    ans: Answer,
    docs_by_id: dict[str, KnowledgeDocument],
    auth: AuthContext,
) -> bool:
    """按当前权限复查历史回答引用，避免已失去访问权限或已停用的知识再次进入模型上下文。"""
    if ans.status == "ANSWERED" and not ans.citations:
        return False
    for cit in ans.citations:
        doc = docs_by_id.get(cit.knowledge_id)
        if doc is None:
            return False
        if doc.publish_status != "PUBLISHED":
            return False
        if not auth.can_access_knowledge_scope(doc.visibility_scope):
            return False
    return True


def _resolve_citation_current_status(
    cit: AnswerCitation,
    doc: KnowledgeDocument | None,
    auth: AuthContext,
) -> tuple[CitationCurrentStatusLiteral, str, int | None]:
    if doc is None:
        return "UNAVAILABLE", "来源知识当前不存在或不可用", None
    if not auth.can_access_knowledge_scope(doc.visibility_scope):
        return "UNAVAILABLE", "来源知识可见范围已调整，当前不可查阅", None
    if doc.publish_status == "DISABLED":
        return "DISABLED", "来源知识已停用（以下为回答生成时的历史引用快照）", doc.current_version
    if doc.publish_status != "PUBLISHED":
        return "UNAVAILABLE", "来源知识当前未处于发布状态", doc.current_version
    if doc.current_version != cit.version:
        return (
            "UPDATED",
            f"来源知识已更新至新版本 v{doc.current_version}（本条回答引用的是历史版本 v{cit.version}）",
            doc.current_version,
        )
    return "ACTIVE", f"来源当前有效（版本 v{doc.current_version}）", doc.current_version


def _to_feedback_response(fb: AnswerFeedback, *, is_updated: bool = False) -> FeedbackResponse:
    return FeedbackResponse(
        id=fb.id,
        answer_id=fb.answer_id,
        rating=fb.rating,  # type: ignore[arg-type]
        reason_code=fb.reason_code,
        comment=fb.comment,
        is_updated=is_updated,
        created_at=fb.created_at,
        updated_at=fb.updated_at,
    )


def _build_turn_response(
    question_row: QuestionMessage,
    answer_row: Answer,
    docs_by_id: dict[str, KnowledgeDocument],
    auth: AuthContext,
    *,
    is_idempotent_replay: bool = False,
) -> QATurnResponse:
    citations_out: list[CitationResponse] = []
    for cit in answer_row.citations:
        doc = docs_by_id.get(cit.knowledge_id)
        cur_status, cur_label, cur_ver = _resolve_citation_current_status(cit, doc, auth)
        citations_out.append(
            CitationResponse(
                knowledge_id=cit.knowledge_id,
                version=cit.version,
                chunk_id=cit.chunk_id,
                title=cit.title,
                source=cit.source,
                excerpt=cit.excerpt,
                source_current_status=cur_status,
                source_current_status_label=cur_label,
                source_current_version=cur_ver,
            )
        )

    status_literal: PersistedAnswerStatusLiteral = answer_row.status  # type: ignore[assignment]
    return QATurnResponse(
        request_id=answer_row.request_id,
        conversation_id=answer_row.conversation_id,
        question_id=question_row.id,
        answer_id=answer_row.id,
        sequence_no=question_row.sequence_no,
        question=question_row.content,
        status=status_literal,
        status_label=_ANSWER_STATUS_LABELS.get(answer_row.status, answer_row.status),
        answer=answer_row.content,
        citations=citations_out,
        latency_ms=answer_row.latency_ms,
        feedback=(
            _to_feedback_response(answer_row.feedback)
            if answer_row.feedback is not None
            else None
        ),
        question_created_at=question_row.created_at,
        answer_created_at=answer_row.created_at,
        is_idempotent_replay=is_idempotent_replay,
    )


def _load_saved_turn_by_answer_id(
    db: Session,
    answer_id: str,
    auth: AuthContext,
    *,
    is_idempotent_replay: bool,
) -> QATurnResponse:
    ans = db.scalar(
        select(Answer)
        .options(
            selectinload(Answer.question),
            selectinload(Answer.citations),
            selectinload(Answer.feedback),
        )
        .where(Answer.id == answer_id)
    )
    if ans is None or ans.question is None:
        raise AppError(
            status_code=500,
            code="IDEMPOTENCY_TARGET_MISSING",
            message="幂等记录关联的历史回答不存在，请更换 request_id 重试",
        )
    knw_ids = list({c.knowledge_id for c in ans.citations})
    docs_by_id = (
        {
            d.id: d
            for d in db.scalars(
                select(KnowledgeDocument).where(KnowledgeDocument.id.in_(knw_ids))
            ).all()
        }
        if knw_ids
        else {}
    )
    return _build_turn_response(
        ans.question,
        ans,
        docs_by_id,
        auth,
        is_idempotent_replay=is_idempotent_replay,
    )


def create_conversation(
    db: Session,
    auth: AuthContext,
    body: ConversationCreateRequest,
) -> ConversationSummaryResponse:
    assert auth.user_id is not None
    title = (body.title or "").strip() or DEFAULT_CONVERSATION_TITLE
    conv = Conversation(
        id=new_opaque_id("conv"),
        user_id=auth.user_id,
        title=title,
    )
    db.add(conv)
    db.commit()
    db.refresh(conv)
    return ConversationSummaryResponse(
        id=conv.id,
        title=conv.title,
        turn_count=0,
        created_at=conv.created_at,
        updated_at=conv.updated_at,
    )


def list_my_conversations(
    db: Session,
    auth: AuthContext,
    *,
    page: int,
    page_size: int,
) -> PageResponse[ConversationSummaryResponse]:
    assert auth.user_id is not None
    page, page_size, offset = validate_pagination(page, page_size)

    total = int(
        db.scalar(
            select(func.count(Conversation.id)).where(Conversation.user_id == auth.user_id)
        )
        or 0
    )
    convs = db.scalars(
        select(Conversation)
        .where(Conversation.user_id == auth.user_id)
        .order_by(Conversation.updated_at.desc())
        .offset(offset)
        .limit(page_size)
    ).all()

    conv_ids = [c.id for c in convs]
    counts: dict[str, int] = {}
    if conv_ids:
        rows = db.execute(
            select(Answer.conversation_id, func.count(Answer.id))
            .where(Answer.conversation_id.in_(conv_ids))
            .group_by(Answer.conversation_id)
        ).all()
        counts = {str(cid): int(cnt) for cid, cnt in rows}

    return PageResponse(
        items=[
            ConversationSummaryResponse(
                id=c.id,
                title=c.title,
                turn_count=counts.get(c.id, 0),
                created_at=c.created_at,
                updated_at=c.updated_at,
            )
            for c in convs
        ],
        total=total,
        page=page,
        page_size=page_size,
    )


def get_my_conversation_detail(
    db: Session,
    auth: AuthContext,
    conversation_id: str,
) -> ConversationDetailResponse:
    assert auth.user_id is not None
    conv = db.get(Conversation, conversation_id)
    if conv is None:
        raise AppError(
            status_code=404,
            code="CONVERSATION_NOT_FOUND",
            message="请求的会话不存在",
        )
    if conv.user_id != auth.user_id:
        raise AppError(
            status_code=403,
            code="OBJECT_FORBIDDEN",
            message="无权访问他人的问答会话记录",
        )

    questions = db.scalars(
        select(QuestionMessage)
        .options(
            selectinload(QuestionMessage.answer).selectinload(Answer.citations),
            selectinload(QuestionMessage.answer).selectinload(Answer.feedback),
        )
        .where(QuestionMessage.conversation_id == conv.id)
        .order_by(QuestionMessage.sequence_no.asc())
    ).all()

    knw_ids = list(
        {
            cit.knowledge_id
            for q in questions
            if q.answer is not None
            for cit in q.answer.citations
        }
    )
    docs_by_id = (
        {
            d.id: d
            for d in db.scalars(
                select(KnowledgeDocument).where(KnowledgeDocument.id.in_(knw_ids))
            ).all()
        }
        if knw_ids
        else {}
    )

    turns = [
        _build_turn_response(q, q.answer, docs_by_id, auth)
        for q in questions
        if q.answer is not None
    ]
    return ConversationDetailResponse(
        id=conv.id,
        title=conv.title,
        created_at=conv.created_at,
        updated_at=conv.updated_at,
        turns=turns,
    )


def _map_ai_unavailable_to_app_error(
    request_id: str,
    error_code: str | None,
    error_message: str | None,
) -> AppError:
    code = (error_code or "AI_UNAVAILABLE").strip().upper()
    if code == "AI_TIMEOUT":
        return AppError(
            status_code=504,
            code="AI_TIMEOUT",
            message=error_message or "问答模型响应超时，本次未生成重复记录，请直接重试",
            request_id=request_id,
        )
    if code == "AI_RATE_LIMITED":
        return AppError(
            status_code=429,
            code="AI_RATE_LIMITED",
            message=error_message or "问答服务当前请求量较大（触发限流），请稍后重试",
            request_id=request_id,
        )
    if code == "KNOWLEDGE_NOT_READY":
        return AppError(
            status_code=503,
            code="KNOWLEDGE_NOT_READY",
            message=error_message or "相关知识资料正在建立索引尚未就绪，请稍后重试",
            request_id=request_id,
        )
    if code == "KNOWLEDGE_STATE_CHANGED":
        return AppError(
            status_code=409,
            code="KNOWLEDGE_STATE_CHANGED",
            message=error_message or "引用的知识资料刚刚发生更新或停用，请重新提交问题",
            request_id=request_id,
        )
    return AppError(
        status_code=503,
        code=code,
        message=error_message or "智能问答服务暂时不可用，请稍后重试或转为人工工单",
        request_id=request_id,
    )


def _mark_qa_request_failed(
    user_id: str,
    request_id: str,
    error_code: str,
    error_message: str,
) -> None:
    with short_transaction() as db:
        idem = db.scalar(
            select(IdempotencyRequest)
            .where(
                IdempotencyRequest.user_id == user_id,
                IdempotencyRequest.operation_scope == "QA_MESSAGE",
                IdempotencyRequest.request_id == request_id,
            )
            .with_for_update()
        )
        if idem is not None and idem.state != "SUCCEEDED":
            idem.state = "FAILED_RETRYABLE"
            idem.locked_until = None
            idem.last_error_code = error_code[:64]
            idem.last_error_message = error_message[:500]


def ask_question_in_conversation(
    auth: AuthContext,
    conversation_id: str,
    body: AskQuestionRequest,
) -> QATurnResponse:
    """
    三阶段无长锁问答编排：
    1. 短事务校验会话所有权、登记/核对 request_id 幂等账本并读取有限历史，立即提交释放连接；
    2. 在无数据库事务锁状态下调用 D 的 AI 内部接口；
    3. 短事务二次复查引用知识版本、发布就绪状态与用户可见权限，原子落库提问、回答与引用快照。
    """
    assert auth.user_id is not None
    settings = get_settings()
    req_hash = _compute_qa_request_hash(conversation_id, body.question)

    # ---------- 阶段1：短事务登记幂等请求并加载有限授权上下文 ----------
    history_turns: list[ConversationTurnContext] = []
    replay_response: QATurnResponse | None = None

    for _attempt in range(2):
        try:
            with short_transaction() as db:
                conv = db.get(Conversation, conversation_id)
                if conv is None:
                    raise AppError(
                        status_code=404,
                        code="CONVERSATION_NOT_FOUND",
                        message="请求的会话不存在",
                        request_id=body.request_id,
                    )
                if conv.user_id != auth.user_id:
                    raise AppError(
                        status_code=403,
                        code="OBJECT_FORBIDDEN",
                        message="无权向他人的会话发送提问",
                        request_id=body.request_id,
                    )

                now = utc_now()
                idem = db.scalar(
                    select(IdempotencyRequest)
                    .where(
                        IdempotencyRequest.user_id == auth.user_id,
                        IdempotencyRequest.operation_scope == "QA_MESSAGE",
                        IdempotencyRequest.request_id == body.request_id,
                    )
                    .with_for_update()
                )
                if idem is not None:
                    if idem.request_hash != req_hash:
                        raise AppError(
                            status_code=409,
                            code="REQUEST_ID_CONFLICT",
                            message="同一 request_id 已被用于不同会话或不同问题内容，请更换 request_id",
                            request_id=body.request_id,
                        )
                    if idem.state == "SUCCEEDED" and idem.result_resource_id:
                        replay_response = _load_saved_turn_by_answer_id(
                            db,
                            idem.result_resource_id,
                            auth,
                            is_idempotent_replay=True,
                        )
                        break
                    locked_until = ensure_utc(idem.locked_until)
                    if (
                        idem.state == "IN_PROGRESS"
                        and locked_until is not None
                        and locked_until > now
                    ):
                        raise AppError(
                            status_code=409,
                            code="REQUEST_IN_PROGRESS",
                            message="相同 request_id 的提问正在处理中，请稍候",
                            request_id=body.request_id,
                        )
                    idem.state = "IN_PROGRESS"
                    idem.attempt_count += 1
                    idem.locked_until = now + timedelta(seconds=settings.idempotency_lock_seconds)
                    idem.last_error_code = None
                    idem.last_error_message = None
                else:
                    db.add(
                        IdempotencyRequest(
                            id=new_opaque_id("idm"),
                            user_id=auth.user_id,
                            operation_scope="QA_MESSAGE",
                            request_id=body.request_id,
                            request_hash=req_hash,
                            target_id=conversation_id,
                            state="IN_PROGRESS",
                            attempt_count=1,
                            locked_until=now
                            + timedelta(seconds=settings.idempotency_lock_seconds),
                        )
                    )
                    db.flush()

                recent_questions = db.scalars(
                    select(QuestionMessage)
                    .options(
                        selectinload(QuestionMessage.answer).selectinload(Answer.citations)
                    )
                    .where(QuestionMessage.conversation_id == conversation_id)
                    .order_by(QuestionMessage.sequence_no.desc())
                    .limit(settings.qa_history_window_turns)
                ).all()
                hist_knw_ids = list(
                    {
                        cit.knowledge_id
                        for q in recent_questions
                        if q.answer is not None
                        for cit in q.answer.citations
                    }
                )
                hist_docs = (
                    {
                        d.id: d
                        for d in db.scalars(
                            select(KnowledgeDocument).where(
                                KnowledgeDocument.id.in_(hist_knw_ids)
                            )
                        ).all()
                    }
                    if hist_knw_ids
                    else {}
                )
                history_turns = [
                    ConversationTurnContext(
                        question=q.content,
                        answer=q.answer.content,
                        status=q.answer.status,
                    )
                    for q in reversed(recent_questions)
                    if q.answer is not None
                    and _is_historical_answer_permitted_for_context(q.answer, hist_docs, auth)
                ]
            break
        except IntegrityError:
            if _attempt == 1:
                raise AppError(
                    status_code=409,
                    code="REQUEST_IN_PROGRESS",
                    message="相同 request_id 的并发请求正在处理中，请稍后重试",
                    request_id=body.request_id,
                )

    if replay_response is not None:
        return replay_response

    # ---------- 阶段2：无数据库锁状态下调用 D 的 AI 内部模块 ----------
    try:
        ai_service = get_ai_service()
        ai_result: GenerateAnswerResult = ai_service.generate_answer(
            GenerateAnswerRequest(
                request_id=body.request_id,
                question=body.question,
                history=history_turns,
                auth_context=auth,
                timeout_seconds=settings.ai_timeout_seconds,
            )
        )
    except TimeoutError:
        err = _map_ai_unavailable_to_app_error(body.request_id, "AI_TIMEOUT", None)
        _mark_qa_request_failed(auth.user_id, body.request_id, err.code, err.message)
        raise err
    except AppError as exc:
        err = AppError(
            status_code=exc.status_code,
            code=exc.code,
            message=exc.message,
            request_id=body.request_id,
        )
        _mark_qa_request_failed(auth.user_id, body.request_id, err.code, err.message)
        raise err
    except Exception:
        err = _map_ai_unavailable_to_app_error(body.request_id, "AI_UNAVAILABLE", None)
        _mark_qa_request_failed(auth.user_id, body.request_id, err.code, err.message)
        raise err

    if ai_result.status == "UNAVAILABLE":
        err = _map_ai_unavailable_to_app_error(
            body.request_id,
            ai_result.error_code,
            ai_result.error_message,
        )
        _mark_qa_request_failed(auth.user_id, body.request_id, err.code, err.message)
        raise err

    if ai_result.status not in ("ANSWERED", "NEED_CLARIFICATION", "NO_EVIDENCE"):
        err = AppError(
            status_code=502,
            code="AI_INVALID_RESPONSE",
            message="AI模块返回了未约定的结果状态",
            request_id=body.request_id,
        )
        _mark_qa_request_failed(auth.user_id, body.request_id, err.code, err.message)
        raise err

    # ---------- 阶段3：短事务二次复查引用版本与权限并原子保存结果 ----------
    deferred_error: AppError | None = None
    turn_response: QATurnResponse | None = None

    with short_transaction() as db:
        idem = db.scalar(
            select(IdempotencyRequest)
            .where(
                IdempotencyRequest.user_id == auth.user_id,
                IdempotencyRequest.operation_scope == "QA_MESSAGE",
                IdempotencyRequest.request_id == body.request_id,
            )
            .with_for_update()
        )
        if idem is not None and idem.state == "SUCCEEDED" and idem.result_resource_id:
            turn_response = _load_saved_turn_by_answer_id(
                db,
                idem.result_resource_id,
                auth,
                is_idempotent_replay=True,
            )
        else:
            fresh_auth: AuthContext | None = None
            try:
                fresh_auth = reverify_auth_in_tx(db, auth)
            except AppError as exc:
                deferred_error = AppError(
                    status_code=exc.status_code,
                    code=exc.code,
                    message=exc.message,
                    request_id=body.request_id,
                )

            conv: Conversation | None = None
            if deferred_error is None:
                assert fresh_auth is not None
                conv = db.scalar(
                    select(Conversation)
                    .where(Conversation.id == conversation_id)
                    .with_for_update()
                )
                if conv is None or conv.user_id != fresh_auth.user_id:
                    deferred_error = AppError(
                        status_code=404 if conv is None else 403,
                        code="CONVERSATION_NOT_FOUND" if conv is None else "OBJECT_FORBIDDEN",
                        message="目标会话不存在或无访问权限",
                        request_id=body.request_id,
                    )

            if deferred_error is not None:
                if idem is not None:
                    idem.state = "FAILED_RETRYABLE"
                    idem.locked_until = None
                    idem.last_error_code = deferred_error.code
                    idem.last_error_message = deferred_error.message[:500]
            else:
                assert fresh_auth is not None and conv is not None
                verified_citation_rows: list[tuple[KnowledgeDocument, str, str]] = []
                docs_by_id: dict[str, KnowledgeDocument] = {}

                if ai_result.status == "ANSWERED":
                    if not ai_result.citations:
                        deferred_error = AppError(
                            status_code=502,
                            code="AI_INVALID_CITATION",
                            message="模型返回有依据状态但未提供任何有效引用，已拦截无依据回答",
                            request_id=body.request_id,
                        )
                    else:
                        for cit in ai_result.citations:
                            doc = db.get(KnowledgeDocument, cit.knowledge_id)
                            if doc is None:
                                deferred_error = AppError(
                                    status_code=502,
                                    code="AI_INVALID_CITATION",
                                    message="回答引用了不存在的知识ID，已被引用校验拦截",
                                    request_id=body.request_id,
                                )
                                break
                            if not fresh_auth.can_access_knowledge_scope(doc.visibility_scope):
                                deferred_error = AppError(
                                    status_code=403,
                                    code="CITATION_FORBIDDEN",
                                    message="回答引用了当前账号无权查阅的知识资料，已被安全拦截",
                                    request_id=body.request_id,
                                )
                                break
                            if (
                                doc.publish_status != "PUBLISHED"
                                or doc.current_version != cit.version
                                or doc.index_status != "READY"
                                or doc.indexed_version != cit.version
                            ):
                                deferred_error = AppError(
                                    status_code=409,
                                    code="KNOWLEDGE_STATE_CHANGED",
                                    message="回答生成期间所引用的知识已更新或已停用，未保存基于旧知识的回答，请重新提问",
                                    request_id=body.request_id,
                                )
                                break
                            chunk = verify_chunk_belongs_to_snapshot(
                                db,
                                chunk_id=cit.chunk_id,
                                knowledge_id=doc.id,
                                version=doc.current_version,
                            )
                            if chunk is None:
                                deferred_error = AppError(
                                    status_code=502,
                                    code="AI_INVALID_CITATION",
                                    message="回答引用的知识切片ID无效或已失效，已被拦截",
                                    request_id=body.request_id,
                                )
                                break

                            docs_by_id[doc.id] = doc
                            excerpt_text = (cit.excerpt or chunk.content[:240]).strip()[:1000]
                            verified_citation_rows.append((doc, chunk.id, excerpt_text))

                answer_body = (ai_result.answer or "").strip()
                if deferred_error is None and not answer_body:
                    deferred_error = AppError(
                        status_code=502,
                        code="AI_EMPTY_ANSWER",
                        message="问答模块返回了空白回答内容，请稍后重试",
                        request_id=body.request_id,
                    )

                if deferred_error is not None:
                    if idem is not None:
                        idem.state = "FAILED_RETRYABLE"
                        idem.locked_until = None
                        idem.last_error_code = deferred_error.code
                        idem.last_error_message = deferred_error.message[:500]
                else:
                    max_seq = int(
                        db.scalar(
                            select(func.coalesce(func.max(QuestionMessage.sequence_no), 0)).where(
                                QuestionMessage.conversation_id == conv.id
                            )
                        )
                        or 0
                    )
                    now = utc_now()
                    q_msg = QuestionMessage(
                        id=new_opaque_id("qst"),
                        conversation_id=conv.id,
                        user_id=fresh_auth.user_id,
                        request_id=body.request_id,
                        content=body.question,
                        sequence_no=max_seq + 1,
                        created_at=now,
                    )
                    db.add(q_msg)
                    db.flush()

                    ans_row = Answer(
                        id=new_opaque_id("ans"),
                        conversation_id=conv.id,
                        question_message_id=q_msg.id,
                        user_id=fresh_auth.user_id,
                        request_id=body.request_id,
                        status=ai_result.status,
                        content=answer_body,
                        latency_ms=max(0, int(ai_result.latency_ms)),
                        created_at=now,
                    )
                    db.add(ans_row)
                    db.flush()

                    saved_citations: list[AnswerCitation] = []
                    for order_idx, (doc, chunk_id, excerpt_text) in enumerate(
                        verified_citation_rows, start=1
                    ):
                        authoritative_source = (
                            f"{doc.source_name} ({doc.source_url})"
                            if doc.source_url
                            else doc.source_name
                        )
                        cit_row = AnswerCitation(
                            id=new_opaque_id("cit"),
                            answer_id=ans_row.id,
                            citation_order=order_idx,
                            knowledge_id=doc.id,
                            version=doc.current_version,
                            chunk_id=chunk_id,
                            title=doc.title,
                            source=authoritative_source,
                            excerpt=excerpt_text,
                            created_at=now,
                        )
                        db.add(cit_row)
                        saved_citations.append(cit_row)
                    db.flush()

                    if max_seq == 0 and conv.title == DEFAULT_CONVERSATION_TITLE:
                        conv.title = body.question[:40] + (
                            "..." if len(body.question) > 40 else ""
                        )
                    conv.updated_at = now

                    if idem is not None:
                        idem.state = "SUCCEEDED"
                        idem.result_resource_id = ans_row.id
                        idem.locked_until = None
                        idem.last_error_code = None
                        idem.last_error_message = None

                    ans_row.citations = saved_citations
                    ans_row.feedback = None
                    turn_response = _build_turn_response(
                        q_msg,
                        ans_row,
                        docs_by_id,
                        fresh_auth,
                        is_idempotent_replay=False,
                    )

    if deferred_error is not None:
        raise deferred_error
    assert turn_response is not None
    return turn_response


def submit_answer_feedback(
    db: Session,
    auth: AuthContext,
    answer_id: str,
    body: FeedbackSubmitRequest,
) -> FeedbackResponse:
    assert auth.user_id is not None
    ans = db.get(Answer, answer_id)
    if ans is None:
        raise AppError(
            status_code=404,
            code="ANSWER_NOT_FOUND",
            message="目标回答记录不存在",
        )
    if ans.user_id != auth.user_id:
        raise AppError(
            status_code=403,
            code="OBJECT_FORBIDDEN",
            message="只能对本人的问答回答提交反馈",
        )

    existing = db.scalar(
        select(AnswerFeedback)
        .where(
            AnswerFeedback.answer_id == ans.id,
            AnswerFeedback.user_id == auth.user_id,
        )
        .with_for_update()
    )
    now = utc_now()
    if existing is not None:
        existing.rating = body.rating
        existing.reason_code = body.reason_code
        existing.comment = body.comment
        existing.updated_at = now
        db.commit()
        db.refresh(existing)
        return _to_feedback_response(existing, is_updated=True)

    fb = AnswerFeedback(
        id=new_opaque_id("fbk"),
        answer_id=ans.id,
        user_id=auth.user_id,
        rating=body.rating,
        reason_code=body.reason_code,
        comment=body.comment,
        created_at=now,
        updated_at=now,
    )
    db.add(fb)
    db.commit()
    db.refresh(fb)
    return _to_feedback_response(fb, is_updated=False)
