from fastapi.routing import iter_route_contexts
from starlette.routing import Match
from starlette.types import Scope

_METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "CONNECT", "TRACE"}


def normalize_method(method: str) -> str:
    return method if method in _METHODS else "_OTHER"


def resolve_route_template(scope: Scope, status: int) -> str:
    app = scope["app"]
    route = scope.get("route")
    # A slash redirect is emitted before a route is selected.
    if route is None and status == 307 and app.router.redirect_slashes:
        path = scope["path"]
        scope = {**scope, "path": path.rstrip("/") if path.endswith("/") else path + "/"}

    # Included routers can share an original route across multiple prefixes.
    # Early responses and 405s may only have a path match.
    partial = None
    for candidate in iter_route_contexts(app.routes):
        if route is not None and candidate.original_route is not route:
            continue
        if not candidate.path:
            continue
        match, _ = candidate.matches(scope)
        if match == Match.FULL:
            return candidate.path
        if match == Match.PARTIAL and partial is None:
            partial = candidate.path
    return partial or "unmatched"
