# Candidate lookup experiment

Run `bash research/local-search/benchmark/run.sh` from the backend root after `uv sync`.
Use Docker with cgroup v2 on a trusted local machine. The script starts two
disposable databases without authentication on random loopback ports and
removes both containers and their volumes on exit. It needs no data files.

## Method

The [driver](lookup.py) generates 100,013 synthetic pairs in memory. There are
80,004 form-to-lemma edges and 20,009 headword-or-variant-to-article edges.
The 20,000 numbered stems and their forms provide background keys. The
small hand-written cases specify expected IDs independently of the queries.
They illustrate lookup behavior and make no claims about dictionary content.

Each serial lookup normalizes the input (trim, lowercase, NFC and remove U+0301),
finds lemmas, then looks up the union of those lemmas and the input. Both
engines use two round trips over persistent connections. PostgreSQL uses a
B-tree and `= ANY` via asyncpg. Elasticsearch uses a single primary, no replicas,
`keyword` fields and `terms` via HTTPX. The driver fails on partial results
or unexpected sets. The Elasticsearch limit of 20 covers these small cases.

## Results

Two local runs on 2026-12-24 used Docker (Linux arm64, 2 CPUs and 2 GiB
per container, 512 MiB JVM heap). Five warm-up cycles precede 50 measured
cycles of nine queries in fixed order per engine. Latencies include driver
overhead, serialization and Docker networking. The first run gives median and
nearest-rank p95 in milliseconds.

| Input | Expected ID set | PostgreSQL 17.12 | Elasticsearch 8.17.3 |
| --- | --- | ---: | ---: |
| слова | A, B | 1.115/3.066 | 8.529/11.884 |
| СЛО́ВА | A, B | 1.152/2.385 | 8.191/11.646 |
| сабакамі | C | 1.118/3.336 | 8.163/12.123 |
| мары | D, E | 1.168/1.895 | 8.410/12.455 |
| няма | ∅ | 1.132/2.654 | 7.234/10.702 |
| белы дом | F | 1.110/2.138 | 7.421/12.407 |
| варыянт | A | 1.160/2.504 | 7.959/11.526 |
| у | ∅ | 1.113/2.092 | 7.592/11.663 |
| и | ∅ | 1.099/2.345 | 7.239/9.220 |
| All 450 probes | — | 1.131/2.411 | 7.763/11.822 |

| Metric | PostgreSQL 17.12 | Elasticsearch 8.17.3 |
| --- | ---: | ---: |
| Initial build, s | 0.181 | 2.946 |
| Second build, s | 0.272 | 1.362 |
| Stored data and index, MiB | 9.72 | 3.76 |
| Idle memory, MiB | 61.6 | 908.8 |
| After queries, MiB | 74.2 | 956.8 |
| After rebuild, MiB | 100.7 | 976.4 |

A separate rerun with fresh containers reproduced all nine sets. Overall
p50/p95 was 0.994/2.491 ms for PostgreSQL and 7.764/11.296 ms for
Elasticsearch. After queries the containers used 74.1 and 962.3 MiB,
respectively. Rebuilds took 0.147 and 1.459 s. The first run overlapped
with other local checks. Treat both runs as local observations.

Build time covers table or index creation through readiness for lookup.
PostgreSQL uses binary COPY, index creation and ANALYZE. Elasticsearch uses
5,000-document bulk batches with automatic refresh disabled, then one refresh.
The rebuild creates a second copy while retaining the first. Memory samples
use the entire container's `memory.current` including page cache. They do not
measure peak RSS or isolate index memory. Storage measures one table with its
index (`pg_total_relation_size`) or one primary's Lucene store
(`_stats/store`), excluding WAL and the translog.

## Interpretation

Both engines returned the correct sets on all nine probes, including distinct
homonyms, two synthetic lemma keys for **мары**, a variant and three misses.
This supports testing PostgreSQL first for exact indexed lookup. Elasticsearch
would add a service to provision, monitor and synchronize with the article
store. Revisit it if a separate context search needs richer text analysis or
PostgreSQL misses the staging target at the intended load.

This test covers candidate retrieval only. A small repeated query set with
synthetic morphology cannot establish linguistic recall, full-text relevance,
article storage cost or API latency. Repeat on the approved corpus with
representative traffic, cold and warm caches, ranking, pagination, concurrent
imports and version switches before setting capacity or release targets.
