from contextlib import ExitStack
from types import TracebackType
from typing import Self

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.core.telemetry import stage


class UnitOfWork:
    """Coordinate sequential transaction scopes, each with a fresh session."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._factory = session_factory
        self._transaction = ExitStack()
        self._session: AsyncSession | None = None

    @property
    def session(self) -> AsyncSession:
        if self._session is None:
            raise RuntimeError("Session accessed outside of an active transaction scope")
        return self._session

    async def __aenter__(self) -> Self:
        if self._session is not None:
            raise RuntimeError("Transaction scope is already active")
        self._session = self._factory()
        self._transaction.enter_context(stage("db.transaction"))
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        session = self._session
        self._session = None
        if session is None:
            return
        try:
            # The transaction measures the entire UoW, including its final DB operation.
            # A successful rollback is normal even when the caller rejected a request.
            with self._transaction:
                if exc_type is None:
                    try:
                        with stage("db.commit"):
                            await session.commit()
                    except BaseException:
                        with stage("db.rollback"):
                            await session.rollback()
                        raise
                else:
                    with stage("db.rollback"):
                        await session.rollback()
        finally:
            await session.close()
