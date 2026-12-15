"""Expose C routes through the shared FastAPI entry point."""

from dataclasses import replace

from app.core.config import get_settings
from identity.http import create_identity_router
from identity.security import Settings
from identity.store import IdentityStore


def build_router():
    config = get_settings()
    settings = replace(Settings.from_env(), cookie_name=config.session_cookie_name)
    return create_identity_router(IdentityStore(), settings, csrf_header=config.csrf_header_name)


# B's app.main imports this attribute when constructing the shared application.
router = build_router()
