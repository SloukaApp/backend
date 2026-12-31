from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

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

        self.cache_reads = sdk.metric_counter("slouka.search.cache.reads")
        self.search_duration = sdk.metric_histogram("slouka.search.duration", unit="s")
        self.verbum_duration = sdk.metric_histogram("slouka.search.verbum.duration", unit="s")
        self.answer_duration = sdk.metric_histogram("slouka.practice.answer.duration", unit="s")

    def record_response(self, method: str, route: str, status: int, seconds: float) -> None:
        labels: dict[str, str | int] = {
            "http.request.method": method,
            "http.route": route,
            "http.response.status_code": status,
        }
        self.requests.add(1, labels)
        self.duration.record(seconds, labels)


type DictionaryOperation = Literal["words", "word_detail", "translate"]
type CacheOutcome = Literal["hit", "miss", "error"]
type AnswerOutcome = Literal["accepted", "replay", "conflict"]


@dataclass(slots=True)
class RequestMetrics:
    metrics: Metrics
    span: Span | None
    search: tuple[DictionaryOperation, CacheOutcome] | None = None
    answer: AnswerOutcome | None = None

    def finish(self, status: int, seconds: float) -> None:
        if self.search is not None:
            operation, outcome = self.search
            self.metrics.search_duration.record(
                seconds, {"operation": operation, "outcome": outcome}
            )
        # Publish the decision only when transaction completion preserves the HTTP outcome.
        if self.answer is not None and status == (409 if self.answer == "conflict" else 200):
            if self.span is not None:
                self.span.set_attribute("practice.outcome", self.answer)
            self.metrics.answer_duration.record(seconds, {"outcome": self.answer})


_current: ContextVar[RequestMetrics | None] = ContextVar("http_metrics", default=None)


def record_cache(operation: DictionaryOperation, outcome: CacheOutcome) -> None:
    if (request := _current.get()) is not None:
        request.search = operation, outcome
        request.metrics.cache_reads.add(1, {"operation": operation, "outcome": outcome})


def record_verbum(operation: DictionaryOperation, seconds: float) -> None:
    if (request := _current.get()) is not None:
        request.metrics.verbum_duration.record(seconds, {"operation": operation})


def note_answer_decision(outcome: AnswerOutcome) -> None:
    """Keep the service decision provisional until the HTTP response is known."""
    if (request := _current.get()) is not None:
        request.answer = outcome


@contextmanager
def active_request(metrics: Metrics | None, span: Span | None) -> Generator[RequestMetrics | None]:
    if metrics is None:
        yield None
        return
    request = RequestMetrics(metrics, span)
    with _current.set(request):
        metrics.active.add(1)
        try:
            yield request
        finally:
            metrics.active.add(-1)


def record_rate_limit_rejection(budgets: tuple[BudgetName, ...]) -> None:
    context = _current.get()
    if context is None:
        return
    metrics, span = context.metrics, context.span
    names = tuple(name.replace(":", "_") for name in budgets)
    if span is not None:
        span.set_attribute("rate_limit.budgets", names)
    for name in names:
        metrics.rejections.add(1, {"budget": name})
