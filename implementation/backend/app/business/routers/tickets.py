from __future__ import annotations

from typing import Literal
from pydantic import BaseModel
from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlalchemy.orm import Session

from app.business.schemas.common import ErrorEnvelopeSchema, PageResponse
from app.business.schemas.ticket import (
    TicketCreateRequest,
    TicketDetailResponse,
    TicketDraftSummaryRequest,
    TicketDraftSummaryResponse,
    TicketSummaryResponse,
)
from app.business.services import ticket_service
from app.core.database import get_db
from app.core.logging import set_current_request_id
from app.identity.contracts import AuthContext
from app.identity.deps import get_current_auth, get_current_auth_detached

router = APIRouter(
    prefix="/api/tickets",
    tags=["个人工单与转人工"],
    responses={
        401: {"model": ErrorEnvelopeSchema},
        403: {"model": ErrorEnvelopeSchema},
        404: {"model": ErrorEnvelopeSchema},
        409: {"model": ErrorEnvelopeSchema},
        422: {"model": ErrorEnvelopeSchema},
    },
)


@router.post(
    "/draft-summary",
    response_model=TicketDraftSummaryResponse,
    summary="根据本人会话上下文生成待用户确认的工单摘要草稿（不会自动创建工单）",
)
def create_ticket_draft_summary(
    body: TicketDraftSummaryRequest,
    auth: AuthContext = Depends(get_current_auth_detached),
) -> TicketDraftSummaryResponse:
    return ticket_service.generate_ticket_draft_summary(auth, body)


@router.post(
    "",
    response_model=TicketDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="用户确认后提交工单（request_id幂等并校验内容一致）",
)
def create_ticket(
    body: TicketCreateRequest,
    request: Request,
    response: Response,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
) -> TicketDetailResponse:
    request.state.request_id = body.request_id
    set_current_request_id(body.request_id)
    detail, is_replay = ticket_service.create_ticket(db, auth, body)
    if is_replay:
        response.status_code = status.HTTP_200_OK
    return detail


class Receipt(BaseModel):
    workspace: Literal["mine", "staff"]
    event_id: str


@router.get("/alerts")
def alerts(auth: AuthContext = Depends(get_current_auth), db: Session = Depends(get_db)):
    admin = "admin" in auth.roles
    staff = admin or "staff" in auth.roles
    return {
        "handling": ["*"] if admin else sorted(auth.staff_ticket_scopes) if staff else [],
        "dispatch": ["*"] if admin else sorted(ticket_service.dispatch_codes(db, auth)) if staff else [],
        "mine": ticket_service.alerts(db, auth, "mine"),
        "staff": ticket_service.alerts(db, auth, "staff") if staff else {},
    }


@router.post("/{ticket_id}/read")
def mark_read(ticket_id: str, body: Receipt, auth: AuthContext = Depends(get_current_auth),
              db: Session = Depends(get_db)):
    return ticket_service.acknowledge(db, auth, ticket_id, body.workspace, body.event_id)


@router.get(
    "",
    response_model=PageResponse[TicketSummaryResponse],
    summary="分页查询本人工单列表",
)
def list_my_tickets(
    page: int = Query(default=1),
    page_size: int = Query(default=20),
    status_filter: str | None = Query(default=None, alias="status"),
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
) -> PageResponse[TicketSummaryResponse]:
    return ticket_service.list_my_tickets(
        db,
        auth,
        page=page,
        page_size=page_size,
        status=status_filter,
    )


@router.get(
    "/{id}",
    response_model=TicketDetailResponse,
    summary="查询本人工单详情与处理结果（拦截对象越权）",
)
def get_my_ticket(
    id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
) -> TicketDetailResponse:
    return ticket_service.get_my_ticket_detail(db, auth, id)
