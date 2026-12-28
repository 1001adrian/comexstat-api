# Comexstat API

Study project for Brazilian foreign-trade data, built around the
[Comexstat](https://comexstat.mdic.gov.br/) open-data API from Brazil's Ministry of
Development, Industry, Trade and Services (MDIC).

> Honest context: this is a teaching/study project started on 2026-12-28, built with
> AI assistance and reviewed by Adrian. It has no clients and is not running in
> production. Commit dates are real; the project grows in small daily steps.

## What exists today (day 1)

- FastAPI application with structured JSON request logs (request id, method, path,
  status, duration).
- PostgreSQL persistence through SQLAlchemy 2 + psycopg 3, orchestrated with
  Docker Compose (api + db, with a database healthcheck).
- JWT authentication: register, login and `GET /auth/me`. Passwords are hashed with
  PBKDF2-HMAC-SHA256 from the standard library.
- Initial trade-record model (flow, year/month, NCM code, country, Brazilian UF,
  FOB value in USD cents, net weight in kg) with domain value objects validating
  each dimension and a unique constraint across dimensions.
- `GET /health` reporting database reachability.
- Pytest suite and GitHub Actions CI running ruff + tests on every push.

## Roadmap

1. Scheduled collector for the Comexstat API (next step).
2. Alembic migrations instead of `create_all` on startup.
3. Aggregation endpoints (by NCM, country, state and period).
4. Public deploy with HTTPS.

## Running with Docker

```bash
docker compose up --build
curl http://localhost:8000/health
```

Interactive docs at <http://localhost:8000/docs>.

## Running locally

```bash
python -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
docker compose up db
.venv/bin/uvicorn app.main:app --reload
```

Configuration comes from `DATABASE_URL` and `JWT_SECRET` (see `.env.example`).
The default secret is for local development only.

## Tests

```bash
.venv/bin/pytest -q
.venv/bin/ruff check .
```

Tests run against in-memory SQLite through SQLAlchemy, which keeps CI fast and
hermetic; the application itself targets PostgreSQL via Docker Compose. The models
use portable column types so the same schema works on both.

## Design notes

- Small domain value objects (`NcmCode`, `YearMonth`, `BrazilianState`,
  `CountryCode`, `EmailAddress`) validate invariants at construction, following
  Object Calisthenics and DDD where they fit without forcing it.
- Money is stored as integer USD cents, never as float.
- No comments in code; names carry the intent.
