# Confluence — Architecture

Confluence surfaces short-term trade signals. A **confirmed alert** fires only
when a *fundamental catalyst* and a *technical confirmation* align for a
watchlisted ticker inside a time window. Everything else is discarded silently.

```
                        ┌────────────────────────────────────┐
   Alpaca ─┐            │            BACKEND                 │
   UW   ───┼─ once per  │                                    │
   Finnhub ┤   ticker   │  1 ingest ──> 2 materiality ──>    │
   EDGAR ──┘  ────────> │  3 tag + open window ──>           │
                        │  4 confirm (per distinct rule set) │
                        │  5 rank ──> 6 push + log           │
                        └───────┬──────────────────┬─────────┘
                                │ WebSocket        │ PostgreSQL
                                v                  v
                        Flutter dashboard      alerts + outcomes
```

## The rule that shapes everything

> Poll each watchlisted ticker **once** per interval, run the catalyst pipeline
> **once**, and fan the results out to every user watching it.

Clients never touch an external API. Cost scales with *tickers*, not *users*.

Confirmation is the subtle part, because technical rules are per-user
configurable while the expensive work is not:

| Work | Frequency | Why |
|---|---|---|
| External I/O (bars, news, flow, filings) | once per **ticker** | The expensive part |
| Catalyst detection | once per **ticker** | Depends only on ticker data |
| Rule evaluation | once per **distinct rule set** | Pure local maths over fetched bars |
| Alert delivery | per **user** | Each watcher gets their own row |

Identical rule sets collapse via `RuleSet.fingerprint()`, so 25 users on the
default profile cause **one** evaluation. `CycleReport.duplicate_fetches` must
always be 0 and is asserted in the test suite.

## The six stages

1. **Ingest** — `pipeline/catalysts.py::detect_catalysts` fans out across every
   provider concurrently. One provider failing loses only its own catalysts.
2. **Score materiality** — text only (8-K, press release, transcript). Numeric
   catalysts carry their own magnitude and skip this step entirely:

   | Catalyst | Magnitude from | Scored? |
   |---|---|---|
   | Earnings surprise | EPS surprise % | no |
   | Insider buy/sell | dollar value | no |
   | Options flow | premium | no |
   | 8-K / news | materiality model | **yes** |

3. **Tag** — assign direction and magnitude, open a confirmation window whose
   duration depends on catalyst type (options 30m, earnings 60m, news 90m,
   8-K 120m, insider 24h).
4. **Confirm** — on new bars, evaluate the user's rules. **Direction must
   match**: a bullish catalyst is never confirmed by a bearish breakout. Nothing
   fires before the window expires → discarded silently.
5. **Rank** — weighted heuristic over catalyst class, magnitude, rule agreement,
   and freshness, behind a `Ranker` protocol so a trained model can replace it.
6. **Push + log** — WebSocket to the dashboard; every alert plus its later
   outcome is written to `outcomes`, which becomes the training set.

## One rule evaluator, two callers

`pipeline/rules.py::evaluate_rule_set(bars, rule_set, direction, index)` is the
only place a rule is interpreted.

- **Live**: called with the newest bars.
- **Backtest**: called in a loop with `index=i`, which restricts it to
  `bars[:i+1]`.

That `index` parameter is the no-look-ahead guarantee, and it is tested three
ways: an early index sees no signal, appending future bars never changes a past
evaluation, and no signal is scored without a full forward horizon available.

Adding rule logic anywhere else is how a backtest starts lying about the rules
you are actually running.

## Data model

`users` → `watchlist_items`, `rule_sets` → `rules`. Detected `catalysts` are
shared across users; `alerts` are per user and reference the catalyst that
caused them; every alert gets an `outcomes` row at birth.

## Deliberate non-goals

| Not built | Where the seam is |
|---|---|
| Broker execution / auto-trading | `ExecutionService`; `PaperExecutionService` records intent and contacts nothing |
| Trained ML ranker | `Ranker` protocol; `ModelRanker` raises `NotImplementedError` |
| Real provider clients | `services/real.py` raises `ServiceNotWired` with the endpoint documented |

Confluence does not place discretionary trades. Any future execution must be
user-preconfigured rules routed through a licensed broker.

## Offline-first

The entire pipeline runs with **no keys, no PostgreSQL, and no Redis**: mock
providers, SQLite, and an in-memory window store. That is what the backend
tests and `python -m app.demo` exercise, and it means a teammate can clone the
repo and see the system work before obtaining a single API key.

## Rule creation and API testing

The Flutter Rules screen hosts a creation form and delegates saves to
`AppState.createRuleSet`, which calls `ApiClient.createRuleSet` and refreshes the
list. It uses the existing ChangeNotifier state, theme, and rule wire names.
The backend validates parameters against shared defaults in `rule_parameters.py`;
the evaluator also fails closed for malformed legacy parameters. Activation
keeps one active profile during sequential requests. Active-profile deletion is
rejected until a replacement is activated.

API tests use the real app/router/auth/serialization via HTTPX ASGI transport,
temporary SQLite databases, and overridden session/settings dependencies. They
skip lifespan so tests cannot start the normal polling loop. Run
`python -m pytest` in `backend/` and `flutter test` / `flutter analyze` in
`frontend/`.


## Real provider wiring

Three of the four provider stubs are now implemented. `app/services/real.py`
holds the clients; `app/services/http.py` owns every outbound request.

| Provider | Serves | Credential | Free-tier reality |
|---|---|---|---|
| Alpaca | bars, news, snapshot | `ALPACA_API_KEY` + `ALPACA_API_SECRET` | IEX feed, 200 calls/min, most recent 15 minutes withheld from history |
| SEC EDGAR | Form 4, 8-K, 10-K, 10-Q | none; `SEC_EDGAR_USER_AGENT` + `ENABLE_REAL_FILINGS=true` | 10 req/s fair-access ceiling |
| Finnhub | earnings, company news, profile | `FINNHUB_API_KEY` | 60 calls/min; see the per-symbol caveat below |

Only bars, Alpaca news, earnings surprises, Form 4 and 8-K feed the alert
pipeline. Snapshots, Finnhub news, profiles, scheduled earnings and 10-K/10-Q
are served on demand by `GET /market/{ticker}/...` (`app/api/market.py`).
Finnhub news is kept out of the pipeline because the same wire story also
arrives through Alpaca, and the two copies would alert twice.
| Unusual Whales | options flow, insider | — | out of scope; stays mocked |

### Why `limit` is a floor, not a cap

`opening_range()` measures the first N bars of the last bar's date. For that to
mean anything, the series has to start at the real 09:30 ET open -- and a full
session is ~390 one-minute bars, more than the default `bar_lookback` of 200.
So `get_bars` returns the whole regular session plus at least 30 warmup bars,
and callers needing an exact count trim it themselves. The backtest route does
exactly that, which is why `bars_tested` is unchanged.

Alpaca bars also include extended hours. Without trimming to regular hours the
"opening range" would be the 04:00 ET pre-market range -- a plausible-looking
number that is simply wrong. `app/services/market_calendar.py` computes the
session boundary arithmetically (no `zoneinfo`, which would need `tzdata` on
Windows).

### Quota arithmetic

The poll loop runs every 60 seconds, 24/7, so caching is what keeps the free
tiers viable. All TTLs are settings.

| Request | TTL | Calls/day/ticker |
|---|---|---|
| Alpaca bars, news | 55 s | ~1,440 each |
| SEC `company_tickers.json` | 24 h | 1 per process, shared |
| SEC submissions | 15 min | ~96 |
| SEC archive documents | 7 days | ~0 (immutable) |
| Finnhub earnings calendar | 30 min | ~48, shared across every ticker |

Single-flight matters as much as the TTLs: the runner gathers all tickers
concurrently, so without it one cache expiry becomes N simultaneous requests.
Alpaca's 200/min ceiling implies a practical limit near 80 watched tickers.

### Finnhub's per-symbol caveat

Measured against the live free tier: querying `/calendar/earnings` **with** a
`symbol` returns only scheduled future rows, whose `epsActual` is always null,
so it can never yield a surprise. The unfiltered window does carry actuals, so
the client fetches the window once and narrows in Python. One response then
serves every watched ticker, which is also cheaper.

### Form 4 transaction codes

Only `P` (open-market purchase) and `S` (open-market sale) produce catalysts.
Real Form 4 traffic is dominated by `M` (option exercise), `F` (tax
withholding) and `A` (grant). Treating those as insider buying or selling would
report routine compensation mechanics as a trading signal.

### 8-K materiality

8-K materiality comes from the item code, not the text scorer. An item code is
a structured fact -- 1.03 is a bankruptcy however its title is worded -- and the
keyword heuristic scores every 8-K identically at 0.18, below the 0.25 floor,
so every 8-K would otherwise be dropped. The scorer still supplies direction,
which item codes do not carry.

## Audit boundaries

- Catalyst IDs hash source event fields and original event timestamps, rather
  than detection/expiry time. Mock event timestamps are stable within a UTC day.
  Real adapters should supply canonical provider IDs; identical reports from
  different sources are still distinct, and corrected source fields can produce
  a new identity.
- Window stores retain seen-event markers for 48 hours (longer than the default
  24-hour poll lookback) and never extend a window on redetection. Confirmed
  events cannot immediately reopen. In-memory markers are lost on restart;
  persisted alert checks still suppress repeat delivery per user/event. Existing
  alerts with old timestamp-based keys are not migrated or deleted.
- Run one polling worker. Persistence deduplication uses a read-before-write
  check; multi-worker races need transactional claims/unique constraints and a
  schema migration. Profile activation also needs database-level serialization
  before supporting concurrent writes. Redis alone does not provide these
  database guarantees; live Redis/PostgreSQL are not tested here.
- The existing runner closes a catalyst after any profile confirms, so a profile
  that would confirm only on a later cycle can miss that event. Per-user window
  completion is future work; this change preserves the current policy.
- Outcome rows are initialized when alerts are persisted; later horizon-price
  collection is not implemented. Mock results are not market performance.
- Flutter clears authenticated state on REST 401 and ignores stale refresh
  results after logout. Socket generations invalidate stale callbacks, cleanup
  is serialized, and only one retry timer is scheduled. There is no proactive
  token refresh/expiry timer or automatic alert replay after socket reconnect;
  refresh the dashboard to retrieve missed persisted alerts.

These changes are on `feature/rule-editor-and-api-tests`, based on
`feature/confluence-scaffold`. They do not imply an integration into `main`.
