from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.business.schemas.common import ErrorEnvelopeSchema, PageResponse
from app.business.schemas.knowledge import KnowledgePublicDetail, KnowledgePublicSummary
from app.business.services import knowledge_service
from app.core.database import get_db
from app.identity.contracts import AuthContext
from app.identity.deps import get_optional_auth

router = APIRouter(
    prefix="/api/knowledge",
    tags=["知识查阅"],
    responses={
        401: {"model": ErrorEnvelopeSchema},
        403: {"model": ErrorEnvelopeSchema},
        404: {"model": ErrorEnvelopeSchema},
        422: {"model": ErrorEnvelopeSchema},
    },
)


@router.get("", response_model=PageResponse[KnowledgePublicSummary], summary="分页查询有效且可见的知识指南")
def list_knowledge(
    page: int = Query(default=1, description="页码，从1开始"),
    page_size: int = Query(default=20, description="每页条数，上限50"),
    category: str | None = Query(default=None, max_length=64, description="按事务分类筛选"),
    q: str | None = Query(default=None, max_length=100, description="按标题、摘要或来源关键词检索"),
    auth: AuthContext = Depends(get_optional_auth),
    db: Session = Depends(get_db),
) -> PageResponse[KnowledgePublicSummary]:
    return knowledge_service.list_visible_knowledge(
        db,
        auth,
        page=page,
        page_size=page_size,
        category=category,
        keyword=q,
    )


@router.get("/{id}", response_model=KnowledgePublicDetail, summary="查看有效且可见知识详情（含版本和来源）")
def get_knowledge_detail(
    id: str,
    auth: AuthContext = Depends(get_optional_auth),
    db: Session = Depends(get_db),
) -> KnowledgePublicDetail:
    return knowledge_service.get_visible_knowledge_detail(db, auth, id)


@router.get("/{id}/attachment", summary="受控下载当前用户可见知识的附件")
def download_knowledge_attachment(
    id: str,
    auth: AuthContext = Depends(get_optional_auth),
    db: Session = Depends(get_db),
) -> FileResponse:
    file_path, filename, mime_type = knowledge_service.resolve_visible_knowledge_attachment(
        db,
        auth,
        id,
    )
    return FileResponse(
        path=file_path,
        filename=filename,
        media_type=mime_type,
        headers={"X-Content-Type-Options": "nosniff"},
    )
