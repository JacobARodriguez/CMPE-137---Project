/// Mirror of `MarketSessionResponse` plus the pure logic that turns it into
/// what the clock shows at a given instant. No timers or I/O here, so every
/// boundary can be unit-tested with a fixed "now".
library;

import 'package:intl/intl.dart';

/// Parses an ISO-8601 timestamp from the server as a UTC DateTime.
DateTime _utc(Object? v) => DateTime.parse(v as String).toUtc();

/// A stretch of time with one market state (e.g. "regular" 9:30-16:00 ET),
/// as UTC start/end instants supplied by the backend.
class SessionSegment {
  const SessionSegment(this.start, this.end, this.state);
  final DateTime start;
  final DateTime end;
  final String state;

  factory SessionSegment.fromJson(Map<String, dynamic> j) =>
      SessionSegment(_utc(j['start']), _utc(j['end']), j['state'] as String);
}

/// New York's UTC offset from [start] onward (changes at daylight saving),
/// with its abbreviation (EST / EDT).
class OffsetSpan {
  const OffsetSpan(this.start, this.offsetSeconds, this.abbreviation);
  final DateTime start;
  final int offsetSeconds;
  final String abbreviation;

  factory OffsetSpan.fromJson(Map<String, dynamic> j) => OffsetSpan(
    _utc(j['start']),
    (j['offset_seconds'] as num).toInt(),
    j['abbreviation'] as String? ?? '',
  );
}

/// One trading day's open and close times, and whether it closes early.
class TradingDayInfo {
  const TradingDayInfo({
    required this.date,
    required this.open,
    required this.close,
    required this.earlyClose,
  });

  /// New York calendar date (time fields are zero).
  final DateTime date;
  final DateTime open;
  final DateTime close;
  final bool earlyClose;

  factory TradingDayInfo.fromJson(Map<String, dynamic> j) => TradingDayInfo(
    date: DateTime.parse(j['date'] as String),
    open: _utc(j['open']),
    close: _utc(j['close']),
    earlyClose: j['early_close'] as bool? ?? false,
  );
}

/// Everything the backend sends about the market calendar for the coming
/// days. The app computes the live open/closed state from this locally, so the
/// clock keeps ticking each second without asking the server.
class MarketSessionData {
  const MarketSessionData({
    required this.serverTime,
    required this.segments,
    required this.offsets,
    required this.tradingDays,
    required this.validUntil,
    required this.source,
    this.holidayName,
    this.closures = const {},
  });

  final DateTime serverTime;
  final List<SessionSegment> segments;
  final List<OffsetSpan> offsets;
  final List<TradingDayInfo> tradingDays;
  final DateTime validUntil;

  /// "alpaca" (exchange calendar API) or "rules" (published NYSE rules).
  final String source;

  /// Name of the holiday on the server's current New York date, if any.
  final String? holidayName;

  /// Named weekday closures across the window, by New York date.
  final Map<DateTime, String> closures;

  factory MarketSessionData.fromJson(Map<String, dynamic> j) =>
      MarketSessionData(
        serverTime: _utc(j['server_time']),
        segments: [
          for (final s in j['segments'] as List? ?? const [])
            SessionSegment.fromJson(s as Map<String, dynamic>),
        ],
        offsets: [
          for (final o in j['offsets'] as List? ?? const [])
            OffsetSpan.fromJson(o as Map<String, dynamic>),
        ],
        tradingDays: [
          for (final d in j['trading_days'] as List? ?? const [])
            TradingDayInfo.fromJson(d as Map<String, dynamic>),
        ],
        validUntil: _utc(j['valid_until']),
        source: j['source'] as String? ?? 'rules',
        holidayName: j['holiday_name'] as String?,
        closures: {
          for (final c in j['closures'] as List? ?? const [])
            DateTime.parse((c as Map<String, dynamic>)['date'] as String):
                c['name'] as String,
        },
      );
}

/// Session state the UI shows. `unknown` when there is no usable schedule.
enum SessionState {
  regular('MARKET OPEN'),
  preMarket('PRE-MARKET'),
  afterHours('AFTER-HOURS'),
  closed('MARKET CLOSED'),
  unknown('STATUS UNAVAILABLE');

  const SessionState(this.label);
  final String label;

  /// Converts the server's state string into the enum.
  static SessionState fromWire(String value) => switch (value) {
    'regular' => SessionState.regular,
    'pre_market' => SessionState.preMarket,
    'after_hours' => SessionState.afterHours,
    'closed' => SessionState.closed,
    _ => SessionState.unknown,
  };
}

/// Everything the clock widget displays at one instant.
class SessionView {
  const SessionView({
    required this.state,
    required this.nyWallClock,
    required this.abbreviation,
    required this.countdown,
    this.detail,
    this.lastSession,
  });

  final SessionState state;

  /// New York wall-clock time, held in a UTC DateTime so formatting prints
  /// the New York fields regardless of the device's own time zone.
  final DateTime? nyWallClock;
  final String abbreviation;

  /// "Closes in 5h 17m", "Next open: Mon, Dec 7 · 9:30 AM", ...
  final String countdown;

  /// Extra context: "Regular market closed", "Thanksgiving Day", ...
  final String? detail;

  /// Most recent completed regular session, shown while closed.
  final DateTime? lastSession;

  String get dateText => nyWallClock == null
      ? ''
      : DateFormat('EEE, MMM d, y').format(nyWallClock!);

  String get timeText => nyWallClock == null
      ? '--:--:--'
      : '${DateFormat('hh:mm:ss a').format(nyWallClock!)} $abbreviation';

  static const unavailable = SessionView(
    state: SessionState.unknown,
    nyWallClock: null,
    abbreviation: '',
    countdown: 'Market schedule unavailable',
  );
}

/// Countdown text: "2d 5h" for long waits, "3h 07m" within a day, and
/// "12m 05s" in the last hour.
String formatCountdown(Duration d) {
  if (d.isNegative) d = Duration.zero;
  final h = d.inHours;
  final m = d.inMinutes % 60;
  final s = d.inSeconds % 60;
  if (h >= 24) return '${d.inDays}d ${h % 24}h';
  if (h > 0) return '${h}h ${m.toString().padLeft(2, '0')}m';
  return '${m}m ${s.toString().padLeft(2, '0')}s';
}

/// New York wall clock for [utcNow] from the offset spans (DST-aware).
(DateTime, String)? nyClock(MarketSessionData data, DateTime utcNow) {
  OffsetSpan? span;
  for (final o in data.offsets) {
    if (!o.start.isAfter(utcNow)) span = o;
  }
  span ??= data.offsets.isEmpty ? null : data.offsets.first;
  if (span == null) return null;
  return (utcNow.add(Duration(seconds: span.offsetSeconds)), span.abbreviation);
}

/// Works out what the header should show at [utcNow]: the current state,
/// New York time, a countdown to the next open/close, and any note (holiday,
/// early close). Returns an "unavailable" view if the data is missing or
/// out of date.
SessionView sessionViewAt(MarketSessionData? data, DateTime utcNow) {
  if (data == null || utcNow.isAfter(data.validUntil)) {
    return SessionView.unavailable;
  }
  SessionSegment? segment;
  for (final s in data.segments) {
    if (!utcNow.isBefore(s.start) && utcNow.isBefore(s.end)) {
      segment = s;
      break;
    }
  }
  final clock = nyClock(data, utcNow);
  if (segment == null || clock == null) return SessionView.unavailable;
  final (wall, abbr) = clock;
  final state = SessionState.fromWire(segment.state);

  final nyDate = DateTime(wall.year, wall.month, wall.day);
  TradingDayInfo? today;
  TradingDayInfo? lastDone;
  TradingDayInfo? nextOpen;
  for (final d in data.tradingDays) {
    if (d.date == nyDate) today = d;
    if (!d.close.isAfter(utcNow)) lastDone = d;
    if (nextOpen == null && d.open.isAfter(utcNow)) nextOpen = d;
  }

  /// Formats a day's opening time in New York time, e.g. "Mon, Dec 8 · 9:30 AM".
  String openAt(TradingDayInfo d) {
    final offset = wall.difference(utcNow);
    return DateFormat("EEE, MMM d '·' h:mm a").format(d.open.add(offset));
  }

  final String countdown;
  String? detail;
  switch (state) {
    case SessionState.regular:
      final close = today?.close ?? segment.end;
      countdown = 'Closes in ${formatCountdown(close.difference(utcNow))}';
      if (today?.earlyClose ?? false) detail = 'Early close today at 1:00 PM';
    case SessionState.preMarket:
      detail = 'Regular market closed';
      countdown = nextOpen == null
          ? 'Opens later today'
          : 'Opens in ${formatCountdown(nextOpen.open.difference(utcNow))}';
    case SessionState.afterHours:
      detail = 'Regular market closed';
      countdown = nextOpen == null ? '' : 'Next open: ${openAt(nextOpen)}';
    case SessionState.closed || SessionState.unknown:
      if (today == null && nyDate.weekday >= DateTime.saturday) {
        detail = 'Weekend';
      } else if (today == null) {
        detail = data.closures[nyDate] ?? 'Market holiday';
      }
      countdown = nextOpen == null ? '' : 'Next open: ${openAt(nextOpen)}';
  }
  return SessionView(
    state: state,
    nyWallClock: wall,
    abbreviation: abbr,
    countdown: countdown,
    detail: detail,
    lastSession: state == SessionState.regular ? null : lastDone?.date,
  );
}
