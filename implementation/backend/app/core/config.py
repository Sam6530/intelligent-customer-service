from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated

from pydantic import field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    """后端配置（全部敏感配置通过环境变量注入，不在代码中硬编码密钥）。"""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = "智能客服或校园事务问答系统"
    app_env: str = "development"
    app_host: str = "0.0.0.0"
    app_port: int = 8000

    # MySQL连接串，由环境变量 DATABASE_URL 提供
    database_url: str = ""
    db_pool_size: int = 10
    db_max_overflow: int = 20
    db_pool_recycle: int = 1800
    db_echo: bool = False

    # 局域网与前端跨域来源（禁止使用 "*" 配合凭据）
    cors_origins: Annotated[list[str], NoDecode] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]

    # 受控文件上传配置（独立存放于代码与静态目录之外）
    upload_dir: str = "./var/uploads"
    max_upload_size_bytes: int = 10 * 1024 * 1024  # 10 MB
    allowed_upload_extensions: Annotated[list[str], NoDecode] = [
        ".md",
        ".txt",
        ".pdf",
        ".doc", ".docx",
    ]

    # 分页规则（B提供上限，A消费）
    default_page_size: int = 20
    max_page_size: int = 50

    # 会话Cookie与CSRF头名称（与C模块协调保持一致）
    session_cookie_name: str = "ics_session"
    csrf_header_name: str = "X-CSRF-Token"
    enforce_csrf: bool = True

    # AI调用与幂等超时预算（与D、A协调）
    # ai_provider: "auto"（优先加载D真实模块，未接入时按allow_ai_stub决定）、"real"、"stub"
    ai_provider: str = "auto"
    allow_ai_stub: bool = False
    ai_timeout_seconds: float = 25.0
    qa_history_window_turns: int = 5
    idempotency_lock_seconds: int = 45
    worker_default_max_attempts: int = 3
    worker_lease_seconds: int = 120

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _parse_cors_origins(cls, value: object) -> list[str]:
        if isinstance(value, str):
            origins = [item.strip() for item in value.split(",") if item.strip()]
        elif isinstance(value, (list, tuple)):
            origins = [str(item).strip() for item in value if str(item).strip()]
        else:
            origins = []
        for origin in origins:
            if origin == "*":
                raise ValueError("携带Cookie凭据时禁止将CORS_ORIGINS配置为通配符 '*'")
        return origins

    @field_validator("allowed_upload_extensions", mode="before")
    @classmethod
    def _parse_extensions(cls, value: object) -> list[str]:
        if isinstance(value, str):
            raw = [item.strip().lower() for item in value.split(",") if item.strip()]
        elif isinstance(value, (list, tuple)):
            raw = [str(item).strip().lower() for item in value if str(item).strip()]
        else:
            raw = [".md", ".txt", ".pdf", ".doc", ".docx"]
        normalized: list[str] = []
        for ext in raw:
            normalized.append(ext if ext.startswith(".") else f".{ext}")
        return normalized

    @property
    def upload_root_path(self) -> Path:
        return Path(self.upload_dir).resolve()


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
