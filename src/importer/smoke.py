"""Read-only HTTP checks for the deployed dictionary API."""

import argparse
import re
from uuid import UUID

import httpx
from pydantic import BaseModel, ValidationError

from src.core.config import API_V1_PREFIX, DictionarySmokeSettings
from src.modules.search.dto import WordDetail, WordPage

_ORIGINS = {
    "local": "http://127.0.0.1:8000",
    "production": "https://api.slouka.csmmark.me",
}
_WORDS = f"{API_V1_PREFIX}/words"
_QUERY = "сабакамі"
_LOOKUP = f"{_WORDS}?query={_QUERY}"
_DICTIONARIES = {"tsbm", "tsblm2022"}


class _OpenAPI(BaseModel):
    paths: dict[str, dict[str, object]]


def _get(client: httpx.Client, path: str, stage: str, expected: int = 200) -> httpx.Response:
    try:
        response = client.get(path)
    except httpx.HTTPError, httpx.InvalidURL:
        raise SystemExit(f"{stage}: HTTP request failed") from None
    if response.status_code != expected:
        raise SystemExit(f"{stage}: expected HTTP {expected}, got {response.status_code}")
    return response


def _check_routes(client: httpx.Client) -> None:
    schema = _get(client, f"{API_V1_PREFIX}/openapi.json", "OpenAPI")
    paths = _OpenAPI.model_validate_json(schema.content).paths
    for route, path in (
        (_WORDS, _LOOKUP),
        (_WORDS + "/{word_id}", f"{_WORDS}/{UUID(int=0)}"),
    ):
        operation = paths.get(route, {}).get("get")
        if not isinstance(operation, dict) or operation.get("security") != [{"HTTPBearer": []}]:
            raise SystemExit(f"OpenAPI: missing protected GET {route}")
        response = _get(client, path, f"Anonymous GET {route}", 401)
        if response.headers.get("WWW-Authenticate") != "Bearer":
            raise SystemExit(f"Anonymous GET {route}: missing Bearer challenge")


def _read_word(client: httpx.Client) -> tuple[WordPage, WordDetail]:
    page = WordPage.model_validate_json(_get(client, _LOOKUP, "Lookup").content, strict=True)
    if page.query != _QUERY or not page.items or page.items[0].lemma != "саба́ка":
        raise SystemExit("Lookup: unexpected first result")
    word = page.items[0]
    if not any(
        match.kind == "form"
        and match.features.get("case") == "instrumental"
        and match.features.get("number") == "plural"
        for match in word.matches
    ):
        raise SystemExit("Lookup: missing instrumental plural reading")

    response = _get(client, f"{_WORDS}/{word.id}", "Detail")
    detail = WordDetail.model_validate_json(response.content, strict=True)
    if detail.id != word.id or detail.lemma != word.lemma:
        raise SystemExit("Detail: different word")
    sources = {item.source for item in detail.sources}
    definitions = {d.source for sense in detail.senses for d in sense.definitions if d.text.strip()}
    if not _DICTIONARIES.issubset(sources & definitions):
        raise SystemExit("Detail: missing dictionary sources or definitions")
    return page, detail


def _authorization() -> str:
    try:
        token = DictionarySmokeSettings().access_token.get_secret_value()
    except ValidationError:
        raise SystemExit("SMOKE_ACCESS_TOKEN required for authenticated checks") from None
    if not re.fullmatch(r"[A-Za-z0-9._-]+", token):
        raise SystemExit("Invalid SMOKE_ACCESS_TOKEN")
    return f"Bearer {token}"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("target", choices=_ORIGINS)
    parser.add_argument(
        "--authenticated", action="store_true", help="Also check word data using SMOKE_ACCESS_TOKEN"
    )
    args = parser.parse_args()
    authorization = _authorization() if args.authenticated else None

    try:
        with httpx.Client(
            base_url=_ORIGINS[args.target],
            timeout=httpx.Timeout(15, connect=5),
            follow_redirects=False,
            trust_env=False,
        ) as client:
            _check_routes(client)
            print("Dictionary routes and Bearer challenges verified")
            if authorization:
                client.headers["Authorization"] = authorization
                first = _read_word(client)
                if _read_word(client) != first:
                    raise SystemExit("Dictionary responses changed on repeat")
                print("Authenticated dictionary lookup, detail and repeat verified")
    except ValidationError:
        raise SystemExit("Unexpected dictionary API response format") from None


if __name__ == "__main__":
    main()
