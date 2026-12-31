from typing import Protocol

from pydantic import BaseModel

from src.modules.search.cache import CacheKey
from src.modules.search.external import VerbumResponse


class SearchCache(Protocol):
    async def get[Result: BaseModel](
        self, key: CacheKey, result_type: type[Result]
    ) -> Result | None: ...

    async def put(self, key: CacheKey, result: BaseModel) -> None: ...


class TranslationClient(Protocol):
    async def search(
        self, query: str, dictionaries: tuple[str, ...], page: int
    ) -> VerbumResponse: ...
