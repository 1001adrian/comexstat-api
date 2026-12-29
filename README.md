# Comexstat API

Study project for Brazilian foreign-trade data, built around the
[Comexstat](https://comexstat.mdic.gov.br/) open-data API from Brazil's Ministry of
Development, Industry, Trade and Services (MDIC).

> Honest context: this is a teaching/study project started on 2026-12-28, built with
> AI assistance and reviewed by Adrian. It has no clients and is not running in
> production. Commit dates are real; the project grows in small daily steps.

## What exists today (day 3)

- FastAPI application with structured JSON request logs (request id, method, path,
  status, duration).
- PostgreSQL persistence through SQLAlchemy 2 + psycopg 3, orchestrated with
  Docker Compose (api + db, with a database healthcheck). Schema changes go
  through Alembic migrations; the application never creates tables on startup.
- JWT authentication: register, login and `GET /auth/me`. Passwords are hashed with
  PBKDF2-HMAC-SHA256 from the standard library.
- Initial trade-record model (flow, year/month, NCM code, country, Brazilian UF,
  FOB value in USD cents, net weight in kg) with domain value objects validating
  each dimension and a unique constraint across dimensions.
- `GET /health` reporting database reachability.
- Comexstat collector foundation: a standard-library HTTP client for the official
  `POST /general` query (monthly rows detailed by NCM, country and state, FOB and
  net-kg metrics) with typed parsing into domain value objects. Each execution
  covers exactly one month (`--from` must equal `--to`) and exactly one NCM code
  (`--ncm` is required, once); collecting more means looping in the scheduler.
  The CLI is dry-run by default — it fetches, parses and summarizes rows without
  writing anything:

  ```bash
  .venv/bin/python -m app.collect --flow export --from 2026-09 --to 2026-09 --ncm 04090000
  ```

  Verified live on 2026-12-28 against the MDIC API (120 honey-export rows for
  2026-09). The API returns country and state as Portuguese labels, not codes.
  Since 2026-12-29 the collector resolves every state label to its UF (or
  Comexstat special) code using the official `/tables/uf` label table, and fails
  loudly on an unknown label instead of guessing; the dry-run sample shows the
  resolved `state_code`. Later the same day it also started resolving every
  country label to its ISO alpha-3 code at collection time, through the
  official `/tables/countries` table and each country's `coPaisIsoa3` detail
  (cached per client, unknown labels fail loudly instead of being guessed);
  verified live again on the same 120 honey-export rows, all countries
  resolved. A special entry without an alpha-3 code (such as an
  "a designar" bucket) aborts the collection instead of getting an invented
  code, a repeated label in the official table aborts it too, and the country
  id is validated as digits only before it goes into a URL.
- Collector persistence: `--write --writer-email <email>` stores the collected
  slice in `trade_records`, replacing the whole slice (flow + the single month
  + the single NCM code) in a single transaction, so rows removed by an MDIC
  revision disappear instead of lingering. An empty response never deletes
  stored rows, and because an execution covers one month and one NCM, a partial
  response cannot delete another month or NCM either. A duplicate dimension key
  in one response aborts the write before any delete instead of being summed —
  the query already groups by NCM, country and state, so a repetition (including
  two country labels resolving to the same alpha-3) signals something wrong and
  summing would hide it. A row outside the requested slice also aborts before
  any delete. The collector owns its slice: there is no origin column, so
  recollecting a slice also deletes records created through `POST /trade-records`
  inside that same slice; the POST stays for manual entry outside collected
  slices. Writing requires an existing user with write permission, the same
  rule as the HTTP API; dry-run stays the default.
  Verified live on 2026-12-29: the 120 honey-export rows were stored,
  recollecting the same slice deleted 120 and inserted 120 with no
  duplicates, and an empty query left the 120 stored rows untouched.
- Collector resilience: every Comexstat HTTP request (the query and the country
  table lookups) retries up to 3 attempts on HTTP 429, HTTP 5xx and transient
  network failures (including a response cut mid-body, observed live against
  the MDIC API on 2026-12-29), with exponential backoff (1s, then 2s) and the server's
  `Retry-After` seconds honored when present; any single wait is capped at 60s
  so a scheduled run cannot hang on an absurd header. Other 4xx responses and
  malformed bodies fail immediately instead of being retried. Requests also
  ask for `Accept-Encoding: gzip` and decompress the body: observed live on
  2026-12-29, the MDIC API cut uncompressed chunked responses mid-body for
  this client while the gzipped response arrived whole (the same 120
  honey-export rows), so gzip is both smaller and, in practice, more
  reliable here.
- Pytest suite and GitHub Actions CI running ruff + tests on every push.

## Roadmap

1. Scheduled collector runs looping over months and NCM codes.
2. Aggregation endpoints (by NCM, country, state and period).
3. Rate limiting on the authentication endpoints.
4. Public deploy with HTTPS.

## Running with Docker

```bash
python3 -c "import secrets; print('JWT_SECRET=' + secrets.token_hex(32))" > .env
docker compose up --build
curl http://localhost:8000/health
```

The api container runs `alembic upgrade head` before starting uvicorn, so the
schema is migrated on every deploy. Interactive docs at
<http://localhost:8000/docs>.

A database created before Alembic was introduced (by the old `create_all`
startup) already has the initial schema: mark it instead of recreating it with
`alembic stamp head`.

## Access model

Trade data is public, so every authenticated user can read every record. Writing is
restricted: new accounts are read-only, and write permission is granted from the
server's command line.

```bash
docker compose exec api python -m app.grant_writer you@example.com
```

## Running locally

```bash
python -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
docker compose up -d db
set -a && . ./.env && set +a
.venv/bin/alembic upgrade head
.venv/bin/uvicorn app.main:create_app --factory --reload
```

Configuration comes from `DATABASE_URL` and `JWT_SECRET` (see `.env.example`).
`JWT_SECRET` is required, must have at least 32 bytes and has no default: the
application refuses to start without it.

## Tests

```bash
docker compose up -d db
docker compose exec db createdb -U comexstat comexstat_test
.venv/bin/pytest -q
.venv/bin/ruff check .
```

Tests run against PostgreSQL, the same engine the application targets. They drop
every table and rebuild the schema by running the Alembic migrations, so they only
accept a database whose name ends in `_test` (override with `TEST_DATABASE_URL`).
A dedicated test also runs `alembic check`, failing if the models drift from the
migrations.

## Design notes

- Small domain value objects (`NcmCode`, `YearMonth`, `BrazilianState`,
  `CountryCode`, `EmailAddress`) validate invariants at construction, following
  Object Calisthenics and DDD where they fit without forcing it.
- Money is stored as integer USD cents, never as float.
- No comments in code; names carry the intent.
- Collection replaces the whole slice instead of upserting row by row, because
  the MDIC revises published months: upsert alone would keep rows a revision
  removed. The delete and the inserts share one transaction, so a failed
  write leaves the previous slice intact. An empty response is treated as a
  suspect answer, not as proof the slice became empty, and deletes nothing.
- One execution covers exactly one month and one NCM code, because the
  empty-response guard only protects the response as a whole: asking for two
  months (or two NCM codes) and getting only one back would delete the other
  as if a revision had removed it. Forcing the smallest slice makes the guard
  protect every slice, and the scheduler loops over months and NCM codes.
- A duplicate dimension key in one response aborts instead of being summed,
  because the query already groups by NCM, country and state: a repetition —
  including two country labels resolving to the same alpha-3 — means the data
  is not what the query promised, and a silently summed total would be wrong
  without any warning.
- The collector owns its slice. Records carry no origin column, so recollecting
  a slice deletes `POST /trade-records` entries inside it too; that is accepted
  and documented for this study project instead of removing the POST, which
  still serves manual entry outside collected slices.
- Special country entries without an ISO alpha-3 code abort the collection:
  inventing a code would corrupt totals just as silently as summing a
  duplicate, so the slice fails loudly and a human decides.
- The collector writes as an existing user with write permission instead of
  bypassing the access model with a system account, keeping one rule for who
  may write trade records.
- Retries cover only failures that can plausibly succeed unchanged — rate
  limits, server errors and transient network failures. A 4xx other than 429
  means the request itself is wrong and a malformed body means the contract
  changed; repeating either would only delay the loud failure. `Retry-After`
  is honored in its delta-seconds form and capped at 60s; the HTTP-date form
  falls back to exponential backoff rather than trusting clock arithmetic.
