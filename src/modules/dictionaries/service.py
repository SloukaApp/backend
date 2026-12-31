from datetime import UTC, datetime
from uuid import UUID, uuid7

from src.core.uow import UnitOfWork
from src.modules.dictionaries import domain, repository
from src.modules.dictionaries.dto import ReleaseInfo, ReleaseInput, WordInput
from src.modules.dictionaries.errors import InvalidReleaseError
from src.modules.dictionaries.models import Release


class DictionaryService:
    """The offline importer owns the transaction boundary for each release operation."""

    def __init__(self, uow: UnitOfWork) -> None:
        self.uow = uow

    async def find_ready(self, data: ReleaseInput) -> ReleaseInfo | None:
        """Find an already validated build. Invalid manifests raise InvalidReleaseError."""
        release = await repository.find_ready(self.uow.session, domain.fingerprint(data))
        if release is None:
            return None
        return ReleaseInfo.model_validate(release, from_attributes=True)

    async def begin(self, data: ReleaseInput) -> ReleaseInfo:
        """Reuse a ready build or start a new one. Invalid manifests raise InvalidReleaseError."""
        fingerprint = domain.fingerprint(data)
        release = await repository.find_ready(self.uow.session, fingerprint)
        if release is None:
            release = Release(
                id=uuid7(),
                fingerprint=fingerprint,
                compiler_version=data.compiler_version,
                state="building",
                created_at=datetime.now(UTC),
            )
            await repository.create_release(self.uow.session, release, data.sources)
        return ReleaseInfo.model_validate(release, from_attributes=True)

    async def append(self, release_id: UUID, words: tuple[WordInput, ...]) -> None:
        """Raise InvalidReleaseError for invalid facts or a missing or closed build."""
        release = await self._building(release_id)
        sources = await repository.source_counts(self.uow.session, release_id)
        for word in words:
            domain.validate_word(word, sources.keys())
        await repository.write_words(self.uow.session, release_id, words)
        release.word_count += len(words)
        release.form_count += sum(len(p.forms) for word in words for p in word.paradigms)
        await repository.save_release(self.uow.session)

    async def finish(self, release_id: UUID, *, expected_words: int) -> ReleaseInfo:
        """Seal only at end of the compiler stream. Raise InvalidReleaseError on mismatch."""
        release = await self._building(release_id)
        if release.word_count != expected_words:
            raise InvalidReleaseError("Word count differs from the completed stream")
        await self._check_contents(release)
        release.state = "ready"
        await repository.save_release(self.uow.session)
        return ReleaseInfo.model_validate(release, from_attributes=True)

    async def validate(self, release_id: UUID) -> ReleaseInfo:
        """Recheck sealed contents. Incomplete or invalid builds raise InvalidReleaseError."""
        release = await repository.get_release(self.uow.session, release_id)
        if release.state != "ready":
            raise InvalidReleaseError("Compilation has not completed")
        await self._check_contents(release)
        return ReleaseInfo.model_validate(release, from_attributes=True)

    async def _check_contents(self, release: Release) -> None:
        release_id = release.id
        expected = await repository.source_counts(self.uow.session, release_id)
        if not expected or expected != await repository.record_counts(self.uow.session, release_id):
            raise InvalidReleaseError("Source counts do not match the manifest")
        if not release.word_count or (domain.GRAMMAR_SOURCE in expected and not release.form_count):
            raise InvalidReleaseError("Missing words or morphology")
        if await repository.content_counts(self.uow.session, release_id) != (
            release.word_count,
            release.form_count,
        ):
            raise InvalidReleaseError("Stored words or forms do not match the build")

    async def fail(self, release_id: UUID) -> None:
        """Abandon a build. Raise InvalidReleaseError if it is missing or already closed."""
        release = await self._building(release_id)
        release.state = "failed"
        await repository.save_release(self.uow.session)

    async def active_id(self) -> UUID | None:
        """Return the published release ID, or None before the first publication."""
        return await repository.active_id(self.uow.session)

    async def activate(self, release_id: UUID, expected: UUID | None) -> None:
        """Raise InvalidReleaseError on a stale predecessor or an unready target."""
        active = await repository.lock_active(self.uow.session)
        if active.release_id != expected:
            raise InvalidReleaseError("Active release changed")
        release = await repository.get_release(self.uow.session, release_id)
        if release.state != "ready":
            raise InvalidReleaseError("Only ready releases can be activated")
        active.release_id = release_id
        await repository.save_release(self.uow.session)

    async def info(self, release_id: UUID) -> ReleaseInfo:
        """Return build progress and state. Unknown releases raise InvalidReleaseError."""
        release = await repository.get_release(self.uow.session, release_id)
        return ReleaseInfo.model_validate(release, from_attributes=True)

    async def _building(self, release_id: UUID) -> Release:
        release = await repository.get_release(self.uow.session, release_id, lock=True)
        if release.state != "building":
            raise InvalidReleaseError("Build already closed")
        return release
