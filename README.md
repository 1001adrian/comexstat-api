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
  net-kg metrics) with typed parsing into domain value objects. The CLI is dry-run
  only for now — it fetches, parses and summarizes rows without writing anything:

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
  resolved.
- Collector persistence: `--write --writer-email <email>` stores the collected
  slice in `trade_records`, replacing the whole slice (flow + period range +
  NCM filter when given) in a single transaction, so rows removed by an MDIC
  revision disappear instead of lingering. An empty response never deletes
  stored rows, duplicate dimension keys in one response are aggregated by
  summing FOB and weight, and a row outside the requested slice aborts the
  write before any delete. Writing requires an existing user with write
  permission, the same rule as the HTTP API; dry-run stays the default.
  Verified live on 2026-12-29: the 120 honey-export rows were stored,
  recollecting the same slice deleted 120 and inserted 120 with no
  duplicates, and an empty query left the 120 stored rows untouched.
- Pytest suite and GitHub Actions CI running ruff + tests on every push.

## Roadmap

1. Scheduled collector runs with retry on rate limits and server errors.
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
- The collector writes as an existing user with write permission instead of
  bypassing the access model with a system account, keeping one rule for who
  may write trade records.
