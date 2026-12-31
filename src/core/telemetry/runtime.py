import asyncio
import gc
from collections import deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from time import perf_counter

import logfire
from logfire.types import StringValue
from redis.asyncio import Redis
from redis.exceptions import RedisError

from src.core.telemetry.metrics import Metrics

_LOOP_INTERVAL = 0.05
_POLL_SECONDS = 15
_GC_INTERVAL = 1.0
_GC_BUFFER_SIZE = 256
# Redis also reports aof-write subtypes. Only collect the aggregate to avoid double counting.
_EVENTS = (
    "command",
    "fast-command",
    "aof-write",
    "aof-fsync-always",
    "aof-rename",
    "fork",
    "expire-cycle",
    "eviction-cycle",
    "active-defrag-cycle",
)


def scrub_callback_name(item: StringValue) -> str:
    # Logfire can format task names and arbitrary callback reprs into both fields.
    if item.path in (("message", "name"), ("attributes", "name")):
        return "callback"
    return item.value


class _GCMonitor:
    def __init__(self) -> None:
        self._started: float | None = None
        # Separate queues keep frequent young collections from displacing rare full ones.
        self._pending = [
            deque[tuple[int, float, int, int]](maxlen=_GC_BUFFER_SIZE) for _ in range(3)
        ]
        self._sequence = [0, 0, 0]
        self._reported = [0, 0, 0]

    def observe(self, phase: str, info: dict[str, int]) -> None:
        # GC may run on an SDK thread holding its own locks. Never call metrics here.
        if phase == "start":
            self._started = perf_counter()
            return
        if self._started is None:
            return
        elapsed = perf_counter() - self._started
        self._started = None
        generation = info["generation"]
        if not 0 <= generation < len(self._pending):
            return
        self._sequence[generation] += 1
        self._pending[generation].append(
            (self._sequence[generation], elapsed, info["collected"], info["uncollectable"])
        )

    def drain(self, metrics: Metrics) -> None:
        for generation, pending in enumerate(self._pending):
            count = len(pending)
            if not count:
                continue
            labels = {"generation": generation}
            collected = uncollectable = 0
            # Bound each drain even if recording metrics itself triggers GC.
            for _ in range(count):
                seq, duration, freed, retained = pending.popleft()
                metrics.gc_duration.record(duration, labels)
                collected += freed
                uncollectable += retained
            dropped = seq - self._reported[generation] - count
            self._reported[generation] = seq
            metrics.gc_collections.add(count, labels)
            metrics.gc_collected.add(collected, labels)
            metrics.gc_uncollectable.add(uncollectable, labels)
            metrics.gc_dropped.add(dropped, labels)

    async def run(self, metrics: Metrics) -> None:
        while True:
            await asyncio.sleep(_GC_INTERVAL)
            self.drain(metrics)


async def _measure_loop(metrics: Metrics) -> None:
    loop = asyncio.get_running_loop()
    while True:
        due = loop.time() + _LOOP_INTERVAL
        await asyncio.sleep(_LOOP_INTERVAL)
        metrics.loop_lag.record(max(0.0, loop.time() - due))


async def _collect_spikes(redis: Redis, metrics: Metrics, since: int | None) -> int:
    # Use Redis time and only finished seconds. Within a second Redis can still
    # replace a sample with a larger one. Never reset the shared server history.
    async with redis.pipeline(transaction=False) as pipe:
        pipe.execute_command("TIME")
        for event in _EVENTS:
            pipe.execute_command("LATENCY HISTORY", event)
        clock, *histories = await pipe.execute()

    now = int(clock[0])
    if since is None or since > now:
        since = now - _POLL_SECONDS
    for event, history in zip(_EVENTS, histories, strict=True):
        for timestamp, milliseconds in history:
            if since <= timestamp < now:
                metrics.redis_spikes.record(milliseconds / 1000, {"event": event})
    return now


async def _monitor_redis(redis: Redis, metrics: Metrics) -> None:
    since = None
    while True:
        await asyncio.sleep(_POLL_SECONDS)
        try:
            async with asyncio.timeout(2):
                since = await _collect_spikes(redis, metrics, since)
        except RedisError, OSError, ValueError, TypeError:
            # A failed poll must not interrupt HTTP requests or advance the cursor.
            metrics.redis_polls.add(1, {"outcome": "error"})
        else:
            metrics.redis_polls.add(1, {"outcome": "ok"})


@asynccontextmanager
async def monitor_runtime(
    sdk: logfire.Logfire, redis: Redis, metrics: Metrics
) -> AsyncIterator[None]:
    with sdk.log_slow_async_callbacks(slow_duration=0.020):
        loop_task = asyncio.create_task(_measure_loop(metrics), name="slouka.loop_lag")
        redis_task = asyncio.create_task(
            _monitor_redis(redis, metrics), name="slouka.redis_latency"
        )
        monitor = _GCMonitor()
        gc_task = asyncio.create_task(monitor.run(metrics), name="slouka.gc")
        gc.callbacks.append(monitor.observe)
        try:
            yield
        finally:
            gc.callbacks.remove(monitor.observe)
            gc_task.cancel()
            loop_task.cancel()
            redis_task.cancel()
            await asyncio.gather(loop_task, redis_task, gc_task, return_exceptions=True)
            monitor.drain(metrics)
