# Local dictionary search

Proposal for [#15](https://github.com/SloukaApp/backend/issues/15) under
[#2](https://github.com/SloukaApp/backend/issues/2), 2026-12-24.
No production behavior changes here. Record accepted choices in the parent
before implementing them.

**Start with PostgreSQL 17 for exact keys and all candidate lemmas.** Parse
articles offline. Use one immutable dataset per lookup. Keep v1 totals in pages,
omit context-only hits and leave Russian translation on Verbum. Two rollout
blockers are unresolved dictionary rights and early pagination termination on
both clients.

## Engine choice

The [reproducible comparison](benchmark/README.md) measures candidate retrieval
on 100,013 synthetic pairs. Both engines recovered all nine expected sets.
Across two local runs the p95 was 2.41–2.49 ms on PostgreSQL and 11.30–11.82 ms
on Elasticsearch. PostgreSQL used less container memory after queries
(about 74 vs 957–962 MiB), while Elasticsearch used less space for one
indexed copy (about 3.8 vs 9.7 MiB). The sample excludes article bodies and
uses only 80,004 form pairs against nearly four million raw XML forms.

The query needs equality on indexed keys, a union, grouping and deterministic ordering.
PostgreSQL can do that alongside the article data and switch versions in the
same transaction. The costs are larger backups, WAL, temporary space for two
versions and possible contention with reviews. Measure import I/O, query plans,
pool waits and review latency on staging. Schedule or throttle builds if needed.

Elasticsearch could help with a future context mode that needs text analyzers,
highlighting or relevance scoring. It would require JVM capacity, monitoring,
snapshots, upgrades and a second copy of the index. To keep it consistent,
build and verify an immutable index per release, then publish its exact name
in the PostgreSQL manifest. Retain both versions for rollback. Revisit only if
approved requirements or representative measurements justify the additional
service. The experiment does not benchmark full-text ranking or production load.

## Data and ownership

The existing `search` module owns import, lookup, ranking and response mapping.
Keep `decks` responsible for card writes and uniqueness. No new service
dependency between them. The following model is a proposal for Alembic and
async SQLAlchemy mappings in #16 and #17.

| Relation | Identity and purpose |
| --- | --- |
| Dictionary and source release | Stable dictionary code and public name. Each release pins the upstream revision, file digests, permissions, attribution, parser and normalization versions, counts and validation state. |
| Dataset, members and active pointer | A UUIDv7 dataset references one immutable release per configured source plus one morphology release. A singleton pointer selects the validated combination. Store membership as rows. |
| Article registry and source mapping | A permanent UUIDv7 per logical article, scoped to a dictionary. Unique mapping from release and source locator to that identity. Retain the reviewed correspondence across releases. |
| Article revision and entry | One revision per release and article. Ordered entries hold original headword, explicit homonym marker and grammar. Use separate ordered child rows for senses, examples with citations, notes, phrases, related forms and synonym text blocks. Preserve labels, expansions and punctuation. |
| Lookup spelling | One row per entry headword or verified variant, with kind, display spelling, position, stress-aware spelling and lookup key. B-tree on (release, key, entry). |
| Morphology | Release-scoped paradigm and variant rows with lemma spellings and grammatical tags. Form rows carry original form, lookup key, stress and form tag. Index (release, key, variant). Keep multiple tags and analyses for a single spelling. |

Use composite foreign keys to keep children within their revision. Make
positions unique per parent. Enforce uniqueness on complete analysis and
spelling identities, never on a bare key. Hydrate ordered children in batches
for the selected page only. No embedded JSON payloads or per-entry queries.

### What a source identifies

Keep `source.dictionary_id` equal to the configured code. Keep
`dictionary_name` from the [name mapping](../../src/modules/search/parser/__init__.py).
Return a stable opaque local `article_id`, e.g. `local:019b0000-0000-7000-8000-000000000001`
(shortened to A below). Preserve provider provenance internally. Treat legacy
Verbum IDs as a separate namespace. Verify any crosswalk explicitly before
resolving old references. Avoid guessing from a matching word or file position.
For example, both entries of a two-homonym article can carry the following source.

```json
{
  "dictionary_id": "tsbm",
  "dictionary_name": "Тлумачальны слоўнік беларускай мовы (1977–1984)",
  "article_id": "local:019b0000-0000-7000-8000-000000000001"
}
```

| Change | Example and outcome |
| --- | --- |
| First load and retry | Map source record 42 in tsbm to A once. Uniqueness on the release and locator makes retry reuse A. Preserve the registry and reviewed mappings in backups and restores. |
| Correction or reorder | A spelling fix in record 42 keeps A and creates a new revision. For sources without stable keys, match unchanged unique fingerprints, then require reviewed mappings for edits, moves or collisions. Block ambiguous matches. |
| Deletion, split or merge | Omit deleted A from new lookup rows. Keep its identity reserved. A split into B and C retires A, a merge gets a fresh ID. Record lineage and never redirect a saved choice silently. |
| Homonyms | An article A containing I and II yields two entries sharing the pair (tsbm, A). Another article B for the same spelling survives separately. An article in tsblm2022 also remains independent. |

A source pair identifies an article, never an individual sense. A caller
selects the actual entry and meaning from the response. Displayed text may
change on reimport. The [current card request](../../src/modules/decks/schemas.py)
accepts text, examples and an optional dictionary name. Additional source IDs
are rejected. Preserve saved text independently of index updates. Durable
entry or sense references, attribution on shared decks and permission to copy
excerpts need separate decisions in [card creation](https://github.com/SloukaApp/.github/issues/8).

## Import, activation and recovery

1. Apply the [source review](https://github.com/SloukaApp/backend/blob/efa3b6c50f692233a17dbb5dcfb3b26af1f3f52a/research/local-search/data-rights.md)
   before downloading. Use synthetic articles until authorized. A separate
   offline command fetches and verifies inputs outside DB scopes. Never fetch
   imports at API startup or on a request.
2. Build isolated releases in bounded batches through the search service and
   repository. An import boundary opens a fresh UoW per batch. Reuse a build
   only for identical inputs and processing versions. Record failures and
   counts. Never activate an incomplete or silently truncated release.
3. For articles, parse original HTML once. Compare stress, abbreviation
   expansions, corrections and separators with rendered cases. Highlighting is
   presentation only. Validate variants by dictionary, since `hw-alt` can mark
   related words in tsblm2022. Independently stream the verified GrammarDB XML
   and preserve its paradigm, variant and form tags. Check duplicate keys,
   source mappings, required sources, counts, known probes and DTO projection.
4. Assemble a dataset only from validated, permitted releases. In one short
   transaction lock the active pointer, check the expected predecessor and
   eligibility again, then switch it. A stale publisher must retry validation.
   Test interruption before this commit, repeat import, competing publishers,
   correction, deletion and rollback with live readers.
5. Pin the dataset once per request and use those release IDs for every
   statement, including count, page, suggestions and materialization. Keep
   immutable releases available for in-flight reads and rollback. Switch back
   using the same procedure after rechecking rights and reader compatibility.
   A late cache write remains scoped to its original version. Define retention
   separately before pruning any data.

## Lookup and HTTP behavior

Keep the confirmed-account dependency, IP limits and [v1 response shapes](../../src/modules/search/schemas.py).
After authentication closes its scope, the router opens a fresh shared UoW for
a local lookup. Inject it into SearchService. The repository reads the pointer
and returns loaded rows. The service materializes DTOs before scope exit.
Redis reads and writes are allowed within that
scope, with no cross-store atomicity assumption. No external HTTP calls in
the scope. The translation and legacy paths stay outside transactions.
This requires approval to change the current database-free search rules.

1. Validate as [today](../../src/modules/search/dto.py). Reject ASCII controls
   and require 1–200 characters after trimming and lowercasing. Echo this
   normalized query with stress intact. Keep the complete query eligible.
   For lookup, normalize to NFC and remove only combining acute U+0301.
   Treat an empty resulting key as a miss without prefix suggestions.
   Convert GrammarDB's stress marker `+` at import, never strip literal plus
   signs from user input. Preserve у/ў, и/й, ё/е and word boundaries.
2. Restrict articles and suggestions to the configured ordered intersection
   with tsblm2022 and tsbm for definitions or klyshka for synonyms.
   Look up all analyses for the whole form. Include every plausible lemma
   plus the original key. Match whole phrases directly even if no form exists.
   Never create a phrase from independently inferred token lemmas.
3. Rank direct headword, direct variant, lemma headword, then lemma variant.
   Within a class prefer compatible explicit stress, then configured dictionary
   priority, stable article ID and entry position. For lemma matches compare
   query stress with the matched form. Retain other analyses. Collapse paths
   per entry to the best rank, then order articles by their best entry.
   Return all matching entries of a selected article together in stable order.
4. Keep occurrences confined to definitions, examples, related words and
   phrases out of the primary results. A phrase that is itself a headword
   qualifies. Propose no context mode or automatic fallback at launch.
   A later explicit mode needs its own relevance tests, cache namespace and
   client agreement.
5. Page the complete ranked article set in groups of 10. Set
   `requested_page = upstream_current = page` (default 1, minimum 1),
   `upstream_total = ceil(distinct matching articles / 10)` and
   `upstream_relation = "eq"`. A page can project more than 10 entries.
   Compare page to total before computing a large SQL offset.
6. Propose up to five distinct display headwords for a miss, from authorized
   headwords with the literal query key as a proper prefix. Use a bounded
   B-tree prefix range, ordered by key in C collation, dictionary priority
   and ID. Return the same suggestions on every page, including out-of-range
   pages. Use an empty array when there are hits or no completions.

### Worked examples

These examples specify behavior. Article names and IDs are illustrative.
The morphology observations come from the [1.11.0 export](https://github.com/Belarus/GrammarDB/releases/tag/v1.11)
under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).
GrammarDB contributors supplied the analyses. Stress marks are converted for display.

| Request or fixture | Expected result |
| --- | --- |
| ` СЛОВА `, `слова`, `сло́ва` | Echo `слова`, `слова`, `сло́ва` respectively. All find `сло́ва`. A definition mentioning it alone does not qualify. |
| `сабакамі` | Keep that key and add `саба́ка` (N3.xml, paradigm 1022579). An article reached through both paths appears once. |
| `мары` | N2.xml has `ма́ра` (1019930) and `мара́` (1200800). V.xml has `мары́ць` (1159723). Preserve all three analyses, even though the two noun keys coincide. `мары́` favors stress-compatible forms. A lemma by itself cannot establish which dictionary sense applies. |
| `белы дом` | Match a full heading if present. An occurrence only in an example is excluded. |
| 12 articles, numbered by input order | Article 12 has the direct heading. Articles 1–11 are equal-rank variants in ID order. Page 1 contains 12, 1–9. Page 2 contains 10 and 11. If 12 has two matching homonyms, both appear on page 1. Page 3 returns 200, no items, current 3, total 2 and relation `eq`. |
| `/synonyms` | Match only klyshka headings and variants, including via lemmas. Keep ordered synonym text, source and word. Preserve the separate synonyms schema. |

For a synthetic corpus with one heading `сло́ва` and no match for `сло`,
a request for ` СЛО ` returns HTTP 200 with this body. An unknown input
without a prefix match also gets 200 with `suggestions: []`.

```json
{
  "query": "сло",
  "items": [],
  "suggestions": ["сло́ва"],
  "pagination": {
    "requested_page": 1,
    "upstream_current": 1,
    "upstream_total": 0,
    "upstream_relation": "eq"
  }
}
```

### Cache and failures

Use a distinct local namespace, for example
`<prefix>:search:local:D7:parser9:rank1:search:primary:<digest>`.
D7 represents the immutable dataset ID including morphology. Hash canonical
UTF-8 JSON of `["сло́ва",["tsblm2022","tsbm"],1,10]` with SHA-256.
Use the echoed query so `слова` cannot return the accented echo. Changes to
the operation, mode, ordered dictionary set, page, dataset, parser or ranking
must isolate results. Version suggestion and normalization changes too.
Keep the existing Verbum namespace for translation. Never log keys or queries.

Cache only complete validated results, including misses. Keep the configured
TTL of at least 30 days without refreshing hits. A malformed DTO is a cache
miss. Redis failure, an unavailable dataset, no eligible dictionaries or
temporary lookup unavailability return safe 503 errors. Never cache partial
results or retry against Verbum on a local miss or failure. Retain auth
401/403, input 422, rate limit 429 with Retry-After and safe 500 handling.
Keep documented legacy 502/503 behavior for upstream operations. Count
cache hits against the same budgets and distinguish local lookup and cache
outcomes in telemetry without identifying the query or user.

The v1 page number alone cannot pin a dataset across separate requests.
Guarantee adjacent pages for a fixed version. Propose an additive dataset
response header on local reads so clients can discard stored pages and restart
at page 1 if it changes. Check CORS exposure and client support before relying
on it. Without this, a live update between pages can create gaps or repeats.

## Compatibility and migration

On 2026-12-24 the [deployed OpenAPI](https://api.slouka.csmmark.me/api/v1/openapi.json)
and `create_app().openapi()` at [backend 61d788c](https://github.com/SloukaApp/backend/blob/61d788c/src/modules/search/schemas.py)
matched for all three GET operations, bearer security and the 12 referenced schemas
(API 0.1.0). This checks the wire description only. The schema describes
`upstream_total` and `upstream_relation` as unmodified Verbum values and
[the service passes them through](https://github.com/SloukaApp/backend/blob/61d788c/src/modules/search/service.py#L97-L106).

**Pagination defect.** [Verbum uses 10 hits per page](https://github.com/verbumby/verbum/blob/06151aa/backend/handlers/api_search.go#L118-L121)
and [returns the ceiling of hits divided by 10](https://github.com/verbumby/verbum/blob/06151aa/backend/handlers/api_search.go#L271-L274).
Both clients compare this **page count** with the number of distinct
`(dictionary_id, article_id)` pairs accumulated when the relation is `eq`.
With 11 articles, page 1 yields 10 pairs and a total of 2. Both stop because
10 ≥ 2 and hide article 11. Both also stop if no new rows are added.

- **Android main b644922.** [Mapping](https://github.com/SloukaApp/android-app/blob/b644922/app/src/main/java/com/slouka/app/words/WordSearchMapping.kt#L9-L27)
  supports all three operations. [HomeViewModel](https://github.com/SloukaApp/android-app/blob/b644922/app/src/main/java/com/slouka/app/ui/screens/home/model/HomeViewModel.kt#L328-L360)
  deduplicates entire mapped results and selects the first stress-insensitive exact
  headword on page 1. It retains first-page suggestions and caches tab state for the
  same query. [The UI](https://github.com/SloukaApp/android-app/blob/b644922/app/src/main/java/com/slouka/app/ui/screens/home/parts/HomeWordSearch.kt#L362-L436)
  can show suggestions alongside an empty state using the user's input.
  [PR 5](https://github.com/SloukaApp/android-app/pull/5) and
  [PR 8](https://github.com/SloukaApp/android-app/pull/8) document these features.
  Confirm the proposed empty state and any separate context action with Android
  before rollout. No agreement on a context mode was found.
- **iOS main 8ec55a2.** [LibraryManager](https://github.com/SloukaApp/ios-app/blob/8ec55a2/Slouka/Managers/LibraryManager.swift#L156-L158)
  calls only `/search`. [Library.swift](https://github.com/SloukaApp/ios-app/blob/8ec55a2/Slouka/Models/Library.swift#L51-L82)
  requires definitions and ignores suggestions. [SearchManager](https://github.com/SloukaApp/ios-app/blob/8ec55a2/Slouka/Managers/SearchManager.swift#L44-L66)
  deduplicates by source pair, word and homonym and moves the first stress-insensitive
  exact match to the front on page 1. Local `feature/ios-android-parity` at
  `1b2c5d4` adds translation, synonyms and suggestions, retaining the same stopping rule.
  Check tab and page cache invalidation on dataset changes.
- **Cards.** [Android](https://github.com/SloukaApp/android-app/blob/b644922/app/src/main/java/com/slouka/app/network/api/requests/CreateDeckCardMeaningRequest.kt)
  and [iOS](https://github.com/SloukaApp/ios-app/blob/8ec55a2/Slouka/Managers/CardEditor.swift#L47-L49)
  currently copy text, dictionary name and examples without source IDs. Persisting
  a match or choosing meanings belongs to [the future card flow](https://github.com/SloukaApp/.github/issues/8).

Preserve page units across local v1, translation and rollback. Update both clients
before switching traffic. With `eq`, stop when the page just fetched reaches
`upstream_total`. With an estimate such as `gte`, continue until no new rows
arrive. An empty page always stops. Changing the unit to articles would silently
split the contract by provider. If separate counts are needed, add explicit fields
after compatibility review. Replay 0, 1, 10, 11 and 21 articles, a multi-entry
article, an estimate and an out-of-range page on both clients. Check selection,
suggestions and empty states cold and warm, including rollback. This review used
source inspection and schema comparison. Device checks remain for rollout.

During a direct Verbum probe on 2026-12-24, `слова` in tsblm2022 and tsbm
returned 10 articles each on pages 1, 2, 3 and 20 with total 20 and relation
`eq`. Page 21 returned HTTP 404. Keep the proposed local out-of-range 200
behavior explicit. Recheck through Slouka before rollout because the current
[Verbum client](../../src/modules/search/verbum.py) maps upstream 404 to a
safe 502. No article bodies were saved for this probe.

### Rollout sequence and approvals

1. Confirm the rights decisions from [#14](https://github.com/SloukaApp/backend/issues/14). Approve PostgreSQL
   ownership and UoW changes to the backend and search module rules before
   implementation. Keep synthetic parser fixtures until real samples have
   clearance. No new runtime dependency is proposed. Obtain approval for any
   added dependency, retention change or destructive migration.
2. Agree with Android and iOS on the empty state, prefix suggestions, paging
   fixes, dataset changes and removal of context-only hits. Review the v1
   semantics with consumers, including the descriptions of the legacy
   pagination fields. If incompatible, obtain explicit approval and use a
   new API version. Record accepted decisions and remaining gates in #2.
3. Develop the article importer (#16) and morphology importer (#17) in
   parallel. Exercise isolated builds, rollback and identity mappings.
   Integrate ranking (#18) against synthetic fixtures. Test all enabled
   sources before activation. A missing required license blocks that rollout.
4. Before switching (#19), save a permitted, sanitized Verbum baseline for
   `слова`, a homonym and a miss. Record build, source set, page, rank,
   counts, suggestions, errors and time. Compare deployed OpenAPI and
   replay fixtures on both clients. Use a reversible provider setting per
   operation. Check local cold and warm reads with outbound access disabled,
   including failures, and verify no Verbum attempts.
5. Compare relevance and p50/p95 on staging (#20), with error rates, memory,
   index size, concurrent updates, Postman and mobile checks. Roll back an
   invalid build by switching the dataset pointer. For a reader regression,
   revert the provider explicitly only while its use is authorized and the
   legacy path is still deployed. Otherwise restore a compatible local build
   or fail closed. Retire the legacy search and synonyms paths after staging,
   client acceptance and a successful rollback drill.
6. Leave `/translate` on its existing Russian-input rbs10 path, including
   parsing, cache and error handling. No Belarusian morphology or shared
   result pages. End that dependency only after separate permission,
   translation-specific design, parity checks and rollout approval.
