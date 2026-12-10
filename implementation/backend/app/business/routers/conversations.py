from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy.orm import Session

from app.business.schemas.common import ErrorEnvelopeSchema, PageResponse
from app.business.schemas.qa import (
    AskQuestionRequest,
    ConversationCreateRequest,
    ConversationDetailResponse,
    ConversationSummaryResponse,
    FeedbackResponse,
    FeedbackSubmitRequest,
    QATurnResponse,
)
from app.business.services import qa_service
from app.core.database import get_db
from app.core.logging import set_current_request_id
from app.identity.contracts import AuthContext
from app.identity.deps import get_current_auth, get_current_auth_detached

router = APIRouter(
    prefix="/api",
    tags=["问答会话与回答反馈"],
    responses={
        401: {"model": ErrorEnvelopeSchema},
        403: {"model": ErrorEnvelopeSchema},
        404: {"model": ErrorEnvelopeSchema},
        409: {"model": ErrorEnvelopeSchema},
        422: {"model": ErrorEnvelopeSchema},
        429: {"model": ErrorEnvelopeSchema},
        503: {"model": ErrorEnvelopeSchema},
        504: {"model": ErrorEnvelopeSchema},
    },
)


@router.post(
    "/conversations",
    response_model=ConversationSummaryResponse,
    status_code=status.HTTP_201_CREATED,
    summary="创建本人问答会话",
)
def create_conversation(
    body: ConversationCreateRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
) -> ConversationSummaryResponse:
    return qa_service.create_conversation(db, auth, body)


@router.get(
    "/conversations",
    response_model=PageResponse[ConversationSummaryResponse],
    summary="分页查询本人问答会话列表",
)
def list_conversations(
    page: int = Query(default=1),
    page_size: int = Query(default=20),
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
) -> PageResponse[ConversationSummaryResponse]:
    return qa_service.list_my_conversations(
        db,
        auth,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/conversations/{id}",
    response_model=ConversationDetailResponse,
    summary="查询本人会话详情及历史引用当前状态（拦截对象越权）",
)
def get_conversation_detail(
    id: str,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
) -> ConversationDetailResponse:
    return qa_service.get_my_conversation_detail(db, auth, id)


@router.post(
    "/conversations/{id}/messages",
    response_model=QATurnResponse,
    summary="提交问题生成带引用回答（无长锁短事务、request_id幂等、保存前二次复查知识版本与权限）",
)
def post_conversation_message(
    id: str,
    body: AskQuestionRequest,
    request: Request,
    auth: AuthContext = Depends(get_current_auth_detached),
) -> QATurnResponse:
    request.state.request_id = body.request_id
    set_current_request_id(body.request_id)
    return qa_service.ask_question_in_conversation(auth, id, body)


@router.post(
    "/answers/{id}/feedback",
    response_model=FeedbackResponse,
    summary="对本人问答回答提交反馈（同用户对同一回答重复提交按唯一键幂等覆盖更新）",
)
def post_answer_feedback(
    id: str,
    body: FeedbackSubmitRequest,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
) -> FeedbackResponse:
    return qa_service.submit_answer_feedback(db, auth, id, body)
