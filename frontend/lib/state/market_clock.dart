/// The one application-wide market clock.
///
/// A single one-second timer drives every place the session widget appears;
/// pages never start their own. The session timeline comes from the backend
/// once and is ticked through locally, so the clock costs no requests until
/// the timeline nears its end (or every few hours, to pick up announced
/// closures). Device clock drift is corrected against the server's time.
library;

import 'dart:async';

import 'package:flutter/foundation.dart';

import '../models/market_session.dart';

/// Ticks once a second and notifies listeners (the header widget), which
/// then redraw the open/closed status and countdown.
class MarketClock extends ChangeNotifier {
  MarketClock({required this.fetch, DateTime Function()? clock})
    : _clock = clock ?? DateTime.now;

  /// Loads the session timeline from the backend. Tests supply a fake.
  final Future<MarketSessionData> Function() fetch;
  final DateTime Function() _clock;

  /// Refetch every few hours to pick up announced closures, and wait a
  /// minute before retrying after a failed fetch.
  static const refreshEvery = Duration(hours: 3);
  static const retryAfter = Duration(seconds: 60);

  MarketSessionData? data;
  String? error;
  /// Difference between the server clock and this device's clock.
  Duration _skew = Duration.zero;
  Timer? _timer;
  bool _fetching = false;
  DateTime? _fetchedAt;
  DateTime? _retryAt;

  /// Whether the once-a-second timer is running.
  bool get isRunning => _timer != null;

  /// Corrected current time (UTC).
  DateTime get now => _clock().toUtc().add(_skew);

  /// What the header should display right now.
  SessionView get view => sessionViewAt(data, now);

  /// Starts ticking and loads the timeline. Safe to call more than once.
  void start() {
    if (_timer != null) return;
    _timer = Timer.periodic(const Duration(seconds: 1), (_) => tick());
    unawaited(refresh());
  }

  /// Stops ticking and forgets the timeline (used on sign-out).
  void stop() {
    _timer?.cancel();
    _timer = null;
    data = null;
    error = null;
  }

  /// One clock step: refetch if the timeline is ending or old, then redraw.
  void tick() {
    final current = now;
    final d = data;
    final due =
        d == null ||
        current.isAfter(d.validUntil.subtract(const Duration(hours: 12))) ||
        (_fetchedAt != null && current.difference(_fetchedAt!) > refreshEvery);
    final retryOk = _retryAt == null || current.isAfter(_retryAt!);
    if (due && retryOk) unawaited(refresh());
    notifyListeners();
  }

  /// Fetches the timeline and measures clock skew against the server.
  Future<void> refresh() async {
    if (_fetching) return;
    _fetching = true;
    try {
      final sent = _clock().toUtc();
      final result = await fetch();
      final received = _clock().toUtc();
      // Assume the server stamped its time halfway through the round trip.
      final midpoint = sent.add(received.difference(sent) ~/ 2);
      _skew = result.serverTime.difference(midpoint);
      data = result;
      error = null;
      _fetchedAt = now;
      _retryAt = null;
    } on Object catch (e) {
      // Keep any schedule we already have: it stays valid for days.
      error = 'Market schedule unavailable';
      _retryAt = now.add(retryAfter);
      debugPrint('Market session fetch failed: $e');
    } finally {
      _fetching = false;
      notifyListeners();
    }
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }
}
