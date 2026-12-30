import sys
from functools import partial
from uuid import UUID, uuid7

import httpx
import pytest

from src.importer import smoke
from tests.test_words_http import WORD_ID, word_detail, word_page

WORDS = "/api/v1/words"
PRIVATE = "private-marker"
type Responses = list[httpx.Response | httpx.HTTPError]


@pytest.fixture
def responses() -> Responses:
    paths: dict[str, object] = {
        route: {"get": {"security": [{"HTTPBearer": []}]}}
        for route in (WORDS, WORDS + "/{word_id}")
    }
    responses: Responses = [httpx.Response(200, json={"paths": paths})]
    responses.extend(httpx.Response(401, headers={"WWW-Authenticate": "Bearer"}) for _ in range(2))
    page = word_page(query="сабакамі")
    page.items[0].lemma = "саба́ка"
    form = page.items[0].matches[1]
    form.spelling = "саба́камі"
    form.features = {"case": "instrumental", "number": "plural"}
    detail = word_detail()
    detail.lemma = page.items[0].lemma
    detail.sources.append(detail.sources[0].model_copy(update={"source": "tsblm2022"}))
    definitions = detail.senses[0].definitions
    definitions.append(definitions[0].model_copy(update={"source": "tsblm2022"}))
    responses.extend(
        httpx.Response(200, json=data.model_dump(mode="json"))
        for data in (page, detail, page, detail)
    )
    return responses


@pytest.fixture
def requests(monkeypatch: pytest.MonkeyPatch, responses: Responses) -> list[httpx.Request]:
    sent: list[httpx.Request] = []

    def send(request: httpx.Request) -> httpx.Response:
        response = responses[len(sent)]
        sent.append(request)
        if isinstance(response, httpx.HTTPError):
            raise response
        return response

    monkeypatch.setattr(httpx, "Client", partial(httpx.Client, transport=httpx.MockTransport(send)))
    monkeypatch.setenv("SMOKE_ACCESS_TOKEN", PRIVATE)
    monkeypatch.setenv("APP__BASE_URL", "https://untrusted.invalid")
    monkeypatch.setattr(sys, "argv", ["smoke", "production", "--authenticated"])
    return sent


def test_deploy_checks_real_routes_without_credentials(
    requests: list[httpx.Request], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "argv", ["smoke", "production"])
    smoke.main()
    schema, lookup, detail = requests
    assert str(schema.url) == "https://api.slouka.csmmark.me/api/v1/openapi.json"
    assert lookup.url.path == WORDS
    assert lookup.url.params["query"] == "сабакамі"
    assert detail.url.path == f"{WORDS}/{UUID(int=0)}"
    assert all("Authorization" not in request.headers for request in requests)


def test_arbitrary_target_rejected(
    requests: list[httpx.Request], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "argv", ["smoke", "https://untrusted.invalid", "--authenticated"])
    with pytest.raises(SystemExit) as error:
        smoke.main()
    assert error.value.code == 2
    assert not requests


@pytest.mark.parametrize(
    ("target", "origin"),
    [
        ("local", "http://127.0.0.1:8000"),
        ("production", "https://api.slouka.csmmark.me"),
    ],
)
def test_confirmed_lookup_and_detail_repeat(
    target: str,
    origin: str,
    requests: list[httpx.Request],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(sys, "argv", ["smoke", target, "--authenticated"])
    smoke.main()
    assert len(requests) == 7
    for request in requests:
        assert request.method == "GET"
        assert str(request.url).startswith(origin + "/api/v1/")
        assert PRIVATE not in str(request.url)
    assert all("Authorization" not in request.headers for request in requests[:3])
    assert all(request.headers["Authorization"] == f"Bearer {PRIVATE}" for request in requests[3:])
    for lookup, detail in (requests[3:5], requests[5:]):
        assert lookup.url == requests[1].url
        assert detail.url.path == f"{WORDS}/{WORD_ID}"
    assert PRIVATE not in str(capsys.readouterr())


@pytest.mark.parametrize("token", [None, "", "private-marker\r\nX: header"])
def test_explicit_auth_never_falls_back_to_anonymous(
    requests: list[httpx.Request], monkeypatch: pytest.MonkeyPatch, token: str | None
) -> None:
    if token is None:
        monkeypatch.delenv("SMOKE_ACCESS_TOKEN")
    else:
        monkeypatch.setenv("SMOKE_ACCESS_TOKEN", token)
    with pytest.raises(SystemExit, match="SMOKE_ACCESS_TOKEN") as error:
        smoke.main()
    assert PRIVATE not in str(error.value)
    assert not requests


@pytest.mark.parametrize(
    ("stage", "response", "message"),
    [
        (0, httpx.Response(200, json={"paths": {}}), "missing protected GET"),
        (0, httpx.Response(200, json={"paths": {WORDS: {"get": {}}}}), "missing protected GET"),
        (1, httpx.Response(404), "got 404"),
        (2, httpx.Response(404), "got 404"),
        (1, httpx.Response(200), "expected HTTP 401"),
        (2, httpx.Response(401), "missing Bearer challenge"),
        (2, httpx.Response(503), "got 503"),
        (3, httpx.Response(403), "got 403"),
        (3, httpx.Response(302, headers={"Location": "https://untrusted.invalid"}), "got 302"),
        (4, httpx.ReadTimeout(PRIVATE), "HTTP request failed"),
        (4, httpx.Response(200, text=PRIVATE), "response format"),
        (5, httpx.Response(401), "got 401"),
    ],
)
def test_fail_closed_without_following_redirects_or_printing_private_data(
    stage: int,
    response: httpx.Response | httpx.HTTPError,
    message: str,
    requests: list[httpx.Request],
    responses: Responses,
    capsys: pytest.CaptureFixture[str],
) -> None:
    responses[stage] = response
    with pytest.raises(SystemExit, match=message) as error:
        smoke.main()
    assert len(requests) == stage + 1
    assert PRIVATE not in str(error.value) + str(capsys.readouterr())


@pytest.mark.parametrize("failure", ["lemma", "id", "sources", "definitions", "repeat"])
def test_unexpected_dictionary_data(
    failure: str, requests: list[httpx.Request], responses: Responses
) -> None:
    index = {"lemma": 3, "repeat": 6}.get(failure, 4)
    response = responses[index]
    assert isinstance(response, httpx.Response)
    data = response.json()
    if failure == "lemma":
        data["items"][0]["lemma"] = "сабака"
    elif failure == "id":
        data["id"] = str(uuid7())
    elif failure == "sources":
        data["sources"].pop()
    elif failure == "definitions":
        data["senses"][0]["definitions"].pop()
    else:
        data["spellings"].append(PRIVATE)
    responses[index] = httpx.Response(200, json=data)
    with pytest.raises(SystemExit, match="Lookup|Detail|changed on repeat") as error:
        smoke.main()
    assert PRIVATE not in str(error.value)
    assert len(requests) == index + 1
