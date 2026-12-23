from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from app.core.config import Settings, get_settings
from app.core.errors import AppError
from app.core.ids import new_opaque_id
from app.core.time import utc_now

_FILENAME_CLEAN_RE = re.compile(r"[^\w.\-\u4e00-\u9fff ()（）【】\[\]]+")

_EXTENSION_MIME_MAP: dict[str, str] = {
    ".md": "text/markdown; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".pdf": "application/pdf",
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


@dataclass(frozen=True)
class StoredAttachment:
    relative_path: str
    original_name: str
    mime_type: str
    size_bytes: int
    sha256: str
    extracted_text: str | None = None


def sanitize_filename(filename: str) -> str:
    base = os.path.basename((filename or "").strip())
    cleaned = _FILENAME_CLEAN_RE.sub("_", base).strip(" ._")
    if not cleaned:
        return "document.txt"
    return cleaned[:200]


def _validate_file_signature_and_extract_text(ext: str, raw_bytes: bytes) -> str | None:
    if ext == ".pdf":
        if not raw_bytes.startswith(b"%PDF-"):
            raise AppError(
                status_code=422,
                code="INVALID_FILE_CONTENT",
                message="上传的PDF文件头校验失败，请确认文件为真实PDF文档",
            )
        return None
    if ext == ".doc":
        if not raw_bytes.startswith(bytes.fromhex("d0cf11e0a1b11ae1")):
            raise AppError(status_code=422, code="INVALID_FILE_CONTENT", message="请选择有效的 Word 文档。")
        return None
    if ext == ".docx":
        if not raw_bytes.startswith(b"PK\x03\x04"):
            raise AppError(
                status_code=422,
                code="INVALID_FILE_CONTENT",
                message="上传的DOCX文件结构校验失败，请确认文件为标准Office Open XML文档",
            )
        return None
    if ext in (".md", ".txt"):
        if b"\x00" in raw_bytes:
            raise AppError(
                status_code=422,
                code="INVALID_FILE_CONTENT",
                message="文本或Markdown附件包含非法二进制字节",
            )
        for encoding in ("utf-8-sig", "utf-8", "gb18030"):
            try:
                return raw_bytes.decode(encoding)
            except UnicodeDecodeError:
                continue
        raise AppError(
            status_code=422,
            code="INVALID_FILE_ENCODING",
            message="文本或Markdown附件编码无法识别，请使用UTF-8编码保存后上传",
        )
    return None


def save_controlled_upload(
    file_obj: BinaryIO,
    original_filename: str,
    settings: Settings | None = None,
) -> StoredAttachment:
    cfg = settings or get_settings()
    safe_name = sanitize_filename(original_filename)
    ext = Path(safe_name).suffix.lower()
    allowed = [item.lower() for item in cfg.allowed_upload_extensions]
    if not ext or ext not in allowed:
        allowed_str = "、".join(allowed)
        raise AppError(
            status_code=422,
            code="UNSUPPORTED_FILE_TYPE",
            message=f"不支持的上传文件格式（当前仅支持：{allowed_str}）",
        )

    max_bytes = cfg.max_upload_size_bytes
    chunks: list[bytes] = []
    total = 0
    hasher = hashlib.sha256()
    while True:
        buf = file_obj.read(64 * 1024)
        if not buf:
            break
        total += len(buf)
        if total > max_bytes:
            max_mb = round(max_bytes / (1024 * 1024), 2)
            raise AppError(
                status_code=413,
                code="FILE_TOO_LARGE",
                message=f"上传文件超出最大限制（上限 {max_mb} MB）",
            )
        hasher.update(buf)
        chunks.append(buf)

    if total == 0:
        raise AppError(
            status_code=422,
            code="EMPTY_FILE",
            message="上传文件不能为空",
        )

    raw_bytes = b"".join(chunks)
    extracted_text = _validate_file_signature_and_extract_text(ext, raw_bytes)

    now = utc_now()
    rel_dir = Path(f"{now.year:04d}") / f"{now.month:02d}"
    stored_name = f"{new_opaque_id('att')}{ext}"
    relative_path = (rel_dir / stored_name).as_posix()

    root = cfg.upload_root_path
    target_path = (root / relative_path).resolve()
    if not target_path.is_relative_to(root):
        raise AppError(
            status_code=400,
            code="INVALID_STORAGE_PATH",
            message="文件存储路径非法",
        )

    target_path.parent.mkdir(parents=True, exist_ok=True)
    target_path.write_bytes(raw_bytes)

    return StoredAttachment(
        relative_path=relative_path,
        original_name=safe_name,
        mime_type=_EXTENSION_MIME_MAP.get(ext, "application/octet-stream"),
        size_bytes=total,
        sha256=hasher.hexdigest(),
        extracted_text=extracted_text,
    )


def resolve_controlled_upload_path(relative_path: str, settings: Settings | None = None) -> Path:
    if not relative_path or ".." in relative_path.replace("\\", "/").split("/"):
        raise AppError(
            status_code=400,
            code="INVALID_STORAGE_PATH",
            message="附件引用路径非法",
        )
    cfg = settings or get_settings()
    root = cfg.upload_root_path
    resolved = (root / relative_path).resolve()
    if not resolved.is_relative_to(root):
        raise AppError(
            status_code=400,
            code="INVALID_STORAGE_PATH",
            message="附件引用路径越界",
        )
    if not resolved.is_file():
        raise AppError(
            status_code=404,
            code="ATTACHMENT_NOT_FOUND",
            message="知识附件文件不存在或已被移除",
        )
    return resolved
