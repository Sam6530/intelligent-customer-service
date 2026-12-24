"""V0 咨询会话与问答 HTTP 路由（前缀 /api）。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, Response
from sqlalchemy.orm import Session

from app.business import service
from app.business.deps import get_ai_service, get_current_user, verify_csrf
from app.business.schemas import (
    ConversationCreatedResponse,
    ConversationDetailResponse,
    CreateConversationRequest,
    SendMessageRequest,
    TurnResponse,
)
from app.core.database import get_db
from app.models.identity import User

router = APIRouter(prefix="/api", tags=["conversations"])

CSRF_DOC = {
    "parameters": [
        {
            "in": "header",
            "name": "X-CSRF-Token",
            "required": True,
            "schema": {"type": "string"},
            "description": "当前会话的 CSRF 令牌，登录后需重新获取。",
        }
    ]
}


@router.post(
    "/conversations",
    status_code=201,
    response_model=ConversationCreatedResponse,
    openapi_extra=CSRF_DOC,
)
def create_conversation_endpoint(
    response: Response,
    _body: CreateConversationRequest = Body(default_factory=CreateConversationRequest),
    current_user: User = Depends(get_current_user),
    _csrf: Any = Depends(verify_csrf),
    db: Session = Depends(get_db),
) -> ConversationCreatedResponse:
    conv = service.create_conversation(db, current_user)
    response.headers["Cache-Control"] = "no-store"
    return ConversationCreatedResponse(id=conv.id, title=conv.title)


@router.post(
    "/conversations/{conversation_id}/messages",
    status_code=200,
    response_model=TurnResponse,
    openapi_extra=CSRF_DOC,
)
def send_message_endpoint(
    conversation_id: str,
    body: SendMessageRequest,
    response: Response,
    current_user: User = Depends(get_current_user),
    _csrf: Any = Depends(verify_csrf),
    db: Session = Depends(get_db),
    ai_service: Any = Depends(get_ai_service),
) -> TurnResponse:
    turn = service.send_message(
        db,
        conversation_id=conversation_id,
        current_user=current_user,
        request_id=body.request_id,
        question=body.question,
        ai_service=ai_service,
    )
    response.headers["Cache-Control"] = "no-store"
    return TurnResponse(**service.turn_to_dict(turn))


@router.get(
    "/conversations/{conversation_id}",
    status_code=200,
    response_model=ConversationDetailResponse,
)
def get_conversation_detail_endpoint(
    conversation_id: str,
    response: Response,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ConversationDetailResponse:
    conv, turns = service.get_conversation_detail(db, conversation_id, current_user)
    response.headers["Cache-Control"] = "no-store"
    return ConversationDetailResponse(
        id=conv.id,
        title=conv.title,
        turns=[TurnResponse(**service.turn_to_dict(t)) for t in turns],
    )
