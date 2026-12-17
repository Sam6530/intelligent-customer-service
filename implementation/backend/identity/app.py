"""Standalone C entry point and mounting function for the shared FastAPI app."""

import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import Engine, create_engine

from .errors import install_identity_handlers
from .http import IdentityDependencies, create_identity_router
from .security import Settings
from .store import IdentityStore


def configured_engine() -> Engine:
    url = os.environ.get("IDENTITY_DATABASE_URL")
    if not url:
        from app.core.database import get_engine

        return get_engine()
    return create_engine(url, pool_pre_ping=True, hide_parameters=True)


def mount_identity(app: FastAPI, engine: Engine, settings: Settings) -> IdentityDependencies:
    store = IdentityStore(engine)
    dependencies = IdentityDependencies(store, settings)
    app.include_router(create_identity_router(
        store, settings, dependencies=dependencies,
        csrf_header=os.getenv("CSRF_HEADER_NAME", "X-CSRF-Token"),
    ))
    app.state.identity = dependencies
    return dependencies


def create_app(engine: Engine | None = None, settings: Settings | None = None) -> FastAPI:
    owns_engine = engine is None
    db = configured_engine() if owns_engine else engine

    @asynccontextmanager
    async def lifespan(app):
        try:
            yield
        finally:
            if owns_engine:
                db.dispose()

    app = FastAPI(title="智能客服或校园事务问答系统", lifespan=lifespan)
    install_identity_handlers(app)
    mount_identity(app, db, settings or Settings.from_env())
    return app
