"""Run with python -m app.ai.worker alongside the API, using the same database."""
import logging
import time
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile

from . import gateway
from .contracts import ChunkDraft
from .index import split
from .types import Knowledge


def document_text(doc, renew=None):
    if not doc.attachment_full_path or not doc.content.startswith("[受控文档附件："):
        return doc.content
    path = Path(doc.attachment_full_path)
    suffix = Path(doc.attachment_name or "").suffix.lower()
    if suffix == ".docx":
        from xml.etree import ElementTree
        with ZipFile(path) as archive:
            if sum(entry.file_size for entry in archive.infolist()) > 32 * 1024 * 1024:
                raise ValueError("DOCUMENT_TOO_LARGE")
            xml = archive.read("word/document.xml")
        if b"<!DOCTYPE" in xml:
            raise ValueError("INVALID_DOCUMENT")
        document = ElementTree.fromstring(xml)
        return "\n".join("".join(t.text or "" for t in p.findall(".//{*}t"))
                         for p in document.findall(".//{*}p"))
    if suffix == ".doc":
        from app.scripts.nbu_extract import plain_doc
        return plain_doc(path.read_bytes()).replace("\r", "\n")
    if suffix == ".pdf":
        from .pdf_text import pdf_text
        return pdf_text(path, renew)
    raise ValueError("UNSUPPORTED_FORMAT")


def run_once(worker_id):
    task = gateway.claim_next_index_task(worker_id)
    if task is None:
        return None
    claim = dict(task_id=task.task_id, worker_id=worker_id, attempt_count=task.attempt_count)
    try:
        drafts = []
        if task.task_type == "BUILD_INDEX":
            doc = gateway.load_knowledge_version_for_worker(task.knowledge_id, task.version)
            if not doc:
                raise ValueError("MISSING_DOCUMENT")
            knowledge = Knowledge(doc.knowledge_id, str(doc.version), doc.title,
                                  doc.source_name, document_text(doc, lambda: gateway.renew_index_task_lease(**claim)), doc.visibility_scope)
            drafts = [ChunkDraft(i, part.excerpt) for i, part in enumerate(split(knowledge))]
        # B checks the lease, attempt and publication lifecycle inside the write transaction.
        return gateway.complete_index_task(**claim, chunks=drafts)
    except ValueError:
        return gateway.fail_index_task(**claim, error_code="DOCUMENT_INVALID",
                                       error_message="请提供可读取的正文。", retryable=False)
    except Exception:
        return gateway.fail_index_task(**claim, error_code="INDEX_TASK_FAILED",
                                       error_message="索引处理失败，请检查文件和服务。", retryable=True)


def main():
    worker_id = "ai-" + uuid4().hex[:16]
    from .memory import compress_once
    while True:
        try:
            compress_once()
        except Exception:
            logging.exception("会话摘要任务失败，将重试")
        try:
            if run_once(worker_id) is None:
                time.sleep(1)
        except Exception:
            logging.error("暂时无法领取或更新索引任务，五秒后重试。")
            time.sleep(5)


if __name__ == "__main__":
    main()
