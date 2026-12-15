from __future__ import annotations

import logging
from pathlib import Path
from typing import BinaryIO

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from app.ai.contracts import IndexTaskType, KnowledgeProcessRequest
from app.ai.stub import get_ai_service
from app.business.schemas.common import PageResponse, validate_pagination
from app.business.schemas.knowledge import (
    IndexTaskBrief,
    KnowledgeAdminDetail,
    KnowledgeAdminSummary,
    KnowledgeAttachmentMeta,
    KnowledgeCreateRequest,
    KnowledgePublicDetail,
    KnowledgePublicSummary,
    KnowledgeUpdateRequest,
    KnowledgeVersionBrief,
)
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.ids import new_opaque_id
from app.core.storage import (
    StoredAttachment,
    resolve_controlled_upload_path,
    save_controlled_upload,
)
from app.core.time import utc_now
from app.identity.contracts import (
    ALL_CAMPUS_CATEGORIES,
    ALL_VISIBILITY_SCOPES,
    DEFAULT_CAMPUS_CATEGORY,
    AuthContext,
)
from app.models.knowledge import (
    KnowledgeChunk,
    KnowledgeDocument,
    KnowledgeIndexTask,
    KnowledgeVersion,
)

logger = logging.getLogger("ics.knowledge")


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _is_doc_index_ready(doc: KnowledgeDocument) -> bool:
    return (
        doc.publish_status == "PUBLISHED"
        and doc.index_status == "READY"
        and doc.indexed_version == doc.current_version
    )


def _build_attachment_meta(
    doc: KnowledgeDocument,
    *,
    admin_download: bool,
) -> KnowledgeAttachmentMeta | None:
    if not doc.attachment_path or not doc.attachment_name:
        return None
    url = (
        f"/api/admin/knowledge/{doc.id}/attachment"
        if admin_download
        else f"/api/knowledge/{doc.id}/attachment"
    )
    return KnowledgeAttachmentMeta(
        filename=doc.attachment_name,
        mime_type=doc.attachment_mime or "application/octet-stream",
        size_bytes=doc.attachment_size or 0,
        sha256=doc.attachment_sha256 or "",
        download_url=url,
    )


def _to_public_summary(doc: KnowledgeDocument) -> KnowledgePublicSummary:
    return KnowledgePublicSummary(
        id=doc.id,
        title=doc.title,
        category=doc.category,
        summary=doc.summary,
        source_name=doc.source_name,
        source_url=doc.source_url,
        visibility_scope=doc.visibility_scope,  # type: ignore[arg-type]
        version=doc.current_version,
        index_status=doc.index_status,  # type: ignore[arg-type]
        is_index_ready=_is_doc_index_ready(doc),
        has_attachment=bool(doc.attachment_path),
        published_at=doc.published_at,
        updated_at=doc.updated_at,
    )


def _to_public_detail(doc: KnowledgeDocument) -> KnowledgePublicDetail:
    summary = _to_public_summary(doc)
    return KnowledgePublicDetail(
        **summary.model_dump(),
        content=doc.content,
        attachment=_build_attachment_meta(doc, admin_download=False),
    )


def _to_admin_summary(doc: KnowledgeDocument) -> KnowledgeAdminSummary:
    return KnowledgeAdminSummary(
        id=doc.id,
        title=doc.title,
        category=doc.category,
        summary=doc.summary,
        source_name=doc.source_name,
        source_url=doc.source_url,
        visibility_scope=doc.visibility_scope,  # type: ignore[arg-type]
        publish_status=doc.publish_status,  # type: ignore[arg-type]
        current_version=doc.current_version,
        index_status=doc.index_status,  # type: ignore[arg-type]
        indexed_version=doc.indexed_version,
        is_index_ready=_is_doc_index_ready(doc),
        index_error=doc.index_error,
        has_attachment=bool(doc.attachment_path),
        created_by=doc.created_by,
        updated_by=doc.updated_by,
        published_at=doc.published_at,
        disabled_at=doc.disabled_at,
        created_at=doc.created_at,
        updated_at=doc.updated_at,
    )


def _build_admin_detail(db: Session, doc: KnowledgeDocument) -> KnowledgeAdminDetail:
    versions = db.scalars(
        select(KnowledgeVersion)
        .where(KnowledgeVersion.knowledge_id == doc.id)
        .order_by(KnowledgeVersion.version.desc())
    ).all()
    latest_task = db.scalar(
        select(KnowledgeIndexTask)
        .where(KnowledgeIndexTask.knowledge_id == doc.id)
        .order_by(KnowledgeIndexTask.created_at.desc())
        .limit(1)
    )
    summary = _to_admin_summary(doc)
    return KnowledgeAdminDetail(
        **summary.model_dump(),
        content=doc.content,
        attachment=_build_attachment_meta(doc, admin_download=True),
        versions=[
            KnowledgeVersionBrief(
                version=v.version,
                title=v.title,
                category=v.category,
                visibility_scope=v.visibility_scope,  # type: ignore[arg-type]
                has_attachment=bool(v.attachment_path),
                created_by=v.created_by,
                created_at=v.created_at,
            )
            for v in versions
        ],
        latest_task=(
            IndexTaskBrief(
                task_id=latest_task.id,
                task_type=latest_task.task_type,
                version=latest_task.version,
                status=latest_task.status,
                attempt_count=latest_task.attempt_count,
                max_attempts=latest_task.max_attempts,
                error_code=latest_task.error_code,
                error_message=latest_task.error_message,
                created_at=latest_task.created_at,
                updated_at=latest_task.updated_at,
            )
            if latest_task is not None
            else None
        ),
    )


def _enqueue_index_task_in_tx(
    db: Session,
    *,
    doc: KnowledgeDocument,
    task_type: IndexTaskType,
) -> KnowledgeProcessRequest:
    """在当前短事务内幂等写入或复用数据库索引任务，返回事务提交后通知D的请求参数。"""
    settings = get_settings()
    now = utc_now()
    dedup_key = f"{task_type}:{doc.id}:v{doc.current_version}:seq{doc.lifecycle_seq}"

    # 将同一知识所有旧生命周期代次尚未执行的排队任务（含旧 BUILD_INDEX 与旧 DEACTIVATE_INDEX）统一归档为 SUPERSEDED
    db.execute(
        update(KnowledgeIndexTask)
        .where(
            KnowledgeIndexTask.knowledge_id == doc.id,
            KnowledgeIndexTask.lifecycle_seq < doc.lifecycle_seq,
            KnowledgeIndexTask.status == "PENDING",
        )
        .values(status="SUPERSEDED", finished_at=now, updated_at=now)
    )

    existing_pending = db.scalar(
        select(KnowledgeIndexTask)
        .where(
            KnowledgeIndexTask.dedup_key == dedup_key,
            KnowledgeIndexTask.status.in_(["PENDING", "PROCESSING"]),
        )
        .limit(1)
    )
    if existing_pending is not None:
        task_id = existing_pending.id
    else:
        task = KnowledgeIndexTask(
            id=new_opaque_id("tsk"),
            task_type=task_type,
            knowledge_id=doc.id,
            version=doc.current_version,
            lifecycle_seq=doc.lifecycle_seq,
            visibility_scope=doc.visibility_scope,
            dedup_key=dedup_key,
            status="PENDING",
            attempt_count=0,
            max_attempts=settings.worker_default_max_attempts,
            next_run_at=now,
        )
        db.add(task)
        db.flush()
        task_id = task.id

    return KnowledgeProcessRequest(
        task_id=task_id,
        task_type=task_type,
        knowledge_id=doc.id,
        version=doc.current_version,
        visibility_scope=doc.visibility_scope,
        attachment_path=doc.attachment_path,
        has_inline_content=bool(doc.content.strip()),
    )


def _notify_d_after_commit(process_req: KnowledgeProcessRequest | None) -> None:
    """事务提交后尝试通知D触发索引任务；即使D未在线，任务已持久化在数据库表供Worker领取，不破坏业务事务。"""
    if process_req is None:
        return
    try:
        ai_service = get_ai_service()
        ai_service.notify_knowledge_task(process_req)
    except Exception as exc:
        logger.info(
            "索引任务已入库等待Worker领取 task_id=%s knowledge_id=%s ver=%d (即时通知跳过: %s)",
            process_req.task_id,
            process_req.knowledge_id,
            process_req.version,
            type(exc).__name__,
        )


def list_visible_knowledge(
    db: Session,
    auth: AuthContext,
    *,
    page: int,
    page_size: int,
    category: str | None = None,
    keyword: str | None = None,
) -> PageResponse[KnowledgePublicSummary]:
    page, page_size, offset = validate_pagination(page, page_size)
    allowed_scopes = list(auth.allowed_knowledge_scopes())
    filters = [
        KnowledgeDocument.publish_status == "PUBLISHED",
        KnowledgeDocument.visibility_scope.in_(allowed_scopes),
    ]
    if category and category.strip():
        filters.append(KnowledgeDocument.category == category.strip())
    if keyword and keyword.strip():
        escaped = f"%{_escape_like(keyword.strip())}%"
        filters.append(
            or_(
                KnowledgeDocument.title.like(escaped, escape="\\"),
                KnowledgeDocument.summary.like(escaped, escape="\\"),
                KnowledgeDocument.source_name.like(escaped, escape="\\"),
            )
        )

    total = int(
        db.scalar(select(func.count(KnowledgeDocument.id)).where(*filters)) or 0
    )
    docs = db.scalars(
        select(KnowledgeDocument)
        .where(*filters)
        .order_by(KnowledgeDocument.published_at.desc(), KnowledgeDocument.updated_at.desc())
        .offset(offset)
        .limit(page_size)
    ).all()

    return PageResponse(
        items=[_to_public_summary(doc) for doc in docs],
        total=total,
        page=page,
        page_size=page_size,
    )


def get_visible_knowledge_detail(
    db: Session,
    auth: AuthContext,
    knowledge_id: str,
) -> KnowledgePublicDetail:
    doc = db.get(KnowledgeDocument, knowledge_id)
    if doc is None or doc.publish_status != "PUBLISHED":
        raise AppError(
            status_code=404,
            code="KNOWLEDGE_NOT_FOUND",
            message="请求的办事指南不存在或当前未发布",
        )
    if not auth.can_access_knowledge_scope(doc.visibility_scope):
        if not auth.is_authenticated:
            raise AppError(
                status_code=401,
                code="AUTH_REQUIRED",
                message="该办事指南需登录后查阅，请先登录",
            )
        raise AppError(
            status_code=403,
            code="KNOWLEDGE_FORBIDDEN",
            message="当前账号无权查阅该可见范围的知识资料",
        )
    return _to_public_detail(doc)


def resolve_visible_knowledge_attachment(
    db: Session,
    auth: AuthContext,
    knowledge_id: str,
) -> tuple[Path, str, str]:
    doc = db.get(KnowledgeDocument, knowledge_id)
    if doc is None or doc.publish_status != "PUBLISHED":
        raise AppError(
            status_code=404,
            code="KNOWLEDGE_NOT_FOUND",
            message="请求的办事指南不存在或当前未发布",
        )
    if not auth.can_access_knowledge_scope(doc.visibility_scope):
        if not auth.is_authenticated:
            raise AppError(
                status_code=401,
                code="AUTH_REQUIRED",
                message="下载该知识附件需先登录",
            )
        raise AppError(
            status_code=403,
            code="KNOWLEDGE_FORBIDDEN",
            message="当前账号无权下载该知识附件",
        )
    if not doc.attachment_path or not doc.attachment_name:
        raise AppError(
            status_code=404,
            code="ATTACHMENT_NOT_FOUND",
            message="该办事指南没有关联附件",
        )
    file_path = resolve_controlled_upload_path(doc.attachment_path)
    return file_path, doc.attachment_name, doc.attachment_mime or "application/octet-stream"


def list_admin_knowledge(
    db: Session,
    *,
    page: int,
    page_size: int,
    publish_status: str | None = None,
    index_status: str | None = None,
    visibility_scope: str | None = None,
    category: str | None = None,
    keyword: str | None = None,
) -> PageResponse[KnowledgeAdminSummary]:
    page, page_size, offset = validate_pagination(page, page_size)
    filters = []
    if publish_status and publish_status.strip():
        filters.append(KnowledgeDocument.publish_status == publish_status.strip().upper())
    if index_status and index_status.strip():
        filters.append(KnowledgeDocument.index_status == index_status.strip().upper())
    if visibility_scope and visibility_scope.strip():
        filters.append(KnowledgeDocument.visibility_scope == visibility_scope.strip().upper())
    if category and category.strip():
        filters.append(KnowledgeDocument.category == category.strip())
    if keyword and keyword.strip():
        escaped = f"%{_escape_like(keyword.strip())}%"
        filters.append(
            or_(
                KnowledgeDocument.title.like(escaped, escape="\\"),
                KnowledgeDocument.summary.like(escaped, escape="\\"),
                KnowledgeDocument.source_name.like(escaped, escape="\\"),
            )
        )

    total = int(
        db.scalar(select(func.count(KnowledgeDocument.id)).where(*filters)) or 0
    )
    docs = db.scalars(
        select(KnowledgeDocument)
        .where(*filters)
        .order_by(KnowledgeDocument.updated_at.desc())
        .offset(offset)
        .limit(page_size)
    ).all()
    return PageResponse(
        items=[_to_admin_summary(doc) for doc in docs],
        total=total,
        page=page,
        page_size=page_size,
    )


def get_admin_knowledge_detail(db: Session, knowledge_id: str) -> KnowledgeAdminDetail:
    doc = db.get(KnowledgeDocument, knowledge_id)
    if doc is None:
        raise AppError(
            status_code=404,
            code="KNOWLEDGE_NOT_FOUND",
            message="指定的知识记录不存在",
        )
    return _build_admin_detail(db, doc)


def resolve_admin_knowledge_attachment(
    db: Session,
    knowledge_id: str,
) -> tuple[Path, str, str]:
    doc = db.get(KnowledgeDocument, knowledge_id)
    if doc is None:
        raise AppError(
            status_code=404,
            code="KNOWLEDGE_NOT_FOUND",
            message="指定的知识记录不存在",
        )
    if not doc.attachment_path or not doc.attachment_name:
        raise AppError(
            status_code=404,
            code="ATTACHMENT_NOT_FOUND",
            message="该知识记录没有上传附件",
        )
    file_path = resolve_controlled_upload_path(doc.attachment_path)
    return file_path, doc.attachment_name, doc.attachment_mime or "application/octet-stream"


def _insert_version_snapshot(
    db: Session,
    doc: KnowledgeDocument,
    actor_id: str | None,
) -> None:
    db.add(
        KnowledgeVersion(
            id=new_opaque_id("kv"),
            knowledge_id=doc.id,
            version=doc.current_version,
            title=doc.title,
            category=doc.category,
            summary=doc.summary,
            content=doc.content,
            source_name=doc.source_name,
            source_url=doc.source_url,
            attachment_path=doc.attachment_path,
            attachment_name=doc.attachment_name,
            attachment_mime=doc.attachment_mime,
            attachment_size=doc.attachment_size,
            attachment_sha256=doc.attachment_sha256,
            visibility_scope=doc.visibility_scope,
            created_by=actor_id,
        )
    )


def create_knowledge(
    db: Session,
    auth: AuthContext,
    body: KnowledgeCreateRequest,
    *,
    stored_attachment: StoredAttachment | None = None,
) -> KnowledgeAdminDetail:
    doc = KnowledgeDocument(
        id=new_opaque_id("knw"),
        title=body.title,
        category=body.category,
        summary=body.summary.strip() if body.summary and body.summary.strip() else None,
        content=body.content,
        source_name=body.source_name,
        source_url=body.source_url,
        attachment_path=stored_attachment.relative_path if stored_attachment else None,
        attachment_name=stored_attachment.original_name if stored_attachment else None,
        attachment_mime=stored_attachment.mime_type if stored_attachment else None,
        attachment_size=stored_attachment.size_bytes if stored_attachment else None,
        attachment_sha256=stored_attachment.sha256 if stored_attachment else None,
        visibility_scope=body.visibility_scope,
        publish_status="DRAFT",
        current_version=1,
        index_status="PENDING",
        indexed_version=None,
        created_by=auth.user_id,
        updated_by=auth.user_id,
    )
    db.add(doc)
    db.flush()
    _insert_version_snapshot(db, doc, auth.user_id)
    db.commit()
    db.refresh(doc)
    return _build_admin_detail(db, doc)


def create_knowledge_with_upload(
    db: Session,
    auth: AuthContext,
    *,
    title: str,
    category: str,
    source_name: str,
    visibility_scope: str,
    file_obj: BinaryIO,
    original_filename: str,
    summary: str | None = None,
    content: str | None = None,
    source_url: str | None = None,
) -> KnowledgeAdminDetail:
    scope_upper = (visibility_scope or "PUBLIC").strip().upper()
    if scope_upper not in ALL_VISIBILITY_SCOPES:
        raise AppError(
            status_code=422,
            code="INVALID_VISIBILITY_SCOPE",
            message=f"可见范围无效：{visibility_scope}",
        )
    cat_upper = (category or DEFAULT_CAMPUS_CATEGORY).strip().upper()
    if cat_upper not in ALL_CAMPUS_CATEGORIES:
        allowed_cats = "、".join(sorted(ALL_CAMPUS_CATEGORIES))
        raise AppError(
            status_code=422,
            code="INVALID_CATEGORY",
            message=f"知识分类无效：{category}（可选值：{allowed_cats}）",
        )
    stored = save_controlled_upload(file_obj, original_filename)
    effective_content = (
        content.strip()
        if content and content.strip()
        else (
            stored.extracted_text.strip()
            if stored.extracted_text and stored.extracted_text.strip()
            else f"[受控文档附件：{stored.original_name}，待D模块解析切分正文]"
        )
    )
    req = KnowledgeCreateRequest(
        title=title,
        category=cat_upper,  # type: ignore[arg-type]
        summary=summary,
        content=effective_content,
        source_name=source_name,
        source_url=source_url,
        visibility_scope=scope_upper,  # type: ignore[arg-type]
    )
    return create_knowledge(db, auth, req, stored_attachment=stored)


def update_knowledge(
    db: Session,
    auth: AuthContext,
    knowledge_id: str,
    body: KnowledgeUpdateRequest,
    *,
    new_attachment: StoredAttachment | None = None,
) -> KnowledgeAdminDetail:
    doc = db.scalar(
        select(KnowledgeDocument)
        .where(KnowledgeDocument.id == knowledge_id)
        .with_for_update()
    )
    if doc is None:
        raise AppError(
            status_code=404,
            code="KNOWLEDGE_NOT_FOUND",
            message="指定的知识记录不存在",
        )

    changed = False
    payload = body.model_dump(exclude_unset=True)
    for field_name in (
        "title",
        "category",
        "summary",
        "content",
        "source_name",
        "source_url",
        "visibility_scope",
    ):
        if field_name in payload:
            new_val = payload[field_name]
            if isinstance(new_val, str) and field_name == "summary":
                new_val = new_val.strip() or None
            if getattr(doc, field_name) != new_val:
                setattr(doc, field_name, new_val)
                changed = True

    if new_attachment is not None:
        doc.attachment_path = new_attachment.relative_path
        doc.attachment_name = new_attachment.original_name
        doc.attachment_mime = new_attachment.mime_type
        doc.attachment_size = new_attachment.size_bytes
        doc.attachment_sha256 = new_attachment.sha256
        if "content" not in payload and new_attachment.extracted_text:
            doc.content = new_attachment.extracted_text.strip() or doc.content
        changed = True

    process_req: KnowledgeProcessRequest | None = None
    if changed:
        doc.current_version += 1
        doc.lifecycle_seq += 1
        doc.updated_by = auth.user_id
        doc.updated_at = utc_now()
        doc.index_status = "PENDING"
        doc.index_error = None
        # 新版本尚未完成索引前，立即将旧版本派生切片失活，防止索引延迟期间继续使用旧版本资料作为回答依据
        db.execute(
            update(KnowledgeChunk)
            .where(KnowledgeChunk.knowledge_id == doc.id)
            .values(is_active=False)
        )
        _insert_version_snapshot(db, doc, auth.user_id)
        if doc.publish_status == "PUBLISHED":
            process_req = _enqueue_index_task_in_tx(db, doc=doc, task_type="BUILD_INDEX")

    db.commit()
    _notify_d_after_commit(process_req)
    db.refresh(doc)
    return _build_admin_detail(db, doc)


def replace_knowledge_attachment(
    db: Session,
    auth: AuthContext,
    knowledge_id: str,
    file_obj: BinaryIO,
    original_filename: str,
) -> KnowledgeAdminDetail:
    stored = save_controlled_upload(file_obj, original_filename)
    return update_knowledge(
        db,
        auth,
        knowledge_id,
        KnowledgeUpdateRequest(),
        new_attachment=stored,
    )


def publish_knowledge(
    db: Session,
    auth: AuthContext,
    knowledge_id: str,
) -> KnowledgeAdminDetail:
    doc = db.scalar(
        select(KnowledgeDocument)
        .where(KnowledgeDocument.id == knowledge_id)
        .with_for_update()
    )
    if doc is None:
        raise AppError(
            status_code=404,
            code="KNOWLEDGE_NOT_FOUND",
            message="指定的知识记录不存在",
        )
    if doc.publish_status == "PUBLISHED":
        raise AppError(
            status_code=409,
            code="INVALID_STATE_TRANSITION",
            message="该知识当前已处于发布状态，不能重复发布",
        )
    if doc.publish_status not in ("DRAFT", "DISABLED"):
        raise AppError(
            status_code=409,
            code="INVALID_STATE_TRANSITION",
            message=f"当前状态 {doc.publish_status} 不允许执行发布转换",
        )

    now = utc_now()
    doc.lifecycle_seq += 1
    doc.publish_status = "PUBLISHED"
    doc.published_at = now
    doc.disabled_at = None
    doc.updated_by = auth.user_id
    doc.updated_at = now
    doc.index_status = "PENDING"
    doc.indexed_version = None
    doc.index_error = None

    process_req = _enqueue_index_task_in_tx(db, doc=doc, task_type="BUILD_INDEX")
    db.commit()
    _notify_d_after_commit(process_req)
    db.refresh(doc)
    return _build_admin_detail(db, doc)


def disable_knowledge(
    db: Session,
    auth: AuthContext,
    knowledge_id: str,
) -> KnowledgeAdminDetail:
    doc = db.scalar(
        select(KnowledgeDocument)
        .where(KnowledgeDocument.id == knowledge_id)
        .with_for_update()
    )
    if doc is None:
        raise AppError(
            status_code=404,
            code="KNOWLEDGE_NOT_FOUND",
            message="指定的知识记录不存在",
        )
    if doc.publish_status == "DRAFT":
        raise AppError(
            status_code=409,
            code="INVALID_STATE_TRANSITION",
            message="草稿状态的知识尚未发布，不能执行停用操作",
        )
    if doc.publish_status == "DISABLED":
        raise AppError(
            status_code=409,
            code="INVALID_STATE_TRANSITION",
            message="该知识已处于停用状态，不能重复停用",
        )
    if doc.publish_status != "PUBLISHED":
        raise AppError(
            status_code=409,
            code="INVALID_STATE_TRANSITION",
            message=f"当前状态 {doc.publish_status} 不允许执行停用转换",
        )

    now = utc_now()
    doc.lifecycle_seq += 1
    doc.publish_status = "DISABLED"
    doc.disabled_at = now
    doc.updated_by = auth.user_id
    doc.updated_at = now
    doc.indexed_version = None

    # 立即在权威库将派生切片置为失活，并取消排队的建索引任务，即使D异步处理有延迟也绝不会被检索或通过保存前复查
    db.execute(
        update(KnowledgeChunk)
        .where(KnowledgeChunk.knowledge_id == doc.id)
        .values(is_active=False)
    )
    db.execute(
        update(KnowledgeIndexTask)
        .where(
            KnowledgeIndexTask.knowledge_id == doc.id,
            KnowledgeIndexTask.task_type == "BUILD_INDEX",
            KnowledgeIndexTask.status == "PENDING",
        )
        .values(status="SUPERSEDED", finished_at=now, updated_at=now)
    )
    process_req = _enqueue_index_task_in_tx(db, doc=doc, task_type="DEACTIVATE_INDEX")
    db.commit()
    _notify_d_after_commit(process_req)
    db.refresh(doc)
    return _build_admin_detail(db, doc)


def reindex_knowledge(
    db: Session,
    auth: AuthContext,
    knowledge_id: str,
) -> KnowledgeAdminDetail:
    doc = db.scalar(
        select(KnowledgeDocument)
        .where(KnowledgeDocument.id == knowledge_id)
        .with_for_update()
    )
    if doc is None:
        raise AppError(
            status_code=404,
            code="KNOWLEDGE_NOT_FOUND",
            message="指定的知识记录不存在",
        )
    if doc.publish_status != "PUBLISHED":
        raise AppError(
            status_code=409,
            code="INVALID_STATE_TRANSITION",
            message="仅已发布状态的知识支持重新触发索引构建",
        )

    doc.lifecycle_seq += 1
    doc.index_status = "PENDING"
    doc.index_error = None
    doc.updated_by = auth.user_id
    doc.updated_at = utc_now()

    process_req = _enqueue_index_task_in_tx(db, doc=doc, task_type="BUILD_INDEX")
    db.commit()
    _notify_d_after_commit(process_req)
    db.refresh(doc)
    return _build_admin_detail(db, doc)
