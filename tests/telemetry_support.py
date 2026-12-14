from collections.abc import Callable

import logfire
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter


def local_export[**P](
    configure: Callable[P, logfire.Logfire],
    spans: InMemorySpanExporter,
    reader: InMemoryMetricReader,
) -> Callable[P, logfire.Logfire]:
    # Keep the SDK configuration and lifespan, redirect only the exporters.
    def configure_local(*args: P.args, **kwargs: P.kwargs) -> logfire.Logfire:
        _ = kwargs.pop("token", None)
        kwargs.update(
            send_to_logfire=False,
            additional_span_processors=[SimpleSpanProcessor(spans)],
            metrics=logfire.MetricsOptions(additional_readers=[reader]),
        )
        return configure(*args, **kwargs)

    return configure_local
