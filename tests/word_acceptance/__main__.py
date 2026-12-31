"""Run the fixed dictionary acceptance sample against one explicit API origin."""

import argparse
import json
import math
import re
import sys
from ipaddress import ip_address
from time import perf_counter, sleep
from uuid import UUID

import httpx
from pydantic import BaseModel, ValidationError

from src.modules.dictionaries.normalization import accented_key, lookup_key
from src.modules.search.dto import WordDetail, WordPage, WordSummary
from tests.word_acceptance.cases import CASES, Case

WORDS = "/api/v1/words"
SOURCES = {"grammardb", "tsbm", "tsblm2022", "klyshka"}


def origin(value: str) -> httpx.URL:
    try:
        url = httpx.URL(value)
        secure = url.scheme == "https" or (
            url.scheme == "http" and ip_address(url.host).is_loopback
        )
        if secure and url.host and not url.userinfo and url.raw_path == b"/" and not url.fragment:
            return url
    except ValueError, httpx.InvalidURL:
        pass
    raise argparse.ArgumentTypeError("Expected an HTTPS origin or HTTP loopback IP and port")


def display(item: WordSummary) -> str:
    # Never include response bodies, previews, IDs or arbitrary server text in reports.
    if not re.fullmatch(r"[а-яёіўА-ЯЁІЎ́'’ʼ -]{1,80}", item.lemma):
        return "?"
    suffix = item.homonym or ""
    return item.lemma + (" " + suffix if re.fullmatch(r"[IVX0-9]{1,6}", suffix) else "")


def check_page(case: Case, page: WordPage) -> list[str]:
    problems = []
    if page.query != case.query or len(page.items) != min(page.total, page.limit) or page.offset:
        problems.append("page")
    if len({item.id for item in page.items}) != len(page.items):
        problems.append("duplicate")
    if not case.expected:
        if page.items or page.total:
            problems.append("unexpected hit")
        if case.query == "белару" and not any(
            lookup_key(s).startswith(case.query) for s in page.suggestions
        ):
            problems.append("missing prefix suggestion")
        return problems

    if case.homonyms:
        actual = tuple(item.homonym for item in page.items if item.homonym is not None)
        if actual != case.homonyms:
            problems.append("homonyms")
    ranks = []
    kinds = (case.kind,) * len(case.expected) if isinstance(case.kind, str) else case.kind
    for word, kind in zip(case.expected, kinds, strict=True):
        key = accented_key if "\u0301" in word else lookup_key
        for rank, item in enumerate(page.items):
            if key(item.lemma) == key(word):
                ranks.append(rank)
                if not item.matches or item.matches[0].kind != kind:
                    problems.append(f"wrong match for {word}")
                break
        else:
            problems.append(f"missing {word}")
    if ranks and (ranks[0] != 0 or ranks != sorted(ranks)):
        problems.append("order")
    return problems


def percentiles(samples: list[float]) -> dict[str, int | float | None]:
    ordered = sorted(samples)
    return {
        "n": len(ordered),
        **{
            f"p{p}_ms": round(ordered[math.ceil(len(ordered) * p / 100) - 1], 2)
            if ordered
            else None
            for p in (50, 95)
        },
    }


def run(client: httpx.Client, delay: float, cases: tuple[Case, ...] = CASES) -> int:
    errors: list[str] = []
    times: dict[str, list[float]] = {}
    pages: dict[str, WordPage] = {}
    cards: dict[UUID, tuple[WordSummary, set[str]]] = {}
    details: dict[UUID, WordDetail] = {}
    stopped = False

    def get[T: BaseModel](group: str, label: str, path: str, model: type[T]) -> T | None:
        nonlocal stopped
        if stopped:
            return None
        if times:
            sleep(delay)
        samples = times.setdefault(group, [])
        params = {"query": label} if path == WORDS else None
        start = perf_counter()
        try:
            response = client.get(path, params=params, follow_redirects=False)
            elapsed = (perf_counter() - start) * 1000
            if response.status_code != 200:
                stopped = response.is_redirect or response.status_code in (401, 403, 429)
                errors.append(f"{group} {label} HTTP {response.status_code}")
                return None
            result = model.model_validate_json(response.content)
        except httpx.HTTPError, httpx.InvalidURL:
            errors.append(f"{group} {label} transport")
            return None
        except ValidationError:
            errors.append(f"{group} {label} invalid response")
            return None
        samples.append(elapsed)
        return result

    for group in ("search_1", "search_2"):
        for case in cases:
            page = get(group, case.query, WORDS, WordPage)
            if page is None:
                continue
            problems = check_page(case, page)
            if group == "search_1":
                pages[case.query] = page
                if case.expected and page.items:
                    first = page.items[0]
                    cards.setdefault(first.id, (first, set()))[1].update(case.sources)
            elif page != pages.get(case.query):
                problems.append("changed")
            errors.extend(f"{group} {case.query} {problem}" for problem in problems)
            if group == "search_1" or problems:
                print(
                    json.dumps(
                        {
                            "pass": group,
                            "query": case.query,
                            "expected": case.expected,
                            "actual": [display(item) for item in page.items],
                            "total": page.total,
                            **({"old_top3": case.old_top3} if case.old_top3 is not None else {}),
                        },
                        ensure_ascii=False,
                    )
                )

    for group in ("detail_1", "detail_2"):
        for word_id, (item, required) in cards.items():
            label = display(item)
            detail = get(group, label, f"{WORDS}/{word_id}", WordDetail)
            if detail is None:
                continue
            if (detail.id, detail.lemma, detail.homonym) != (word_id, item.lemma, item.homonym):
                errors.append(f"{group} {label} identity")
            sources = {s.source for s in detail.sources} | {s.source for s in detail.synonyms}
            if (
                not detail.sources
                or sources - SOURCES
                or any(not (s.version and s.attribution and s.locator) for s in detail.sources)
            ):
                errors.append(f"{group} {label} invalid sources")
            definitions = {d.source for sense in detail.senses for d in sense.definitions}
            for missing in sorted((required & {"tsbm", "tsblm2022"}) - definitions):
                errors.append(f"{group} {label} missing definition from {missing}")
            for missing in sorted(required - sources):
                errors.append(f"{group} {label} missing {missing}")
            if group == "detail_1":
                details[word_id] = detail
                print(
                    json.dumps(
                        {"word": label, "sources": sorted(sources & SOURCES)}, ensure_ascii=False
                    )
                )
            elif detail != details.get(word_id):
                errors.append(f"{group} {label} changed")

    stats = {key: percentiles(values) for key, values in times.items()}
    print(json.dumps({"timings": stats, "errors": errors, "stopped": stopped}, ensure_ascii=False))
    return int(bool(errors))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("origin", type=origin)
    parser.add_argument(
        "--delay", type=float, default=2.2, help="Seconds between GETs (default %(default)s)"
    )
    args = parser.parse_args()
    if not math.isfinite(args.delay) or args.delay < 0:
        parser.error("Delay must be finite and nonnegative")
    if sys.stdin.isatty():
        parser.error("Pipe the confirmed user's access token on stdin")
    token = sys.stdin.read().strip()
    if not re.fullmatch(r"[A-Za-z0-9._~-]+", token):
        parser.error("Expected a single raw access token on stdin")
    with httpx.Client(
        base_url=args.origin,
        headers={"Authorization": f"Bearer {token}"},
        trust_env=False,
        timeout=10,
    ) as client:
        return run(client, args.delay)


if __name__ == "__main__":
    sys.exit(main())
