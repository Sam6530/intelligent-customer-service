"""V0 FastAPI 共享入口：挂载健康检查、成员 C 身份路由与成员 B 业务路由。"""
from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.business.router import router as business_router
from app.core.database import check_database_ready, get_db
from app.core.errors import AppError, app_error_handler, validation_error_handler

logger = logging.getLogger(__name__)


def _mount_identity_router(application: FastAPI) -> bool:
    """优先使用成员 C 提供的 install_identity(app)，兼容仅导出 router 的情况。"""
    try:
        from app.identity import router as identity_router_module  # type: ignore[import-not-found]
    except ModuleNotFoundError as exc:
        if exc.name not in ("app.identity", "app.identity.router"):
            raise
        logger.warning(
            "未检测到 app.identity.router（成员 C 模块尚未合入），当前仅挂载健康检查与业务路由"
        )
        return False

    install_fn = getattr(identity_router_module, "install_identity", None)
    if callable(install_fn):
        install_fn(application)
    else:
        application.include_router(identity_router_module.router)
    return True


def create_app() -> FastAPI:
    application = FastAPI(title="智能客服或校园事务问答系统 · V0")

    application.add_exception_handler(AppError, app_error_handler)
    application.add_exception_handler(RequestValidationError, validation_error_handler)

    @application.get("/api/health", tags=["health"])
    def health(request: Request) -> JSONResponse:
        override = request.app.dependency_overrides.get(get_db)
        if override is not None:
            gen = override()
            try:
                db = next(gen) if hasattr(gen, "__next__") else gen
                ready = check_database_ready(db)
            except Exception:
                ready = False
            finally:
                if hasattr(gen, "close"):
                    try:
                        gen.close()
                    except Exception:
                        pass
        else:
            ready = check_database_ready()
        if ready:
            return JSONResponse(
                status_code=200,
                content={"status": "ok", "database_ready": True},
                headers={"Cache-Control": "no-store"},
            )
        return JSONResponse(
            status_code=503,
            content={"status": "degraded", "database_ready": False},
            headers={"Cache-Control": "no-store"},
        )

    _mount_identity_router(application)
    application.include_router(business_router)
    return application


app = create_app()
