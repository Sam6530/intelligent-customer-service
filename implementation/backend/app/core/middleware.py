from __future__ import annotations

import logging
import re
import time

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

from app.core.ids import new_opaque_id
from app.core.logging import request_id_ctx, set_current_request_id

logger = logging.getLogger("ics.access")
_SAFE_REQ_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")


class RequestIdMiddleware(BaseHTTPMiddleware):
    """统一提取或生成 request_id，并串联请求访问日志（不记录Cookie、密钥及敏感参数）。"""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        incoming = (request.headers.get("X-Request-ID") or "").strip()
        rid = incoming if _SAFE_REQ_ID_RE.match(incoming) else new_opaque_id("req")
        request.state.request_id = rid
        token = set_current_request_id(rid)
        started = time.perf_counter()
        try:
            response = await call_next(request)
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            final_rid = getattr(request.state, "request_id", rid)
            response.headers["X-Request-ID"] = final_rid
            logger.info(
                "%s %s status=%s duration_ms=%d",
                request.method,
                request.url.path,
                response.status_code,
                elapsed_ms,
            )
            return response
        finally:
            request_id_ctx.reset(token)
