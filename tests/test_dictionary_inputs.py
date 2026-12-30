import hashlib
from pathlib import Path

import httpx
import pytest

from src.importer.catalog import Asset
from src.modules.dictionaries.normalization import accented_key, lookup_key


def test_belarusian_lookup_preserves_letters_and_stress_signal() -> None:
    assert lookup_key("  СЛО́ВА  \u00a0слова ") == "слова слова"
    assert accented_key(" СЛО́ВА ") == "сло́ва"
    assert len({lookup_key(c) for c in "іийуўеё"}) == 7
    assert lookup_key("у\u0306") == "ў"
    assert lookup_key("и\u0306") == "й"
    for apostrophe in "’‘ʼ`'＇":
        assert lookup_key(f"аб{apostrophe}ект") == "аб'ект"


def test_checked_download_is_atomic_and_reusable(tmp_path: Path) -> None:
    data = b"test input"
    asset = Asset("articles", hashlib.sha256(data).hexdigest(), "https://example.org/a")
    path = tmp_path / asset.name
    replies = [b"truncated", data]

    def respond(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=replies.pop(0))

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(ValueError, match="Checksum"):
            asset.fetch(tmp_path, client)
        assert not list(tmp_path.iterdir())
        asset.fetch(tmp_path, client)
        assert path.read_bytes() == data
        asset.fetch(tmp_path, client)
        path.write_bytes(b"corrupt")
        with pytest.raises(ValueError, match="Checksum"):
            asset.fetch(tmp_path, client)
        assert path.read_bytes() == b"corrupt"
