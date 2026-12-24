"""V0 业务服务：公开切片加载、D 引用校验、幂等防重与原子落库。"""
from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models.base import utc_now
from app.models.conversation import Conversation, ConversationTurn
from app.models.identity import User
from app.models.knowledge import KnowledgeChunk, KnowledgeDocument

logger = logging.getLogger(__name__)

VALID_STATUSES = {"ANSWERED", "NO_EVIDENCE"}
DEFAULT_CONVERSATION_TITLE = "校园事务咨询"


def load_public_chunks(db: Session) -> list[dict[str, Any]]:
    """仅读取公开、已发布、启用且版本一致的知识切片交给成员 D。"""
    stmt = (
        select(KnowledgeChunk, KnowledgeDocument)
        .join(
            KnowledgeDocument,
            KnowledgeChunk.knowledge_id == KnowledgeDocument.id,
        )
        .where(
            KnowledgeDocument.visibility == "PUBLIC",
            KnowledgeDocument.status == "PUBLISHED",
            KnowledgeChunk.is_active.is_(True),
            KnowledgeChunk.version == KnowledgeDocument.version,
        )
        .order_by(
            KnowledgeDocument.id.asc(),
            KnowledgeChunk.chunk_index.asc(),
            KnowledgeChunk.id.asc(),
        )
    )
    rows = db.execute(stmt).all()
    return [
        {
            "knowledge_id": doc.id,
            "version": int(doc.version),
            "chunk_id": chunk.id,
            "title": doc.title,
            "source": doc.source,
            "excerpt": chunk.excerpt,
        }
        for chunk, doc in rows
    ]


def validate_ai_response(
    request_id: str,
    ai_result: Any,
    allowed_chunks: list[dict[str, Any]],
) -> tuple[str, str, list[dict[str, Any]]]:
    """核对 D 返回结构与引用集合完全来自本次传入的有效公开切片。"""
    if not isinstance(ai_result, dict):
        raise AppError(502, "AI_INVALID_RESPONSE", "问答服务返回格式异常")

    if ai_result.get("request_id") != request_id:
        raise AppError(502, "AI_INVALID_RESPONSE", "问答服务返回的 request_id 不匹配")

    status = ai_result.get("status")
    if not isinstance(status, str) or status not in VALID_STATUSES:
        raise AppError(502, "AI_INVALID_RESPONSE", "问答服务返回了无效状态")

    answer = ai_result.get("answer")
    if not isinstance(answer, str) or not answer.strip():
        raise AppError(502, "AI_INVALID_RESPONSE", "问答服务未返回有效回答")
    normalized_answer = answer.strip()

    citations = ai_result.get("citations")
    if not isinstance(citations, list):
        raise AppError(502, "AI_INVALID_RESPONSE", "问答服务返回的引用格式异常")

    if status == "NO_EVIDENCE":
        if citations:
            raise AppError(
                502, "AI_INVALID_RESPONSE", "无依据响应不应包含引用条目"
            )
        return status, normalized_answer, []

    if not citations:
        raise AppError(
            502, "AI_INVALID_RESPONSE", "已回答状态缺少可核验的引用来源"
        )

    allowed_map: dict[tuple[str, int, str], dict[str, Any]] = {
        (c["knowledge_id"], int(c["version"]), c["chunk_id"]): c
        for c in allowed_chunks
    }

    verified: list[dict[str, Any]] = []
    for item in citations:
        if not isinstance(item, dict):
            raise AppError(502, "AI_INVALID_RESPONSE", "引用条目格式异常")

        knowledge_id = item.get("knowledge_id")
        version = item.get("version")
        chunk_id = item.get("chunk_id")
        title = item.get("title")
        source = item.get("source")
        excerpt = item.get("excerpt")

        if (
            not isinstance(knowledge_id, str)
            or not isinstance(chunk_id, str)
            or not isinstance(title, str)
            or not isinstance(source, str)
            or not isinstance(excerpt, str)
            or not isinstance(version, int)
            or isinstance(version, bool)
            or not excerpt.strip()
        ):
            raise AppError(502, "AI_INVALID_RESPONSE", "引用字段类型不完整")

        matched = allowed_map.get((knowledge_id, version, chunk_id))
        if matched is None:
            raise AppError(
                502, "AI_INVALID_RESPONSE", "引用切片不在本次允许的公开知识集合内"
            )
        if title != matched["title"] or source != matched["source"]:
            raise AppError(
                502, "AI_INVALID_RESPONSE", "引用元数据与传入切片不一致"
            )
        if excerpt not in matched["excerpt"]:
            raise AppError(
                502, "AI_INVALID_RESPONSE", "引用摘录与传入切片原文不一致"
            )

        verified.append(
            {
                "knowledge_id": matched["knowledge_id"],
                "version": int(matched["version"]),
                "chunk_id": matched["chunk_id"],
                "title": matched["title"],
                "source": matched["source"],
                "excerpt": excerpt,
            }
        )

    return status, normalized_answer, verified


def create_conversation(db: Session, current_user: User) -> Conversation:
    """为当前登录学生创建一条新的咨询会话。"""
    conv = Conversation(
        user_id=str(current_user.id),
        title=DEFAULT_CONVERSATION_TITLE,
    )
    db.add(conv)
    try:
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        logger.error("创建咨询会话失败")
        raise AppError(500, "DATABASE_ERROR", "创建会话失败，请稍后重试") from exc
    return conv


def get_owned_conversation(
    db: Session, conversation_id: str, current_user: User
) -> Conversation:
    """按会话 ID 查询并严格校验当前用户归属。"""
    conv = db.get(Conversation, conversation_id)
    if conv is None:
        raise AppError(404, "NOT_FOUND", "目标会话不存在")
    if str(conv.user_id) != str(current_user.id):
        raise AppError(403, "FORBIDDEN", "无权访问他人会话")
    return conv


def get_conversation_detail(
    db: Session, conversation_id: str, current_user: User
) -> tuple[Conversation, list[ConversationTurn]]:
    """读取本人会话详情及按时间正序排列的问答轮次。"""
    conv = get_owned_conversation(db, conversation_id, current_user)
    stmt = (
        select(ConversationTurn)
        .where(
            ConversationTurn.conversation_id == conv.id,
            ConversationTurn.user_id == str(current_user.id),
        )
        .order_by(ConversationTurn.created_at.asc(), ConversationTurn.id.asc())
    )
    turns = list(db.execute(stmt).scalars().all())
    return conv, turns


def _find_turn_by_request(
    db: Session, conversation_id: str, user_id: str, request_id: str
) -> ConversationTurn | None:
    stmt = select(ConversationTurn).where(
        ConversationTurn.conversation_id == conversation_id,
        ConversationTurn.user_id == user_id,
        ConversationTurn.request_id == request_id,
    )
    return db.execute(stmt).scalar_one_or_none()


def send_message(
    db: Session,
    *,
    conversation_id: str,
    current_user: User,
    request_id: str,
    question: str,
    ai_service: Any,
) -> ConversationTurn:
    """校验归属与幂等性，调用 D 生成回答，核验引用后在同一事务内原子写入。"""
    user_id = str(current_user.id)
    conv = get_owned_conversation(db, conversation_id, current_user)

    existing = _find_turn_by_request(db, conv.id, user_id, request_id)
    if existing is not None:
        if existing.question == question:
            return existing
        raise AppError(409, "CONFLICT", "相同 request_id 对应的问题内容不一致")

    chunks = load_public_chunks(db)
    ai_req = {
        "request_id": request_id,
        "question": question,
        "chunks": chunks,
    }

    try:
        ai_result = ai_service.generate_answer(ai_req)
    except AppError:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        logger.error("调用问答服务失败")
        raise AppError(502, "AI_SERVICE_ERROR", "问答服务暂不可用") from exc

    status, answer, verified_citations = validate_ai_response(
        request_id, ai_result, chunks
    )

    turn = ConversationTurn(
        conversation_id=conv.id,
        user_id=user_id,
        request_id=request_id,
        question=question,
        status=status,
        answer=answer,
        citations_json=verified_citations,
    )
    conv.updated_at = utc_now()
    db.add(turn)

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raced = _find_turn_by_request(db, conv.id, user_id, request_id)
        if raced is not None:
            if raced.question == question:
                return raced
            raise AppError(
                409, "CONFLICT", "相同 request_id 对应的问题内容不一致"
            ) from exc
        logger.error("保存问答轮次触发约束冲突")
        raise AppError(500, "DATABASE_ERROR", "保存问答记录失败") from exc
    except SQLAlchemyError as exc:
        db.rollback()
        logger.error("保存问答轮次失败，已回滚")
        raise AppError(500, "DATABASE_ERROR", "保存问答记录失败") from exc

    return turn


def turn_to_dict(turn: ConversationTurn) -> dict[str, Any]:
    """将 ConversationTurn ORM 行转换为 HTTP 契约规定的单轮结构。"""
    return {
        "question_id": turn.question_id,
        "answer_id": turn.answer_id,
        "question": turn.question,
        "status": turn.status,
        "answer": turn.answer,
        "citations": list(turn.citations_json or []),
    }
