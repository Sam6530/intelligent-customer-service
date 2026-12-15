from __future__ import annotations

import contextvars
import logging
import re

request_id_ctx: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")

_SENSITIVE_PATTERNS = [
    re.compile(r"(?i)(password|passwd|secret|api_key|apikey|token|cookie|authorization)\s*[:=]\s*([^\s,;\"']+)"),
]


def get_current_request_id() -> str:
    return request_id_ctx.get()


def set_current_request_id(request_id: str) -> contextvars.Token[str]:
    return request_id_ctx.set(request_id)


class RequestIdAndRedactionFilter(logging.Filter):
    """在日志中注入 request_id 并遮蔽潜在敏感键值。"""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = getattr(record, "request_id", None) or get_current_request_id()
        if isinstance(record.msg, str):
            redacted = record.msg
            for pattern in _SENSITIVE_PATTERNS:
                redacted = pattern.sub(r"\1=[REDACTED]", redacted)
            record.msg = redacted
        return True


def configure_logging() -> None:
    root = logging.getLogger("ics")
    if root.handlers:
        return
    handler = logging.StreamHandler()
    handler.addFilter(RequestIdAndRedactionFilter())
    formatter = logging.Formatter(
        fmt="%(asctime)s [%(levelname)s] [request_id=%(request_id)s] %(name)s: %(message)s"
    )
    handler.setFormatter(formatter)
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    root.propagate = False
