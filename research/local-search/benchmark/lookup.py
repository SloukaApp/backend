"""Compare candidate retrieval over identical synthetic lookup edges."""

import asyncio
import json
import subprocess
import sys
from collections.abc import Awaitable, Callable
from math import ceil
from statistics import median
from time import perf_counter
from unicodedata import normalize

import asyncpg  # type: ignore[import-untyped]
import httpx

type Lookup = Callable[[list[str]], Awaitable[set[str]]]
type Build = Callable[[str], Awaitable[None]]

# Prefixes separate the form index from the headword/variant index.
ROWS = [
    ("h:слова", "A"),
    ("h:слова", "B"),
    ("h:сабака", "C"),
    ("h:мара", "D"),
    ("h:марыць", "E"),
    ("h:белы дом", "F"),
    ("h:варыянт", "A"),
    ("h:ў", "G"),
    ("h:й", "H"),
    ("f:сабакамі", "сабака"),
    ("f:мары", "мара"),
    ("f:мары", "марыць"),
    ("f:слова", "слова"),
]
for i in range(20_000):
    ROWS.append((f"h:тэст{i}", str(i)))
    ROWS.extend((f"f:тэст{i}-{j}", f"тэст{i}") for j in range(4))

CASES = {
    "слова": {"A", "B"},
    "СЛО́ВА": {"A", "B"},
    "сабакамі": {"C"},
    "мары": {"D", "E"},
    "няма": set(),
    "белы дом": {"F"},
    "варыянт": {"A"},
    "у": set(),
    "и": set(),
}


async def bulk(es: httpx.AsyncClient, index: str) -> None:
    settings = {"number_of_shards": 1, "number_of_replicas": 0, "refresh_interval": "-1"}
    fields = {name: {"type": "keyword"} for name in ("key", "value")}
    await es.put(f"/{index}", json={"settings": settings, "mappings": {"properties": fields}})
    for offset in range(0, len(ROWS), 5000):
        payload = "".join(
            '{"index":{}}\n' + json.dumps({"key": k, "value": v}, ensure_ascii=False) + "\n"
            for k, v in ROWS[offset : offset + 5000]
        )
        result = await es.post(
            f"/{index}/_bulk?filter_path=errors",
            content=payload.encode(),
            headers={"Content-Type": "application/x-ndjson"},
        )
        if result.json()["errors"]:
            raise RuntimeError("Bulk indexing failed")
    await es.post(f"/{index}/_refresh")


async def memory(container: str) -> float:
    proc = await asyncio.create_subprocess_exec(
        "docker",
        "exec",
        container,
        "cat",
        "/sys/fs/cgroup/memory.current",
        stdout=subprocess.PIPE,
    )
    out, _ = await proc.communicate()
    return round(int(out) / 2**20, 1)


async def measure(
    name: str, container: str, build: Build, lookup: Lookup, size: Callable[[], Awaitable[int]]
) -> None:
    print(name, "idle MiB", await memory(container))
    start = perf_counter()
    await build("v1")
    print("build s", round(perf_counter() - start, 3))
    timings: dict[str, list[float]] = {q: [] for q in CASES}
    for iteration in range(55):
        for query, expected in CASES.items():
            start = perf_counter()
            key = normalize("NFC", query.strip().lower()).replace("\u0301", "")
            lemmas = await lookup(["f:" + key])
            matches = await lookup(["h:" + k for k in sorted(lemmas | {key})])
            elapsed = 1000 * (perf_counter() - start)
            if matches != expected:
                raise ValueError((query, matches, expected))
            if iteration >= 5:
                timings[query].append(elapsed)

    for query, values in [*timings.items(), ("all", [t for ts in timings.values() for t in ts])]:
        p95 = sorted(values)[ceil(len(values) * 0.95) - 1]
        print(query, f"p50/p95 ms {median(values):.3f}/{p95:.3f}")
    print("warm MiB", await memory(container), "store MiB", round(await size() / 2**20, 2))
    start = perf_counter()
    await build("v2")
    print(
        "rebuild s", round(perf_counter() - start, 3), "two versions MiB", await memory(container)
    )


async def main(pg_id: str, pg_port: str, es_id: str, es_port: str) -> None:
    pg = await asyncpg.connect(host="127.0.0.1", port=int(pg_port), user="postgres")

    async def pg_build(index: str) -> None:
        await pg.execute(f'CREATE TABLE {index} (key text COLLATE "C", value text)')
        await pg.copy_records_to_table(index, records=ROWS)
        await pg.execute(f"CREATE INDEX ON {index} (key); ANALYZE {index}")

    async def pg_lookup(keys: list[str]) -> set[str]:
        rows = await pg.fetch("SELECT value FROM v1 WHERE key=ANY($1::text[])", keys)
        return {row[0] for row in rows}

    async def pg_size() -> int:
        return int(await pg.fetchval("SELECT pg_total_relation_size('v1')"))

    try:
        await measure("PostgreSQL", pg_id, pg_build, pg_lookup, pg_size)
    finally:
        await pg.close()

    async def check(response: httpx.Response) -> None:
        response.raise_for_status()

    async with httpx.AsyncClient(
        base_url=f"http://127.0.0.1:{es_port}",
        timeout=30,
        trust_env=False,
        event_hooks={"response": [check]},
    ) as es:

        async def es_build(index: str) -> None:
            await bulk(es, index)

        async def es_lookup(keys: list[str]) -> set[str]:
            body = {"query": {"terms": {"key": keys}}, "size": 20, "_source": ["value"]}
            data = (await es.post("/v1/_search", json=body)).json()
            hits = data["hits"]
            if (
                data["timed_out"]
                or data["_shards"]["failed"]
                or hits["total"]["value"] != len(hits["hits"])
            ):
                raise RuntimeError("Incomplete response")
            return {hit["_source"]["value"] for hit in hits["hits"]}

        async def es_size() -> int:
            stats = (await es.get("/v1/_stats/store")).json()
            return int(stats["_all"]["primaries"]["store"]["size_in_bytes"])

        await measure("Elasticsearch", es_id, es_build, es_lookup, es_size)


if __name__ == "__main__":
    asyncio.run(main(*sys.argv[1:]))
