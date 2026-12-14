from time import perf_counter

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from src.core.logging import log_request_completed
from src.core.telemetry.metrics import active_request
from src.core.telemetry.routing import normalize_method, resolve_route_template
from src.core.telemetry.setup import Telemetry
from src.core.telemetry.tracing import finish_server_span, server_span


class TelemetryMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        telemetry: Telemetry | None = getattr(scope["app"].state, "telemetry", None)
        metrics = telemetry.metrics if telemetry else None
        method = normalize_method(scope["method"])
        status = 500
        start = perf_counter()

        async def respond(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        with (
            server_span(telemetry.tracer if telemetry else None, method) as span,
            active_request(metrics, span) as request,
        ):
            try:
                await self.app(scope, receive, respond)
            finally:
                elapsed = perf_counter() - start
                route = resolve_route_template(scope, status)
                if request is not None:
                    request.finish(status, elapsed)
                    request.metrics.record_response(method, route, status, elapsed)
                finish_server_span(span, method, route, status)
                log_request_completed(method, route, status, elapsed)
