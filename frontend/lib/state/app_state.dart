/// Application state.
///
/// Plain `ChangeNotifier` with `ListenableBuilder` -- no state-management
/// package. For an app this size that is less machinery to learn and one fewer
/// dependency to keep current; swap in Riverpod later if the tree outgrows it.
library;

import 'dart:async';

import 'package:flutter/foundation.dart';

import '../core/alert_socket.dart';
import '../core/api_client.dart';
import '../models/alert.dart';
import '../models/dashboard.dart';
import '../models/outlook.dart';
import 'market_clock.dart';

/// Dashboard filter state. Mirrors `AlertFilters` in the backend schemas.
class AlertFilters {
  const AlertFilters({
    this.tickers = const [],
    this.catalystTypes = const [],
    this.direction,
    this.minConfidence = 0.0,
    this.confirmedOnly = true,
    this.sortBy = 'confidence',
  });

  final List<String> tickers;
  final List<CatalystType> catalystTypes;
  final Direction? direction;
  final double minConfidence;

  /// False also shows catalysts still inside their confirmation window.
  final bool confirmedOnly;

  /// "confidence" or "recency".
  final String sortBy;

  bool get isActive =>
      tickers.isNotEmpty ||
      catalystTypes.isNotEmpty ||
      direction != null ||
      minConfidence > 0 ||
      !confirmedOnly;

  /// Returns a copy with only the given fields changed.
  AlertFilters copyWith({
    List<String>? tickers,
    List<CatalystType>? catalystTypes,
    Direction? direction,
    bool clearDirection = false,
    double? minConfidence,
    bool? confirmedOnly,
    String? sortBy,
  }) {
    return AlertFilters(
      tickers: tickers ?? this.tickers,
      catalystTypes: catalystTypes ?? this.catalystTypes,
      direction: clearDirection ? null : (direction ?? this.direction),
      minConfidence: minConfidence ?? this.minConfidence,
      confirmedOnly: confirmedOnly ?? this.confirmedOnly,
      sortBy: sortBy ?? this.sortBy,
    );
  }
}

/// One watchlist ticker's outlook as the dashboard sees it: loading, loaded,
/// or failed (keeping the last good data so a failed refresh does not blank
/// the card).
class OutlookEntry {
  const OutlookEntry({this.data, this.loading = false, this.error});

  final TickerOutlook? data;
  final bool loading;
  final String? error;
}

/// Dashboard sort orders. The default never ranks a strong but historically
/// unreliable signal as the best opportunity.
enum OutlookSort {
  recommended('Recommended', 'Alerts first, then well-supported signals'),
  direction('Directional score', 'Most bullish first, most bearish last'),
  strength('Signal strength', 'Strongest signal first, either direction'),
  reliability('Historical reliability', 'Best historical support first'),
  dailyMove('Daily move', 'Biggest price move first'),
  developments('Recent developments', 'Most to look at first'),
  alphabetical('A to Z', 'By ticker');

  const OutlookSort(this.label, this.description);
  final String label;
  final String description;
}

/// Dashboard view options. `horizon` picks which horizon the direction filter
/// and the "strongest" sort read.
class DashboardFilters {
  const DashboardFilters({
    this.horizon = 'day',
    this.direction,
    this.alertsOnly = false,
    this.sort = OutlookSort.recommended,
  });

  final String horizon;
  final Lean? direction;
  final bool alertsOnly;
  final OutlookSort sort;

  /// Whether any filter hides tickers. Sorting and horizon only reorder.
  bool get hidesTickers => direction != null || alertsOnly;

  /// Returns a copy with only the given fields changed.
  DashboardFilters copyWith({
    String? horizon,
    Lean? direction,
    bool clearDirection = false,
    bool? alertsOnly,
    OutlookSort? sort,
  }) {
    return DashboardFilters(
      horizon: horizon ?? this.horizon,
      direction: clearDirection ? null : (direction ?? this.direction),
      alertsOnly: alertsOnly ?? this.alertsOnly,
      sort: sort ?? this.sort,
    );
  }
}

/// The single source of truth for the whole app. Screens read their data
/// from here and call its methods to change things; every change calls
/// `notifyListeners()`, which redraws the screens that are listening.
/// It talks to the backend through [api] and receives live alerts from
/// [socket].
class AppState extends ChangeNotifier {
  AppState({required this.api, required this.socket}) {
    api.onUnauthorized = _expireSession;
    _socketSub = socket.alerts.listen(_onPushedAlert);
    _statusSub = socket.status.listen((s) {
      socketStatus = s;
      notifyListeners();
    });
  }

  final ApiClient api;
  final AlertSocket socket;

  /// The single app-wide market clock. The app shell starts and stops it.
  late final MarketClock clock = MarketClock(fetch: api.fetchMarketSession);

  /// When market data last loaded successfully, and the latest failure (if
  /// the most recent attempt failed). Shown in the header's data status.
  DateTime? lastDataUpdate;
  String? dataError;

  late final StreamSubscription<Alert> _socketSub;
  late final StreamSubscription<SocketStatus> _statusSub;

  bool isAuthenticated = false;
  bool isLoading = false;
  String? errorMessage;
  SocketStatus socketStatus = SocketStatus.disconnected;

  List<Alert> alerts = [];
  List<WatchlistItem> watchlist = [];
  List<RuleSet> ruleSets = [];
  AlertFilters filters = const AlertFilters();

  /// Outlook per watchlist ticker. Only tickers on the watchlist have entries.
  Map<String, OutlookEntry> outlooks = {};
  DashboardFilters dashboardFilters = const DashboardFilters();

  /// Market overview, briefing and needs-attention items for the dashboard.
  DashboardSummary? summary;
  bool summaryLoading = false;
  String? summaryError;

  /// Whether this user has finished onboarding. Null until known, so the
  /// guide is never shown on a guess.
  bool? onboardingCompleted;

  /// Alerts that arrived over the socket since the last manual refresh, so the
  /// UI can badge them as new.
  final Set<int> unseenAlertIds = {};
  /// Bumped on every sign-in/sign-out. A request that finishes after the
  /// user signed out sees a different version and drops its result, so stale
  /// data never leaks into the next session.
  int _sessionVersion = 0;

  /// The server rejected our token: sign out and explain why.
  void _expireSession() {
    _clearSession();
    errorMessage = 'Your session expired. Please sign in again.';
    notifyListeners();
  }

  /// Forgets everything about the current user.
  void _clearSession() {
    _sessionVersion++;
    unawaited(socket.disconnect());
    api.logout();
    isAuthenticated = false;
    alerts = [];
    watchlist = [];
    ruleSets = [];
    filters = const AlertFilters();
    outlooks = {};
    summary = null;
    summaryError = null;
    lastDataUpdate = null;
    dataError = null;
    dashboardFilters = const DashboardFilters();
    onboardingCompleted = null;
    unseenAlertIds.clear();
  }

  // -------------------------------------------------------------- auth -----

  /// Signs in. Returns true on success; on failure sets [errorMessage].
  Future<bool> login(String email, String password) =>
      _authenticate(() => api.login(email, password));

  /// Creates an account and signs in. Same result as [login].
  Future<bool> register(String email, String password) =>
      _authenticate(() => api.register(email, password));

  /// Shared sign-in logic: get a token, connect the alert socket, then load
  /// the user's data.
  Future<bool> _authenticate(Future<String> Function() action) async {
    isLoading = true;
    errorMessage = null;
    notifyListeners();
    try {
      final token = await action();
      isAuthenticated = true;
      socket.connect(token);
      await refreshAll();
      return isAuthenticated;
    } on ApiException catch (e) {
      errorMessage = e.message;
      return false;
    } on Exception catch (e) {
      errorMessage = 'Could not reach the server. $e';
      return false;
    } finally {
      isLoading = false;
      notifyListeners();
    }
  }

  /// Signs out and returns to the sign-in screen.
  Future<void> logout() async {
    _clearSession();
    errorMessage = null;
    notifyListeners();
  }

  // ------------------------------------------------------------- data ------

  /// Loads everything needed after sign-in.
  Future<void> refreshAll() async {
    await Future.wait([
      refreshAlerts(),
      refreshWatchlist(),
      refreshRuleSets(),
      refreshHealth(),
      loadPreferences(),
    ]);
    // Not awaited: outlooks can take several seconds on a cold backend cache,
    // and each card fills in as its own request returns. The summary reuses
    // the same server-side cache, so it adds no provider calls.
    unawaited(refreshOutlooks());
    unawaited(refreshSummary());
  }

  /// Dashboard refresh: alerts, every watchlist ticker's outlook, and the
  /// summary (overview, briefing, attention).
  Future<void> refreshDashboard() async {
    await Future.wait([refreshAlerts(), refreshOutlooks(), refreshSummary()]);
  }

  /// Loads the market overview, briefing and needs-attention list.
  Future<void> refreshSummary() async {
    final version = _sessionVersion;
    summaryLoading = true;
    notifyListeners();
    try {
      final loaded = await api.fetchDashboardSummary();
      if (version != _sessionVersion) return;
      summary = loaded;
      summaryError = null;
      lastDataUpdate = DateTime.now();
    } on ApiException catch (e) {
      if (version == _sessionVersion) summaryError = e.message;
    } on Exception {
      if (version == _sessionVersion) {
        summaryError = 'Could not load the market summary.';
      }
    } finally {
      if (version == _sessionVersion) {
        summaryLoading = false;
        notifyListeners();
      }
    }
  }

  // ----------------------------------------------------------- outlook -----

  /// Reloads the outlook for every watchlist ticker (dropping entries for
  /// tickers no longer watched).
  Future<void> refreshOutlooks() async {
    final tickers = watchlist.map((w) => w.ticker).toSet();
    outlooks = {
      for (final e in outlooks.entries)
        if (tickers.contains(e.key)) e.key: e.value,
    };
    await Future.wait(tickers.map(loadOutlook));
  }

  /// Loads (or reloads) one ticker's outlook card.
  Future<void> loadOutlook(String ticker) async {
    final version = _sessionVersion;
    outlooks = {
      ...outlooks,
      ticker: OutlookEntry(data: outlooks[ticker]?.data, loading: true),
    };
    notifyListeners();
    String? error;
    TickerOutlook? data;
    try {
      data = await api.fetchOutlook(ticker);
    } on ApiException catch (e) {
      error = e.message;
    } on Exception {
      error = 'Could not reach the server.';
    }
    // Dropped if the session ended or the ticker was removed meanwhile.
    if (version != _sessionVersion ||
        !watchlist.any((w) => w.ticker == ticker)) {
      return;
    }
    outlooks = {
      ...outlooks,
      ticker: OutlookEntry(
        data: data ?? outlooks[ticker]?.data,
        error: data == null ? error : null,
      ),
    };
    if (data != null) {
      lastDataUpdate = DateTime.now();
      dataError = null;
    } else {
      dataError = 'Last data refresh failed';
    }
    notifyListeners();
  }

  /// Applies new dashboard sort/filter choices.
  void updateDashboardFilters(DashboardFilters next) {
    dashboardFilters = next;
    notifyListeners();
  }

  /// Resets the dashboard filters (keeps the chosen sort).
  void clearDashboardFilters() => updateDashboardFilters(
    DashboardFilters(
      horizon: dashboardFilters.horizon,
      sort: dashboardFilters.sort,
    ),
  );

  /// Watchlist tickers to show, filtered and ordered per [dashboardFilters].
  ///
  /// Tickers still loading are kept unless a filter needs their data. Tickers
  /// with a recent confirmed alert sort first under "strongest".
  List<String> get dashboardTickers {
    final f = dashboardFilters;
    final tickers = <String>[];
    for (final item in watchlist) {
      final data = outlooks[item.ticker]?.data;
      if (f.hidesTickers && data == null) continue;
      if (f.direction != null &&
          data?.horizon(f.horizon)?.direction != f.direction) {
        continue;
      }
      if (f.alertsOnly && data?.latestAlert == null) continue;
      tickers.add(item.ticker);
    }
    HorizonOutlook? h(String t) => outlooks[t]?.data?.horizon(f.horizon);
    int alert(String t) => outlooks[t]?.data?.latestAlert != null ? 1 : 0;
    int strength(String t) => (h(t)?.score ?? 0).abs();
    int assessment(String t) => switch (h(t)?.assessment) {
      'supported' => 3,
      'unconfirmed' => 2,
      'mixed' => 1,
      _ => 0, // conflicting or insufficient never lead
    };
    num key(String t) => switch (f.sort) {
      OutlookSort.recommended =>
        alert(t) * 10000 + assessment(t) * 1000 + strength(t),
      OutlookSort.direction => h(t)?.score ?? 0,
      OutlookSort.strength => strength(t),
      OutlookSort.reliability =>
        (h(t)?.reliability.rank ?? 0) * 1000 + strength(t),
      OutlookSort.dailyMove => (outlooks[t]?.data?.changePct ?? 0).abs(),
      OutlookSort.developments => summary?.developmentsFor(t) ?? 0,
      OutlookSort.alphabetical => 0,
    };
    tickers.sort((a, b) {
      final byKey = key(b).compareTo(key(a));
      return byKey != 0 ? byKey : a.compareTo(b);
    });
    return tickers;
  }

  // -------------------------------------------------------- onboarding -----

  /// Asks the server whether this user has completed onboarding.
  Future<void> loadPreferences() async {
    final version = _sessionVersion;
    try {
      final completed = await api.fetchOnboardingCompleted();
      if (version == _sessionVersion) onboardingCompleted = completed;
    } on Exception {
      // Unknown stays unknown: better to skip the guide once than to nag.
      if (version == _sessionVersion) onboardingCompleted = null;
    }
    notifyListeners();
  }

  /// Records that the user acknowledged the welcome guide.
  Future<void> completeOnboarding() async {
    onboardingCompleted = true;
    notifyListeners();
    try {
      await api.setOnboardingCompleted(true);
    } on Exception {
      // Saved locally for this session; the server copy retries next time.
    }
  }

  /// Which provider implementation the backend actually chose, per service.
  ///
  /// Empty means "not known yet" -- deliberately distinct from "mock", so the
  /// badge can stay hidden rather than claim the data is fake.
  Map<String, String> providerSelection = const {};

  bool get hasLiveProviders =>
      providerSelection.values.any((v) => v != 'mock' && v != 'paper_mock');

  bool get hasMockProviders =>
      providerSelection.values.any((v) => v == 'mock' || v == 'paper_mock');

  /// Loads which data provider is live for each service (for the Settings
  /// page and the header's data-status chip).
  Future<void> refreshHealth() async {
    try {
      final body = await api.health();
      final services = body['services'];
      providerSelection = services is Map
          ? services.map((k, v) => MapEntry(k.toString(), v.toString()))
          : const {};
    } on Exception {
      // A dead /health is not worth a banner over the alert list; an unknown
      // data mode simply hides the badge.
      providerSelection = const {};
    }
    notifyListeners();
  }

  /// Reloads confirmed alerts using the current filters.
  Future<void> refreshAlerts() async {
    final version = _sessionVersion;
    isLoading = true;
    notifyListeners();
    try {
      final loaded = await api.fetchAlerts(
        tickers: filters.tickers,
        catalystTypes: filters.catalystTypes,
        direction: filters.direction,
        minConfidence: filters.minConfidence,
        confirmedOnly: filters.confirmedOnly,
        sortBy: filters.sortBy,
      );
      if (version != _sessionVersion) return;
      alerts = loaded;
      lastDataUpdate = DateTime.now();
      unseenAlertIds.clear();
      errorMessage = null;
    } on ApiException catch (e) {
      if (version == _sessionVersion) errorMessage = e.message;
    } on Exception catch (e) {
      errorMessage = 'Could not load alerts. $e';
    } finally {
      isLoading = false;
      notifyListeners();
    }
  }

  /// Reloads the watchlist.
  Future<void> refreshWatchlist() async {
    final version = _sessionVersion;
    try {
      final loaded = await api.fetchWatchlist();
      if (version == _sessionVersion) watchlist = loaded;
    } on Exception catch (e) {
      if (version == _sessionVersion) {
        errorMessage = 'Could not load watchlist. $e';
      }
    }
    notifyListeners();
  }

  /// Reloads the saved rule sets. Returns false if the request failed.
  Future<bool> refreshRuleSets() async {
    final version = _sessionVersion;
    try {
      final loaded = await api.fetchRuleSets();
      if (version != _sessionVersion) return false;
      ruleSets = loaded;
      errorMessage = null;
    } on Exception catch (e) {
      if (version == _sessionVersion) {
        errorMessage = 'Could not load rule sets. $e';
      }
      notifyListeners();
      return false;
    }
    notifyListeners();
    return true;
  }

  /// Adds a ticker, then loads its outlook card and refreshes the summary.
  Future<void> addTicker(String ticker) async {
    final version = _sessionVersion;
    try {
      final item = await api.addTicker(ticker.trim().toUpperCase());
      if (version != _sessionVersion) return;
      watchlist = [...watchlist, item]
        ..sort((a, b) => a.ticker.compareTo(b.ticker));
      errorMessage = null;
      unawaited(loadOutlook(item.ticker));
      unawaited(refreshSummary());
    } on ApiException catch (e) {
      if (!e.isUnauthorized || isAuthenticated) errorMessage = e.message;
    }
    notifyListeners();
  }

  /// Suggestions for the watchlist field. Never throws: a failed lookup just
  /// means no suggestions, and the user can still add a ticker by hand.
  Future<List<SymbolMatch>> searchSymbols(String query) async {
    if (query.trim().isEmpty) return const [];
    try {
      return await api.searchSymbols(query.trim());
    } on Exception {
      return const [];
    }
  }

  /// Removes a ticker along with its card, alerts and attention items.
  Future<void> removeTicker(String ticker) async {
    final version = _sessionVersion;
    try {
      await api.removeTicker(ticker);
      if (version != _sessionVersion) return;
      watchlist = watchlist.where((w) => w.ticker != ticker).toList();
      // Its card and alerts leave the dashboard with it.
      outlooks = {...outlooks}..remove(ticker);
      alerts = alerts.where((a) => a.ticker != ticker).toList();
      final s = summary;
      if (s != null) {
        summary = DashboardSummary(
          generatedAt: s.generatedAt,
          marketOpen: s.marketOpen,
          briefing: s.briefing,
          attention: s.attention.where((a) => a.ticker != ticker).toList(),
          overview: s.overview,
        );
      }
    } on ApiException catch (e) {
      if (!e.isUnauthorized || isAuthenticated) errorMessage = e.message;
    }
    notifyListeners();
  }

  /// Makes rule set [id] the active one used to confirm alerts.
  Future<void> activateRuleSet(int id) async {
    final version = _sessionVersion;
    try {
      errorMessage = null;
      await api.activateRuleSet(id);
      if (version != _sessionVersion) return;
      await refreshRuleSets();
    } on ApiException catch (e) {
      if (!e.isUnauthorized || isAuthenticated) errorMessage = e.message;
      notifyListeners();
    } on Exception catch (e) {
      errorMessage = 'Could not activate rule set. $e';
      notifyListeners();
    }
  }

  /// Saves a new rule set. Returns true on success.
  Future<bool> createRuleSet({
    required String name,
    required String combinator,
    required List<RuleSpec> rules,
    required bool isActive,
  }) async {
    final version = _sessionVersion;
    errorMessage = null;
    try {
      final created = await api.createRuleSet(
        name: name,
        combinator: combinator,
        rules: rules,
        isActive: isActive,
      );
      if (version != _sessionVersion) return false;
      // Keep the saved result even if the follow-up GET fails; do not invite
      // a duplicate POST by reporting a successful save as a failed save.
      ruleSets = [
        for (final existing in ruleSets)
          RuleSet(
            id: existing.id,
            name: existing.name,
            combinator: existing.combinator,
            isActive: created.isActive ? false : existing.isActive,
            rules: existing.rules,
          ),
        created,
      ];
      await refreshRuleSets();
      return version == _sessionVersion;
    } on ApiException catch (e) {
      if (version == _sessionVersion) errorMessage = e.message;
      return false;
    } on Exception {
      if (version == _sessionVersion) {
        errorMessage = 'Could not reach the server. Please try again.';
      }
      return false;
    } finally {
      notifyListeners();
    }
  }

  /// Saves changes to an existing rule set. Returns true on success.
  Future<bool> updateRuleSet({
    required int id,
    required String name,
    required String combinator,
    required List<RuleSpec> rules,
  }) async {
    final version = _sessionVersion;
    errorMessage = null;
    try {
      final updated = await api.updateRuleSet(
        id: id,
        name: name,
        combinator: combinator,
        rules: rules,
      );
      if (version != _sessionVersion) return false;
      // Show the saved edit even if the follow-up GET fails.
      ruleSets = [
        for (final existing in ruleSets) existing.id == id ? updated : existing,
      ];
      await refreshRuleSets();
      return version == _sessionVersion;
    } on ApiException catch (e) {
      if (version == _sessionVersion) errorMessage = e.message;
      return false;
    } on Exception {
      if (version == _sessionVersion) {
        errorMessage = 'Could not reach the server. Please try again.';
      }
      return false;
    } finally {
      notifyListeners();
    }
  }

  /// Deletes an inactive rule set. Returns true on success.
  Future<bool> deleteRuleSet(int id) async {
    final version = _sessionVersion;
    errorMessage = null;
    try {
      await api.deleteRuleSet(id);
      if (version != _sessionVersion) return false;
      ruleSets = ruleSets.where((r) => r.id != id).toList();
      return true;
    } on ApiException catch (e) {
      if (version == _sessionVersion &&
          (!e.isUnauthorized || isAuthenticated)) {
        errorMessage = e.message;
      }
      return false;
    } on Exception {
      if (version == _sessionVersion) {
        errorMessage = 'Could not reach the server. Please try again.';
      }
      return false;
    } finally {
      notifyListeners();
    }
  }

  // ----------------------------------------------------------- filters -----

  /// Applies new alert filters and reloads alerts from the server.
  void updateFilters(AlertFilters next) {
    filters = next;
    notifyListeners();
    refreshAlerts();
  }

  /// Removes all alert filters.
  void clearFilters() => updateFilters(const AlertFilters());

  // ------------------------------------------------------------ socket -----

  /// Handles an alert pushed live over the WebSocket: adds it to the list
  /// (marked as new) if it belongs to the user's watchlist and filters.
  void _onPushedAlert(Alert alert) {
    if (!isAuthenticated) return;
    // Only watchlist tickers are shown, matching the backend's /alerts rule.
    if (!watchlist.any((w) => w.ticker == alert.ticker)) return;
    // Drop a push that the current filters would hide, so the list stays
    // consistent with what the user asked to see.
    if (!_matchesFilters(alert)) return;
    // The ticker's card shows its latest alert; refresh it.
    unawaited(loadOutlook(alert.ticker));

    alerts = [alert, ...alerts.where((a) => a.id != alert.id)];
    if (filters.sortBy == 'confidence') {
      alerts.sort((a, b) => b.confidence.compareTo(a.confidence));
    }
    unseenAlertIds.add(alert.id);
    notifyListeners();
  }

  /// Whether [alert] passes the current alert filters (same rules as the
  /// server applies).
  bool _matchesFilters(Alert alert) {
    if (filters.confirmedOnly && alert.status != AlertStatus.confirmed) {
      return false;
    }
    if (filters.direction != null && alert.direction != filters.direction) {
      return false;
    }
    if (alert.confidence < filters.minConfidence) return false;
    if (filters.tickers.isNotEmpty && !filters.tickers.contains(alert.ticker)) {
      return false;
    }
    if (filters.catalystTypes.isNotEmpty &&
        !filters.catalystTypes.contains(alert.catalystType)) {
      return false;
    }
    return true;
  }

  /// Releases timers, subscriptions and network connections.
  @override
  void dispose() {
    api.onUnauthorized = null;
    clock.dispose();
    _socketSub.cancel();
    _statusSub.cancel();
    socket.dispose();
    api.dispose();
    super.dispose();
  }
}
