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

        self.loop_lag = sdk.metric_histogram("slouka.event_loop.lag", unit="s")
        self.gc_collections = sdk.metric_counter("slouka.gc.collections")
        self.gc_duration = sdk.metric_histogram("slouka.gc.duration", unit="s")
        self.gc_collected = sdk.metric_counter("slouka.gc.collected", unit="{object}")
        self.gc_uncollectable = sdk.metric_counter("slouka.gc.uncollectable", unit="{object}")
        self.gc_dropped = sdk.metric_counter("slouka.gc.dropped")
        self.redis_client = sdk.metric_histogram("slouka.redis.client.duration", unit="s")
        self.redis_spikes = sdk.metric_histogram("slouka.redis.server.spike", unit="s")
        self.redis_polls = sdk.metric_counter("slouka.redis.server.polls")
        self.db_queries = sdk.metric_histogram("slouka.db.queries", unit="{query}")
        self.db_duration = sdk.metric_histogram("slouka.db.duration", unit="s")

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
    queries: int = 0
    selects: int = 0
    db_seconds: float = 0.0

    def finish(self, method: str, route: str, status: int, seconds: float) -> None:
        self.metrics.record_response(method, route, status, seconds)
        if self.queries:
            labels = {"http.request.method": method, "http.route": route}
            if self.search is not None:
                labels["cache.outcome"] = self.search[1]
            self.metrics.db_queries.record(self.queries, labels)
            self.metrics.db_duration.record(self.db_seconds, labels)
            if self.span is not None:
                self.span.set_attribute("db.query_count", self.queries)
                self.span.set_attribute("db.select_count", self.selects)
                self.span.set_attribute("db.duration", self.db_seconds)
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


def current_request() -> RequestMetrics | None:
    return _current.get()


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
