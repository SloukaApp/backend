from dataclasses import dataclass
from typing import NamedTuple

from starlette._utils import get_route_path
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp

from src.core.config import API_V1_PREFIX, RateLimitConfig
from src.core.dependencies import get_client_ip, get_redis
from src.core.rate_limit import Budget, IpBudgetName, RateLimiter


class Route(NamedTuple):
    method: str
    path: str


@dataclass(frozen=True, slots=True, kw_only=True)
class IpBudget:
    name: IpBudgetName
    window_seconds: int
    maximum: int

    def for_ip(self, ip: str) -> Budget:
        return Budget(self.name, ip, self.window_seconds, self.maximum)


class RateLimitMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: ASGIApp, *, config: RateLimitConfig, key_prefix: str) -> None:
        super().__init__(app)
        self.key_prefix = key_prefix
        self.default_budget = IpBudget(
            name="api:ip",
            window_seconds=config.api_ip_window_seconds,
            maximum=config.api_ip_max_requests,
        )
        self.word_budget = IpBudget(
            name="search:ip",
            window_seconds=config.search_ip_window_seconds,
            maximum=config.search_ip_max_requests,
        )
        self.route_budgets: dict[Route, IpBudget] = {
            Route("POST", f"{API_V1_PREFIX}/auth/login"): IpBudget(
                name="login:ip",
                window_seconds=config.login_ip_window_seconds,
                maximum=config.login_ip_max_attempts,
            ),
            Route("POST", f"{API_V1_PREFIX}/auth/confirm-email"): IpBudget(
                name="confirmation:ip",
                window_seconds=config.confirmation_ip_window_seconds,
                maximum=config.confirmation_ip_max_attempts,
            ),
            Route("POST", f"{API_V1_PREFIX}/auth/password-reset/confirm"): IpBudget(
                name="password_reset:ip",
                window_seconds=config.password_reset_ip_window_seconds,
                maximum=config.password_reset_ip_max_attempts,
            ),
        }
        # OpenAPI also serves as the deployment health probe.
        self.exempt_routes = {
            Route(method, f"{API_V1_PREFIX}/{path}")
            for method in ("GET", "HEAD")
            for path in ("openapi.json", "docs")
        }

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        path = get_route_path(request.scope)
        route = Route(request.method, path)
        is_api_path = path == API_V1_PREFIX or path.startswith(f"{API_V1_PREFIX}/")
        if not is_api_path or route in self.exempt_routes:
            return await call_next(request)

        ip = get_client_ip(request)
        words = f"{API_V1_PREFIX}/words"
        parent, _, segment = path.rpartition("/")
        # Charge malformed IDs before validation, but leave unrelated nested paths on the API limit.
        if route.method == "GET" and (path == words or (parent == words and segment)):
            budgets = [self.word_budget.for_ip(ip)]
        else:
            budgets = [self.default_budget.for_ip(ip)]
            route_budget = self.route_budgets.get(route)
            if route_budget is not None:
                budgets.append(route_budget.for_ip(ip))
        limiter = RateLimiter(get_redis(request), self.key_prefix)
        await limiter.check_many(budgets)
        return await call_next(request)
