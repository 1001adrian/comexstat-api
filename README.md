# Comexstat API

Study project for Brazilian foreign-trade data, built around the
[Comexstat](https://comexstat.mdic.gov.br/) open-data API from Brazil's Ministry of
Development, Industry, Trade and Services (MDIC).

> Honest context: this is a teaching/study project started on 2026-12-28, built with
> AI assistance and reviewed by Adrian. It has no clients and is not running in
> production. Commit dates are real; the project grows in small daily steps.

## What exists today (day 6)

- FastAPI application with structured JSON request logs (request id, method, path,
  status, duration).
- PostgreSQL persistence through SQLAlchemy 2 + psycopg 3, orchestrated with
  Docker Compose (api + db, with a database healthcheck). Schema changes go
  through Alembic migrations; the application never creates tables on startup.
- JWT authentication: register, login and `GET /auth/me`. Passwords are hashed with
  PBKDF2-HMAC-SHA256 from the standard library.
- Rate limiting on the authentication endpoints (added 2026-12-31): an in-memory
  sliding-window limiter returns `429` with a `Retry-After` header once a budget is
  spent. Login attempts are capped per account and client address (5 per 15 minutes
  by default; a successful login clears that account's failures) and per client
  address across accounts (30 per 15 minutes); registrations are capped per client
  address (10 per hour). Every limit is tunable through the environment (see
  `.env.example`). Honest limits: the counters live in the process memory, so they
  reset on restart and are not shared between replicas — fine for the single
  instance this study project runs, not a distributed limiter. Memory stays
  bounded two ways: at most 10,000 keys are tracked (the oldest is evicted
  under capacity pressure) and a sweep at most once a minute discards keys
  whose window has fully expired, so addresses that never return do not pile
  up until the cap forces them out. The client address
  is the one the server sees (`request.client`); `X-Forwarded-For` is only honored
  from proxies listed in `FORWARDED_ALLOW_IPS` (localhost only by default), so
  behind a reverse proxy that setting decides whether addresses are per-visitor
  or shared.
- Bot protection (added 2027-01-01), in three layers, because no single one
  stops a bot that imitates a browser: `GET /robots.txt` disallows every
  crawler (well-behaved ones obey; the rest ignore it); requests whose
  `User-Agent` names a known vulnerability scanner (sqlmap, nikto, nmap,
  nuclei, gobuster and similar) get `403` before routing or authentication,
  without spending the rate-limit budget — trivially spoofed by changing the
  header, so this only cuts scanner noise, and legitimate API clients such as
  curl or httpx are deliberately not on the list. The scanner block can be
  switched off with `BLOCK_SCANNER_USER_AGENTS=false`, because an authorized
  vulnerability scan would otherwise be refused by the very check it is meant
  to exercise; and a global per-address
  rate limit (300 requests per minute by default, tunable through
  `GLOBAL_IP_MAX_REQUESTS`/`GLOBAL_IP_WINDOW_SECONDS`) now caps every route,
  not only authentication, returning `429` with `Retry-After`. That 300 is
  an initial guess — five requests per second — chosen before any real
  traffic exists, not a measured capacity: nothing is deployed yet, so
  there is no usage data to calibrate against, and the honest move is to
  revisit it once the deploy produces real numbers instead of presenting
  it as tuned. Authenticated
  requests additionally spend a per-user budget (also 300 per minute by
  default, the same uncalibrated starting point, tunable through
  `AUTHENTICATED_USER_MAX_REQUESTS`/
  `AUTHENTICATED_USER_WINDOW_SECONDS`), so one account cannot multiply its
  allowance by rotating addresses; it does not solve the opposite case,
  where many legitimate users behind one NAT still share the per-address
  cap. `/health` and
  `/robots.txt` are exempt from the global cap so platform health checks and
  crawlers reading the rules are never throttled into a false outage. The
  real barrier remains authentication: without a valid token a bot reads
  nothing. A platform-level bot filter (for example Cloudflare in front of
  the deploy) would be stronger than anything in-process and can be added
  when the host is chosen.
- Initial trade-record model (flow, year/month, NCM code, country, Brazilian UF,
  FOB value in USD cents, net weight in kg) with domain value objects validating
  each dimension and a unique constraint across dimensions.
- `GET /health` reporting database reachability. The probe result is cached
  for five seconds, because the route is exempt from the global rate limit
  (platform health checks must not be throttled into a false outage) and an
  uncached `SELECT 1` per hit would make it a cheap way to churn the
  connection pool; the trade-off is that a database outage or recovery shows
  up at most five seconds late.
- Comexstat collector foundation: a standard-library HTTP client for the official
  `POST /general` query (monthly rows detailed by NCM, country and state, FOB and
  net-kg metrics) with typed parsing into domain value objects. Each slice
  covers exactly one month and exactly one NCM code; since 2026-12-30 the CLI
  loops over a month range (`--from` to `--to`) and repeated `--ncm` codes,
  one slice at a time (see the batch bullet below). The CLI is dry-run by
  default — it fetches, parses and summarizes rows without writing anything:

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
  the MDIC API on 2026-12-29), TLS failures and bodies that arrive truncated
  (gzip or JSON that does not decode), with exponential backoff (1s, then 2s)
  and the server's `Retry-After` seconds honored when present; a
  `Retry-After` above 60s gives up instead of returning before the server
  asked, so a scheduled run cannot hang on an absurd header or hammer a
  server that asked for a long pause. Other 4xx responses fail immediately
  instead of being retried. Requests also ask for `Accept-Encoding: gzip`
  and decompress the body: observed once live on 2026-12-29, the MDIC API
  cut an uncompressed chunked response mid-body for this client while the
  gzipped response arrived whole (the same 120 honey-export rows). That is
  one observation, not a proven fix — the coffee slice still failed with
  gzip on 2026-12-30 and only passed when rerun alone later that day
  (236 rows, 4,100-byte gzip body, no exception), which points to
  instability rather than a slice that always fails.
- Collector batches: one run covers a month range crossed with several NCM
  codes, expanding into single-month, single-NCM slices collected month by
  month, each stored in its own transaction, so the slice guards above hold
  unchanged inside a batch. Slices run sequentially through one client (the
  country-code cache is shared across the batch) with a polite pause between
  them (`--pause-seconds`, 1s by default), and one run is capped at 120
  slices — a year of ten NCM codes — so a scheduled job stays bounded and a
  bigger backfill is split into several runs. A repeated `--ncm` code is
  rejected before any request instead of collecting the same slice twice.
  A failed slice (API error after retries, unknown label, duplicate key,
  storage conflict) does not stop the others: the summary JSON reports every
  slice and the totals, and the run exits non-zero if any slice failed.
  Infrastructure failures are different — the database being down or the
  writer permission being revoked mid-batch would fail every remaining
  slice the same way, so the batch aborts there instead of burning API
  requests, but it still prints the partial summary (planned slices,
  attempted slices, what was already stored) and exits non-zero; no
  traceback, no lost summary. Rerunning does not skip what already
  succeeded: the batch keeps no state, so it recollects every slice in the
  range. That is safe because recollecting a slice replaces it
  idempotently, but it is not free — it repeats the API requests. The writer permission is checked once, before the
  first request, so a misconfigured scheduled run fails fast instead of
  after collecting. `--sample` is opt-in (0 by default) so scheduled batch
  logs stay compact. Verified live on 2026-12-30 against the MDIC API in
  dry-run: a 2-month x 2-NCM batch (honey and coffee exports, 2026-08 to
  2026-09) collected 135, 120 and 214 rows in three slices while the fourth
  (coffee, 2026-08) failed with the server closing the connection even
  after the built-in retries; the other slices were unaffected and the run
  exited 1 reporting the failure.
- Scheduled collection (added 2027-01-01): `python -m app.collect_scheduled`
  collects a moving window instead of an explicit range — the last
  `COLLECT_MONTHS` closed months (3 by default), ending `COLLECT_LAG_MONTHS`
  before the current month (1 by default, so an unfinished month is never
  collected), for the comma-separated NCM codes in `COLLECT_NCM_CODES`
  (required; there is no default list to silently collect the wrong thing)
  and the flows in `COLLECT_FLOWS` (`export,import` by default). Every run
  recollects the whole window: each slice replaces the stored one, so MDIC
  revisions of recent months are picked up with no state to keep, at the
  cost of repeating the requests. A month the MDIC has not published yet
  returns empty and, per the empty-response guard, deletes nothing, so
  running before publication is harmless and the next run fills it in.
  Dry-run by default; `--write` stores as the writer named by
  `--writer-email` or `COLLECT_WRITER_EMAIL`, checked once before the first
  request. A failed slice does not stop the other flow, an infrastructure
  failure aborts with the partial summary, and any failure exits non-zero
  so the scheduler surfaces it. On the deploy host it is one cron line (or
  a systemd timer) inside the api container, for example weekly:

  ```bash
  docker compose exec -T api python -m app.collect_scheduled --write
  ```

  Nothing runs it yet: there is no host until the deploy below happens, so
  this is ready to enable, not a running schedule. Verified live on
  2027-01-01 in dry-run against the MDIC API with the defaults and the
  honey NCM: window 2026-10 to 2026-12, 127 and 118 export rows for
  October and November, December empty (not yet published on January 1st),
  imports empty, exit 0.
- Aggregation endpoint: `GET /trade-records/aggregates?group_by=country`
  groups stored records by one dimension — `ncm`, `country`, `state` or
  `period` (year + month) — and returns, per group, the record count and the
  summed FOB value in USD cents and net weight in kg; the grouped dimension
  fields are filled and the other dimension fields are `null`. Optional filters
  (`flow`, `year`, `month`, `ncm_code`, `country_code`, `state_code`) narrow
  the groups, groups come ordered by total FOB descending with the group key
  as tie-breaker, and `limit`/`offset` paginate with the same bounds as the
  record list. Reading aggregates needs authentication, like the record list,
  and read-only accounts can use it:

  ```bash
  curl -H "Authorization: Bearer <token>" \
    "http://localhost:8000/trade-records/aggregates?group_by=country&flow=export&year=2026&month=9&ncm_code=04090000"
  ```
- Deploy-ready container (added 2026-12-31): uvicorn listens on the `PORT`
  environment variable when the hosting platform injects one (8000 by
  default, so Docker Compose is unchanged), and a provider-style
  `DATABASE_URL` (`postgres://` or bare `postgresql://`, as managed Postgres
  add-ons hand out) is normalized to the installed psycopg 3 driver
  (`postgresql+psycopg://`) everywhere it is read — application settings,
  Alembic migrations, collector and writer grant. SQLAlchemy no longer
  accepts the `postgres://` scheme and psycopg 2 is not installed, so
  without this the first deploy would fail at startup on exactly the URL
  the provider gives. The public deploy itself still waits on choosing
  where to host it; nothing is running in production yet. Since
  2027-01-01 the container also passes uvicorn `--proxy-headers` with
  `--forwarded-allow-ips` taken from `FORWARDED_ALLOW_IPS` (localhost only
  by default): behind the hosting platform's HTTPS proxy, set it to that
  proxy's addresses or networks — or `*` only when the platform proxy is
  the sole way in — so the rate limiter sees the per-visitor address
  instead of bucketing everyone under the proxy's address, and the request
  scheme is the public `https`. Trusting everyone while the container is
  directly reachable would let visitors spoof `X-Forwarded-For` and evade
  the per-IP limits, which is why the default trusts nobody off-host.
  Responses served over https carry `Strict-Transport-Security`
  (`max-age=31536000; includeSubDomains`, no preload); plain-http responses
  do not, so local development is unaffected. Verified live locally on
  2027-01-01 against uvicorn with the container's flags: with a trusted
  proxy, a forwarded https request got the HSTS header and registrations
  were rate-limited per forwarded address; with an untrusted peer, the
  forwarded headers were ignored entirely (no HSTS, one shared bucket).
- Pytest suite and GitHub Actions CI running ruff + tests on every push.

## Roadmap

Order set on 2026-12-30 after external review: failure handling first
(done the same day — retry of truncated bodies and TLS failures, batch
abort with partial summary on infrastructure failure, slice-total
cross-check), then rate limiting on the authentication endpoints (done
2026-12-31), then:

1. Public deploy with HTTPS. The container side is ready (injected `PORT`
   and provider-style `DATABASE_URL` handled since 2026-12-31,
   trusted-proxy forwarding and HSTS since 2027-01-01, the scheduled
   collection ready to enable on the host the same day, and the
   production Compose override with Caddy below since 2027-01-02); what
   remains is provisioning the host and pointing a domain at it.

Aggregation was already delivered on 2026-12-30 before this ordering was
set; a working public address is worth more than another endpoint, so
nothing new jumps ahead of the deploy.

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

## Running in production (prepared 2027-01-02, not deployed yet)

`docker-compose.prod.yml` layers on top of the development file for a
single small VM: Caddy terminates HTTPS with an automatically issued
Let's Encrypt certificate for `DOMAIN` and is the only publicly
reachable service (80/443); the api binds to loopback only and the
database publishes no port at all. `POSTGRES_PASSWORD`, `JWT_SECRET`
and `DOMAIN` are required interpolation variables, so Compose refuses
to start instead of falling back to the development defaults in the
base file. The Compose network is pinned to `172.28.0.0/16` and
`FORWARDED_ALLOW_IPS` trusts exactly that subnet, because Caddy is the
only way in and its address inside the network is not fixed; trusting
`*` would also work here but would silently keep trusting everyone if
the api port were ever published again. Services restart
`unless-stopped`, container logs rotate at 10 MB x 3, the api has a
`/health` healthcheck, and the `COLLECT_*` settings pass through to
the api container so the scheduled collection can run there. Tests pin
these properties (loopback-only api, no database port, required
secrets, trusted subnet matching the network, certificate volumes),
but the stack has not run on a real host yet: there is no host or
domain until the deploy itself happens.

On the host, with DNS for the domain already pointing at it and ports
80/443 open:

```bash
cat > .env <<EOF
DOMAIN=api.example.com
POSTGRES_PASSWORD=$(openssl rand -hex 32)
JWT_SECRET=$(openssl rand -hex 32)
COLLECT_NCM_CODES=04090000
COLLECT_WRITER_EMAIL=you@example.com
EOF
chmod 600 .env
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
curl https://api.example.com/health
```

The database password goes into a URL, so generate it hex (as above)
instead of using characters that would need URL-encoding. Then
register the writer account through the API, grant it write
permission (see Access model), and add the weekly collection cron
with both `-f` flags so it targets the production stack.

## Access model

Trade data is public, so every authenticated user can read every record. The
HTTP API has no write endpoint at all: the collector is the only writer, it
writes as an existing user, and that write permission is granted from the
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

Configuration comes from `DATABASE_URL` and `JWT_SECRET` (see `.env.example`),
plus the optional rate-limit and `FORWARDED_ALLOW_IPS` variables listed there.
`JWT_SECRET` is required,
must have at least 32 bytes and has no default: the application refuses to start
without it.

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
- Detail is cross-checked against the slice total (same month and NCM, no
  country/state detail) before anything is stored, because no other guard
  sees a response that is complete-looking but missing rows inside the
  slice. It costs one extra request per slice and catches truncated
  detail; data missing at the source still passes, since both answers
  agree — that limit is documented instead of hidden.
- One slice covers exactly one month and one NCM code, because the
  empty-response guard only protects the response as a whole: asking for two
  months (or two NCM codes) and getting only one back would delete the other
  as if a revision had removed it. Forcing the smallest slice makes the guard
  protect every slice, and the batch runner loops over months and NCM codes,
  one slice and one transaction at a time.
- A duplicate dimension key in one response aborts instead of being summed,
  because the query already groups by NCM, country and state: a repetition —
  including two country labels resolving to the same alpha-3 — means the data
  is not what the query promised, and a silently summed total would be wrong
  without any warning.
- The collector owns its slice, and there is no manual write endpoint:
  `POST /trade-records` had no real use, so it was removed instead of adding
  an origin column to protect manual rows from recollection. One writer,
  one ownership rule, nothing to reconcile.
- Special country entries without an ISO alpha-3 code abort the collection:
  inventing a code would corrupt totals just as silently as summing a
  duplicate, so the slice fails loudly and a human decides.
- The collector writes as an existing user with write permission instead of
  bypassing the access model with a system account, keeping one rule for who
  may write trade records.
- Retries cover only failures that can plausibly succeed unchanged — rate
  limits, server errors, transient network and TLS failures, and bodies
  truncated in transit (gzip or JSON that does not decode: a cut body and a
  changed contract look the same at decode time, and the attempt budget is
  small). A 4xx other than 429 means the request itself is wrong; repeating
  it would only delay the loud failure. `Retry-After` is honored in its
  delta-seconds form up to a 60s wait budget; above that the collector
  gives up instead of returning earlier than the server asked, and the
  HTTP-date form falls back to exponential backoff rather than trusting
  clock arithmetic.
- Aggregation is one endpoint with a closed `group_by` enum instead of four
  near-identical endpoints: the dimension maps to fixed columns chosen in
  code, never to a user-supplied column name, and every filter value goes
  through the same domain value objects as a write, so a malformed filter is
  a 422 instead of a silently empty result. Totals are computed on read in
  PostgreSQL — `sum(bigint)` is `numeric`, converted to a Python `int`, so a
  total stays exact even past the int64 range a single record is bounded by,
  with no float anywhere — instead of materialized totals that could drift
  when the collector replaces a slice. Ordering by total FOB descending with
  the group key as tie-breaker keeps pagination stable when totals tie, and
  there is deliberately no grand-total row mixed into the groups.
- The scheduled window recollects recent closed months instead of tracking
  what is already stored, because the collector keeps no state and slice
  replacement is idempotent: a state file would be one more thing to drift
  from the database, while recollecting three months is a handful of polite
  requests that also absorbs MDIC revisions. The lag exists because the
  current month is unfinished — collecting it would store a partial slice
  that looks complete — and the window length is the revision horizon: a
  revision older than the window is only picked up by an explicit
  backfill run of `app.collect`, which is documented instead of hidden.
- A batch isolates slice failures instead of aborting on the first one,
  because the slices are independent and recollecting is idempotent: aborting
  would let one bad NCM code (or one flaky response) block every other month
  until a human intervenes, while continuing plus a non-zero exit lets the
  scheduler both make progress and surface the failure. Infrastructure
  failures (database down, writer permission revoked) abort the batch,
  because every remaining slice would fail the same way and continuing
  would only burn API requests; the partial summary is still printed, so
  what was already stored is never lost from the report. There is no
  per-slice state, so a rerun recollects the whole range instead of only
  what is missing — safe by idempotence, not free in requests. The 120-slice cap
  and the pause between slices keep one run a bounded, polite client of the
  MDIC API; there is deliberately no parallelism, since the bottleneck is a
  public API with unknown rate limits, not local CPU.
