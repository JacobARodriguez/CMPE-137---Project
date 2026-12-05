# Confluence — Backend

FastAPI service that detects fundamental catalysts, confirms them against
technical rules, ranks the survivors, and pushes them to the Flutter client.

## Quick start (no keys, no database, no Redis)

```bash
cd backend
python -m venv .venv
.venv\Scripts\activate          # Windows
pip install -r requirements.txt

python -m app.demo               # see the pipeline run offline
python -m pytest                 # all offline tests
uvicorn app.main:app --reload    # API on http://127.0.0.1:8000
```

Interactive API docs: <http://127.0.0.1:8000/docs>

With no `.env` at all the service runs on SQLite, an in-memory catalyst-window
store, and mock data providers. `GET /health` reports which implementation is
live for each provider, so mock-vs-real is never a guess.


## Running against real providers

With no `.env` the service stays entirely on mocks. To go live, copy
`.env.example` to `.env` and fill in what you have -- each provider switches
independently, so a partial configuration is fine.

```
ALPACA_API_KEY=...          # both are required before Alpaca is selected
ALPACA_API_SECRET=...
FINNHUB_API_KEY=...
SEC_EDGAR_USER_AGENT=YourProject/0.1 (you@example.com)
ENABLE_REAL_FILINGS=true    # SEC has no key, so it needs an explicit opt-in
```

`GET /health` reports what was actually selected, and flags a provider that is
selected but refusing to serve us (for example an endpoint the key is not
entitled to). Keys: <https://app.alpaca.markets> and <https://finnhub.io/dashboard>.
SEC needs no key but rejects requests whose User-Agent has no contact address.

### Per-ticker data endpoints

Read-only, authenticated (`Authorization: Bearer <token>`), and served through
the same provider services as the poll loop, so they fall back to mocks with
no keys. Every response names its `provider`.

| Route | Source | Notes |
|---|---|---|
| `GET /market/search?q=micron` | Alpaca asset list | ticker autocomplete by ticker prefix or company name; the list is fetched once a day and searched in memory (`ALPACA_TRADING_URL`) |
| `GET /market/{ticker}/snapshot` | Alpaca | latest trade/quote + daily bar; `realtime`, `delay_minutes`, `coverage` say what the feed is |
| `GET /market/{ticker}/bars?limit=200` | Alpaca | historical 1-minute bars; `delay_minutes` is the free-tier embargo |
| `GET /market/{ticker}/news?hours=72` | Alpaca + Finnhub | merged, duplicate headlines removed |
| `GET /market/{ticker}/profile` | Finnhub | 404 for an unknown symbol |
| `GET /market/{ticker}/earnings?days=30` | Finnhub | scheduled, not-yet-reported releases |
| `GET /market/{ticker}/filings?forms=10-K&forms=10-Q&days=365` | SEC EDGAR | `4`, `8-K`, `10-K`, `10-Q` (and `/A`); `{ticker}` may be a CIK |

`ALPACA_SNAPSHOT_FEED` picks the snapshot feed: `iex` (free, real-time, IEX
venue only) or `delayed_sip` (free, all venues, 15 minutes late).

### Outlook (dashboard cards)

`GET /outlook/{ticker}` returns a Bullish / Bearish / Neutral read for the next
day, week and month, computed in `app/pipeline/outlook.py`. It works with the
market closed (it reads the last completed session). Each horizon's score
(-100..100) is the sum of named factors, each with a plain-English explanation:
chart factors from daily bars, plus news tone, recent earnings, insider trades
and the session's average traded price. The track record shows how often
similar past chart setups moved the predicted way on that ticker, compared with
a typical day. It is computed only from data available on each past day.
Options flow is excluded because its provider is still a mock. This is an
educational estimate, not a forecast; the API includes a disclaimer.

`GET/PUT /auth/me/preferences` stores whether the user has finished onboarding
(table `user_preferences`, created automatically). `GET /alerts` now returns
only tickers currently on the user's watchlist.

### Live smoke tests

`tests_live/` sits outside `testpaths`, so a bare `pytest` never collects it --
these call real APIs and consume quota. Run them deliberately:

```
python -m pytest tests_live -m live
```

Each test skips rather than fails when its credential is missing. They assert
shape, never values: a market moves, and an assertion on a price would fail for
reasons unrelated to this code.

## Layout

```
app/
  config.py        Settings; decides mock vs real per provider
  domain.py        Shared vocabulary (Bar, Catalyst, RuleSet, Alert, ...)
  security.py      PBKDF2 password hashing + JWT
  schemas.py       Pydantic API contract (mirrored by the Dart models)
  repository.py    DB <-> domain conversion; the queries the pipeline needs
  main.py          App, WebSocket channel, polling loop
  api/             Routes and dependencies
  db/              SQLAlchemy models and session management
  services/        External providers: Protocol + mock + real stub
  pipeline/        The six stages
    catalysts.py     1-3  ingest, score materiality, tag + open window
    rules.py         4    THE rule evaluator (live and backtest share it)
    indicators.py         EMA / VWAP / opening range / average volume
    ranking.py       5    heuristic ranker behind a swappable interface
    runner.py        6    orchestration and fan-out
    windows.py            confirmation-window state (Redis or in-memory)
    backtest.py           historical replay, no look-ahead
```

## Two invariants worth protecting

**One poll per ticker.** `PipelineRunner` fetches each ticker once per cycle and
fans results out to everyone watching it. Rule evaluation runs once per *distinct
rule set* (collapsed via `RuleSet.fingerprint()`), not once per user. `CycleReport`
exposes `duplicate_fetches`, which must always be 0; a test asserts it.

**One rule evaluator.** `evaluate_rule_set()` is called by both the live engine
and the backtester. The backtester passes `index=i` so only `bars[:i+1]` is
visible, which is what makes historical results honest. Never add rule logic
anywhere else — a second implementation is how a backtest starts lying.

## Configuration

Copy `.env.example` to `.env`. Everything is optional.

| Variable | Default | Effect |
|---|---|---|
| `DATABASE_URL` | SQLite file | Use `postgresql+asyncpg://...` in production (also `pip install -r requirements-postgres.txt`) |
| `REDIS_URL` | unset | Unset uses the in-memory window store |
| `SERVICE_MODE` | `auto` | `mock` forces mocks even when keys exist |
| `MATERIALITY_BACKEND` | `mock` | `claude` or `finbert` for real scoring |
| `POLL_INTERVAL_SECONDS` | 60 | Pipeline cycle period |
| `SECRET_KEY` | dev default | **Must** be changed outside dev |

Provider keys (`ALPACA_*`, `UNUSUAL_WHALES_*`, `FINNHUB_*`) select the real
implementation for that provider only when set.

## Status: what is and is not built

Built and tested: the full pipeline on mocks, rule engine, ranking, backtest,
auth, watchlist and rule-set CRUD, alert queries with filters, WebSocket push,
outcome logging.

Rule creation rejects blank names, all-disabled profiles, unknown rules or
parameters, nonpositive/nonfinite numbers, fractional periods, and fast EMA
periods greater than or equal to slow EMA periods. Omitted supported parameters
use the evaluator's defaults. Invalid legacy parameters fail closed during
evaluation. Deleting an active profile returns 409: activate a replacement first.

## Tests and checks

From `backend/`, with the virtual environment activated:

```bash
python -m pytest
python -m pytest tests/test_api.py
python -m pytest tests/test_regressions.py
python -m app.demo
python -m compileall -q app tests
```

`test_api.py` uses HTTPX ASGI transport against actual FastAPI routes, real
password hashing/JWT auth, and a new temporary SQLite database for every test.
Foreign keys are enabled. Dependency overrides force mock providers and bypass
the normal lifespan, so there is no polling worker, Redis, PostgreSQL, provider
API, or access to your existing local database. Fixtures clear settings
environment variables and block network connections after the Windows asyncio
loop creates its internal socket pair. Overrides and engines are cleaned up
after each test. Existing pipeline tests remain in place.

Coverage includes auth, watchlist CRUD/duplicates, profile creation/activation,
ownership, invalid inputs, active-profile deletion, alert filtering, and backtest
ownership. Audit regressions cover repeated polls, event identity, window-store
behavior (Redis via an in-process fake), persistence deduplication, and fan-out
profile IDs. No additional backend runtime/test dependency is required.

Optional Python lint/format tool: `python -m pip install ruff`. Run
`python -m ruff check app tests` and `python -m ruff format --check app tests`
to inspect repository-wide results; legacy lint/format findings remain outside
this focused change. Changed Python files are formatted with Ruff.

Deduplication is designed for the current single polling worker. It suppresses
repeat alerts per user/event, including after restart using persisted alerts.
See [audit boundaries](../docs/ARCHITECTURE.md#audit-boundaries) for retention,
old-data, and multi-worker limitations. No schema migration or new environment
variable is introduced by this work.

**Real providers:** Alpaca, SEC EDGAR and Finnhub are implemented in
`app/services/real.py` (see "Running against real providers" above). Unusual
Whales is still a stub that raises `ServiceNotWired`; leave its key unset.

Also deliberately absent: broker execution (`PaperExecutionService` records
intent and contacts nothing), and the trained ranking model (`ModelRanker`
raises `NotImplementedError`; the `outcomes` table is its future training set).

## Dependencies

`requirements.txt` uses version **floors**, not exact pins. Exact pins to older
releases break on newer Python versions: pip cannot find a matching wheel, falls
back to a source build, and then needs Rust (for `pydantic-core`) or a C
compiler (for `asyncpg`). Floors let pip pick a release that has a wheel for
whatever interpreter you are on. Verified clean-install on Python 3.14.

Two extras are kept out of the default install on purpose:

| File | When you need it |
|---|---|
| `requirements-postgres.txt` | `asyncpg`, only when `DATABASE_URL` points at Postgres |
| `requirements-optional.txt` | `anthropic` or `transformers`, only for real materiality scoring |

If you want reproducible builds, generate a lockfile per environment with
`pip freeze > requirements.lock`.

## Migrations

`init_db()` runs `create_all` on startup, which creates missing tables but never
alters existing ones. Adopt Alembic before the schema changes under data you
care about.
