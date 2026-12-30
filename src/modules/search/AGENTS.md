# Word lookup and translation
Use confirmed authentication on both GET /words and GET /words/{word_id}.
Search reads a pinned, active PostgreSQL release through a read-only repository and a UoW.
Rank unique words before pagination and preserve all readings. Retain original accented
spellings and source attribution. Cache successful responses by release, operation, input
and pagination. An unavailable dataset returns 503, an unknown word ID returns 404.
Only /translate may contact Verbum, outside the database scope. Preserve its RBS behavior,
page contract, external validation, cache, retries, safe telemetry and parser regressions.

## RBS parsing
- RBS (`rbs10`): b.hw headwords, b numbered senses, examples in p.ms-3 and phraseology after standalone ◊. A translation may occupy the header paragraph. Superscript Roman homonym indices and grammar alone must not create a translation sense.
- In RBS, collect leading `b.hw-alt` variants in `alternative_words` without their separators. Preserve labels and explicit homonym indices. Keep variants after translation text in place. Do not apply this rule to TSLM-2022, where `hw-alt` also marks related forms.
- For RBS editorial replacements, discard deleted text (`del`) and parse the corrected content (`ins`) with its nested markup, including corrected headwords.
- RBS also uses plain sequential sense numbers in the header or after an example's semicolon. Split these before assigning paragraph semantics; keep header grammar separate and assign the following translation to the new sense. Do not interpret numbers inside bold example originals, italic explanations or phraseology as sense boundaries. Preserve nonsequential numbers as text. Regression: `собака` must have senses 1/2, two examples under sense 1 and `слімак` under sense 2.
- Concatenate span.accent fragments without inserted spaces. Search highlight tags may cross semantic tag boundaries; ignore their wrapper while preserving text. Reject active content. Standalone section markers switch sections without becoming content blocks.
- Use configured HTTPS endpoint, timeouts and bounded retries. Retry only network/timeouts and upstream 429/502/503/504. Exhaustion maps to SearchUnavailableError (503); other HTTP errors, redirects, invalid JSON, dictionary mismatch or unsupported HTML map to SearchInvalidResponseError (502). Cache errors map to SearchCacheUnavailableError (503).
