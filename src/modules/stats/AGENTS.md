# Stats Module Rules

Inherits the root AGENTS.md. Stats owns streaks, the review summary and the monthly activity calendar.
Use ConfirmedUserDep for the account ID and optional profile timezone. Only the stats
repository may read practice mappings for this projection. Filter both review and session
by owner and include only forward and reverse sessions. Keep deleted subjects in history.

One accepted answer of any grade makes its local day active, even in an unfinished session.
Use the original accepted_at for every review. Recompute history in the current IANA zone,
falling back to UTC without updating the profile. Return the effective zone and local today.
The current run ends today or yesterday. Keep the all-time record out of `GET /stats/streak`.
`GET /stats/summary` includes the longest run across all active dates, including the current
run. Count individual accepted answers since local Monday and since the first of the local
month. Stream the full history once for the summary, retaining counts per local day only.

For `GET /stats/streak`, stream reviews newest first. Stop only after older UTC instants
cannot fill the missing local day, allowing for clock changes across midnight. Close the
cursor on early exit.

Filter reviews in PostgreSQL and stream acceptance times in batches. Use Python ZoneInfo
for both today and distinct local dates, matching profile validation. Apply the exact
local month after conversion. Never persist an activity log or counters.
