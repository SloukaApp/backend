from weakref import WeakKeyDictionary

from opentelemetry.trace import Span, SpanKind, StatusCode, get_current_span
from sqlalchemy import Delete, Insert, Update, event
from sqlalchemy.engine import Connection, ExceptionContext, ExecutionContext
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.sql.selectable import SelectBase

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
    pending: WeakKeyDictionary[ExecutionContext, Span] = WeakKeyDictionary()

    def before(
        conn: Connection,
        cursor: object,
        statement: str,
        parameters: object,
        context: ExecutionContext | None,
        executemany: bool,
    ) -> None:
        tracer = current_tracer()
        if context is None or tracer is None or not get_current_span().is_recording():
            return
        operation = _operation(context)
        pending[context] = tracer.start_span(
            f"db.{operation}",
            kind=SpanKind.CLIENT,
            record_exception=False,
            set_status_on_exception=False,
            attributes={"db.system.name": "postgresql", "db.operation.name": operation},
        )

    def after(
        conn: Connection,
        cursor: object,
        statement: str,
        parameters: object,
        context: ExecutionContext | None,
        executemany: bool,
    ) -> None:
        if context is not None and (span := pending.pop(context, None)) is not None:
            span.end()

    def on_error(error: ExceptionContext) -> None:
        context = error.execution_context
        if context is not None and (span := pending.pop(context, None)) is not None:
            span.set_status(StatusCode.ERROR)
            span.end()

    event.listen(engine.sync_engine, "before_cursor_execute", before)
    event.listen(engine.sync_engine, "after_cursor_execute", after)
    event.listen(engine.sync_engine, "handle_error", on_error)
