from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.business.schemas.common import ErrorEnvelopeSchema, PageResponse
from app.business.schemas.ticket import (
    StaffAssigneeOptionResponse,
    StaffTicketAssignRequest,
    StaffTicketCloseRequest,
    StaffTicketReplyRequest,
    TicketDetailResponse,
    TicketSummaryResponse,
)
from app.business.services import ticket_service
from app.core.database import get_db
from app.identity.contracts import AuthContext
from app.identity.deps import require_staff_or_admin

router = APIRouter(
    prefix="/api/staff/tickets",
    tags=["工作人员工单处理"],
    responses={
        401: {"model": ErrorEnvelopeSchema},
        403: {"model": ErrorEnvelopeSchema},
        404: {"model": ErrorEnvelopeSchema},
        409: {"model": ErrorEnvelopeSchema},
        422: {"model": ErrorEnvelopeSchema},
    },
)


@router.get(
    "",
    response_model=PageResponse[TicketSummaryResponse],
    summary="按当前工作人员授权范围分页查询工单",
)
def list_staff_tickets(
    page: int = Query(default=1),
    page_size: int = Query(default=20),
    status_filter: str | None = Query(default=None, alias="status"),
    category: str | None = Query(default=None, max_length=64),
    assigned_to_me: bool = Query(default=False),
    group: str = "",
    q: str = Query(default="", max_length=200),
    auth: AuthContext = Depends(require_staff_or_admin),
    db: Session = Depends(get_db),
) -> PageResponse[TicketSummaryResponse]:
    return ticket_service.list_staff_tickets(
        db,
        auth,
        page=page,
        page_size=page_size,
        status=status_filter,
        category=category,
        assigned_to_me=assigned_to_me, group=group, q=q,
    )


@router.get(
    "/assignees",
    response_model=list[StaffAssigneeOptionResponse],
    summary="查询指定工单分类下获授权的可分派工作人员与管理员列表",
)
def list_staff_assignees(
    category: str | None = Query(default=None, max_length=64),
    auth: AuthContext = Depends(require_staff_or_admin),
    db: Session = Depends(get_db),
) -> list[StaffAssigneeOptionResponse]:
    return ticket_service.list_authorized_staff_assignees(db, auth, category=category)


@router.get(
    "/{id}",
    response_model=TicketDetailResponse,
    summary="查看授权范围内工单详情",
)
def get_staff_ticket(
    id: str,
    auth: AuthContext = Depends(require_staff_or_admin),
    db: Session = Depends(get_db),
) -> TicketDetailResponse:
    return ticket_service.get_staff_ticket_detail(db, auth, id)


@router.post(
    "/{id}/assign",
    response_model=TicketDetailResponse,
    summary="认领或分派授权范围内工单（校验合法前态与接收人授权范围）",
)
def assign_ticket(
    id: str,
    body: StaffTicketAssignRequest,
    auth: AuthContext = Depends(require_staff_or_admin),
    db: Session = Depends(get_db),
) -> TicketDetailResponse:
    return ticket_service.assign_staff_ticket(db, auth, id, body)


@router.post(
    "/{id}/reply",
    response_model=TicketDetailResponse,
    summary="回复授权范围内已分派工单（校验合法前态与负责处理人）",
)
def reply_ticket(
    id: str,
    body: StaffTicketReplyRequest,
    auth: AuthContext = Depends(require_staff_or_admin),
    db: Session = Depends(get_db),
) -> TicketDetailResponse:
    return ticket_service.reply_staff_ticket(db, auth, id, body)


@router.post(
    "/{id}/close",
    response_model=TicketDetailResponse,
    summary="关闭已回复处理结果的工单（严格检查合法前态 REPLIED -> CLOSED）",
)
def close_ticket(
    id: str,
    body: StaffTicketCloseRequest,
    auth: AuthContext = Depends(require_staff_or_admin),
    db: Session = Depends(get_db),
) -> TicketDetailResponse:
    return ticket_service.close_staff_ticket(db, auth, id, body)
