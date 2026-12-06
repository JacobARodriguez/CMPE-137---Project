/// Mirrors of `MarketIndicatorResponse`, `AttentionItemResponse` and
/// `DashboardSummaryResponse` in backend/app/schemas.py.
library;

/// JSON helpers: a number as double / an ISO timestamp as DateTime, or null.
double? _d(Object? v) => v is num ? v.toDouble() : null;
DateTime? _t(Object? v) => v is String ? DateTime.tryParse(v) : null;

/// One market overview tile (S&P 500, Nasdaq, Dow, volatility). Each is
/// measured through a liquid ETF, e.g. SPY for the S&P 500.
class MarketIndicator {
  const MarketIndicator({
    required this.key,
    required this.name,
    required this.symbol,
    required this.basis,
    required this.dataLabel,
    this.proxy,
    this.value,
    this.changePct,
    this.asOf,
  });

  final String key;
  final String name;
  final String symbol;

  /// What is actually measured, e.g. "Measured with SPY, an ETF that ...".
  final String? proxy;
  final double? value;
  final double? changePct;

  /// "today so far" | "last session" | "unavailable".
  final String basis;
  final DateTime? asOf;
  final String dataLabel;

  bool get available => value != null;

  factory MarketIndicator.fromJson(Map<String, dynamic> j) => MarketIndicator(
    key: j['key'] as String? ?? '',
    name: j['name'] as String? ?? '',
    symbol: j['symbol'] as String? ?? '',
    proxy: j['proxy'] as String?,
    value: _d(j['value']),
    changePct: _d(j['change_pct']),
    basis: j['basis'] as String? ?? 'unavailable',
    asOf: _t(j['as_of']),
    dataLabel: j['data_label'] as String? ?? '',
  );
}

/// One "Needs attention" item: what happened, to which stock, how severe
/// (3 high, 2 medium, 1 low), and where tapping it should go.
class AttentionItem {
  const AttentionItem({
    required this.id,
    required this.kind,
    required this.severity,
    required this.ticker,
    required this.title,
    required this.detail,
    required this.linkKind,
    this.at,
    this.url,
  });

  final String id;

  /// price_move | unusual_volume | reversal | conflict | news | filing |
  /// earnings | missing_data
  final String kind;

  /// 3 high, 2 medium, 1 low.
  final int severity;
  final String ticker;
  final String title;
  final String detail;
  final DateTime? at;

  /// "stock" | "filing" | "news".
  final String linkKind;
  final String? url;

  factory AttentionItem.fromJson(Map<String, dynamic> j) => AttentionItem(
    id: j['id'] as String? ?? '',
    kind: j['kind'] as String? ?? '',
    severity: (j['severity'] as num?)?.toInt() ?? 1,
    ticker: j['ticker'] as String? ?? '',
    title: j['title'] as String? ?? '',
    detail: j['detail'] as String? ?? '',
    at: _t(j['at']),
    linkKind: j['link_kind'] as String? ?? 'stock',
    url: j['url'] as String?,
  );
}

/// The dashboard summary: market overview tiles, briefing sentences and the
/// needs-attention list.
class DashboardSummary {
  const DashboardSummary({
    required this.generatedAt,
    required this.marketOpen,
    required this.briefing,
    required this.attention,
    required this.overview,
  });

  final DateTime generatedAt;
  final bool marketOpen;
  final List<String> briefing;
  final List<AttentionItem> attention;
  final List<MarketIndicator> overview;

  /// Developments per ticker, weighted by severity (for the sort order).
  int developmentsFor(String ticker) => attention
      .where((a) => a.ticker == ticker)
      .fold(0, (sum, a) => sum + a.severity);

  factory DashboardSummary.fromJson(Map<String, dynamic> j) => DashboardSummary(
    generatedAt: _t(j['generated_at']) ?? DateTime.now(),
    marketOpen: j['market_open'] as bool? ?? false,
    briefing: [
      for (final s in j['briefing'] as List? ?? const []) s.toString(),
    ],
    attention: [
      for (final a in j['attention'] as List? ?? const [])
        AttentionItem.fromJson(a as Map<String, dynamic>),
    ],
    overview: [
      for (final o in j['overview'] as List? ?? const [])
        MarketIndicator.fromJson(o as Map<String, dynamic>),
    ],
  );
}
