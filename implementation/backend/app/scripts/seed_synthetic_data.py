"""V0 幂等初始化脚本：创建演示学生账号 student_alice 与校园卡补办指南 guide_card/card_1。

运行方式（在 implementation\\backend 目录下）：
    python -m app.scripts.seed_synthetic_data
"""
from __future__ import annotations

import hashlib
import os
import secrets
import sys
from collections.abc import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_seed_student_password
from app.core.database import get_session_factory
from app.models.identity import User
from app.models.knowledge import KnowledgeChunk, KnowledgeDocument

SEED_USERNAME = "student_alice"
SEED_DISPLAY_NAME = "Alice"

SEED_KNOWLEDGE_ID = "guide_card"
SEED_KNOWLEDGE_VERSION = 1
SEED_KNOWLEDGE_TITLE = "校园卡补办指南"
SEED_KNOWLEDGE_SOURCE = "合成示例"
SEED_CHUNK_ID = "card_1"
SEED_CHUNK_EXCERPT = "请到演示服务大厅一号窗口补办校园卡。"

PLACEHOLDER_PASSWORDS = {"CHANGE_ME_BEFORE_RUN", "CHANGE_ME"}


def _fallback_scrypt_hash(password: str) -> str:
    """仅用于成员 C 尚未合入且显式开启 V0_DEV_ALLOW_PASSWORD_HASH_FALLBACK=1 的本地独立自测。"""
    if not isinstance(password, str) or not password:
        raise ValueError("密码不能为空")
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=32768,
        r=8,
        p=3,
        dklen=32,
        maxmem=64 * 1024 * 1024,
    )
    return f"scrypt-v1${salt.hex()}${derived.hex()}"


def resolve_password_hasher() -> Callable[[str], str]:
    """优先调用成员 C 的 app.identity.security.hash_password。"""
    try:
        from app.identity.security import hash_password  # type: ignore[import-not-found]

        return hash_password
    except ModuleNotFoundError as exc:
        if exc.name not in ("app.identity", "app.identity.security"):
            raise
        if os.environ.get("V0_DEV_ALLOW_PASSWORD_HASH_FALLBACK") == "1":
            print(
                "[WARNING] 未检测到 app.identity.security（成员 C 尚未合入），"
                "当前按 V0_DEV_ALLOW_PASSWORD_HASH_FALLBACK=1 使用兼容占位散列，"
                "正式联调前请合入成员 C 模块并复测。",
                file=sys.stderr,
            )
            return _fallback_scrypt_hash
        raise RuntimeError(
            "未检测到 app.identity.security.hash_password（成员 C 尚未合入）。"
            "请先合入成员 C 模块；若仅需在独立分支进行 B 模块自测，可显式设置 "
            "V0_DEV_ALLOW_PASSWORD_HASH_FALLBACK=1 后再运行。"
        ) from exc


def seed_synthetic_data(
    db: Session,
    *,
    seed_password: str | None = None,
    password_hasher: Callable[[str], str] | None = None,
) -> dict[str, bool]:
    """幂等初始化演示用户与合成指南。重复执行不重复插入，不重置已有密码。"""
    user_created = False
    document_created = False
    chunk_created = False

    try:
        existing_user = db.execute(
            select(User).where(User.username == SEED_USERNAME)
        ).scalar_one_or_none()
        if existing_user is None:
            raw_password = (
                seed_password
                if seed_password is not None
                else get_seed_student_password()
            )
            if (
                not raw_password
                or not raw_password.strip()
                or raw_password.strip() in PLACEHOLDER_PASSWORDS
            ):
                raise ValueError(
                    "请先通过环境变量或 .env 设置有效的 SEED_STUDENT_PASSWORD（不可留空或保留示例占位符）"
                )
            hasher = password_hasher or resolve_password_hasher()
            db.add(
                User(
                    username=SEED_USERNAME,
                    display_name=SEED_DISPLAY_NAME,
                    password_hash=hasher(raw_password),
                )
            )
            user_created = True

        existing_doc = db.get(KnowledgeDocument, SEED_KNOWLEDGE_ID)
        if existing_doc is None:
            db.add(
                KnowledgeDocument(
                    id=SEED_KNOWLEDGE_ID,
                    version=SEED_KNOWLEDGE_VERSION,
                    title=SEED_KNOWLEDGE_TITLE,
                    source=SEED_KNOWLEDGE_SOURCE,
                    visibility="PUBLIC",
                    status="PUBLISHED",
                )
            )
            # 先刷入父表，避免 MySQL 8 在同事务中先插入子表切片触发外键 1452 冲突。
            db.flush()
            document_created = True

        existing_chunk = db.get(KnowledgeChunk, SEED_CHUNK_ID)
        if existing_chunk is None:
            db.add(
                KnowledgeChunk(
                    id=SEED_CHUNK_ID,
                    knowledge_id=SEED_KNOWLEDGE_ID,
                    version=SEED_KNOWLEDGE_VERSION,
                    chunk_index=0,
                    excerpt=SEED_CHUNK_EXCERPT,
                    is_active=True,
                )
            )
            chunk_created = True

        db.commit()
    except Exception:
        db.rollback()
        raise

    return {
        "user_created": user_created,
        "document_created": document_created,
        "chunk_created": chunk_created,
    }


def main() -> int:
    session_factory = get_session_factory()
    with session_factory() as db:
        result = seed_synthetic_data(db)
    print(
        f"Seed completed: user_created={result['user_created']}, "
        f"document_created={result['document_created']}, "
        f"chunk_created={result['chunk_created']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
