# Practice Module Rules

Inherits the root AGENTS.md. Public interface: `PracticeService`; DTOs: `dto.py`;
documented public exceptions: `errors.py`. HTTP handlers belong in `http_errors.py`
and are registered in `main.py`, never imported by services or workers.

## Ownership & Atomicity

- Own sessions, accepted answers, scheduling calculations and session summaries. Deck/card content and stored learning state belong to decks; use DecksService for reads, locking and updates.
- Accept the review and apply its learning-state update through DecksService in one transaction. Lock the card through DecksService before reading its current state, calculate SM2 locally, then apply the result through DecksService. Redelivery preserves the original acceptance time.
- An unconfirmed account receives 403 on learning routes. Missing or inaccessible learning objects return 404.

## Event Idempotency & History

- Idempotency: client event ids immutable, unique per account in DB. Same id + same payload → return the stored result of that accepted answer, not the card's current state; write nothing. Same id + different payload → 409. Acceptance time and derived state are fixed at first acceptance; client timestamps and redelivery never change them. Concurrent events on one row serialize in server order. Event referencing a deleted object → 404, writes nothing; already-accepted events stay recognizable. A finished session is never resumed; late events still update its summary.
- Deletion is deliberate: accepted answers outlive their subjects → nullable FK + `SET NULL` + stored historical id, not cascades.

## Scheduling

- `domain.py` scheduling, pure function of prior state + grade + acceptance time. Grades 1, 2, 4, 5 (3 intentionally absent; anything else 422); success = 4 or 5. Below threshold: `repetitions=0`, `interval=1`. Else `repetitions++`; first success 1 day, second 6, then `interval = min(365, (prev_interval * old_EF).to_integral_value(rounding=ROUND_HALF_UP))` — `round()` is banker's and forbidden; never mix `Decimal` and `float` in one expression. Every grade: `EF = max(1.3, old_EF + 0.1 - (5 - q) * (0.08 + (5 - q) * 0.02))` with `old_EF`. Use the same capped interval for storage and `next_review_at = accepted_at + interval * 24h`. The cap leaves EF and repetition updates unchanged. Clear "new" on any first grade; set `learned_at` on first success after creation. Later failures preserve it.

## Session Composition & Answers

- Start with `deck_id` and `mode`. Verify ownership before selecting cards. Select due cards by next_review_at/id, then new cards by created_at/id: at most 20 total and 10 new, without repeats. New-only selections are valid; an empty selection returns 204 and creates no session.
- Forward and reverse are session modes with shared card progress, grade scale and limits. Record the mode once per session and persist ordered membership. Multiple open sessions may contain the same card. Serialize updates to its shared progress.
- Check ownership and membership using `session_card_id` within the requested session. The session supplies the mode. A second event ID for an answered item returns 409. Looking at a card without an accepted grade is not a review or activity. Changes from another device do not invalidate an otherwise valid answer; apply it to current locked state.
- Deleting a deck finishes its active sessions with partial summaries. Finished sessions never resume; valid late answers update their original summary. Persist historical card IDs and each answer's resulting state so retries remain recognizable after deletion and subsequent reviews.

The stats repository reads accepted reviews, session membership and modes directly for its read-only projection. Practice never calls stats or updates streak counters.

## Planned Capabilities

- Once decks supports tags, filter by selected deck tags before applying session limits.
- Progress reset belongs to decks. Preserve history and set `learned_at` on the first success after reset. Auxiliary exercises must leave scheduling, new status and `learned_at` unchanged.
