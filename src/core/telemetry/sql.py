from time import perf_counter
from weakref import WeakKeyDictionary

from opentelemetry.trace import Span, SpanKind, StatusCode, get_current_span
from sqlalchemy import Delete, Insert, Update, event
from sqlalchemy.engine import Connection, ExceptionContext, ExecutionContext
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.sql.selectable import SelectBase

from src.core.telemetry.metrics import RequestMetrics, current_request
from src.core.telemetry.tracing import current_tracer


def _operation(context: ExecutionContext) -> str:
    # Classify compiled expressions only. Raw SQL and parameters stay opaque.
    statement = context.compiled.statement if context.compiled is not None else None
    match statement:
        case SelectBase():
            return "SELECT"
        case Insert():
            return "INSERT"
        case Update():
            return "UPDATE"
        case Delete():
            return "DELETE"
        case _:
            return "OTHER"


def trace_sql(engine: AsyncEngine) -> None:
    """Measure each cursor execution, excluding pool checkout, ORM work and commit/rollback."""
    pending: WeakKeyDictionary[ExecutionContext, tuple[RequestMetrics, float, Span | None]] = (
        WeakKeyDictionary()
    )

    def before(
        conn: Connection,
        cursor: object,
        statement: str,
        parameters: object,
        context: ExecutionContext | None,
        executemany: bool,
    ) -> None:
        request = current_request()
        if context is None or request is None:
            return
        operation = _operation(context)
        request.queries += 1
        if operation == "SELECT":
            request.selects += 1
        tracer = current_tracer()
        span = None
        if tracer is not None and get_current_span().is_recording():
            span = tracer.start_span(
                f"db.{operation}",
                kind=SpanKind.CLIENT,
                record_exception=False,
                set_status_on_exception=False,
                attributes={"db.system.name": "postgresql", "db.operation.name": operation},
            )
        pending[context] = request, perf_counter(), span

    def finish(context: ExecutionContext | None, *, failed: bool) -> None:
        if context is None or (entry := pending.pop(context, None)) is None:
            return
        request, started, span = entry
        request.db_seconds += perf_counter() - started
        if span is not None:
            if failed:
                span.set_status(StatusCode.ERROR)
            span.end()

    def after(
        conn: Connection,
        cursor: object,
        statement: str,
        parameters: object,
        context: ExecutionContext | None,
        executemany: bool,
    ) -> None:
        finish(context, failed=False)

    def on_error(error: ExceptionContext) -> None:
        finish(error.execution_context, failed=True)

    event.listen(engine.sync_engine, "before_cursor_execute", before)
    event.listen(engine.sync_engine, "after_cursor_execute", after)
    event.listen(engine.sync_engine, "handle_error", on_error)
