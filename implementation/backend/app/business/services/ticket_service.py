from __future__ import annotations

import hashlib
import json

from sqlalchemy import func, select, and_, or_
from app.models.identity import DispatchScope, TicketRead
from app.identity.deps import reverify_auth_in_tx
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.ai.contracts import ConversationTurnContext, TicketSummaryRequest
from app.ai.stub import get_ai_service
from app.business.schemas.common import PageResponse, validate_pagination
from app.business.schemas.ticket import (
    StaffAssigneeOptionResponse,
    StaffTicketAssignRequest,
    StaffTicketCloseRequest,
    StaffTicketReplyRequest,
    TicketContextTurnSnapshot,
    TicketCreateRequest,
    TicketDetailResponse,
    TicketDraftSummaryRequest,
    TicketDraftSummaryResponse,
    TicketEventItemResponse,
    TicketReplyItemResponse,
    TicketStatusLiteral,
    TicketSummaryResponse,
)
from app.core.config import get_settings
from app.core.database import short_transaction
from app.core.errors import AppError
from app.core.ids import new_opaque_id
from app.core.logging import get_current_request_id
from app.core.time import utc_now
from app.identity.contracts import (
    ALL_CAMPUS_CATEGORIES,
    CampusCategoryLiteral,
    DEFAULT_CAMPUS_CATEGORY,
    ROLE_ADMIN,
    ROLE_STAFF,
    AuthContext,
)
from app.models.idempotency import IdempotencyRequest
from app.models.identity import StaffTicketScope, User, UserRole
from app.models.knowledge import KnowledgeDocument
from app.models.qa import Answer, Conversation, QuestionMessage
from app.models.ticket import Ticket, TicketEvent, TicketReply

_TICKET_STATUS_LABELS: dict[str, str] = {
    "OPEN": "待分派",
    "ASSIGNED": "处理中（已分派）",
    "REPLIED": "已回复待结单",
    "CLOSED": "已关闭",
}


def _compute_ticket_request_hash(body: TicketCreateRequest) -> str:
    canonical = json.dumps(
        {
            "title": body.title,
            "confirmed_question": body.confirmed_question,
            "category": body.category,
            "description": (body.description or "").strip() or None,
            "conversation_id": body.conversation_id,
            "answer_id": body.answer_id,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _load_display_names(db: Session, user_ids: set[str]) -> dict[str, str]:
    clean_ids = [uid for uid in user_ids if uid]
    if not clean_ids:
        return {}
    rows = db.execute(
        select(User.id, User.display_name).where(User.id.in_(clean_ids))
    ).all()
    return {str(uid): str(name) for uid, name in rows}


def _to_ticket_summary(
    ticket: Ticket,
    names: dict[str, str],
) -> TicketSummaryResponse:
    status_lit: TicketStatusLiteral = ticket.status  # type: ignore[assignment]
    return TicketSummaryResponse(
        id=ticket.id,
        title=ticket.title,
        confirmed_question=ticket.confirmed_question,
        category=ticket.category,
        status=status_lit,
        status_label=_TICKET_STATUS_LABELS.get(ticket.status, ticket.status),
        user_id=ticket.user_id,
        submitter_display_name=names.get(ticket.user_id, "未知用户"),
        assignee_id=ticket.assignee_id,
        assignee_display_name=(
            names.get(ticket.assignee_id, "未知工作人员") if ticket.assignee_id else None
        ),
        conversation_id=ticket.conversation_id,
        answer_id=ticket.answer_id,
        assigned_at=ticket.assigned_at,
        replied_at=ticket.replied_at,
        closed_at=ticket.closed_at,
        created_at=ticket.created_at,
        updated_at=ticket.updated_at,
    )


def _to_ticket_detail(
    db: Session,
    ticket: Ticket,
    *,
    is_idempotent_replay: bool = False,
) -> TicketDetailResponse:
    user_ids: set[str] = {ticket.user_id}
    if ticket.assignee_id:
        user_ids.add(ticket.assignee_id)
    for r in ticket.replies:
        user_ids.add(r.author_id)
    for ev in ticket.events:
        user_ids.add(ev.actor_id)
    transfers = {}
    for ev in ticket.events:
        if ev.event_type == "ASSIGNED":
            try:
                data = json.loads(ev.detail_json or "{}")
            except ValueError:
                continue
            if isinstance(data, dict):
                pair = tuple(data.get(k) for k in ("previous_id", "assignee_id"))
                transfers[ev.id] = pair
                user_ids.update(uid for uid in pair if isinstance(uid, str))
    names = _load_display_names(db, user_ids)

    try:
        raw_snapshot = json.loads(ticket.context_snapshot_json or "[]")
        snapshot_items = [TicketContextTurnSnapshot(**item) for item in raw_snapshot]
    except Exception:
        snapshot_items = []

    summary = _to_ticket_summary(ticket, names)
    return TicketDetailResponse(
        **summary.model_dump(),
        description=ticket.description,
        resolution_note=ticket.resolution_note,
        context_snapshot=snapshot_items,
        replies=[
            TicketReplyItemResponse(
                id=r.id,
                author_id=r.author_id,
                author_display_name=names.get(r.author_id, "工作人员"),
                author_role=r.author_role,
                content=r.content,
                created_at=r.created_at,
            )
            for r in ticket.replies
        ],
        events=[
            TicketEventItemResponse(
                id=ev.id,
                actor_id=ev.actor_id,
                actor_display_name=names.get(ev.actor_id, "系统用户"),
                event_type=ev.event_type,
                previous_handler=names.get(transfers.get(ev.id, (None, None))[0]),
                next_handler=names.get(transfers.get(ev.id, (None, None))[1]),
                from_status=ev.from_status,
                to_status=ev.to_status,
                created_at=ev.created_at,
            )
            for ev in ticket.events
        ],
        is_idempotent_replay=is_idempotent_replay,
    )


def _extract_authorized_conversation_context(
    db: Session,
    auth: AuthContext,
    conversation_id: str,
    answer_id: str | None = None,
    max_turns: int = 5,
) -> tuple[list[TicketContextTurnSnapshot], list[ConversationTurnContext]]:
    assert auth.user_id is not None
    conv = db.get(Conversation, conversation_id)
    if conv is None:
        raise AppError(
            status_code=404,
            code="CONVERSATION_NOT_FOUND",
            message="关联的问答会话不存在",
        )
    if conv.user_id != auth.user_id:
        raise AppError(
            status_code=403,
            code="OBJECT_FORBIDDEN",
            message="无权将他人的问答会话关联至工单",
        )

    target_seq: int | None = None
    if answer_id:
        focus_ans = db.scalar(
            select(Answer)
            .options(selectinload(Answer.question))
            .where(Answer.id == answer_id)
        )
        if focus_ans is None:
            raise AppError(
                status_code=404,
                code="ANSWER_NOT_FOUND",
                message="关联的回答记录不存在",
            )
        if focus_ans.user_id != auth.user_id or focus_ans.conversation_id != conv.id:
            raise AppError(
                status_code=403,
                code="OBJECT_FORBIDDEN",
                message="关联的回答记录不属于当前用户或指定会话",
            )
        if focus_ans.question is not None:
            target_seq = focus_ans.question.sequence_no

    stmt = (
        select(QuestionMessage)
        .options(selectinload(QuestionMessage.answer).selectinload(Answer.citations))
        .where(QuestionMessage.conversation_id == conv.id)
    )
    if target_seq is not None:
        stmt = stmt.where(QuestionMessage.sequence_no <= target_seq)
    recent_q = db.scalars(
        stmt.order_by(QuestionMessage.sequence_no.desc()).limit(max_turns)
    ).all()
    ordered_q = list(reversed(recent_q))

    knw_ids = list(
        {
            c.knowledge_id
            for q in ordered_q
            if q.answer is not None
            for c in q.answer.citations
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

    snapshots: list[TicketContextTurnSnapshot] = []
    ai_turns: list[ConversationTurnContext] = []
    for q in ordered_q:
        ans = q.answer
        citations_permitted = True
        if ans is not None:
            for c in ans.citations:
                doc = docs_by_id.get(c.knowledge_id)
                if (
                    doc is None
                    or doc.publish_status != "PUBLISHED"
                    or not auth.can_access_knowledge_scope(doc.visibility_scope)
                ):
                    citations_permitted = False
                    break

        snapshots.append(
            TicketContextTurnSnapshot(
                question_id=q.id,
                answer_id=ans.id if ans else None,
                question=q.content,
                answer=(ans.content if (ans and citations_permitted) else None),
                answer_status=(ans.status if ans else None),
                citation_titles=(
                    [c.title for c in ans.citations] if (ans and citations_permitted) else []
                ),
            )
        )
        if ans is not None and citations_permitted:
            ai_turns.append(
                ConversationTurnContext(
                    question=q.content,
                    answer=ans.content,
                    status=ans.status,
                )
            )
    return snapshots, ai_turns


def _normalize_category(raw: str | None) -> CampusCategoryLiteral:
    candidate = (raw or "").strip().upper()
    if candidate in ALL_CAMPUS_CATEGORIES:
        return candidate  # type: ignore[return-value]
    return DEFAULT_CAMPUS_CATEGORY


def generate_ticket_draft_summary(
    auth: AuthContext,
    body: TicketDraftSummaryRequest,
) -> TicketDraftSummaryResponse:
    """
    先通过短只读事务核对会话归属并提取获授权上下文，释放数据库连接后调用D生成建议摘要；
    支持无成功回答、无 answer_id 或无会话时传入 draft_question 预填，AI异常时平滑降级不阻塞人工建单。
    """
    settings = get_settings()
    snapshots: list[TicketContextTurnSnapshot] = []
    ai_turns: list[ConversationTurnContext] = []
    effective_conv_id = body.conversation_id

    if effective_conv_id or body.answer_id:
        with short_transaction() as db:
            if not effective_conv_id and body.answer_id:
                ans = db.get(Answer, body.answer_id)
                if ans is None:
                    raise AppError(
                        status_code=404,
                        code="ANSWER_NOT_FOUND",
                        message="关联的回答记录不存在",
                    )
                if ans.user_id != auth.user_id:
                    raise AppError(
                        status_code=403,
                        code="OBJECT_FORBIDDEN",
                        message="无权关联他人的回答记录",
                    )
                effective_conv_id = ans.conversation_id
            assert effective_conv_id is not None
            snapshots, ai_turns = _extract_authorized_conversation_context(
                db,
                auth,
                effective_conv_id,
                body.answer_id,
            )

    if body.draft_question:
        ai_turns = [
            *ai_turns,
            ConversationTurnContext(
                question=body.draft_question,
                answer="",
                status="UNANSWERED_DRAFT",
            ),
        ]

    fallback_q = (
        body.draft_question
        or (snapshots[-1].question if snapshots else None)
        or "需要人工协助处理校园事务咨询"
    )
    fallback_title = f"咨询：{fallback_q[:40]}" + ("..." if len(fallback_q) > 40 else "")

    try:
        ai_service = get_ai_service()
        summary = ai_service.generate_ticket_summary(
            TicketSummaryRequest(
                request_id=get_current_request_id(),
                conversation_id=effective_conv_id or "",
                focus_answer_id=body.answer_id,
                turns=ai_turns,
                auth_context=auth,
                timeout_seconds=settings.ai_timeout_seconds,
            )
        )
        return TicketDraftSummaryResponse(
            conversation_id=effective_conv_id,
            answer_id=body.answer_id,
            suggested_title=(summary.title or fallback_title).strip()[:200],
            suggested_question=(summary.question_summary or fallback_q).strip()[:4000],
            suggested_category=_normalize_category(summary.suggested_category),
            context_preview=snapshots,
            is_ai_generated=True,
            notice="以上工单摘要由AI根据您的问题上下文生成，请核对或修改后确认提交。",
        )
    except Exception:
        return TicketDraftSummaryResponse(
            conversation_id=effective_conv_id,
            answer_id=body.answer_id,
            suggested_title=fallback_title,
            suggested_question=fallback_q,
            suggested_category=DEFAULT_CAMPUS_CATEGORY,
            context_preview=snapshots,
            is_ai_generated=False,
            notice="AI摘要服务暂不可用，已为您预填原始提问内容，确认或补充说明后即可直接提交工单。",
        )


def create_ticket(
    db: Session,
    auth: AuthContext,
    body: TicketCreateRequest,
) -> tuple[TicketDetailResponse, bool]:
    """创建工单：按 (user_id, TICKET_CREATE, request_id) 保证幂等与内容一致性校验。返回 (detail, is_replay)。"""
    assert auth.user_id is not None
    req_hash = _compute_ticket_request_hash(body)

    idem = db.scalar(
        select(IdempotencyRequest)
        .where(
            IdempotencyRequest.user_id == auth.user_id,
            IdempotencyRequest.operation_scope == "TICKET_CREATE",
            IdempotencyRequest.request_id == body.request_id,
        )
        .with_for_update()
    )
    if idem is not None:
        if idem.request_hash != req_hash:
            raise AppError(
                status_code=409,
                code="REQUEST_ID_CONFLICT",
                message="同一 request_id 已被用于不同内容的工单提交，请更换 request_id",
                request_id=body.request_id,
            )
        if idem.state == "SUCCEEDED" and idem.result_resource_id:
            existing_ticket = db.scalar(
                select(Ticket)
                .options(selectinload(Ticket.replies), selectinload(Ticket.events))
                .where(Ticket.id == idem.result_resource_id)
            )
            if existing_ticket is not None:
                return _to_ticket_detail(db, existing_ticket, is_idempotent_replay=True), True

    snapshots: list[TicketContextTurnSnapshot] = []
    effective_conv_id = body.conversation_id
    if body.answer_id and not effective_conv_id:
        ans = db.get(Answer, body.answer_id)
        if ans is None:
            raise AppError(
                status_code=404,
                code="ANSWER_NOT_FOUND",
                message="关联的回答记录不存在",
                request_id=body.request_id,
            )
        if ans.user_id != auth.user_id:
            raise AppError(
                status_code=403,
                code="OBJECT_FORBIDDEN",
                message="无权关联他人的回答记录",
                request_id=body.request_id,
            )
        effective_conv_id = ans.conversation_id

    if effective_conv_id:
        snapshots, _ = _extract_authorized_conversation_context(
            db,
            auth,
            effective_conv_id,
            body.answer_id,
        )

    now = utc_now()
    ticket = Ticket(
        id=new_opaque_id("tkt"),
        user_id=auth.user_id,
        request_id=body.request_id,
        conversation_id=effective_conv_id,
        answer_id=body.answer_id,
        title=body.title,
        confirmed_question=body.confirmed_question,
        description=(body.description or "").strip() or None,
        category=body.category,
        context_snapshot_json=json.dumps(
            [item.model_dump() for item in snapshots],
            ensure_ascii=False,
        ),
        status="OPEN",
        created_at=now,
        updated_at=now,
    )
    db.add(ticket)
    db.flush()

    ev = TicketEvent(
        id=new_opaque_id("tev"),
        ticket_id=ticket.id,
        actor_id=auth.user_id,
        event_type="CREATED",
        from_status=None,
        to_status="OPEN",
        created_at=now,
    )
    db.add(ev)

    if idem is None:
        db.add(
            IdempotencyRequest(
                id=new_opaque_id("idm"),
                user_id=auth.user_id,
                operation_scope="TICKET_CREATE",
                request_id=body.request_id,
                request_hash=req_hash,
                target_id=ticket.id,
                state="SUCCEEDED",
                result_resource_id=ticket.id,
                attempt_count=1,
            )
        )
    else:
        idem.state = "SUCCEEDED"
        idem.result_resource_id = ticket.id
        idem.locked_until = None

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing_idem = db.scalar(
            select(IdempotencyRequest).where(
                IdempotencyRequest.user_id == auth.user_id,
                IdempotencyRequest.operation_scope == "TICKET_CREATE",
                IdempotencyRequest.request_id == body.request_id,
            )
        )
        if existing_idem and existing_idem.request_hash != req_hash:
            raise AppError(
                status_code=409,
                code="REQUEST_ID_CONFLICT",
                message="同一 request_id 已被用于不同内容的工单提交",
                request_id=body.request_id,
            )
        if existing_idem and existing_idem.result_resource_id:
            existing_ticket = db.scalar(
                select(Ticket)
                .options(selectinload(Ticket.replies), selectinload(Ticket.events))
                .where(Ticket.id == existing_idem.result_resource_id)
            )
            if existing_ticket is not None:
                return _to_ticket_detail(db, existing_ticket, is_idempotent_replay=True), True
        raise

    loaded = db.scalar(
        select(Ticket)
        .options(selectinload(Ticket.replies), selectinload(Ticket.events))
        .where(Ticket.id == ticket.id)
    )
    assert loaded is not None
    return _to_ticket_detail(db, loaded, is_idempotent_replay=False), False


def list_my_tickets(
    db: Session,
    auth: AuthContext,
    *,
    page: int,
    page_size: int,
    status: str | None = None,
) -> PageResponse[TicketSummaryResponse]:
    assert auth.user_id is not None
    page, page_size, offset = validate_pagination(page, page_size)
    filters = [Ticket.user_id == auth.user_id]
    if status and status.strip():
        filters.append(Ticket.status == status.strip().upper())

    total = int(db.scalar(select(func.count(Ticket.id)).where(*filters)) or 0)
    tickets = db.scalars(
        select(Ticket)
        .where(*filters)
        .order_by(Ticket.updated_at.desc())
        .offset(offset)
        .limit(page_size)
    ).all()

    uids = {t.user_id for t in tickets} | {t.assignee_id for t in tickets if t.assignee_id}
    names = _load_display_names(db, uids)
    return PageResponse(
        items=[_to_ticket_summary(t, names) for t in tickets],
        total=total,
        page=page,
        page_size=page_size,
    )


def get_my_ticket_detail(
    db: Session,
    auth: AuthContext,
    ticket_id: str,
) -> TicketDetailResponse:
    assert auth.user_id is not None
    ticket = db.scalar(
        select(Ticket)
        .options(selectinload(Ticket.replies), selectinload(Ticket.events))
        .where(Ticket.id == ticket_id)
    )
    if ticket is None:
        raise AppError(
            status_code=404,
            code="TICKET_NOT_FOUND",
            message="请求的工单不存在",
        )
    if ticket.user_id != auth.user_id:
        raise AppError(
            status_code=403,
            code="OBJECT_FORBIDDEN",
            message="无权查看他人的个人工单详情",
        )
    return _to_ticket_detail(db, ticket)


def dispatch_codes(db, auth):
    if ROLE_ADMIN in auth.roles:
        return ALL_CAMPUS_CATEGORIES
    grants = set(db.scalars(select(DispatchScope.scope_code).where(DispatchScope.user_id == auth.user_id)))
    return {cat for cat in ALL_CAMPUS_CATEGORIES if auth.can_handle_ticket_category(cat)
            and (cat in grants or "*" in grants)}


def visible(db, auth):
    if ROLE_ADMIN in auth.roles:
        return True
    categories = [cat for cat in ALL_CAMPUS_CATEGORIES if auth.can_handle_ticket_category(cat)]
    return and_(Ticket.category.in_(categories), or_(
        and_(Ticket.status == "OPEN", Ticket.assignee_id.is_(None)),
        Ticket.assignee_id == auth.user_id, Ticket.category.in_(dispatch_codes(db, auth))))


def covered_categories(db):
    rows = set(db.scalars(select(StaffTicketScope.scope_code).join(User, User.id == StaffTicketScope.user_id)
        .where(User.is_active.is_(True), User.roles.any(UserRole.role_code == ROLE_STAFF),
               ~User.roles.any(UserRole.role_code == ROLE_ADMIN))))
    return ALL_CAMPUS_CATEGORIES if "*" in rows else rows


def _assert_staff_authorized_for_ticket(db, auth, ticket):
    if not db.scalar(select(Ticket.id).where(Ticket.id == ticket.id, visible(db, auth))):
        raise AppError(status_code=403, code="STAFF_SCOPE_FORBIDDEN", message="工单已转交或权限已变更，请刷新列表。")
    if not auth.can_handle_ticket_category(ticket.category):
        raise AppError(
            status_code=403,
            code="STAFF_SCOPE_FORBIDDEN",
            message=f"该工单所属分类（{ticket.category}）不在您的工作人员授权处理范围内",
        )


def list_staff_tickets(
    db: Session,
    auth: AuthContext,
    *,
    page: int,
    page_size: int,
    status: str | None = None,
    category: str | None = None,
    assigned_to_me: bool = False,
    group: str = "",
    q: str = "",
) -> PageResponse[TicketSummaryResponse]:
    assert auth.user_id is not None
    page, page_size, offset = validate_pagination(page, page_size)

    is_unrestricted = ROLE_ADMIN in auth.roles or "*" in auth.staff_ticket_scopes
    if not is_unrestricted and not auth.staff_ticket_scopes:
        return PageResponse(items=[], total=0, page=page, page_size=page_size)

    filters = [visible(db, auth)]
    if q.strip():
        filters.append(Ticket.title.contains(q.strip(), autoescape=True))
    if group == "queue":
        filters.extend([Ticket.assignee_id.is_(None), Ticket.status == "OPEN"])
    elif group == "supervise":
        filters.extend([Ticket.category.in_(dispatch_codes(db, auth)), Ticket.assignee_id != auth.user_id])
    elif group == "gap":
        if ROLE_ADMIN not in auth.roles:
            raise AppError(status_code=403, code="FORBIDDEN", message="仅管理员可查看覆盖缺口")
        filters.extend([Ticket.status == "OPEN", Ticket.category.not_in(covered_categories(db))])
    if not is_unrestricted:
        filters.append(Ticket.category.in_(list(auth.staff_ticket_scopes)))

    if category and category.strip():
        cat = category.strip()
        if not auth.can_handle_ticket_category(cat):
            raise AppError(
                status_code=403,
                code="STAFF_SCOPE_FORBIDDEN",
                message=f"您未被授权查询分类为 {cat} 的工单",
            )
        filters.append(Ticket.category == cat)

    if status and status.strip():
        filters.append(Ticket.status == status.strip().upper())

    if assigned_to_me:
        filters.append(Ticket.assignee_id == auth.user_id)

    total = int(db.scalar(select(func.count(Ticket.id)).where(*filters)) or 0)
    tickets = db.scalars(
        select(Ticket)
        .where(*filters)
        .order_by(Ticket.updated_at.desc())
        .offset(offset)
        .limit(page_size)
    ).all()

    uids = {t.user_id for t in tickets} | {t.assignee_id for t in tickets if t.assignee_id}
    names = _load_display_names(db, uids)
    covered = covered_categories(db) if ROLE_ADMIN in auth.roles else ALL_CAMPUS_CATEGORIES
    summaries = [_to_ticket_summary(t, names) for t in tickets]
    for row in summaries:
        row.uncovered = row.status == "OPEN" and row.category not in covered
    return PageResponse(
        items=summaries,
        total=total,
        page=page,
        page_size=page_size,
    )


def list_authorized_staff_assignees(
    db: Session,
    auth: AuthContext,
    *,
    category: str | None = None,
) -> list[StaffAssigneeOptionResponse]:
    """返回指定分类（或当前工作人员可见分类）下获授权接收工单的活跃工作人员与管理员列表。"""
    if not category or not category.strip():
        raise AppError(status_code=422, code="CATEGORY_REQUIRED", message="请选择工单分类")
    cat: str | None = None
    if category and category.strip():
        cat = category.strip().upper()
        if cat not in ALL_CAMPUS_CATEGORIES:
            raise AppError(
                status_code=422,
                code="INVALID_CATEGORY",
                message=f"工单分类无效：{category}",
            )
        if cat not in dispatch_codes(db, auth):
            raise AppError(
                status_code=403,
                code="STAFF_SCOPE_FORBIDDEN",
                message="没有该分类的分派权限",
            )

    candidate_users = db.scalars(
        select(User)
        .options(selectinload(User.roles), selectinload(User.staff_scopes))
        .where(User.is_active.is_(True))
        .order_by(User.display_name.asc())
    ).all()

    items: list[StaffAssigneeOptionResponse] = []
    for u in candidate_users:
        r_codes = sorted({r.role_code for r in u.roles})
        if ROLE_ADMIN not in r_codes and ROLE_STAFF not in r_codes:
            continue
        s_codes = sorted({s.scope_code for s in u.staff_scopes})
        if cat is not None:
            can_take = ROLE_ADMIN in r_codes or "*" in s_codes or cat in s_codes
            if not can_take:
                continue
        items.append(
            StaffAssigneeOptionResponse(
                id=u.id,
                display_name=u.display_name,
                roles=r_codes,
                staff_ticket_scopes=(["*"] if ROLE_ADMIN in r_codes and not s_codes else s_codes),
            )
        )
    return items


def get_staff_ticket_detail(
    db: Session,
    auth: AuthContext,
    ticket_id: str,
) -> TicketDetailResponse:
    ticket = db.scalar(
        select(Ticket)
        .options(selectinload(Ticket.replies), selectinload(Ticket.events))
        .where(Ticket.id == ticket_id)
    )
    if ticket is None:
        raise AppError(
            status_code=404,
            code="TICKET_NOT_FOUND",
            message="请求的工单不存在",
        )
    _assert_staff_authorized_for_ticket(db, auth, ticket)
    return _to_ticket_detail(db, ticket)


def _verify_target_assignee(db: Session, assignee_id: str, category: str) -> User:
    target = db.get(User, assignee_id, with_for_update=True, populate_existing=True)
    if target is None or not target.is_active:
        raise AppError(
            status_code=404,
            code="ASSIGNEE_NOT_FOUND",
            message="指定的工单接收人员不存在或已停用",
        )
    target_roles = set(
        db.scalars(select(UserRole.role_code).where(UserRole.user_id == target.id)).all()
    )
    if not (target_roles & {ROLE_STAFF, ROLE_ADMIN}):
        raise AppError(
            status_code=422,
            code="INVALID_ASSIGNEE_ROLE",
            message="工单只能分派给具有工作人员或管理员角色的账号",
        )
    if ROLE_ADMIN not in target_roles:
        target_scopes = set(
            db.scalars(
                select(StaffTicketScope.scope_code).where(StaffTicketScope.user_id == target.id)
            ).all()
        )
        if "*" not in target_scopes and category not in target_scopes:
            raise AppError(
                status_code=403,
                code="ASSIGNEE_OUT_OF_SCOPE",
                message=f"目标工作人员不具备分类 {category} 的工单处理授权",
            )
    return target


def assign_staff_ticket(
    db: Session,
    auth: AuthContext,
    ticket_id: str,
    body: StaffTicketAssignRequest,
) -> TicketDetailResponse:
    assert auth.user_id is not None
    ticket = db.scalar(
        select(Ticket)
        .options(selectinload(Ticket.replies), selectinload(Ticket.events))
        .where(Ticket.id == ticket_id)
        .with_for_update()
    )
    if ticket is None:
        raise AppError(
            status_code=404,
            code="TICKET_NOT_FOUND",
            message="请求的工单不存在",
        )
    auth = reverify_auth_in_tx(db, auth)
    if not body.assignee_id and ticket.assignee_id and auth.can_handle_ticket_category(ticket.category):
        raise AppError(status_code=409, code="ALREADY_CLAIMED", message="该单已有处理人，请刷新列表")
    _assert_staff_authorized_for_ticket(db, auth, ticket)
    if ticket.status == "CLOSED":
        raise AppError(
            status_code=409,
            code="INVALID_STATE_TRANSITION",
            message="已关闭的工单不能重新分派",
        )
    if ticket.status not in ("OPEN", "ASSIGNED", "REPLIED"):
        raise AppError(
            status_code=409,
            code="INVALID_STATE_TRANSITION",
            message=f"当前工单状态 {ticket.status} 不允许执行分派操作",
        )

    raw = body.assignee_id
    if raw is not None and not raw.strip():
        raise AppError(status_code=422, code="INVALID_ASSIGNEE", message="处理人不能为空白")
    target_assignee_id = raw.strip() if raw else auth.user_id
    claim = ticket.status == "OPEN" and ticket.assignee_id is None and target_assignee_id == auth.user_id
    if not claim and ticket.category not in dispatch_codes(db, auth):
        raise AppError(status_code=403, code="DISPATCH_FORBIDDEN", message="没有该分类的分派权限")
    if target_assignee_id == ticket.assignee_id:
        raise AppError(status_code=409, code="SAME_HANDLER", message="请另选处理人")
    previous_id = ticket.assignee_id
    if target_assignee_id != auth.user_id:
        _verify_target_assignee(db, target_assignee_id, ticket.category)

    now = utc_now()
    prev_status = ticket.status
    ticket.assignee_id = target_assignee_id
    ticket.status = "ASSIGNED"
    ticket.replied_at = None
    ticket.assigned_at = now
    ticket.updated_at = now

    ev = TicketEvent(
        id=new_opaque_id("tev"),
        ticket_id=ticket.id,
        actor_id=auth.user_id,
        event_type="ASSIGNED",
        from_status=prev_status,
        to_status="ASSIGNED",
        detail_json=json.dumps({"previous_id": previous_id, "assignee_id": target_assignee_id}, ensure_ascii=False),
        created_at=now,
    )
    db.add(ev)
    ticket.events.append(ev)
    db.commit()
    db.refresh(ticket)
    return _to_ticket_detail(db, ticket)


def reply_staff_ticket(
    db: Session,
    auth: AuthContext,
    ticket_id: str,
    body: StaffTicketReplyRequest,
) -> TicketDetailResponse:
    assert auth.user_id is not None
    ticket = db.scalar(
        select(Ticket)
        .options(selectinload(Ticket.replies), selectinload(Ticket.events))
        .where(Ticket.id == ticket_id)
        .with_for_update()
    )
    if ticket is None:
        raise AppError(
            status_code=404,
            code="TICKET_NOT_FOUND",
            message="请求的工单不存在",
        )
    auth = reverify_auth_in_tx(db, auth)
    _assert_staff_authorized_for_ticket(db, auth, ticket)

    if ticket.status == "OPEN":
        raise AppError(
            status_code=409,
            code="INVALID_STATE_TRANSITION",
            message="待分派状态的工单不能直接回复，请先认领或分派后再回复",
        )
    if ticket.status == "CLOSED":
        raise AppError(
            status_code=409,
            code="INVALID_STATE_TRANSITION",
            message="已关闭的工单不能继续回复",
        )
    if ticket.status not in ("ASSIGNED", "REPLIED"):
        raise AppError(
            status_code=409,
            code="INVALID_STATE_TRANSITION",
            message=f"当前工单状态 {ticket.status} 不允许执行回复操作",
        )

    if ROLE_ADMIN not in auth.roles and ticket.assignee_id != auth.user_id:
        raise AppError(
            status_code=403,
            code="TICKET_NOT_ASSIGNEE",
            message="仅当前工单负责处理人或管理员可提交处理回复",
        )

    now = utc_now()
    prev_status = ticket.status
    author_role = ROLE_ADMIN if ROLE_ADMIN in auth.roles else ROLE_STAFF
    reply = TicketReply(
        id=new_opaque_id("trp"),
        ticket_id=ticket.id,
        author_id=auth.user_id,
        author_role=author_role,
        content=body.content,
        created_at=now,
    )
    db.add(reply)

    ticket.status = "REPLIED"
    ticket.replied_at = now
    ticket.updated_at = now

    ev = TicketEvent(
        id=new_opaque_id("tev"),
        ticket_id=ticket.id,
        actor_id=auth.user_id,
        event_type="REPLIED",
        from_status=prev_status,
        to_status="REPLIED",
        created_at=now,
    )
    db.add(ev)
    ticket.replies.append(reply)
    ticket.events.append(ev)
    db.commit()
    db.refresh(ticket)
    return _to_ticket_detail(db, ticket)


def close_staff_ticket(
    db: Session,
    auth: AuthContext,
    ticket_id: str,
    body: StaffTicketCloseRequest,
) -> TicketDetailResponse:
    assert auth.user_id is not None
    ticket = db.scalar(
        select(Ticket)
        .options(selectinload(Ticket.replies), selectinload(Ticket.events))
        .where(Ticket.id == ticket_id)
        .with_for_update()
    )
    if ticket is None:
        raise AppError(
            status_code=404,
            code="TICKET_NOT_FOUND",
            message="请求的工单不存在",
        )
    auth = reverify_auth_in_tx(db, auth)
    _assert_staff_authorized_for_ticket(db, auth, ticket)

    if ticket.status == "OPEN":
        raise AppError(
            status_code=409,
            code="INVALID_STATE_TRANSITION",
            message="待分派工单尚未处理回复，不能直接关闭",
        )
    if ticket.status == "ASSIGNED":
        raise AppError(
            status_code=409,
            code="INVALID_STATE_TRANSITION",
            message="工单尚未向用户提交处理回复，请先回复处理结果后再关闭",
        )
    if ticket.status == "CLOSED":
        raise AppError(
            status_code=409,
            code="INVALID_STATE_TRANSITION",
            message="工单已处于关闭状态，不能重复关闭",
        )
    if ticket.status != "REPLIED":
        raise AppError(
            status_code=409,
            code="INVALID_STATE_TRANSITION",
            message=f"当前工单状态 {ticket.status} 不允许执行关闭操作",
        )

    if ROLE_ADMIN not in auth.roles and ticket.assignee_id != auth.user_id:
        raise AppError(
            status_code=403,
            code="TICKET_NOT_ASSIGNEE",
            message="仅当前工单负责处理人或管理员可关闭工单",
        )

    now = utc_now()
    ticket.status = "CLOSED"
    ticket.closed_at = now
    ticket.updated_at = now
    if body.resolution_note and body.resolution_note.strip():
        ticket.resolution_note = body.resolution_note.strip()

    ev = TicketEvent(
        id=new_opaque_id("tev"),
        ticket_id=ticket.id,
        actor_id=auth.user_id,
        event_type="CLOSED",
        from_status="REPLIED",
        to_status="CLOSED",
        created_at=now,
    )
    db.add(ev)
    ticket.events.append(ev)
    db.commit()
    db.refresh(ticket)
    return _to_ticket_detail(db, ticket)


def latest_event():
    return (select(TicketEvent.id).where(TicketEvent.ticket_id == Ticket.id)
            .order_by(TicketEvent.created_at.desc(), TicketEvent.id.desc())
            .correlate(Ticket).limit(1).scalar_subquery())


def alerts(db, auth, workspace):
    staff = workspace == "staff"
    gate = visible(db, auth) if staff else Ticket.user_id == auth.user_id
    waiting = Ticket.status.in_(["OPEN", "ASSIGNED"])
    if staff:
        waiting = and_(waiting, or_(Ticket.status == "OPEN", Ticket.assignee_id == auth.user_id))
    rows = db.execute(select(Ticket.id, TicketEvent.id, TicketEvent.actor_id, TicketRead.event_id,
                             TicketEvent.event_type, waiting)
        .select_from(Ticket).join(TicketEvent, TicketEvent.id == latest_event())
        .outerjoin(TicketRead, and_(TicketRead.ticket_id == Ticket.id,
                    TicketRead.workspace == workspace, TicketRead.user_id == auth.user_id))
        .where(gate, waiting if staff else True))
    dots = {}
    for tid, eid, actor, seen, kind, pending in rows:
        if eid != seen and actor != auth.user_id and (staff or kind != "CREATED"):
            dots[tid] = "red"
        elif pending:
            dots[tid] = "blue"
    return dots


def acknowledge(db, auth, ticket_id, workspace, event_id):
    ticket = db.scalar(select(Ticket).where(Ticket.id == ticket_id).with_for_update())
    auth = reverify_auth_in_tx(db, auth)
    if not ticket or (workspace == "mine" and ticket.user_id != auth.user_id):
        raise AppError(status_code=404, code="TICKET_NOT_FOUND", message="工单不存在")
    if workspace == "staff":
        _assert_staff_authorized_for_ticket(db, auth, ticket)
    current = db.scalar(select(latest_event()).select_from(Ticket).where(Ticket.id == ticket_id))
    if current != event_id:
        raise AppError(status_code=409, code="NEW_EVENT", message="工单有新动态，请刷新")
    db.merge(TicketRead(user_id=auth.user_id, ticket_id=ticket_id, workspace=workspace, event_id=event_id))
    db.commit()
    return {"ok": True}
