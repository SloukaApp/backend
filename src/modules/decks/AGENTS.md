# Decks Module Rules

Inherits the root AGENTS.md. Public interface: `DecksService`; DTOs: `dto.py`;
documented public exceptions: `errors.py`. HTTP handlers belong in `http_errors.py`
and are registered in `main.py`, never imported by services or workers.

## Ownership & Dependencies

- Own both decks and cards, including their content, visibility, access rules, shared reads, and copying. Use one public DecksService; mount the card router under `/decks/{deck_id}/cards` and check each parent ID in the requested path.
- ORM relationships between decks and cards are internal to this module and allowed. Own the stored learning state in `cards`: EF, interval, repetitions, next review, new flag, and learned_at. Practice owns the scheduling calculation and answer workflow, not writes to cards.
- Sharing a deck is a decks use case; do not introduce a separate sharing module for visibility or copying.
- Verify access and persist the copy in one transaction. Save a new card, its meanings and their examples atomically. Re-check access after external calls before writing.
- Review history outlives deleted cards and decks: use nullable foreign keys with `SET NULL` and a stored historical ID rather than cascading their deletion.

## Foreign Content

- Foreign content: read-only, re-check visibility on every read, copy, and cache hit. Foreign DTO exposes navigation/copy ids + public learning content only — never author or author id, notes, tags, progress, scheduling state, statistics, settings.

## Learning State & Concurrency

- Expose public operations to read an owned card under `SELECT ... FOR UPDATE` and apply a calculated learning-state DTO. Only the decks repository writes `cards`; keep the lock until the caller's UoW exits. Decks never calls PracticeService.
- Practice locks the card through DecksService, computes SM2, then applies the result through DecksService in the same transaction as the accepted answer. Do not read state unlocked and later overwrite a concurrent update.
- New cards start with `EF=2.5`, `interval=0`, `repetitions=0`, `is_new=true` and both timestamps (`next_review_at`, `learned_at`) NULL. First success sets `learned_at`. Later failures preserve it.

## Content

- Card creation requires a word and at least one meaning with a nonblank definition. Each meaning accepts an omitted or empty examples list. Reads must also handle legacy cards with no meanings.
- Edit a definition in place via PATCH. Individual meanings cannot be deleted, even when a card has several. Deleting the whole card cascades to its meanings and examples.
- Edit examples in place via PATCH. Individual examples may be deleted down to zero. Deleting the last example preserves the meaning and returns an empty examples list on subsequent reads.
- Trim surrounding whitespace and preserve original case, diacritics and labels. Do not lemmatize. The PostgreSQL unique index on `(deck_id, lower(word))` enforces case-insensitive uniqueness. Return 409 on duplicates. Homonyms and meanings of one spelling share one card.
- Store meanings, their examples and provided dictionary sources in related tables, preserving ordering and meaning–example relationships. Never invent absent content. Preserve Markdown notes without rewriting.

## Visibility & Copying

- Both `UpdateDeckRequest` and `UpdateDeckInput` require at least one of `name` or `visibility`. Reject explicit nulls and unknown fields. Preserve omitted values.
- New decks are `private`. PATCH accepts `private` or `by_link`. Shared reads and cloning require a confirmed account and current `by_link` visibility. Links use the stable `deck_id` without a separate token. Switching to private closes access. Reopening restores the same link.
- Copy only words, meanings, examples and sources, never notes/tags/progress. Copied cards start new and unlearned. Copies are independent of later changes/deletion of the source or its owner.
- A copied deck is private. Require a name from the caller and return 409 on a duplicate name. The client can prefill the source name.
- Serialize the source visibility check with visibility changes and read a consistent content snapshot during copying. The database trigger closes active practice sessions with partial summaries when a deck is deleted. Keep the service dependency `practice → decks`.

## Planned Capabilities

- Tags belong to a deck. Enforce case-insensitive name uniqueness per deck and constrain assigned tags to the card’s deck in PostgreSQL.
- Progress reset restores the new-card state and preserves review history. Auxiliary exercises must leave progress unchanged.
- The visibility enum reserves `public` for future sharing. The catalog will list public decks only, with limit/offset pagination and case-insensitive name substring matching. Empty queries list all public decks. No matches return an empty list.
- Copying cards into an existing owned deck must preserve its visibility and reject duplicate words with 409.
