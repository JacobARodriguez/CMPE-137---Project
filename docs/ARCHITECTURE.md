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
