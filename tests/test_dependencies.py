from inspect import isasyncgenfunction, iscoroutinefunction

import pytest
from fastapi.routing import APIRoute, iter_route_contexts

from src import main
from src.core.config import RedisConfig, Settings
from src.core.dependencies import get_uow


def test_api_dependencies_stay_on_the_event_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings.model_construct(
        redis=RedisConfig.model_validate({"dsn": "redis://localhost"})
    )
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    app = main.create_app()

    # FastAPI dispatches regular def providers to the thread pool, even for simple lookups.
    providers = set()
    for route in iter_route_contexts(app.routes):
        if not isinstance(route.original_route, APIRoute):
            continue
        pending = list(route.dependant.dependencies)
        while pending:
            dependency = pending.pop()
            providers.add(dependency.call)
            pending.extend(dependency.dependencies)

    assert get_uow in providers
    for provider in providers:
        assert (
            iscoroutinefunction(provider)
            or isasyncgenfunction(provider)
            or iscoroutinefunction(provider.__call__)
        ), provider
