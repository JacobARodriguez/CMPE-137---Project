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

  /// Alerts that arrived over the socket since the last manual refresh, so the
  /// UI can badge them as new.
  final Set<int> unseenAlertIds = {};
  int _sessionVersion = 0;

  void _expireSession() {
    _clearSession();
    errorMessage = 'Your session expired. Please sign in again.';
    notifyListeners();
  }

  void _clearSession() {
    _sessionVersion++;
    unawaited(socket.disconnect());
    api.logout();
    isAuthenticated = false;
    alerts = [];
    watchlist = [];
    ruleSets = [];
    filters = const AlertFilters();
    unseenAlertIds.clear();
  }

  // -------------------------------------------------------------- auth -----

  Future<bool> login(String email, String password) =>
      _authenticate(() => api.login(email, password));

  Future<bool> register(String email, String password) =>
      _authenticate(() => api.register(email, password));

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

  Future<void> logout() async {
    _clearSession();
    errorMessage = null;
    notifyListeners();
  }

  // ------------------------------------------------------------- data ------

  Future<void> refreshAll() async {
    await Future.wait([
      refreshAlerts(),
      refreshWatchlist(),
      refreshRuleSets(),
      refreshHealth(),
    ]);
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

  Future<void> addTicker(String ticker) async {
    final version = _sessionVersion;
    try {
      final item = await api.addTicker(ticker.trim().toUpperCase());
      if (version != _sessionVersion) return;
      watchlist = [...watchlist, item]
        ..sort((a, b) => a.ticker.compareTo(b.ticker));
      errorMessage = null;
    } on ApiException catch (e) {
      if (!e.isUnauthorized || isAuthenticated) errorMessage = e.message;
    }
    notifyListeners();
  }

  Future<void> removeTicker(String ticker) async {
    final version = _sessionVersion;
    try {
      await api.removeTicker(ticker);
      if (version != _sessionVersion) return;
      watchlist = watchlist.where((w) => w.ticker != ticker).toList();
    } on ApiException catch (e) {
      if (!e.isUnauthorized || isAuthenticated) errorMessage = e.message;
    }
    notifyListeners();
  }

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

  // ----------------------------------------------------------- filters -----

  void updateFilters(AlertFilters next) {
    filters = next;
    notifyListeners();
    refreshAlerts();
  }

  void clearFilters() => updateFilters(const AlertFilters());

  // ------------------------------------------------------------ socket -----

  void _onPushedAlert(Alert alert) {
    if (!isAuthenticated) return;
    // Drop a push that the current filters would hide, so the list stays
    // consistent with what the user asked to see.
    if (!_matchesFilters(alert)) return;

    alerts = [alert, ...alerts.where((a) => a.id != alert.id)];
    if (filters.sortBy == 'confidence') {
      alerts.sort((a, b) => b.confidence.compareTo(a.confidence));
    }
    unseenAlertIds.add(alert.id);
    notifyListeners();
  }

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

  @override
  void dispose() {
    api.onUnauthorized = null;
    _socketSub.cancel();
    _statusSub.cancel();
    socket.dispose();
    api.dispose();
    super.dispose();
  }
}
