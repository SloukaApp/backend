"""Transaction boundaries for the one-shot import process."""

from asyncio import CancelledError
from contextlib import closing
from itertools import batched
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from src.core.uow import UnitOfWork
from src.importer.catalog import fetch, manifest, pinned_manifest
from src.importer.pipeline.compile import compile_words
from src.modules.dictionaries.dto import ReleaseInfo
from src.modules.dictionaries.errors import InvalidReleaseError
from src.modules.dictionaries.service import DictionaryService
from src.modules.search.dto import WordQuery
from src.modules.search.service import ReleasePreviewService


async def ensure(uow: UnitOfWork, service: DictionaryService) -> ReleaseInfo:
    """Deploy the image's dictionary, downloading inputs only for a missing build."""
    async with uow:
        current = await service.active_id()
        ready = await service.find_ready(pinned_manifest())

    if ready is None:
        with TemporaryDirectory(prefix="slouka-inputs-") as directory:
            root = Path(directory)
            fetch(root)
            ready = await build(root, uow, service)

    if ready.id == current:
        await check_lookup(uow, ready.id)
    else:
        await publish(uow, service, ready.id, current)
    return ready


async def build(root: Path, uow: UnitOfWork, service: DictionaryService) -> ReleaseInfo:
    inputs = manifest(root)
    async with uow:
        release = await service.begin(inputs)
    if release.state == "ready":
        return release

    compiled = 0
    try:
        with closing(compile_words(root)) as words:
            for batch in batched(words, 500, strict=False):
                compiled += len(batch)
                async with uow:
                    await service.append(release.id, batch)
        # Files can be replaced while the compiler is working.
        if manifest(root) != inputs:
            raise ValueError("Dictionary inputs changed during compilation")
        async with uow:
            return await service.finish(release.id, expected_words=compiled)
    except Exception, CancelledError, KeyboardInterrupt:
        async with uow:
            await service.fail(release.id)
        raise


async def check_lookup(uow: UnitOfWork, release_id: UUID) -> None:
    """Check the pinned catalog through the actual lookup paths before switching readers."""
    preview = ReleasePreviewService(uow, release_id)
    async with uow:
        dog = await preview.lookup(WordQuery(query="сабакамі"))
        if not dog.items or dog.items[0].lemma != "саба́ка":
            raise InvalidReleaseError("Unexpected form ranking")
        if not any(
            reading.features.get("case") == "instrumental"
            and reading.features.get("number") == "plural"
            for reading in dog.items[0].matches
        ):
            raise InvalidReleaseError("Missing grammatical reading")
        detail = await preview.detail(dog.items[0].id)
        if detail is None or not {"tsbm", "tsblm2022"} <= {
            d.source for sense in detail.senses for d in sense.definitions
        }:
            raise InvalidReleaseError("Missing dictionary definitions")
        readings = await preview.lookup(WordQuery(query="мары"))
        if not {"ма́ра", "мары́ць"} <= {item.lemma for item in readings.items}:
            raise InvalidReleaseError("Missing ambiguous readings")


async def publish(
    uow: UnitOfWork, service: DictionaryService, release_id: UUID, expected: UUID | None
) -> None:
    await check_lookup(uow, release_id)
    async with uow:
        await service.activate(release_id, expected)
