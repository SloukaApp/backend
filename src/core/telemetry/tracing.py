from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from opentelemetry.context import Context
from opentelemetry.sdk.trace.id_generator import RandomIdGenerator
from opentelemetry.trace import Span, SpanKind, StatusCode, Tracer, use_span

from src.core.request_context import current_request_id

_tracer: ContextVar[Tracer | None] = ContextVar("request_tracer", default=None)
_root_id: ContextVar[str | None] = ContextVar("http_root_id", default=None)


class RequestIdGenerator(RandomIdGenerator):
    def generate_trace_id(self) -> int:
        request_id = _root_id.get()
        return int(request_id, 16) if request_id else super().generate_trace_id()


@contextmanager
def server_span(tracer: Tracer | None, method: str) -> Iterator[Span | None]:
    if tracer is None:
        yield None
        return
    # Only the ingress span may reuse the request ID, even for nested root traces.
    with _root_id.set(current_request_id()):
        span = tracer.start_span(
            method,
            context=Context(),
            kind=SpanKind.SERVER,
            attributes={"http.request.method": method},
        )
    with (
        _tracer.set(tracer),
        use_span(span, end_on_exit=True, record_exception=False, set_status_on_exception=False),
    ):
        yield span


def finish_server_span(span: Span | None, method: str, route: str, status: int) -> None:
    if span is None:
        return
    span.update_name(f"{method} {route}")
    span.set_attribute("http.route", route)
    span.set_attribute("http.response.status_code", status)
    if status >= 500:
        span.set_status(StatusCode.ERROR)


@contextmanager
def stage(name: str) -> Iterator[None]:
    tracer = _tracer.get()
    if tracer is None:
        yield
        return
    with tracer.start_as_current_span(
        name, record_exception=False, set_status_on_exception=False
    ) as span:
        try:
            yield
        except Exception:
            span.set_status(StatusCode.ERROR)
            raise
