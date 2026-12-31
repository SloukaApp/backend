"""Opt-in Logfire EU smoke run. Only this in-process app gets diagnostic routes."""

import asyncio
from uuid import uuid7

import httpx

from src.core.config import Environment, get_settings
from src.core.telemetry import stage
from src.main import create_app


async def run() -> None:
    settings = get_settings()
    if settings.app.env != Environment.SANDBOX or not settings.logfire.enabled:
        raise RuntimeError("Run only with sandbox telemetry enabled")
    settings.redis.key_prefix = f"be24-{uuid7()}"
    settings.rate_limit.search_ip_max_requests = 1
    if settings.logfire.sample_ratio != 1 or settings.logfire.detail_sample_ratio != 1:
        raise RuntimeError(
            "Set LOGFIRE__SAMPLE_RATIO=1 and LOGFIRE__DETAIL_SAMPLE_RATIO=1 for this probe"
        )
    app = create_app()

    @app.get("/api/v1/test-delay")
    async def slow() -> None:
        with stage("test.delay"):
            await asyncio.sleep(0.35)

    @app.get("/api/v1/test-error")
    async def error() -> None:
        with stage("test.failure"):
            raise RuntimeError("BE24_CANARY")

    external = "a" * 32
    seen: set[str] = set()
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test/api/v1/",
            headers={
                "X-Request-ID": external,
                "traceparent": f"00-{external}-bbbbbbbbbbbbbbbb-01",
                "tracestate": "vendor=BE24_CANARY",
                "Authorization": "Bearer BE24_CANARY",
            },
        ) as client,
    ):
        for path, expected in [
            ("openapi.json", 200),
            ("words?query=BE24_CANARY", 401),
            ("words?query=BE24_CANARY", 429),
            ("test-error", 500),
            (f"decks/{uuid7()}/cards/", 401),
            (f"decks/{uuid7()}/cards/", 401),
            ("test-delay", 200),
        ]:
            response = await client.get(path)
            request_id = response.headers["X-Request-ID"]
            assert len(request_id) == 32
            assert int(request_id, 16)
            assert request_id != external
            assert request_id not in seen
            seen.add(request_id)
            print(response.status_code, request_id)
            assert response.status_code == expected
    print("Local checks passed. Verify 7 requests, 7 durations and 7 traces in Logfire.")


if __name__ == "__main__":
    asyncio.run(run())
