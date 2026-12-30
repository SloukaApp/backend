from time import perf_counter
from uuid import UUID

from src.core.telemetry import stage
from src.core.telemetry.metrics import record_verbum
from src.core.uow import UnitOfWork
from src.modules.search import repository
from src.modules.search.adapters import SearchCache, TranslationClient
from src.modules.search.cache import CacheKey
from src.modules.search.dto import (
    Pagination,
    SearchInput,
    TranslateResult,
    WordDetail,
    WordPage,
    WordQuery,
)
from src.modules.search.errors import (
    SearchInvalidResponseError,
    SearchUnavailableError,
    WordNotFoundError,
)
from src.modules.search.projections import translate_entries


class SearchService:
    def __init__(self, uow: UnitOfWork, cache: SearchCache) -> None:
        self.uow = uow
        self.cache = cache
        self._pending: tuple[CacheKey, WordPage | WordDetail] | None = None

    async def cache_result(self) -> None:
        """Cache a successfully committed read. Raises SearchCacheUnavailableError."""
        if self._pending is not None:
            key, result = self._pending
            await self.cache.put(key, result)
            self._pending = None

    async def _active_release(self) -> UUID:
        with stage("search.release"):
            release_id = await repository.active_release_id(self.uow.session)
        if release_id is None:
            raise SearchUnavailableError()
        return release_id

    async def lookup(self, data: WordQuery) -> WordPage:
        """Find words. Raises SearchUnavailableError or SearchCacheUnavailableError."""
        release_id = await self._active_release()
        key = CacheKey.words(release_id, data)
        cached = await self.cache.get(key, WordPage)
        if cached is not None:
            return cached

        with stage("search.lookup"):
            result = await repository.lookup(self.uow.session, release_id, data)
        self._pending = key, result
        return result

    async def detail(self, word_id: UUID) -> WordDetail:
        """Return a word from the active release.

        Raises WordNotFoundError, SearchUnavailableError or SearchCacheUnavailableError.
        """
        release_id = await self._active_release()
        key = CacheKey.detail(release_id, word_id)
        cached = await self.cache.get(key, WordDetail)
        if cached is not None:
            return cached

        with stage("search.detail"):
            result = await repository.detail(self.uow.session, release_id, word_id)
        if result is None:
            raise WordNotFoundError()
        self._pending = key, result
        return result


class TranslationService:
    def __init__(
        self, client: TranslationClient, cache: SearchCache, dictionaries: tuple[str, ...]
    ) -> None:
        self.client = client
        self.cache = cache
        self.dictionaries = tuple(value for value in dictionaries if value == "rbs10")

    async def translate(self, data: SearchInput) -> TranslateResult:
        """Return Russian–Belarusian translations outside DB scopes.

        Raises SearchInvalidResponseError, SearchUnavailableError or SearchCacheUnavailableError.
        """
        if not self.dictionaries:
            raise SearchUnavailableError()

        key = CacheKey.translation(data, self.dictionaries)
        cached = await self.cache.get(key, TranslateResult)
        if cached is not None:
            return cached

        with stage("search.verbum"):
            started = perf_counter()
            try:
                upstream = await self.client.search(data.query, self.dictionaries, data.page)
            finally:
                record_verbum("translate", perf_counter() - started)

        with stage("search.parse") as span:
            if span is not None:
                span.set_attribute("search.article_count", len(upstream.Articles))
            if tuple(upstream.DictIDs) != self.dictionaries or any(
                article.DictionaryID not in self.dictionaries for article in upstream.Articles
            ):
                raise SearchInvalidResponseError()
            try:
                items = [
                    entry for article in upstream.Articles for entry in translate_entries(article)
                ]
            except (ValueError, KeyError, RecursionError, AssertionError) as exc:
                raise SearchInvalidResponseError() from exc

            result = TranslateResult(
                query=data.query,
                items=items,
                suggestions=upstream.TermSuggestions,
                pagination=Pagination(
                    requested_page=data.page,
                    upstream_current=upstream.Pagination.Current,
                    upstream_total=upstream.Pagination.Total,
                    upstream_relation=upstream.Pagination.Relation,
                ),
            )
        await self.cache.put(key, result)
        return result


class ReleasePreviewService:
    """Uncached search on one unpublished release, only for the offline compiler."""

    def __init__(self, uow: UnitOfWork, release_id: UUID) -> None:
        self.uow = uow
        self.release_id = release_id

    async def lookup(self, data: WordQuery) -> WordPage:
        return await repository.lookup(self.uow.session, self.release_id, data)

    async def detail(self, word_id: UUID) -> WordDetail | None:
        return await repository.detail(self.uow.session, self.release_id, word_id)
