from __future__ import annotations

from pydantic import BaseModel, Field
from app.business.services.web_import import preview
from fastapi import APIRouter, Depends, File, Form, Query, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.business.schemas.common import ErrorEnvelopeSchema, PageResponse
from app.business.schemas.knowledge import (
    KnowledgeAdminDetail,
    KnowledgeAdminSummary,
    KnowledgeCreateRequest,
    KnowledgeUpdateRequest,
)
from app.business.services import knowledge_service
from app.core.database import get_db
from app.identity.contracts import AuthContext
from app.identity.deps import require_admin

router = APIRouter(
    prefix="/api/admin/knowledge",
    tags=["知识管理（管理员）"],
    responses={
        401: {"model": ErrorEnvelopeSchema},
        403: {"model": ErrorEnvelopeSchema},
        404: {"model": ErrorEnvelopeSchema},
        409: {"model": ErrorEnvelopeSchema},
        413: {"model": ErrorEnvelopeSchema},
        422: {"model": ErrorEnvelopeSchema},
    },
)


@router.get("", response_model=PageResponse[KnowledgeAdminSummary], summary="管理员分页查询全部知识及发布/索引状态")
def list_admin_knowledge(
    page: int = Query(default=1),
    page_size: int = Query(default=20),
    publish_status: str | None = Query(default=None, description="DRAFT / PUBLISHED / DISABLED"),
    index_status: str | None = Query(default=None, description="PENDING / PROCESSING / READY / FAILED"),
    visibility_scope: str | None = Query(default=None),
    category: str | None = Query(default=None, max_length=64),
    q: str | None = Query(default=None, max_length=100),
    _auth: AuthContext = Depends(require_admin),
    db: Session = Depends(get_db),
) -> PageResponse[KnowledgeAdminSummary]:
    return knowledge_service.list_admin_knowledge(
        db,
        page=page,
        page_size=page_size,
        publish_status=publish_status,
        index_status=index_status,
        visibility_scope=visibility_scope,
        category=category,
        keyword=q,
    )


@router.post(
    "",
    response_model=KnowledgeAdminDetail,
    status_code=status.HTTP_201_CREATED,
    summary="新增草稿知识（JSON正文）",
)
def create_knowledge(
    body: KnowledgeCreateRequest,
    auth: AuthContext = Depends(require_admin),
    db: Session = Depends(get_db),
) -> KnowledgeAdminDetail:
    return knowledge_service.create_knowledge(db, auth, body)


@router.post(
    "/upload",
    response_model=KnowledgeAdminDetail,
    status_code=status.HTTP_201_CREATED,
    summary="受控上传文档附件并新增草稿知识",
)
def upload_and_create_knowledge(
    title: str = Form(..., min_length=1, max_length=200),
    category: str = Form(default="GENERAL", min_length=1, max_length=64),
    source_name: str = Form(..., min_length=1, max_length=200),
    visibility_scope: str = Form(default="PUBLIC"),
    summary: str | None = Form(default=None, max_length=500),
    content: str | None = Form(default=None),
    source_url: str | None = Form(default=None, max_length=500),
    file: UploadFile = File(...),
    auth: AuthContext = Depends(require_admin),
    db: Session = Depends(get_db),
) -> KnowledgeAdminDetail:
    return knowledge_service.create_knowledge_with_upload(
        db,
        auth,
        title=title,
        category=category,
        source_name=source_name,
        visibility_scope=visibility_scope,
        file_obj=file.file,
        original_filename=file.filename or "upload.txt",
        summary=summary,
        content=content,
        source_url=source_url,
    )


class PageSource(BaseModel):
    url: str = Field(min_length=1, max_length=500)


@router.post("/preview-url", summary="提取公开网页正文")
def preview_url(body: PageSource, _auth: AuthContext = Depends(require_admin)):
    return preview(body.url)


@router.get("/{id}", response_model=KnowledgeAdminDetail, summary="管理员查看知识详情（含版本历史与最近索引任务）")
def get_admin_knowledge(
    id: str,
    _auth: AuthContext = Depends(require_admin),
    db: Session = Depends(get_db),
) -> KnowledgeAdminDetail:
    return knowledge_service.get_admin_knowledge_detail(db, id)


@router.put("/{id}", response_model=KnowledgeAdminDetail, summary="修改知识内容或可见范围（产生新版本并重置索引状态）")
@router.patch("/{id}", response_model=KnowledgeAdminDetail, summary="部分更新知识内容或可见范围")
def update_knowledge(
    id: str,
    body: KnowledgeUpdateRequest,
    auth: AuthContext = Depends(require_admin),
    db: Session = Depends(get_db),
) -> KnowledgeAdminDetail:
    return knowledge_service.update_knowledge(db, auth, id, body)


@router.post("/{id}/attachment", response_model=KnowledgeAdminDetail, summary="上传或替换知识附件（递增版本）")
def replace_attachment(
    id: str,
    file: UploadFile = File(...),
    auth: AuthContext = Depends(require_admin),
    db: Session = Depends(get_db),
) -> KnowledgeAdminDetail:
    return knowledge_service.replace_knowledge_attachment(
        db,
        auth,
        id,
        file.file,
        file.filename or "upload.txt",
    )


@router.get("/{id}/attachment", summary="管理员受控下载知识附件")
def download_admin_attachment(
    id: str,
    _auth: AuthContext = Depends(require_admin),
    db: Session = Depends(get_db),
) -> FileResponse:
    file_path, filename, mime_type = knowledge_service.resolve_admin_knowledge_attachment(db, id)
    return FileResponse(
        path=file_path,
        filename=filename,
        media_type=mime_type,
        headers={"X-Content-Type-Options": "nosniff"},
    )


@router.post("/{id}/publish", response_model=KnowledgeAdminDetail, summary="发布知识并触发当前版本索引构建任务")
def publish_knowledge(
    id: str,
    auth: AuthContext = Depends(require_admin),
    db: Session = Depends(get_db),
) -> KnowledgeAdminDetail:
    return knowledge_service.publish_knowledge(db, auth, id)


@router.post("/{id}/disable", response_model=KnowledgeAdminDetail, summary="停用已发布知识并立即失活派生索引")
def disable_knowledge(
    id: str,
    auth: AuthContext = Depends(require_admin),
    db: Session = Depends(get_db),
) -> KnowledgeAdminDetail:
    return knowledge_service.disable_knowledge(db, auth, id)


@router.post("/{id}/reindex", response_model=KnowledgeAdminDetail, summary="对已发布知识重新触发后台索引任务")
def reindex_knowledge(
    id: str,
    auth: AuthContext = Depends(require_admin),
    db: Session = Depends(get_db),
) -> KnowledgeAdminDetail:
    return knowledge_service.reindex_knowledge(db, auth, id)
