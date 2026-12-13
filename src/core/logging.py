import json
import logging
import logging.config
from datetime import UTC, datetime
from enum import StrEnum
from traceback import walk_tb
from typing import override

from src.core.request_context import current_request_id

_access = logging.getLogger("http.access")


class LogEvent(StrEnum):
    API_STARTED = "API started"
    API_STOPPED = "API stopped"
    WORKER_STARTED = "Worker started"
    WORKER_STOPPED = "Worker stopped"
    REQUEST_COMPLETED = "Request completed"
    TELEMETRY_SHUTDOWN_FAILED = "Telemetry shutdown incomplete"
    UNHANDLED_ERROR = "Unhandled application error"
    LOGIN_REJECTED = "Login credentials rejected"
    DELIVERY_EXHAUSTED = "Auth email delivery attempts exhausted"
    REDIS_TIMEOUT = "Redis pool wait timed out"
    REDIS_FAILURE = "Redis operation failed"


def log_request_completed(method: str, route: str, status: int, seconds: float) -> None:
    _access.info(
        LogEvent.REQUEST_COMPLETED,
        extra={
            "method": method,
            "route": route,
            "status": status,
            "duration_ms": round(seconds * 1000, 3),
        },
    )


def _safe_exception(record: logging.LogRecord) -> dict[str, object]:
    if not record.exc_info or not record.exc_info[0]:
        return {}
    details: dict[str, object] = {"exception": record.exc_info[0].__name__}
    stack: list[dict[str, str | int]] = []
    for frame, line in walk_tb(record.exc_info[2]):
        module = frame.f_globals.get("__name__")
        if isinstance(module, str) and module.startswith("src."):
            stack.append({"module": module, "function": frame.f_code.co_name, "line": line})
    if stack:
        details["stack"] = stack
    return details


class JsonFormatter(logging.Formatter):
    @override
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "level": record.levelname,
            "logger": record.name,
            "request_id": current_request_id() or "-",
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(
                timespec="milliseconds"
            ),
        }
        if isinstance(record.msg, LogEvent):
            payload["message"] = record.msg.value
        else:
            # Library messages and their arguments can contain request data.
            payload["function"] = record.funcName
            payload["line"] = record.lineno
        if record.msg is LogEvent.REQUEST_COMPLETED:
            for field in ("method", "route", "status", "duration_ms"):
                payload[field] = getattr(record, field)
        if record.msg is LogEvent.REDIS_TIMEOUT or record.msg is LogEvent.REDIS_FAILURE:
            operation = getattr(record, "operation", None)
            if operation in ("rate limit check", "search cache read", "search cache write"):
                payload["operation"] = operation.replace(" ", "_")
        payload.update(_safe_exception(record))
        return json.dumps(payload, ensure_ascii=False)


def _should_emit(record: logging.LogRecord) -> bool:
    return isinstance(record.msg, LogEvent) or record.levelno >= logging.WARNING


def setup_logging(level: str) -> None:
    logging.config.dictConfig(
        {
            "version": 1,
            "disable_existing_loggers": False,
            "formatters": {"json": {"()": JsonFormatter}},
            "handlers": {
                "console": {
                    "class": "logging.StreamHandler",
                    "stream": "ext://sys.stdout",
                    "formatter": "json",
                    "level": level,
                    "filters": [_should_emit],
                },
            },
            "loggers": {
                "src": {"level": level, "propagate": True},
                "http.access": {"level": level, "propagate": True},
                "taskiq": {"level": "WARNING", "propagate": True},
                "uvicorn": {"level": "WARNING", "propagate": True},
                "uvicorn.access": {"handlers": [], "propagate": False},
            },
            "root": {"level": "WARNING", "handlers": ["console"]},
        }
    )
