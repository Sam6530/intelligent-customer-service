"""后端环境配置加载。仅从进程环境变量或本目录 .env 读取，不内置真实密钥。"""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parents[2]
ENV_FILE = BACKEND_DIR / ".env"

# 进程环境变量优先于 .env 文件，便于测试使用独立测试库覆盖配置。
load_dotenv(dotenv_path=ENV_FILE, override=False)


def get_database_url() -> str:
    """返回配置的 DATABASE_URL；未配置时返回空字符串。"""
    return os.environ.get("DATABASE_URL", "").strip()


def get_seed_student_password() -> str:
    """返回初始化演示学生账号所需的 SEED_STUDENT_PASSWORD。"""
    return os.environ.get("SEED_STUDENT_PASSWORD", "")
