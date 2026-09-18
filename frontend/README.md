# Confluence — Flutter client

The client talks only to our FastAPI backend. Default backend providers use
synthetic data; the application does not place trades.

## Run locally

Install Flutter with Dart compatible with `^3.9.0`, start the backend using
[its README](../backend/README.md), then from `frontend/`:

```bash
flutter pub get
flutter run -d windows
```

Use your device ID from `flutter devices` for another target. The default API
URL is `http://127.0.0.1:8000`. For the Android emulator:

```bash
flutter run --dart-define=CONFLUENCE_API=http://10.0.2.2:8000
```

For a physical device, substitute your backend machine's reachable LAN address.
Register with a valid email and a password of at least eight characters.

## Create a rule profile

Open **Rules → Create rule set** after signing in. Enter a name and choose
**AND** (every enabled rule must fire) or **OR** (any enabled rule can confirm).

| Rule | Configuration | Defaults |
|---|---|---|
| Opening Range Breakout | Opening-range minutes, breakout threshold (%) | 15, 0.1 |
| EMA cross | Fast and slow periods | 9, 21 |
| Volume spike | Lookback period, volume multiple | 20, 2.0 |
| VWAP reclaim | Lookback period | 30 |

Each rule has an enable switch. All numeric values, including retained values
for disabled rules, must be finite and positive. Minutes and periods must be
whole numbers. Fast EMA must be lower than slow EMA, the name cannot be blank,
and at least one rule must be enabled. The threshold is a percentage: `0.1`
means 0.1%, not 10%.

**Make active** is on by default. Turn it off to save without switching the
current strategy. **Save rule set** refreshes the saved list; **Use this** still
activates an existing profile. Validation and API errors stay visible, and a
failed save retains the form. If saving succeeds but refreshing fails, the
saved profile remains visible with a refresh error, avoiding an accidental
duplicate save. **Cancel** leaves saved profiles alone.

## Tests and analysis

```bash
flutter pub get
flutter analyze
flutter test
```

Tests run without a backend. HTTP requests use `MockClient`; socket tests use
fake channels and `fake_async` (a development-only dependency) to exercise
reconnection and timer cancellation. Tests cover rule form validation, the JSON
contract, save/refresh/activation, errors, session expiry, and existing widgets.

State remains plain `ChangeNotifier`/`ListenableBuilder`. A 401 on any REST
request clears the token, disconnects the socket, removes private cached data,
and returns the app to sign-in. Authentication is kept in memory; there is no
refresh-token or persistent-login flow. Expiry is detected on the next REST
request, not by a proactive expiry timer. Socket status becomes connected only
after its handshake succeeds.

Editing/deleting existing profiles in the UI, mobile push notifications, and
real provider/broker integrations are not implemented. Development is based on
`feature/confluence-scaffold`; this work lives on
`feature/rule-editor-and-api-tests`, not `main`.
