"""Pinned input manifest. Only the explicit fetch command needs network access."""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

import httpx

from src.importer.matching.classifier import MODEL
from src.modules.dictionaries.dto import ReleaseInput, SourceInput

SLOUNIKI = "91ca19a768eacbe6a96c976bfbb9e6d53f826b61"
_RAW = f"https://raw.githubusercontent.com/verbumby/slouniki/{SLOUNIKI}"
_MAVEN = (
    "https://repo.maven.apache.org/maven2/io/github/belarus/linguistics.grammardb.data.assembly"
)
# Manual revision covers adapter, normalization, linking and classifier feature changes.
# Different trained weights or thresholds always produce distinct release fingerprints.
_MODEL_DIGEST = hashlib.sha256(json.dumps(MODEL).encode()).hexdigest()
COMPILER_VERSION = f"1/model-{_MODEL_DIGEST}"


@dataclass(frozen=True)
class Asset:
    name: str
    checksum: str
    url: str

    def verify(self, path: Path) -> None:
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != self.checksum:
                raise ValueError(f"Checksum mismatch for {self.name}")

    def fetch(self, root: Path, client: httpx.Client) -> None:
        destination = root / self.name
        if destination.exists():
            self.verify(destination)
            return
        with NamedTemporaryFile(dir=root, delete_on_close=False) as tmp:
            with client.stream("GET", self.url) as response:
                response.raise_for_status()
                for block in response.iter_bytes():
                    tmp.write(block)
            tmp.close()
            path = Path(tmp.name)
            self.verify(path)
            path.replace(destination)


@dataclass(frozen=True)
class Source:
    code: str
    version: str
    attribution: str
    count: int
    data: Asset
    abbreviations: Asset | None = None

    @property
    def assets(self) -> tuple[Asset, ...]:
        return (self.data, self.abbreviations) if self.abbreviations else (self.data,)

    def manifest(self) -> SourceInput:
        return SourceInput(
            code=self.code,
            version=self.version,
            checksum=":".join(asset.checksum for asset in self.assets),
            attribution=self.attribution,
            record_count=self.count,
        )


SOURCES = (
    Source(
        "tsbm",
        SLOUNIKI,
        "Тлумачальны слоўнік беларускай мовы (ТСБМ)",
        98484,
        Asset(
            "tsbm.html",
            "016c89ddb3350f31dc5a0788fd3a43f5fb2a76e0832b8815d06da45ce0459b1b",
            f"{_RAW}/tsbm/tsbm.html",
        ),
        Asset(
            "tsbm_abrv.dsl",
            "d6391b737976476720142758153a432bff2df92ccddb8b3bcd18d18685c56fd0",
            f"{_RAW}/tsbm/tsbm_abrv.dsl",
        ),
    ),
    Source(
        "tsblm2022",
        SLOUNIKI,
        "Тлумачальны слоўнік беларускай літаратурнай мовы (2022)",
        42038,
        Asset(
            "tsblm2022.html",
            "ca7867ca8d8930bd61617e149ccfdf681676d7567d4ba319672eb3b58008a29d",
            f"{_RAW}/tsblm2022/tsblm2022.html",
        ),
        Asset(
            "tsblm2022_abbr.txt",
            "26ca9dd5ca66cc062baba29a55981619cfee416d9cec0f12d5ec9dee44197fbe",
            f"{_RAW}/tsblm2022/tsblm2022_abbr.txt",
        ),
    ),
    Source(
        "klyshka",
        SLOUNIKI,
        "М. Клышка. Слоўнік сінонімаў і блізказначных слоў",
        1938,
        Asset(
            "klyshka.html",
            "94ee306795fdb2618f5f32b95388eb0fb180c4ac475c4e404daf04d0b2706a1c",
            f"{_RAW}/klyshka/klyshka.html",
        ),
    ),
    Source(
        "grammardb",
        "1.11.0",
        "Граматычная база беларускай мовы, GrammarDB contributors, v1.11. "
        "https://github.com/Belarus/GrammarDB — adapted by Slouka, "
        "CC BY-SA 4.0 https://creativecommons.org/licenses/by-sa/4.0/",
        248450,
        Asset(
            "grammardb-1.11.0.zip",
            "298fd6a1e2546f1c431745e138f4331a4f4ad6f7bd92649e24e80c81bf3caa20",
            f"{_MAVEN}/1.11.0/linguistics.grammardb.data.assembly-1.11.0.zip",
        ),
    ),
)


def fetch(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    with httpx.Client(timeout=60, follow_redirects=True) as client:
        for source in SOURCES:
            for asset in source.assets:
                asset.fetch(root, client)


def pinned_manifest() -> ReleaseInput:
    """Describe the inputs expected by this image without accessing any files."""
    return ReleaseInput(
        compiler_version=COMPILER_VERSION, sources=tuple(source.manifest() for source in SOURCES)
    )


def manifest(root: Path) -> ReleaseInput:
    for source in SOURCES:
        for asset in source.assets:
            asset.verify(root / asset.name)
    return pinned_manifest()
