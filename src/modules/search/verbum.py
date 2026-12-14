import asyncio

import httpx
from opentelemetry.trace import StatusCode
from pydantic import ValidationError

from src.core.config import VerbumConfig
from src.core.telemetry import stage
from src.modules.search.errors import SearchInvalidResponseError, SearchUnavailableError
from src.modules.search.external import VerbumResponse


class VerbumClient:
    def __init__(self, client: httpx.AsyncClient, config: VerbumConfig) -> None:
        self.client = client
        self.config = config

    async def search(self, query: str, dictionaries: tuple[str, ...], page: int) -> VerbumResponse:
        for attempt in range(self.config.max_retries + 1):
            try:
                with stage("search.verbum.attempt") as span:
                    if span is not None:
                        span.set_attribute("search.attempt", attempt + 1)
                    response = await self.client.get(
                        str(self.config.url),
                        params={"q": query, "in": ",".join(dictionaries), "page": page},
                    )
                    if span is not None:
                        span.set_attribute("http.response.status_code", response.status_code)
                        if response.is_error or response.is_redirect:
                            span.set_status(StatusCode.ERROR)
            except (httpx.TimeoutException, httpx.NetworkError) as exc:
                if attempt == self.config.max_retries:
                    raise SearchUnavailableError() from exc
            except httpx.HTTPError as exc:
                raise SearchInvalidResponseError() from exc
            else:
                if response.status_code in {429, 502, 503, 504}:
                    if attempt == self.config.max_retries:
                        raise SearchUnavailableError()
                elif response.is_error or response.is_redirect:
                    raise SearchInvalidResponseError()
                else:
                    try:
                        return VerbumResponse.model_validate_json(response.content)
                    except ValidationError as exc:
                        raise SearchInvalidResponseError() from exc
            with stage("search.verbum.backoff"):
                await asyncio.sleep(0.2 * (2**attempt))
        raise SearchUnavailableError()
