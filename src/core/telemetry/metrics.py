from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING

import logfire
from opentelemetry.trace import Span

if TYPE_CHECKING:
    from src.core.rate_limit import BudgetName


class Metrics:
    def __init__(self, sdk: logfire.Logfire) -> None:
        self.requests = sdk.metric_counter("http.server.requests")
        self.duration = sdk.metric_histogram("http.server.request.duration", unit="s")
        self.active = sdk.metric_up_down_counter("http.server.active_requests")
        self.rejections = sdk.metric_counter("slouka.rate_limit.rejections")

    def record_response(self, method: str, route: str, status: int, seconds: float) -> None:
        labels: dict[str, str | int] = {
            "http.request.method": method,
            "http.route": route,
            "http.response.status_code": status,
        }
        self.requests.add(1, labels)
        self.duration.record(seconds, labels)


_current: ContextVar[tuple[Metrics, Span | None] | None] = ContextVar("http_metrics", default=None)


@contextmanager
def active_request(metrics: Metrics | None, span: Span | None) -> Iterator[None]:
    if metrics is None:
        yield
        return
    with _current.set((metrics, span)):
        metrics.active.add(1)
        try:
            yield
        finally:
            metrics.active.add(-1)


def record_rate_limit_rejection(budgets: tuple[BudgetName, ...]) -> None:
    context = _current.get()
    if context is None:
        return
    metrics, span = context
    names = tuple(name.replace(":", "_") for name in budgets)
    if span is not None:
        span.set_attribute("rate_limit.budgets", names)
    for name in names:
        metrics.rejections.add(1, {"budget": name})
