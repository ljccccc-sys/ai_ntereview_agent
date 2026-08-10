import contextvars
import logging
import re
import time
import uuid

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.services.common.metrics import metrics
from app.core.observability import current_trace_id


logger = logging.getLogger(__name__)
request_id_context = contextvars.ContextVar("request_id", default="-")
_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def get_request_id() -> str:
    return request_id_context.get()


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        supplied = Headers(scope=scope).get("X-Request-ID", "")
        request_id = supplied if _REQUEST_ID_PATTERN.fullmatch(supplied) else uuid.uuid4().hex
        token = request_id_context.set(request_id)
        started = time.perf_counter()
        status_code = 500

        async def send_with_request_id(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                MutableHeaders(scope=message)["X-Request-ID"] = request_id
                trace_id = current_trace_id()
                if trace_id:
                    MutableHeaders(scope=message)["X-Trace-ID"] = trace_id
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        finally:
            duration_ms = (time.perf_counter() - started) * 1000
            route = scope.get("route")
            path = getattr(route, "path", scope.get("path", ""))
            method = scope.get("method", "")
            metrics.increment("http_requests_total", method=method, path=path, status=status_code)
            metrics.observe("http_request_duration_ms", duration_ms, method=method, path=path)
            logger.info(
                "request_completed request_id=%s method=%s path=%s status=%s duration_ms=%.2f",
                request_id,
                method,
                path,
                status_code,
                duration_ms,
            )
            request_id_context.reset(token)
