from __future__ import annotations

import importlib
import logging

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from app.business.routers import (
    admin_knowledge,
    conversations,
    knowledge,
    staff_tickets,
    tickets,
)
from app.core.config import get_settings
from app.core.database import short_transaction
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging
from app.core.middleware import RequestIdMiddleware
from app.core.time import utc_now

logger = logging.getLogger("ics.main")


def _try_mount_identity_routers(app: FastAPI) -> None:
    """若C角色已在 app.identity.router 提供认证与用户管理路由，自动挂载，避免入口文件冲突。"""
    try:
        mod = importlib.import_module("app.identity.router")
    except ModuleNotFoundError:
        return
    router = getattr(mod, "router", None)
    if isinstance(router, APIRouter):
        app.include_router(router)
        logger.info("已自动挂载C角色身份路由 app.identity.router")


def create_app() -> FastAPI:
    configure_logging()
    settings = get_settings()

    app = FastAPI(
        title="智能客服或校园事务问答系统",
        description="校园公开办事指南查询、带来源引用的智能问答、历史反馈与人工工单闭环后端API",
        version="1.0.0",
        openapi_url="/api/openapi.json",
        docs_url="/api/docs",
        redoc_url="/api/redoc",
    )

    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["Content-Type", settings.csrf_header_name, "X-Request-ID"],
            expose_headers=["X-Request-ID"],
        )

    app.add_middleware(RequestIdMiddleware)
    register_exception_handlers(app)

    @app.get("/api/health", tags=["运行健康检查"], summary="服务运行与数据库连接状态检查")
    def health_check() -> dict[str, object]:
        db_ok = False
        try:
            with short_transaction() as db:
                db.execute(text("SELECT 1"))
            db_ok = True
        except Exception:
            db_ok = False
        return {
            "service": "智能客服或校园事务问答系统",
            "status": "ok" if db_ok else "degraded",
            "database_ready": db_ok,
            "timestamp": utc_now().isoformat(),
        }

    _try_mount_identity_routers(app)

    app.include_router(knowledge.router)
    app.include_router(admin_knowledge.router)
    app.include_router(conversations.router)
    app.include_router(tickets.router)
    app.include_router(staff_tickets.router)
    return app


app = create_app()
