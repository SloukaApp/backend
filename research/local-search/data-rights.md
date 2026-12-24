# Which sources can Slouka host?

Investigation [#14](https://github.com/SloukaApp/backend/issues/14) for
[#2](https://github.com/SloukaApp/backend/issues/2), reviewed 2026-12-24.
These are engineering recommendations based on published terms. They do not
establish title, resolve private agreements or authorize deployment.

**Proceed with a separate GrammarDB morphology index under CC BY-SA 4.0.**
Use synthetic articles for development. Hold local definitions, synonyms and
translation until the rights for each edition and use are documented.
A form index alone cannot provide definitions or replace Verbum.

## GrammarDB

| Source | Download, transform, store and index | API and cache | Private cards | Shared decks and exports |
| --- | --- | --- | --- | --- |
| [GrammarDB v1.11](https://github.com/Belarus/GrammarDB/releases/tag/v1.11), XML export 1.11.0 | Yes under [CC BY-SA 4.0](https://github.com/Belarus/GrammarDB/blob/60eb649f05dfcf74c70c75b19710b99b2859c5a8/LICENSE.txt) | Use internally to find lemmas. Attribute shared licensed material and license shared adaptations as below. | Private reuse is permitted. Keep provenance for any copied data. | Conditional on retaining notices and meeting ShareAlike where applicable. Review exports before enabling. |

The [release README](https://github.com/Belarus/GrammarDB/blob/60eb649f05dfcf74c70c75b19710b99b2859c5a8/README.md)
licenses the XML and directs developers to verified releases. Its bibliography
does not license the underlying dictionary articles. Use only the 17 root XML
files in the [Maven Central export](https://repo.maven.apache.org/maven2/io/github/belarus/linguistics.grammardb.data.assembly/1.11.0/linguistics.grammardb.data.assembly-1.11.0.zip).
Exclude the working tree, OCR and spellchecker lists. No Java reader or code
from the project is needed.

Verified the ZIP (37,588,608 bytes) against the [published SHA-256](https://repo.maven.apache.org/maven2/io/github/belarus/linguistics.grammardb.data.assembly/1.11.0/linguistics.grammardb.data.assembly-1.11.0.zip.sha256)
`298fd6a1e2546f1c431745e138f4331a4f4ad6f7bd92649e24e80c81bf3caa20`.
ZIP integrity checks and streaming XML parsing passed. The raw counts were
248,450 Paradigm, 249,788 Variant and 3,980,971 Form elements before filtering
or deduplication. These checks establish a reproducible input. We did not
verify a publisher signature or validate every linguistic analysis.

[CC BY-SA 4.0 §§2–4](https://creativecommons.org/licenses/by-sa/4.0/legalcode.en)
permit commercial use, reproduction and adaptation within the grant. For
licensed material shared through the API, a fixture, a deck or an export:

- Provide source and license links, supplied credits, copyright and disclaimer
  notices, and prior and new change notices. Link a durable credits page from
  API documentation and the app. Carry the information with offline exports.
- License shared adaptations under BY-SA 4.0 or a permitted compatible license.
  Allow downstream reuse without extra restrictions or technical locks.
  Internal processing alone does not require publishing an index.
- Where database rights apply, incorporating a substantial part into a new
  protected database can make that database an adaptation. Keep the morphology
  index independently attributable and review bulk redistribution. Avoid
  assuming every individual word, unrelated article or application component
  has the same license.

Suggested credit for an index built as proposed, supplemented by any supplied
notices and a record of the actual changes:

> [Граматычная база беларускай мовы, GrammarDB contributors, v1.11](https://github.com/Belarus/GrammarDB/releases/tag/v1.11).
> [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).
> Slouka extracted forms and lemmas, converted stress marks and indexed normalized keys.

## Verbum dictionary sources

Reviewed [verbumby/slouniki at 91ca19a768eacbe6a96c976bfbb9e6d53f826b61](https://github.com/verbumby/slouniki/tree/91ca19a768eacbe6a96c976bfbb9e6d53f826b61) (11 December 2026).
The root and these four directories contain no standalone license. The
[README](https://github.com/verbumby/slouniki/blob/91ca19a/README.md) and the
edition notes below provide no grant for Slouka. [Public GitHub access](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/licensing-a-repository)
allows viewing and forking. [Verbum's MIT license](https://github.com/verbumby/verbum/blob/06151aa/LICENSE)
covers its software and accompanying documentation. Retain its copyright and
permission notices if copying substantial code. Neither source establishes
permission to republish dictionary data.

**Hold** means exclude this use until a documented grant or a reviewed legal basis covers it.
The import column includes bulk download, transformation, local storage, index construction and backups.
Cards refer to Slouka copying excerpts into private cards. Sharing includes deck cloning and export.

| Source at `91ca19a` and edition evidence | Import | Local API and cache | Cards | Sharing | What to verify |
| --- | --- | --- | --- | --- | --- |
| [`tsblm2022`](https://github.com/verbumby/slouniki/blob/91ca19a/tsblm2022/tsblm2022_pradmova.html) · І. Л. Капылоў, ed., Беларусь, 2022 | Hold | Hold · /search | Hold | Hold | Check the institute, publisher and contributors' rights. The [digitization credit](https://github.com/verbumby/slouniki/blob/91ca19a/tsblm2022/tsblm2022_pradmova.html#L286-L290) names МТГ «RэЗервацыЯ» and specifies preparation for Verbum. Confirm third-party reuse of that edition and its corrections. |
| [`tsbm`](https://github.com/verbumby/slouniki/blob/91ca19a/tsbm/tsbm_pradmova.html) · К. Крапіва, ed., Беларуская Савецкая Энцыклапедыя, five volumes, 1977–84 | Hold | Hold · /search | Hold | Hold | Trace the institute, publisher, authors and digital contributors. The [preface](https://verbum.by/tsbm?section=preface) identifies multiple authors and literary quotations. Check examples and citations separately. Publication dates alone do not establish public-domain status. |
| [`klyshka`](https://github.com/verbumby/slouniki/blob/91ca19a/klyshka/info.txt#L7-L20) · Міхась Клышка, Вышэйшая школа, 2nd ed., 1993, ISBN 5-339-00904-1 | Hold | Hold · /synonyms | Hold | Hold | Identify the author's or successors' rights, publisher terms and digital editor. The electronic version omits illustrations. Verify reuse of the selection, grouping, labels and ordering. |
| [`rbs10`](https://github.com/verbumby/slouniki/blob/91ca19a/rbs10/rbs10_pradmova.html) · National Academy of Sciences of Belarus, Беларуская Энцыклапедыя, 10th ed., 2012 | Hold | Hold · /translate | Hold | Hold | Obtain separate clearance for bilingual text and examples and the [electronic edition prepared for Verbum](https://github.com/verbumby/slouniki/blob/91ca19a/rbs10/rbs10_pradmova.html#L415-L419). Keep the current Russian-input translation path unchanged pending separate review. |

Ask Verbum for the chain of permissions and confirm who can authorize each use
for each edition. Record required credits, changes, territories, duration,
commercial scope, update rights and whether users may redistribute excerpts.
Attribution alone cannot resolve a missing grant. Review derived indexes and
database exports separately before distribution. For legal review see
[Belarus Law 262-Z, arts. 10–11, 16 and 32(2), WIPO text through January 2023](https://www.wipo.int/wipolex/ru/legislation/details/22302).
The quotation exception depends on purpose and extent. Do not assume it covers
bulk import, automated card creation or shared decks.

## Import and update controls

1. Keep a reviewed allowlist by source, immutable revision, file set, digest
   and permitted uses. Record the evidence, reviewer, date, notices, changes,
   license, restrictions and expiry. Store private permission documents outside
   public Git. Recheck the scope for every update, including corrections.
2. Before fetching, check permission for that stage. Verify hashes before
   parsing. Reject unknown versions, missing grants, unexpected files and
   incomplete releases. Publish only a validated set with the required credits.
   Verify rollback targets against current permissions too.
3. Keep excluded data out of local indexes, derived suggestions, caches,
   dumps and new fixtures. Use independently written examples and mock HTML.
   Audit existing real parser samples separately before extending or reusing
   them. Do not commit source archives or capture new article bodies in logs.
4. If a required source is missing, block that cutover. Keep the previous
   approved version if still allowed. Disable affected reads if none is
   eligible. Invalidate affected caches and review retained copies and decks
   before any removal. Review existing Verbum API usage and caching separately.
   This assessment grants no new rights to the hosted service.
