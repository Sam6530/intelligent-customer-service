from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta

from sqlalchemy import and_, delete, or_, select, update
from sqlalchemy.orm import Session, load_only

from app.ai.contracts import (
    AuthorizedKnowledgeSnapshot,
    ChunkDraft,
    ClaimedIndexTask,
    RetrievableChunkRecord,
    WorkerKnowledgeInput,
)
from app.core.config import get_settings
from app.core.database import short_transaction
from app.core.ids import new_opaque_id
from app.core.storage import resolve_controlled_upload_path
from app.core.time import ensure_utc, utc_now
from app.identity.contracts import AuthContext
from app.models.knowledge import (
    KnowledgeChunk,
    KnowledgeDocument,
    KnowledgeIndexTask,
    KnowledgeVersion,
)

TERMINAL_TASK_STATES = frozenset({"SUCCEEDED", "FAILED", "SUPERSEDED"})


def has_pending_published_knowledge(auth_context: AuthContext, db: Session | None = None) -> bool:
    """检查当前用户可见范围内是否存在已发布但索引尚未就绪的知识（用于区分“知识未就绪”与“无匹配依据”）。"""
    allowed_scopes = list(auth_context.allowed_knowledge_scopes())

    def _query(session: Session) -> bool:
        stmt = (
            select(KnowledgeDocument.id)
            .where(
                KnowledgeDocument.publish_status == "PUBLISHED",
                KnowledgeDocument.visibility_scope.in_(allowed_scopes),
                or_(
                    KnowledgeDocument.index_status.in_(["PENDING", "PROCESSING"]),
                    KnowledgeDocument.indexed_version.is_(None),
                    KnowledgeDocument.indexed_version != KnowledgeDocument.current_version,
                ),
            )
            .limit(1)
        )
        return session.scalar(stmt) is not None

    if db is not None:
        return _query(db)
    with short_transaction() as session:
        return _query(session)


def list_retrievable_chunks(
    auth_context: AuthContext,
    *,
    category: str | None = None,
    vector_candidates: list[str] | None = None,
    db: Session | None = None,
) -> list[RetrievableChunkRecord]:
    """D -> B：检索前严格按已发布、当前版本索引就绪、当前用户可见范围过滤有效知识切片。"""
    allowed_scopes = list(auth_context.allowed_knowledge_scopes())

    def _query(session: Session) -> list[RetrievableChunkRecord]:
        conditions = [
            KnowledgeDocument.publish_status == "PUBLISHED",
            KnowledgeDocument.index_status == "READY",
            KnowledgeDocument.indexed_version == KnowledgeDocument.current_version,
            KnowledgeDocument.visibility_scope.in_(allowed_scopes),
            KnowledgeChunk.version == KnowledgeDocument.current_version,
            KnowledgeChunk.is_active.is_(True),
        ]
        if vector_candidates is not None:
            # Published edits and manually maintained articles remain searchable.
            conditions.append(or_(KnowledgeChunk.id.in_(vector_candidates),
                                  ~KnowledgeChunk.id.startswith("NBU-")))
        if category:
            conditions.append(KnowledgeDocument.category == category)

        stmt = (
            select(KnowledgeChunk, KnowledgeDocument)
            .options(load_only(KnowledgeDocument.title, KnowledgeDocument.category,
                               KnowledgeDocument.source_name, KnowledgeDocument.source_url,
                               KnowledgeDocument.visibility_scope))
            .join(KnowledgeDocument, KnowledgeChunk.knowledge_id == KnowledgeDocument.id)
            .where(*conditions)
            .order_by(KnowledgeDocument.updated_at.desc(), KnowledgeChunk.chunk_index.asc())
        )
        rows = session.execute(stmt).all()
        return [
            RetrievableChunkRecord(
                chunk_id=chunk.id,
                knowledge_id=doc.id,
                version=chunk.version,
                chunk_index=chunk.chunk_index,
                section_title=chunk.section_title,
                content=chunk.content,
                embedding_json=chunk.embedding_json,
                title=doc.title,
                category=doc.category,
                source_name=doc.source_name,
                source_url=doc.source_url,
                visibility_scope=doc.visibility_scope,
            )
            for chunk, doc in rows
        ]

    if db is not None:
        return _query(db)
    with short_transaction() as session:
        return _query(session)


def verify_knowledge_snapshots(
    auth_context: AuthContext,
    items: Sequence[tuple[str, int]],
    *,
    db: Session | None = None,
) -> dict[tuple[str, int], AuthorizedKnowledgeSnapshot]:
    """D -> B & B保存前复查：核对 (knowledge_id, version) 当前仍已发布、为最新就绪版本且在用户可见范围内。"""
    unique_pairs = list({(kid, int(ver)) for kid, ver in items if kid})
    if not unique_pairs:
        return {}
    allowed_scopes = auth_context.allowed_knowledge_scopes()
    target_ids = list({kid for kid, _ in unique_pairs})

    def _query(session: Session) -> dict[tuple[str, int], AuthorizedKnowledgeSnapshot]:
        docs = {
            doc.id: doc
            for doc in session.scalars(
                select(KnowledgeDocument).where(KnowledgeDocument.id.in_(target_ids))
            ).all()
        }
        valid: dict[tuple[str, int], AuthorizedKnowledgeSnapshot] = {}
        for kid, ver in unique_pairs:
            doc = docs.get(kid)
            if doc is None:
                continue
            if doc.publish_status != "PUBLISHED":
                continue
            if doc.current_version != ver:
                continue
            if doc.index_status != "READY" or doc.indexed_version != ver:
                continue
            if doc.visibility_scope not in allowed_scopes:
                continue

            full_path: str | None = None
            if doc.attachment_path:
                try:
                    full_path = str(resolve_controlled_upload_path(doc.attachment_path))
                except Exception:
                    full_path = None

            valid[(kid, ver)] = AuthorizedKnowledgeSnapshot(
                knowledge_id=doc.id,
                version=doc.current_version,
                title=doc.title,
                category=doc.category,
                source_name=doc.source_name,
                source_url=doc.source_url,
                visibility_scope=doc.visibility_scope,
                publish_status=doc.publish_status,
                index_status=doc.index_status,
                content=doc.content,
                attachment_full_path=full_path,
            )
        return valid

    if db is not None:
        return _query(db)
    with short_transaction() as session:
        return _query(session)


def verify_chunk_belongs_to_snapshot(
    session: Session,
    *,
    chunk_id: str,
    knowledge_id: str,
    version: int,
) -> KnowledgeChunk | None:
    """校验引用中的 chunk_id 确实属于对应知识版本的当前有效切片，防止模型编造chunk_id。"""
    return session.scalar(
        select(KnowledgeChunk).where(
            KnowledgeChunk.id == chunk_id,
            KnowledgeChunk.knowledge_id == knowledge_id,
            KnowledgeChunk.version == version,
            KnowledgeChunk.is_active.is_(True),
        )
    )


def load_knowledge_version_for_worker(
    knowledge_id: str,
    version: int,
) -> WorkerKnowledgeInput | None:
    """供D的Worker读取待解析的指定知识版本快照与受控附件路径。"""
    with short_transaction() as session:
        doc = session.get(KnowledgeDocument, knowledge_id)
        ver = session.scalar(
            select(KnowledgeVersion).where(
                KnowledgeVersion.knowledge_id == knowledge_id,
                KnowledgeVersion.version == version,
            )
        )
        if doc is None or ver is None:
            return None
        full_path: str | None = None
        if ver.attachment_path:
            try:
                full_path = str(resolve_controlled_upload_path(ver.attachment_path))
            except Exception:
                full_path = None
        return WorkerKnowledgeInput(
            knowledge_id=doc.id,
            version=ver.version,
            title=ver.title,
            category=ver.category,
            content=ver.content,
            source_name=ver.source_name,
            source_url=ver.source_url,
            visibility_scope=ver.visibility_scope,
            publish_status=doc.publish_status,
            current_version=doc.current_version,
            attachment_full_path=full_path,
            attachment_name=ver.attachment_name,
            attachment_mime=ver.attachment_mime,
        )


def _is_task_matching_current_doc_lifecycle(
    task: KnowledgeIndexTask,
    doc: KnowledgeDocument | None,
) -> bool:
    """检查任务是否仍属于知识主表当前的生命周期代次与目标状态。"""
    if doc is None:
        return False
    if task.lifecycle_seq != doc.lifecycle_seq:
        return False
    if task.task_type == "BUILD_INDEX":
        return doc.publish_status == "PUBLISHED" and doc.current_version == task.version
    if task.task_type == "DEACTIVATE_INDEX":
        return doc.publish_status == "DISABLED"
    return False


def _verify_active_claim(
    task: KnowledgeIndexTask | None,
    *,
    worker_id: str,
    attempt_count: int,
    now: datetime,
) -> str | None:
    """
    严格围栏校验（Fencing Validation）：
    1. 终态任务（SUCCEEDED / FAILED / SUPERSEDED）不可被任何迟到尝试覆盖；
    2. 任务当前必须处于 PROCESSING 状态；
    3. 报告者必须匹配当前领取者 worker_id；
    4. 报告代次必须匹配当前领取代次 attempt_count；
    5. 当前租约 lease_expires_at 必须尚未过期。
    返回 None 表示校验通过；否则返回稳定拒绝状态码且调用方不得修改业务状态。
    """
    if task is None:
        return "NOT_FOUND"
    if task.status in TERMINAL_TASK_STATES:
        return "STALE_TERMINAL"
    if task.status != "PROCESSING":
        return "STALE_STATUS"
    if not worker_id or task.worker_id != worker_id:
        return "STALE_WORKER"
    if task.attempt_count != attempt_count:
        return "STALE_ATTEMPT"
    lease_exp = ensure_utc(task.lease_expires_at)
    if lease_exp is None or lease_exp <= now:
        return "LEASE_EXPIRED"
    return None


def claim_next_index_task(
    worker_id: str,
    *,
    lease_seconds: int | None = None,
) -> ClaimedIndexTask | None:
    """Worker从数据库任务表安全领取任务（使用 FOR UPDATE SKIP LOCKED，支持租约超时的崩溃任务恢复与过时代次自动归档）。"""
    if not worker_id or not worker_id.strip():
        raise ValueError("worker_id 不能为空")
    clean_worker_id = worker_id.strip()
    settings = get_settings()
    lease = settings.worker_lease_seconds if lease_seconds is None else lease_seconds

    with short_transaction() as session:
        while True:
            now = utc_now()
            stmt = (
                select(KnowledgeIndexTask)
                .where(
                    or_(
                        and_(
                            KnowledgeIndexTask.status == "PENDING",
                            KnowledgeIndexTask.next_run_at <= now,
                        ),
                        and_(
                            KnowledgeIndexTask.status == "PROCESSING",
                            KnowledgeIndexTask.lease_expires_at.is_not(None),
                            KnowledgeIndexTask.lease_expires_at <= now,
                        ),
                    )
                )
                .order_by(KnowledgeIndexTask.created_at.asc())
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            task = session.scalar(stmt)
            if task is None:
                return None

            doc = session.scalar(
                select(KnowledgeDocument)
                .where(KnowledgeDocument.id == task.knowledge_id)
                .with_for_update()
            )
            # 若该任务已被更新的发布/停用/改版代次取代，直接归档为SUPERSEDED，不干扰新状态
            if not _is_task_matching_current_doc_lifecycle(task, doc):
                task.status = "SUPERSEDED"
                task.lease_expires_at = None
                task.finished_at = now
                session.flush()
                continue

            # 若崩溃恢复的任务已达到重试上限，则归档为FAILED并继续扫描下一条
            if task.attempt_count >= task.max_attempts:
                task.status = "FAILED"
                task.lease_expires_at = None
                task.finished_at = now
                task.error_code = task.error_code or "WORKER_LEASE_EXHAUSTED"
                task.error_message = (
                    task.error_message or "后台索引任务多次租约超时未完成，已达最大重试次数"
                )
                if doc is not None and task.task_type == "BUILD_INDEX":
                    doc.index_status = "FAILED"
                    doc.index_error = task.error_message
                session.flush()
                continue

            lease_until = now + timedelta(seconds=lease)
            task.status = "PROCESSING"
            task.attempt_count += 1
            task.worker_id = clean_worker_id
            task.started_at = now
            task.lease_expires_at = lease_until

            if doc is not None and task.task_type == "BUILD_INDEX":
                doc.index_status = "PROCESSING"
                doc.index_error = None

            session.flush()
            return ClaimedIndexTask(
                task_id=task.id,
                task_type=task.task_type,  # type: ignore[arg-type]
                knowledge_id=task.knowledge_id,
                version=task.version,
                lifecycle_seq=task.lifecycle_seq,
                visibility_scope=task.visibility_scope,
                worker_id=clean_worker_id,
                attempt_count=task.attempt_count,
                max_attempts=task.max_attempts,
                lease_expires_at=lease_until,
            )


def renew_index_task_lease(
    task_id: str,
    *,
    worker_id: str,
    attempt_count: int,
    lease_seconds: int | None = None,
) -> bool:
    """长文档解析时续期当前有效租约；同样校验领取者、领取代次、有效租约与PROCESSING状态。"""
    settings = get_settings()
    lease = settings.worker_lease_seconds if lease_seconds is None else lease_seconds
    with short_transaction() as session:
        now = utc_now()
        task = session.scalar(
            select(KnowledgeIndexTask)
            .where(KnowledgeIndexTask.id == task_id)
            .with_for_update()
        )
        rejection = _verify_active_claim(
            task,
            worker_id=worker_id,
            attempt_count=attempt_count,
            now=now,
        )
        if rejection is not None or task is None:
            return False
        task.lease_expires_at = now + timedelta(seconds=lease)
        return True


def complete_index_task(
    task_id: str,
    *,
    worker_id: str,
    attempt_count: int,
    chunks: Sequence[ChunkDraft] = (),
) -> str:
    """
    Worker处理成功后原子回写切片与索引状态：
    - 校验当前领取者、领取代次、有效租约和任务状态，终态不能被旧尝试覆盖；
    - 校验 lifecycle_seq，旧停用任务或旧建索引任务迟到执行时标记为 SUPERSEDED，绝不影响重新发布后的新索引。
    """
    with short_transaction() as session:
        now = utc_now()
        task = session.scalar(
            select(KnowledgeIndexTask)
            .where(KnowledgeIndexTask.id == task_id)
            .with_for_update()
        )
        rejection = _verify_active_claim(
            task,
            worker_id=worker_id,
            attempt_count=attempt_count,
            now=now,
        )
        if rejection is not None:
            return rejection
        assert task is not None

        doc = session.scalar(
            select(KnowledgeDocument)
            .where(KnowledgeDocument.id == task.knowledge_id)
            .with_for_update()
        )
        if not _is_task_matching_current_doc_lifecycle(task, doc):
            task.status = "SUPERSEDED"
            task.finished_at = now
            task.lease_expires_at = None
            return "SUPERSEDED"
        assert doc is not None

        if task.task_type == "DEACTIVATE_INDEX":
            session.execute(
                update(KnowledgeChunk)
                .where(KnowledgeChunk.knowledge_id == doc.id)
                .values(is_active=False)
            )
            task.status = "SUCCEEDED"
            task.finished_at = now
            task.lease_expires_at = None
            return "SUCCEEDED"

        # BUILD_INDEX：原子停用旧切片并清理同版本残留切片，杜绝重复有效索引
        session.execute(
            update(KnowledgeChunk)
            .where(KnowledgeChunk.knowledge_id == doc.id)
            .values(is_active=False)
        )
        session.execute(
            delete(KnowledgeChunk).where(
                KnowledgeChunk.knowledge_id == doc.id,
                KnowledgeChunk.version == task.version,
            )
        )

        seen_indices: set[int] = set()
        for draft in chunks:
            if draft.chunk_index in seen_indices:
                continue
            seen_indices.add(draft.chunk_index)
            text_body = (draft.content or "").strip()
            if not text_body:
                continue
            session.add(
                KnowledgeChunk(
                    id=new_opaque_id("chk"),
                    knowledge_id=doc.id,
                    version=task.version,
                    chunk_index=draft.chunk_index,
                    section_title=draft.section_title,
                    content=text_body,
                    char_count=len(text_body),
                    embedding_json=draft.embedding_json,
                    is_active=True,
                )
            )

        doc.index_status = "READY"
        doc.indexed_version = task.version
        doc.index_error = None

        task.status = "SUCCEEDED"
        task.finished_at = now
        task.lease_expires_at = None
        task.error_code = None
        task.error_message = None

        # 将同知识同代次其余排队的重复BUILD_INDEX任务合并标记为SUPERSEDED
        session.execute(
            update(KnowledgeIndexTask)
            .where(
                KnowledgeIndexTask.knowledge_id == doc.id,
                KnowledgeIndexTask.version == task.version,
                KnowledgeIndexTask.task_type == "BUILD_INDEX",
                KnowledgeIndexTask.id != task.id,
                KnowledgeIndexTask.status == "PENDING",
            )
            .values(status="SUPERSEDED", finished_at=now, updated_at=now)
        )
        return "SUCCEEDED"


def fail_index_task(
    task_id: str,
    *,
    worker_id: str,
    attempt_count: int,
    error_code: str,
    error_message: str,
    retryable: bool = True,
    retry_delay_seconds: int = 15,
) -> str:
    """
    Worker处理失败回写：
    - 严格校验当前领取者、领取代次、有效租约与PROCESSING状态，绝不允许旧Worker把已完成(SUCCEEDED)或新Worker处理中的任务改回PENDING或FAILED；
    - 若知识已进入新生命周期代次，直接归档为SUPERSEDED，不污染当前知识的index_status。
    """
    with short_transaction() as session:
        now = utc_now()
        task = session.scalar(
            select(KnowledgeIndexTask)
            .where(KnowledgeIndexTask.id == task_id)
            .with_for_update()
        )
        rejection = _verify_active_claim(
            task,
            worker_id=worker_id,
            attempt_count=attempt_count,
            now=now,
        )
        if rejection is not None:
            return rejection
        assert task is not None

        doc = session.scalar(
            select(KnowledgeDocument)
            .where(KnowledgeDocument.id == task.knowledge_id)
            .with_for_update()
        )
        task.error_code = error_code[:64]
        task.error_message = error_message[:500]
        task.lease_expires_at = None

        if not _is_task_matching_current_doc_lifecycle(task, doc):
            task.status = "SUPERSEDED"
            task.finished_at = now
            return "SUPERSEDED"
        assert doc is not None

        if retryable and task.attempt_count < task.max_attempts:
            backoff = retry_delay_seconds * max(1, task.attempt_count)
            task.status = "PENDING"
            task.worker_id = None
            task.next_run_at = now + timedelta(seconds=backoff)
            return "RETRY_SCHEDULED"

        task.status = "FAILED"
        task.finished_at = now
        if task.task_type == "BUILD_INDEX":
            doc.index_status = "FAILED"
            doc.index_error = task.error_message
        return "FAILED"
