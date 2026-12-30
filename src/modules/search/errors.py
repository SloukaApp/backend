from src.core.errors import ApplicationError


class WordNotFoundError(ApplicationError):
    pass


class SearchUnavailableError(ApplicationError):
    pass


class SearchInvalidResponseError(ApplicationError):
    pass


class SearchCacheUnavailableError(ApplicationError):
    pass
