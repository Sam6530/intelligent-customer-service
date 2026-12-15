"""OpenAI-compatible HTTPS API adapter. No SDK or paid calls in self-tests."""
import json
import os
import socket
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, build_opener, HTTPRedirectHandler


class ModelFailure(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class APIModel:
    def __init__(self):
        self.key = os.environ.get("DEEPSEEK_API_KEY") or os.environ.get("AI_API_KEY", "")
        self.model = os.environ.get("AI_MODEL", "deepseek-flash")
        self.url = os.environ.get("AI_API_URL", "https://api.deepseek.com/chat/completions")
        self.timeout = float(os.environ.get("AI_TIMEOUT_SECONDS", "15"))
        parsed = urlparse(self.url)
        if not self.key or not self.model or parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
            raise ValueError("AI_CONFIGURATION_INVALID")
        if not 0 < self.timeout <= 30:
            raise ValueError("AI_TIMEOUT_INVALID")

    def generate(self, messages, timeout):
        body = json.dumps({"model": self.model, "messages": list(messages),
                           "temperature": 0, "max_tokens": 1200,
                           "response_format": {"type": "json_object"},
                           "thinking": {"type": "disabled"}}).encode()
        request = Request(self.url, data=body, headers={
            "Authorization": "Bearer " + self.key, "Content-Type": "application/json"})
        try:
            with build_opener(NoRedirect).open(request, timeout=min(timeout, self.timeout)) as response:
                data = response.read(256 * 1024 + 1)
            if len(data) > 256 * 1024:
                raise ModelFailure("MODEL_INVALID_RESPONSE")
            payload = json.loads(data)
            result = payload["choices"][0]["message"]["content"]
            if not isinstance(result, str):
                raise ValueError()
            return result
        except HTTPError as exc:
            raise ModelFailure("MODEL_RATE_LIMIT" if exc.code == 429 else "MODEL_HTTP_ERROR") from None
        except (TimeoutError, socket.timeout):
            raise ModelFailure("MODEL_TIMEOUT") from None
        except URLError as exc:
            raise ModelFailure("MODEL_TIMEOUT" if isinstance(exc.reason, (TimeoutError, socket.timeout)) else "MODEL_NETWORK_ERROR") from None
        except (ValueError, KeyError, IndexError, TypeError):
            raise ModelFailure("MODEL_INVALID_RESPONSE") from None
