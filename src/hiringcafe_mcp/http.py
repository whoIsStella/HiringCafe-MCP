"""Request-scoped HTTP transport for native MCP clients."""

import hmac
import os

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse, Response
from starlette.types import Message, Receive, Scope, Send

from .operations import Bucket, metrics
from .server import _http_request, mcp

_requests = Bucket(burst=60, per_second=2)


def access_token() -> str:
    token = os.getenv("MCP_ACCESS_TOKEN", "")
    if not token.isascii() or not token.isprintable() or " " in token:
        return ""
    return token


def _check_request(scope: Scope) -> Response | None:
    if scope["path"] in ("/", "/health"):
        return JSONResponse({"service": "HiringCafe MCP", "status": "ok"})
    diagnostics = scope["path"] == "/metrics"
    if not diagnostics and scope["path"] not in ("/mcp", "/mcp/", "/api/index", "/api/index.py"):
        return Response(status_code=404)
    allowed = "GET" if diagnostics else "POST"
    if scope["method"] != allowed:
        # No unsolicited events. Never hold open a standalone SSE connection.
        return Response(status_code=405, headers={"Allow": allowed})

    token = access_token()
    if not token:
        return JSONResponse({"error": "MCP_ACCESS_TOKEN must be configured"}, status_code=503)
    headers = Headers(scope=scope)
    # The adapter serves native clients only. Browser origins (including null)
    # need a separate, explicitly trusted integration.
    if "origin" in headers:
        return Response(status_code=403)
    auth = headers.getlist("authorization")
    if len(auth) != 1 or not hmac.compare_digest(
        auth[0].encode("latin1"), b"Bearer " + token.encode()
    ):
        metrics.add("unauthorized")
        return Response(status_code=401, headers={"WWW-Authenticate": "Bearer"})
    if delay := _requests.delay():
        metrics.add("http_throttled")
        return JSONResponse(
            {"error": "Too many requests", "retry_after": delay},
            status_code=429,
            headers={"Retry-After": str(delay)},
        )
    if diagnostics:
        return JSONResponse(metrics.snapshot())
    return None


async def app(scope: Scope, receive: Receive, send: Send) -> None:
    if scope["type"] == "lifespan":
        while True:
            message = await receive()
            if message["type"] == "lifespan.startup":
                await send({"type": "lifespan.startup.complete"})
            elif message["type"] == "lifespan.shutdown":
                await send({"type": "lifespan.shutdown.complete"})
                return
    if scope["type"] != "http":
        return

    async def private_send(message: Message) -> None:
        if message["type"] == "http.response.start":
            headers = MutableHeaders(scope=message)
            headers["Cache-Control"] = "private, no-store"
            headers["X-Content-Type-Options"] = "nosniff"
        await send(message)

    response = _check_request(scope)
    if response is not None:
        await response(scope, receive, private_send)
        return

    # Vercel need not run ASGI startup. One stateless manager per request
    # avoids sharing a single-use SDK lifespan across invocations.
    transport = mcp.streamable_http_app(
        streamable_http_path="/mcp",
        stateless_http=True,
        json_response=True,
        max_request_body_size=64 * 1024,
        host="0.0.0.0" if os.getenv("VERCEL") else os.getenv("MCP_HOST", "127.0.0.1"),
    )
    marker = _http_request.set(True)
    try:
        async with transport.router.lifespan_context(transport):
            await transport({**scope, "path": "/mcp"}, receive, private_send)
    finally:
        _http_request.reset(marker)
