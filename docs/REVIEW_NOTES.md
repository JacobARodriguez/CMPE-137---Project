# Rule creator and API tests — review handoff

This report records verification before publication. The user subsequently
authorized committing and pushing this working branch for partner review.
The Git handoff below describes the original pre-publication snapshot.

## 1. Implemented

The Flutter Rules screen now creates named profiles with AND/OR, enable switches
and all requested ORB, EMA, volume-spike, and VWAP parameters. It validates the
name, enabled-rule count, positive finite numbers, integer periods, and EMA
ordering. The form retains input on failure, prevents repeated submission while
saving, supports saving inactive profiles, refreshes after creation, and preserves
saved-profile activation. API and AppState methods use the existing architecture.
No runtime state-management dependency was added.

The backend now has isolated endpoint integration tests. Root/component READMEs
and architecture documentation explain configuration, tests, development branches,
and confirmed limitations. No new environment variables or database migration
are needed. `fake_async` is now an explicit Flutter development dependency; Ruff
was installed only in the local Python environment for verification.

## 2. Exact files changed

Paths below are relative to the repository root. M = modified; A = new/untracked.

| Status | File |
|---|---|
| M | README.md |
| M | backend/README.md |
| M | backend/app/api/routes.py |
| A | backend/app/catalyst_identity.py |
| M | backend/app/main.py |
| M | backend/app/pipeline/catalysts.py |
| M | backend/app/pipeline/rules.py |
| M | backend/app/pipeline/runner.py |
| M | backend/app/pipeline/windows.py |
| M | backend/app/repository.py |
| A | backend/app/rule_parameters.py |
| M | backend/app/schemas.py |
| M | backend/app/services/mocks.py |
| A | backend/tests/conftest.py |
| A | backend/tests/test_api.py |
| A | backend/tests/test_regressions.py |
| M | docs/ARCHITECTURE.md |
| A | docs/REVIEW_NOTES.md |
| M | frontend/README.md |
| M | frontend/lib/core/alert_socket.dart |
| M | frontend/lib/core/api_client.dart |
| A | frontend/lib/screens/rule_set_editor.dart |
| M | frontend/lib/screens/rules_screen.dart |
| M | frontend/lib/state/app_state.dart |
| M | frontend/pubspec.lock |
| M | frontend/pubspec.yaml |
| A | frontend/test/alert_socket_test.dart |
| A | frontend/test/rule_editor_test.dart |

## 3. Tests added

36 backend cases were added: 22 API integration cases and 14 audit regressions.
The original 27 pipeline tests were preserved without edits.

- Registration, duplicate email, successful/invalid login, missing/expired/invalid authentication.
- Watchlist add/list/duplicate/remove and cross-user isolation.
- Rule creation, retained parameters, activation, one active profile in sequential
  requests, ownership rejection, invalid payloads, active-deletion rejection,
  and inactive deletion with child-rule cleanup.
- Alert ticker/type/direction/confidence/status filters, sorting, limit, ownership.
- Owned backtests, missing/unowned rule sets, and forward-horizon boundaries.
- Stable catalyst keys, repeated polling, retained window expiry, closed-window
  suppression for memory and fake Redis, persistence deduplication across runner
  restarts, per-user profile IDs during fan-out, and malformed legacy profiles.

17 Flutter cases were added: 13 editor/API/state cases and four socket cases.
The original nine Flutter tests were preserved without edits.

- Form validation, all parameters and JSON payload, inactive save, list refresh,
  activation, cancellation, API/network errors, duplicate-submit prevention,
  successful-save/failed-refresh behavior, and narrow-screen layout.
- Invalid-login messages, REST 401 state cleanup, and stale refresh suppression.
- Stale handshake callbacks, repeated failure signals, backoff, replacement
  during pending cleanup, and retry cancellation on connect/disconnect/dispose.

Tests use temporary SQLite files, real FastAPI routing/auth, mock services, fake
HTTP/socket transports, and virtual time. No existing local database or external
service is used. Windows asyncio initializes its internal socket pair before
network connections are blocked by the backend fixture.

## 4. Commands and results

The repository was initially clean. `git fetch origin feature/confluence-scaffold`
succeeded after a sandbox network restriction was resolved. `git rev-list
--left-right --count HEAD...origin/feature/confluence-scaffold` returned `0 0`.
No pull was necessary. `git switch -c feature/rule-editor-and-api-tests` created
the working branch from that up-to-date scaffold.

Python commands below ran from `backend/` using `venv\Scripts\python.exe`.
Flutter/Dart commands ran from `frontend/` using the sibling SDK at
`..\..\flutter\bin\flutter.bat` and `..\..\flutter\bin\dart.bat`.

| Command | Result |
|---|---|
| `venv\Scripts\python.exe -m pytest` before changes | 27 passed |
| `flutter test` before changes | 9 passed |
| `venv\Scripts\python.exe -m pytest` final | 63 passed |
| `flutter test --no-pub` final | 26 passed |
| `flutter analyze --no-pub` final | No issues found |
| `venv\Scripts\python.exe -m app.demo` final | Passed; all mock providers, 6 tickers/fetches, 0 duplicates, 8 catalysts, 16 evaluations, 21 alerts |
| `venv\Scripts\python.exe -m compileall -q app tests` | Passed |
| `venv\Scripts\python.exe -m ruff check --select E4,E7,E9,F,I <changed Python files>` | Passed, 14 changed Python files |
| `venv\Scripts\python.exe -m ruff format --check <changed Python files>` | Passed, 14 already formatted |
| `dart format --output=none --set-exit-if-changed <changed Dart files>` | Passed, 7 files, 0 changes |
| `venv\Scripts\python.exe -m ruff check app tests --statistics` | 43 existing findings; not a clean repository-wide lint result |
| `venv\Scripts\python.exe -m ruff format --check app tests --output-format concise` | 9 unchanged files would be reformatted; 29 already formatted |
| `git diff --check` | Passed; Git also prints expected LF/CRLF conversion notices |

The changed-file lists were obtained with `git diff --name-only --relative` plus
`git ls-files --others --exclude-standard`, filtered to Python files from the
backend directory. Dart checks named the five changed/new library files and two
new tests listed above. Formatting and import fixes were limited to changed files.

The 43 remaining Ruff findings are B008 (29), RUF100 (6), UP037 (5), PERF102 (1),
I001 (1), and F401 (1). Each was compared with Ruff output for the corresponding
original `HEAD` file: no remaining finding was introduced by this task. The nine
formatting findings are in unchanged files: models, demo, domain, ranking,
_series, service base/materiality/real, and the original pipeline test file.

Initial runtime attempts were not successful: the sandbox denied Python launch
and Flutter SDK ownership checks; the existing `.venv` also lacked pytest. The
existing `venv` worked after running with the required access. Flutter downloaded
missing SDK components and resolved packages. Intermediate new tests exposed
fixture assumptions, a socket-test async-zone issue, and a narrow-layout overflow;
those were corrected before the final passing runs. No original test was removed
or weakened to obtain a pass.

## 5. Confirmed bugs fixed

- Catalyst identities changed with polling expiry; source-event hashing now
  supplies stable bounded keys, and mock timestamps stay stable within a UTC day.
- Redetection reopened closed windows and produced duplicate alerts. Seen-event
  markers suppress reopen/extension; persistence suppresses repeat user/event
  alerts and duplicate outcome rows across process restarts.
- Deleting an active profile left users without a profile. The API now returns
  409 until another profile is activated; inactive deletion uses ORM cascade.
- Malformed parameters could crash evaluation or allow unsafe interpretation.
  Creation validates them; malformed stored profiles fail closed without
  breaking evaluation for another user.
- REST 401 handling was incomplete. Any authenticated REST 401 clears session
  state and the socket; stale refresh responses cannot refill private lists.
- Socket replacement/retry callbacks could overlap. Generations, serialized
  cleanup, handshake readiness, and one retry timer prevent the tested races.
- Shared rule fingerprints assigned the first user's profile ID to other users'
  alerts. Fan-out now retains each watcher's actual profile ID.

## 6. Not verified and known limits

No native desktop/mobile build or manual device walkthrough was performed.
The UI was verified with widgets, including a 360-pixel-wide layout, and static
analysis. Real Redis, PostgreSQL, providers, brokers, and push services were not
used or verified. API tests intentionally bypass application lifespan/polling.

Deduplication and sequential profile activation are designed for one polling
worker. Multi-worker persistence and concurrent activation need database-level
coordination. Seen-event retention is 48 hours for the default 24-hour lookback;
in-memory markers disappear on restart, while persisted alerts remain the final
duplicate check. Old timestamp-based alert keys are not migrated. Different
sources/corrected source fields may still identify the same event differently.

The pre-existing policy closes a catalyst when any profile confirms, so another
profile that confirms only later may miss it. Outcome horizon-price collection
is not wired. Session expiry is detected on the next REST request, with no token
refresh/expiry timer. Socket reconnect does not automatically replay missed
alerts; refresh the dashboard. These limits are also in the architecture docs.

## 7. Recommended follow-up

- Review the uncommitted diff and manually walk the desktop/mobile workflow.
- Add transactional deduplication and serialized activation with migrations
  before multiple backend workers or concurrent writes are supported.
- Track confirmation completion per user/profile and adopt canonical provider
  event IDs when real adapters are implemented.
- Add reconnect catch-up, a deliberate session-renewal policy, outcome collection,
  and saved-profile editing/deletion in the Flutter UI as separate work.
- Address the existing lint/format backlog in a separate cleanup.

No real trading, trained ranker, paid data, EDGAR, Firebase/APNs, or major
architecture rewrite was implemented.

## 8. Git handoff

Current branch: `feature/rule-editor-and-api-tests`.
Base/HEAD: `3e2692d072f848bb5b26a761ef49fc64e66c1f3d`.
Working tree: 19 modified tracked files and 9 new untracked files, including this
report; nothing staged. No commit, push, pull request, or merge was performed.
`main` remains `bec3d46cc632f586f23568458f1aae5dc9c0ae00`; it was not changed.
The older `mobileApp` branch was not merged.

---

# Real provider integration — known issues

Recorded during the Alpaca / SEC EDGAR / Finnhub milestone.

## Carried forward deliberately

**The news 8-K sniff is now a duplicate path.** `catalyst_from_news` still
classifies any Alpaca article whose body contains "8-k" as `FILING_8K`, tagged
`CatalystSource.ALPACA`. With real SEC 8-Ks flowing, one event can now produce
two catalysts with different keys, and an article merely *mentioning* an 8-K is
mislabelled. Left alone this milestone to avoid changing behaviour the existing
tests pin. Recommended fix: drop the sniff so `catalyst_from_news` only ever
emits `CatalystType.NEWS`.

**Mock mode never emits an 8-K.** `MockFilings.get_8k` returns `[]` on purpose:
a mock that emitted 8-Ks would change catalyst and alert counts across the
existing suite. The real path is covered by provider tests and by direct
`catalyst_from_filing` tests instead.

**Adding `accession_no` to `InsiderTransaction` changed every insider event
key, once.** The field is defaulted, so no constructor broke, but because
`event_key` hashes `asdict(dto)` the hash input changed. On the first cycle
after deploy, any insider catalyst with an open window can alert one extra
time. Harmless on a dev database; drain the window store first if it matters.

**No market-hours gate.** The loop still polls at 03:00 ET against a dead tape,
opening confirmation windows that cannot confirm. Caching absorbs the quota
cost, but this is the highest-value follow-up and would cut external calls by
roughly 70%.

**`filings.recent` covers ~1,000 filings.** For a heavy filer that is about a
year; fine for the 24-hour detection window, but a longer lookback would need
the paginated `filings.files[]` archives.

**Form 4/A amendments are skipped.** They restate an earlier filing under a new
accession number, so ingesting them would double-alert. Deduping an amendment
against its original needs the period-of-report plus reporting-owner pair.

## Measured provider limits

**Finnhub per-symbol earnings queries are useless on the free tier.** Querying
`/calendar/earnings` with `symbol=` returns only scheduled future rows, whose
`epsActual` is null, so no surprise can ever be computed. Verified live. The
client fetches the unfiltered window and narrows in Python instead.

**Alpaca's SIP feed returned 200 on this account**, contrary to the public
free-tier documentation. The client still defaults to `iex` because that is the
documented entitlement; `ALPACA_FEED` overrides it.

**The backtest 503 path is defensive, not routine.** `get_bars` catches its own
failures and returns `[]`, so a dead provider yields a 200 with an empty result
rather than a 503. The 503 guard remains for an unexpected raise.
