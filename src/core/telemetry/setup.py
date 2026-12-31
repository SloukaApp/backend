import asyncio
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass

import logfire
from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased
from opentelemetry.trace import Tracer
from redis.asyncio import Redis

from src.core.config import Settings
from src.core.logging import LogEvent
from src.core.telemetry.metrics import Metrics
from src.core.telemetry.runtime import monitor_runtime, scrub_callback_name
from src.core.telemetry.tracing import RequestIdGenerator

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Telemetry:
    tracer: Tracer
    metrics: Metrics


@asynccontextmanager
async def telemetry(settings: Settings, redis: Redis) -> AsyncGenerator[Telemetry | None]:
    config = settings.logfire
    if not config.enabled or config.token is None:
        yield None
        return
    sdk = logfire.configure(
        local=True,
        send_to_logfire=True,
        token=config.token.get_secret_value(),
        service_name="slouka-backend",
        resource_attributes={"host.name": "redacted", "host.id": "redacted"},
        service_version=config.version,
        environment=settings.app.env,
        console=False,
        inspect_arguments=False,
        scrubbing=logfire.ScrubbingOptions(transform_string=scrub_callback_name),
        distributed_tracing=False,
        add_baggage_to_attributes=False,
        fleet=False,
        sampling=logfire.SamplingOptions(
            head=ParentBased(
                root=TraceIdRatioBased(config.sample_ratio),
                # Both samplers compare the same trace ID. Scale the detail threshold
                # relative to kept roots so all levels of a request agree.
                local_parent_sampled=TraceIdRatioBased(
                    config.sample_ratio * config.detail_sample_ratio
                ),
            )
        ),
        advanced=logfire.AdvancedOptions(
            id_generator=RequestIdGenerator(),
            base_url="https://logfire-eu.pydantic.dev",
            pending_spans=False,
            emit_configuration_span=False,
            resource_detectors=[],
        ),
    )
    try:
        tracer = sdk.config.get_tracer_provider().get_tracer("slouka.http")
        metrics = Metrics(sdk)
        async with monitor_runtime(sdk, redis, metrics):
            yield Telemetry(tracer, metrics)
    finally:
        try:
            complete = await asyncio.to_thread(sdk.shutdown, timeout_millis=5000)
        except Exception:
            # Exporter failures must not mask the original lifespan error.
            complete = False
        if not complete:
            logger.warning(LogEvent.TELEMETRY_SHUTDOWN_FAILED)
