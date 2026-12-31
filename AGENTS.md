# Backend Rules

Work from `backend/`. Import root is `src`.

## Setup & Commands

```bash
uv sync                      # sole package manager; commit uv.lock
uv run ruff check .
uv run ruff format --check .
uv run mypy --strict src
```

Run these commands for application code changes; report failures or commands that could not run. Documentation-only changes require a consistency review. Use only `uv`, never `pip` / `poetry` / `pipenv`; commit generated `uv.lock` changes, never hand-edit it. New dependencies require approval. FastAPI `Depends` is the DI mechanism; no DI containers, sync DB drivers, or alternate ORMs.

For local PostgreSQL tests, reuse the `slouka-test-postgres` container (`127.0.0.1:54032`, database `slouka_test`). Start that container if stopped. Apply migrations to the test database using `DB__DSN` only for the Alembic command. Set `TEST_DATABASE_DSN` for `make test` in the shell or in the local `.env`. The shell value takes precedence. Keep the container between runs.

For a full local `make test` run, also set `TEST_REDIS_DSN` to a dedicated test Redis instance (e.g. `redis://127.0.0.1:56379/0`). Use the Redis image from `.github/workflows/ci.yaml` and wait for `PONG`. Check pytest's skip summary. Missing test DSNs skip the corresponding integration tests locally.

Stack is fixed: Python 3.14, FastAPI, SQLAlchemy 2 async + asyncpg, Alembic, PostgreSQL 17, Redis, Taskiq + taskiq-redis, aiosmtplib, httpx, Pydantic v2, pydantic-settings, PyJWT, pwdlib[argon2].

```text
src/main.py            # lifespan; explicit router + handler registration
src/core/              # config, db, redis, uow, errors, http_errors, schemas, logging, middleware/, dependencies.py
src/modules/<name>/{router,service,dto,domain,errors,http_errors,repository,models,schemas,adapters,dependencies}.py
src/worker/            # bootstrap.py, broker.py, queue.py, tasks/
src/importer/          # offline dictionary compiler and CLI
migrations/
```

## Module Responsibilities

| Module | Owns | Local rules |
| --- | --- | --- |
| `users` | Accounts, credentials, onboarding and reminder settings | [users/AGENTS.md](src/modules/users/AGENTS.md) |
| `auth` | Authentication, devices, tokens, email confirmation and password reset | [auth/AGENTS.md](src/modules/auth/AGENTS.md) |
| `decks` | Decks/cards, stored learning state, link sharing and cloning | [decks/AGENTS.md](src/modules/decks/AGENTS.md) |
| `mail` | Email formatting, SMTP delivery and retries | [mail/AGENTS.md](src/modules/mail/AGENTS.md) |
| `practice` | Sessions, accepted answers and scheduling calculations | [practice/AGENTS.md](src/modules/practice/AGENTS.md) |
| `stats` | Current and best streaks, weekly/monthly review counts and activity calendar | [stats/AGENTS.md](src/modules/stats/AGENTS.md) |
| `dictionaries` | Unified dictionary records, morphology and publication | [dictionaries/AGENTS.md](src/modules/dictionaries/AGENTS.md) |
| `search` | Local word search and Verbum translation | [search/AGENTS.md](src/modules/search/AGENTS.md) |

Read the local rules of each module affected by a change, including cross-module workflows. The worker coordinates auth email delivery. It obtains a reservation through `AuthService` and passes the prepared message to `MailService` after the database scope closes.

### Planned Capabilities

Keep `settings`, `notifications` and `exercises` as future modules until needed. Profile settings currently live in `users`. Deck tags and progress reset are planned within `decks`.

`auth` already owns `devices` (authorization sessions). Future `notifications` owns `push_subscriptions` linked by `device_id`, plus delivery records. Keep push tokens, permission and push-disable state on the subscription. Notifications must verify account and device authorization through public auth operations before sending. Auth must never call notifications. Disabling push never revokes authorization.

Only review sessions count toward learning activity. Derive active days and streaks from accepted reviews and their session mode, using the acceptance time in the user’s timezone. Read learned status and difficulty from `cards`. Compute statistics on demand without an activity log, stored calendars or `user_stats`.

## Module Boundaries & Public Contracts

- Modules own business capabilities and invariants. Do not split by entity name or create unused modules. Discuss boundary changes before implementing them.
- `service.py` exposes the public service class with typed instance methods; helpers are private. Cross-module imports are limited to this interface, its DTOs and documented public exceptions from `errors.py`, with the projection exception below. HTTP routers and dependency providers may also import public FastAPI dependencies from another module’s `dependencies.py` for authentication and service assembly. Dictionary normalization and grammar decoding are public pure helpers. Keep service dependencies acyclic even when HTTP wiring runs in the opposite direction. Public exceptions are part of the service contract; callers may catch them to translate their meaning for the owning workflow. Routers and workers call the service owning the use case.
- Assemble service instances explicitly in module `dependencies.py` using FastAPI `Depends`, and in `worker/bootstrap.py` for workers. Inject collaborating service instances through constructors; services never import or invoke FastAPI dependency providers or construct collaborators inside business methods.
- Put service input/result DTOs in `dto.py` as Pydantic v2 models. Keep HTTP request/response schemas in `schemas.py`; routers translate them to/from service DTOs. Keep inbound and outbound types separate and create only types needed by existing operations. ORM instances may pass from the owning repository to its service internally; public service inputs/results never contain ORM instances or lazy collections. When converting ORM instances with `model_validate`, use `from_attributes=True` and explicitly load all required attributes first.
- Each cross-module use case has one explicit owner: the module responsible for the business outcome. Record the owner and dependency direction alongside the first implementation. The owner coordinates public operations; participants never call back into the owner. Keep inter-module application dependencies acyclic. If no existing module is a natural owner, discuss a dedicated workflow module or revised boundaries before introducing one; do not put orchestration in `core` or routers.
- Each table has one owning module. Only that module's repository performs application writes. Foreign keys across modules are allowed and use string table/column targets, without importing the target ORM class. A foreign key expresses database integrity, not an application dependency or permission to navigate foreign objects.
- Keep ORM `relationship()` navigation within a module by default. Cross-module references use scalar IDs and public service queries. `TYPE_CHECKING` imports and string relationship annotations still couple modules and are not a workaround for this boundary. Register all model mappings explicitly in the Alembic metadata aggregator.
- Exception for read-only cross-module queries: a repository implementing an explicit search, statistics, or reporting projection may import the required foreign ORM mappings and use JOINs/aggregates. Keep imports local to that repository's responsibility, return materialized projection data, and never mutate foreign objects or expose ORM results. This exception does not permit command workflows to bypass public services or ownership/visibility checks.

## UoW & Transactions

- Inject one shared `UnitOfWork` into the operation’s database-backed services. Translation and `MailService` run without a UoW. FastAPI uses the same cached `get_uow` dependency (no `use_cache=False`). Workers wire it explicitly. Services are operation-scoped, never global singletons. Store `self.uow`; obtain `self.uow.session` during method execution and pass it only to repositories.
- The router, authentication dependency, offline importer or worker must enter `async with uow` before any database-backed service call, including reads. Authentication dependencies close their read scope before returning the principal or account DTO. A router can then open a fresh scope on the same UoW. Construction before entry is allowed, but session access outside a context must fail. Only the boundary manages the context; services/repositories never open, commit, roll back, or close it. No manual commits, nested contexts/transactions, or concurrent use.
- Sequential contexts of the same UoW are allowed. Each creates a fresh session, commits on success, rolls back on body/commit failure, and always closes. Never reuse completed sessions/transactions. A failed stage stops the scenario; retries start a new operation/UoW. Earlier commits remain committed. Session factory: `expire_on_commit=False`, `autoflush=False`.
- External HTTP/API, SMTP, push, and broker publication run outside DB transactions. A subsequent context re-checks access and relevant state before writing. Redis cache/rate-limit calls are allowed but are not atomic with PostgreSQL. External side effects cannot be undone by DB rollback.
- Between stages pass only materialized DTOs/IDs. Build DB-backed service results and response DTOs before context exit; flush and explicitly load/refresh required generated values first, without lazy loading. `return` inside the context is allowed: commit must succeed before it returns.

Login uses one database stage.

```python
async with uow:
    result = await service.login(data.email, data.password)
    return TokenResponse(**result.model_dump())
```

Registration publishes the confirmation ID after commit. Publication failure leaves the reservation in the database.

```python
async with uow:
    confirmation_id = await service.register(CreateUserInput(**data.model_dump()))
await queue.enqueue(confirmation_id)
return DeliveryResponse()
```

For an external read between database stages, follow this pattern. The final stage must re-check access and state.

```python
async with uow:
    prepared = await service.prepare(data)

external_result = await service.fetch_external(prepared)

async with uow:
    result = await service.apply(prepared, external_result)
    return ResponseSchema(**result.model_dump())
```

## Code Conventions & Invariants

| File | Responsibility |
| --- | --- |
| `router.py` | Validate HTTP input, sequence service stages, map results to response schemas. |
| `service.py` | Orchestrate use cases and business decisions. |
| `dto.py` | Pydantic service input/result models. |
| `domain.py` | Pure business rules; time is an explicit parameter. |
| `errors.py` | Transport-independent exceptions forming the public service contract. |
| `http_errors.py` | HTTP handlers for public exceptions, wired by `main.py`. |
| `repository.py` | Typed async queries with `AsyncSession` as the first argument. |
| `models.py` | ORM mappings. |
| `schemas.py` | HTTP request/response models. |
| `adapters.py` | External-client Protocols and implementations. |
| `dependencies.py` | Dependency assembly for API handlers. |

- Routers contain no SQL or business decisions. Services never import transport. Domain code has no I/O, session, configuration, or clock access. Services depend on external-client `Protocol` interfaces unless the module rules explicitly allow concrete clients; clients are wired in composition roots.
- Absolute imports rooted at `src`; relative cross-module imports forbidden. `core` never imports `modules` (sole exception: the ORM metadata aggregator Alembic needs). Beyond module skeletons, create only files with real content; no speculative helpers or empty packages.
- Generate entity UUIDs as UUIDv7 in application code; never assign generated/trigger-maintained columns such as `updated_at`.
- Store event instants in UTC using `timestamptz`; derive local dates using the user's validated IANA timezone. Keep local reminder times and delivery dates distinct from instants.
- Store structured content in related PostgreSQL tables, not JSONB, arrays of answer options, or JSON encoded as text.
- `numeric` columns computed in `Decimal`; never binary `float`. No N+1 aggregates.
- Translate DB violations, never leak 500: `23505`→409, `23503` missing parent on write→404, `23503` NO ACTION blocking delete→409, `23514`→409 or 422 by meaning.
- REST/JSON under `/api/v1`, OpenAPI at `/api/v1/openapi.json` with declared response + error schemas. Use `"/"` for handlers at the root of a router prefix. Incompatible changes require a new API version. The approved pre-launch #2 cutover replaces search and synonyms with words in v1.
- Statuses: 401 authentication failure · 403 operation forbidden by account state · 404 object missing **or** no ownership right · 409 duplicate, event conflict, limit reached · 422 invalid input · 429 + `Retry-After` · 502/503 upstream. Never answer an existence question with 403.
- Filter ownership by `user_id` in SQL; reach children through their parent. Trust forwarded IP only for configured trusted proxies. Own lists: `limit`/`offset` in, `{items, total, limit, offset}` out. Never silently ignore an accepted parameter — apply it or reject.
- External clients are created and closed by the lifecycle of the process using them, with explicit timeouts and bounded retries. FastAPI manages API resources in lifespan; a separately launched worker manages its resources in its own startup/shutdown. If a queue consumer is embedded in the API process, lifespan manages its start/stop and resource cleanup. Upstream bodies pass a dedicated external Pydantic schema before parsing; failure or parse error is an error, never an empty result; missing data never invented. Upstream outage must not break unrelated modules.
- Redis middleware checks IP limits before authentication, validation and cache access. Both GET word routes share a dedicated IP budget. In `src/modules/search/dependencies.py` check their shared account budget using the confirmed account ID across IPs before reading the dictionary or cache. Hits count. Account denial leaves the earlier IP charge in place. Other metered routes share the general IP budget and any applicable route IP budget. GET and HEAD on `/api/v1/docs` and `/api/v1/openapi.json` are exempt. Auth dependencies check email or email–IP budgets after body validation. See `RateLimitConfig` in `src/core/config.py`, `src/core/middleware/rate_limit.py` and `src/modules/auth/rate_limit.py`.
- Worker deps assembled explicitly in `worker/bootstrap.py`. Delivery state keyed so a rerun creates no new logical unit; failure never marked sent; one unit's failure doesn't abort the batch; periodic cleanup respects retention and answer idempotency.
- pydantic-settings with `env_nested_delimiter="__"`, cached `get_settings()` for the API and `get_worker_settings()` for the worker; the migrator reads DB settings only. Structured logging with propagated request id.

## Error Handling

- Define module errors in `errors.py` as `ApplicationError` subclasses with an `Error` suffix. They are part of the public service contract; document them on service methods. Carry semantic data only, with no HTTP imports, statuses, headers, or response text.
- Define named HTTP handlers and the `EXCEPTION_HANDLERS` dictionary in the owning module's `http_errors.py`. Register each exception only in its owning module. Combine the dictionaries in `main.py` and pass them to `FastAPI(exception_handlers=...)`. Services and workers never import HTTP handlers. Use `fastapi.status` constants for HTTP statuses in handlers and routers.
- The HTTP error middleware calls the same handlers for expected exceptions from lower middleware and for unexpected failures. Keep CORS and request-ID middleware outside it so their headers are applied to error responses. Register the internal error handler for `Exception` as the outer server fallback.
- Return safe public text and the protocol headers required by the error. Do not expose exception messages, submitted values, or raw validation details in responses. Preserve FastAPI request validation and handle `RequestValidationError` as a safe `422` with `ErrorResponse`. Unhandled exceptions get a safe `500`. Declare expected HTTP errors in each operation's OpenAPI responses using `ErrorResponse`.
- Routers need no error-handling `try/except`. Services catch errors only for recovery or workflow-specific translation; workers apply their own failure/retry policy.
- Translate known DB violations around repository `flush()` using SQLSTATE and constraint identity. UoW rolls back/closes; it knows no module semantics. Deferred constraints need explicit commit-time translation when introduced; unknown DB failures are not business conflicts.

## Boundaries & Safety

**Always**

- Secrets from environment only; read them via `src/core/config.py`.
- API and worker require distinct random `AUTH__JWT_SECRET` and `AUTH__CONFIRMATION_SECRET` values, each at least 32 characters. Keep validation errors free of secret values.
- Store personal data required by a feature in its intended tables, including account email and necessary profile data.
- Use static `LogEvent` messages for application logs and pass only safe structured fields explicitly allowed by `JsonFormatter` in `src/core/logging.py`.

**Ask first**

- New dependency; changing API version prefix or a response contract incompatibly; auth TTLs or device limit; deletion/retention semantics; any migration that drops or rewrites data.

**Never**

- Hardcode a secret default in code, or edit `.env`.
- Log plaintext credentials, tokens, or personal data; persist plaintext passwords or tokens.
- Bypass a DB constraint from application code.
- Generic CRUD base repositories.
- Bare `# type: ignore`, `Any` escaping, or untyped defs (mypy strict).

## Migrations

- Pass URL-encoded credentials in `DB__DSN` and Compose’s `DB__CONTAINER_DSN`. Keep the raw password in `DB__PASSWORD`. Escape `%` as `%%` only when passing the URL to Alembic’s `set_main_option` so SQLAlchemy receives the original DSN.

- Every database schema change uses Alembic, including indexes, constraints, functions, and triggers. Python-only changes need no migration. Keep mappings and DB schema aligned, including composite unique keys referenced by foreign keys. Never edit migrations already applied elsewhere.
- For schema/migration changes, run the following cycle against a dedicated disposable database, never production or a shared development database:

```bash
uv run alembic upgrade head
uv run alembic downgrade -1
uv run alembic upgrade head
uv run alembic check
```

## Workflow Rules

- Before finishing any change, review the root and affected modules' `AGENTS.md` files for outdated or missing guidance. If updates are needed, tell the user which files should change and why, summarize the proposed edits, and ask for explicit approval. Only create or edit `AGENTS.md` files after the user approves those changes.
- Follow Conventional Commits for every commit message. Always create commits with `git commit -s` to add the `Signed-off-by` trailer.
- Do not report completion with lint/type failures outstanding.
- Where these rules conflict with observed code, stop and ask — do not silently pick a side.

## HTTP telemetry

- Generate a fresh server-owned nonzero random 128-bit ID encoded as 32 hexadecimal characters on public HTTP ingress. Ignore caller-supplied X-Request-ID and tracing context. Use the same value for the response X-Request-ID, structured request_id and any exported trace_id, including early errors. Keep ID generation independent of sampling and export.
- Record HTTP metrics for every request when telemetry is enabled, independently of trace sampling. Use route templates and bounded labels. Never attach identifiers to metric labels or export raw URLs, parameters, IPs, credentials, personal data, exception text or Redis keys. Instrument stages explicitly with safe attributes.
- HTTP middleware owns request counts, duration, concurrency and safe access logs. Record semantic events at the decision point through telemetry helpers. RateLimiter reports each exhausted budget independently of the HTTP status count.
