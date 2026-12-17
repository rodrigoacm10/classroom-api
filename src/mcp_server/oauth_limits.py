import time

from limits import RateLimitItem, parse_many
from slowapi import Limiter
from slowapi.util import get_remote_address
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

from mcp_server.oauth_pages import too_many_attempts_page


class OAuthRateLimitMiddleware:
    """Aplica o slowapi em /oauth/login e /register.

    O /register pertence ao SDK: o endpoint é um app ASGI, então o decorator
    do slowapi não alcança o handler. O limite fica nesta borda, nos dois caminhos.
    """

    def __init__(self, app: ASGIApp, limiter: Limiter, rules: dict[tuple[str, str], str]) -> None:
        self.app = app
        self.limiter = limiter
        self.rules = {key: parse_many(value) for key, value in rules.items()}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not self.limiter.enabled:
            await self.app(scope, receive, send)
            return
        method = str(scope.get("method") or "")
        path = str(scope.get("path") or "")
        items = self.rules.get((method, path))
        if not items:
            await self.app(scope, receive, send)
            return
        identity = get_remote_address(Request(scope))
        bucket = f"mcp-oauth:{method}:{path}"
        for item in items:
            if self.limiter.limiter.hit(item, bucket, identity):
                continue
            response = _rejected(path, _retry_after(self.limiter, item, bucket, identity))
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


def _retry_after(limiter: Limiter, item: RateLimitItem, *identifiers: str) -> int:
    try:
        stats = limiter.limiter.get_window_stats(item, *identifiers)
        return max(1, int(stats.reset_time - time.time()))
    except Exception:
        return 60


def _rejected(path: str, retry_after: int) -> Response:
    headers = {"Retry-After": str(retry_after)}
    if path == "/oauth/login":
        return HTMLResponse(too_many_attempts_page(), status_code=429, headers=headers)
    return JSONResponse(
        {
            "error": "too_many_requests",
            "error_description": "Muitas tentativas de registro. Espere um momento.",
        },
        status_code=429,
        headers=headers,
    )
