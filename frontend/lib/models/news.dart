/// Mirrors of the news, filing-feed and discover schemas in
/// backend/app/schemas.py.
///
/// Each class is a plain, immutable data holder with a `fromJson` factory that
/// turns the backend's JSON into typed Dart objects. Missing fields get safe
/// defaults so a partial response never crashes the UI.
library;

import 'outlook.dart';

// Small JSON helpers used by every factory below:
//  _d       - a number (int or double) as double, or null if absent.
//  _t       - an ISO-8601 timestamp string as DateTime (now if unparsable).
//  _strings - a JSON array as a list of strings.
double? _d(Object? v) => v is num ? v.toDouble() : null;
DateTime _t(Object? v) =>
    (v is String ? DateTime.tryParse(v) : null) ?? DateTime.now();
List<String> _strings(Object? v) => [
  for (final s in v as List? ?? const []) s.toString(),
];

/// One news headline on the News page, with its tone and relevance tags.
class NewsArticle {
  const NewsArticle({
    required this.id,
    required this.headline,
    required this.tickers,
    required this.company,
    required this.publishedAt,
    required this.source,
    required this.sentiment,
    required this.relevance,
    required this.summary,
    required this.similarCount,
    required this.similarSources,
    this.url,
  });

  final String id;
  final String headline;
  final List<String> tickers;
  final String company;
  final DateTime publishedAt;
  final String source;

  /// Tone of the wording: positive | negative | neutral | uncertain.
  final String sentiment;

  /// high | medium | market.
  final String relevance;
  final String summary;
  // How many near-duplicate stories (from other outlets) were merged into
  // this one, and which outlets they came from.
  final int similarCount;
  final List<String> similarSources;
  final String? url;

  factory NewsArticle.fromJson(Map<String, dynamic> j) => NewsArticle(
    id: j['id'] as String? ?? '',
    headline: j['headline'] as String? ?? '',
    tickers: _strings(j['tickers']),
    company: j['company'] as String? ?? '',
    publishedAt: _t(j['published_at']),
    source: j['source'] as String? ?? '',
    sentiment: j['sentiment'] as String? ?? 'neutral',
    relevance: j['relevance'] as String? ?? 'market',
    summary: j['summary'] as String? ?? '',
    similarCount: (j['similar_count'] as num?)?.toInt() ?? 0,
    similarSources: _strings(j['similar_sources']),
    url: j['url'] as String?,
  );
}

/// The whole news response: the articles plus which providers supplied them.
class NewsFeed {
  const NewsFeed({
    required this.articles,
    required this.sources,
    required this.note,
  });

  final List<NewsArticle> articles;
  final List<String> sources;
  final String note;

  factory NewsFeed.fromJson(Map<String, dynamic> j) => NewsFeed(
    articles: [
      for (final a in j['articles'] as List? ?? const [])
        NewsArticle.fromJson(a as Map<String, dynamic>),
    ],
    sources: _strings(j['sources']),
    note: j['note'] as String? ?? '',
  );
}

/// One transaction inside an SEC Form 4 insider filing (a buy, sale, grant,
/// option exercise, tax withholding...).
class InsiderTradeInfo {
  const InsiderTradeInfo({
    required this.kind,
    required this.label,
    this.shares,
    this.price,
    this.valueUsd,
    this.derivative = false,
  });

  final String kind;
  final String label;
  final double? shares;
  final double? price;
  final double? valueUsd;
  final bool derivative;

  /// True for real buys/sells on the open market, which say more about an
  /// insider's view than automatic grants or tax withholding.
  bool get isMarketTrade => kind.startsWith('open_market');

  factory InsiderTradeInfo.fromJson(Map<String, dynamic> j) => InsiderTradeInfo(
    kind: j['kind'] as String? ?? 'other',
    label: j['label'] as String? ?? '',
    shares: _d(j['shares']),
    price: _d(j['price']),
    valueUsd: _d(j['value_usd']),
    derivative: j['derivative'] as bool? ?? false,
  );
}

/// Who filed a Form 4 (name and role) and the trades it reported.
class InsiderDetail {
  const InsiderDetail({
    required this.owner,
    required this.role,
    required this.summary,
    required this.trades,
  });

  final String owner;
  final String role;
  final String summary;
  final List<InsiderTradeInfo> trades;

  factory InsiderDetail.fromJson(Map<String, dynamic> j) => InsiderDetail(
    owner: j['owner'] as String? ?? '',
    role: j['role'] as String? ?? '',
    summary: j['summary'] as String? ?? '',
    trades: [
      for (final t in j['trades'] as List? ?? const [])
        InsiderTradeInfo.fromJson(t as Map<String, dynamic>),
    ],
  );
}

/// One SEC filing shown on the News & Filings page.
class FilingItem {
  const FilingItem({
    required this.ticker,
    required this.company,
    required this.form,
    required this.filedAt,
    required this.description,
    required this.summary,
    this.insider,
    this.url,
  });

  final String ticker;
  final String company;
  final String form;
  final DateTime filedAt;
  final String description;
  final String summary;
  final InsiderDetail? insider;
  final String? url;

  /// Group for the form-type filter.
  String get group => switch (form.split('/').first) {
    '4' => 'Form 4',
    '8-K' => '8-K',
    '10-K' || '10-Q' => '10-K / 10-Q',
    'S-1' || 'S-3' => 'S-1 / S-3',
    _ => '13D / 13G',
  };

  factory FilingItem.fromJson(Map<String, dynamic> j) => FilingItem(
    ticker: j['ticker'] as String? ?? '',
    company: j['company'] as String? ?? '',
    form: j['form'] as String? ?? '',
    filedAt: _t(j['filed_at']),
    description: j['description'] as String? ?? '',
    summary: j['summary'] as String? ?? '',
    insider: j['insider'] is Map<String, dynamic>
        ? InsiderDetail.fromJson(j['insider'] as Map<String, dynamic>)
        : null,
    url: j['url'] as String?,
  );
}

/// The whole filings response.
class FilingFeed {
  const FilingFeed({required this.filings, required this.note});

  final List<FilingItem> filings;
  final String note;

  factory FilingFeed.fromJson(Map<String, dynamic> j) => FilingFeed(
    filings: [
      for (final f in j['filings'] as List? ?? const [])
        FilingItem.fromJson(f as Map<String, dynamic>),
    ],
    note: j['note'] as String? ?? '',
  );
}

/// One stock's quick-scan reading for one horizon (day, week or month) on the
/// Discover page.
class DiscoverHorizon {
  const DiscoverHorizon({
    required this.key,
    required this.direction,
    required this.score,
    required this.signalStrength,
    required this.reliability,
    required this.assessment,
  });

  final String key;
  final Lean direction;
  final int score;
  final int signalStrength;
  final Reliability reliability;
  final String assessment;

  factory DiscoverHorizon.fromJson(Map<String, dynamic> j) => DiscoverHorizon(
    key: j['key'] as String? ?? '',
    direction: Lean.fromWire(j['direction'] as String?),
    score: (j['score'] as num?)?.toInt() ?? 0,
    signalStrength: (j['signal_strength'] as num?)?.toInt() ?? 0,
    reliability: Reliability.fromWire(j['reliability'] as String?),
    assessment: j['assessment'] as String? ?? 'mixed',
  );
}

/// One stock in the Discover scan: price, today's change, relative volume,
/// news count and the three horizon readings.
class DiscoverRow {
  const DiscoverRow({
    required this.ticker,
    required this.name,
    required this.horizons,
    required this.newsCount,
    required this.warnings,
    this.price,
    this.changePct,
    this.relativeVolume,
    this.topHeadline,
  });

  final String ticker;
  final String name;
  final double? price;
  final double? changePct;
  final double? relativeVolume;
  final List<DiscoverHorizon> horizons;
  final int newsCount;
  final String? topHeadline;
  final int warnings;

  /// The reading for [key] ("day", "week" or "month"), or null if missing.
  DiscoverHorizon? horizon(String key) {
    for (final h in horizons) {
      if (h.key == key) return h;
    }
    return null;
  }

  factory DiscoverRow.fromJson(Map<String, dynamic> j) => DiscoverRow(
    ticker: j['ticker'] as String? ?? '',
    name: j['name'] as String? ?? '',
    price: _d(j['price']),
    changePct: _d(j['change_pct']),
    relativeVolume: _d(j['relative_volume']),
    horizons: [
      for (final h in j['horizons'] as List? ?? const [])
        DiscoverHorizon.fromJson(h as Map<String, dynamic>),
    ],
    newsCount: (j['news_count'] as num?)?.toInt() ?? 0,
    topHeadline: j['top_headline'] as String?,
    warnings: (j['warnings'] as num?)?.toInt() ?? 0,
  );
}

/// The whole Discover response: which stocks were scanned, when, whether a
/// scan is still running, and one row per stock.
class DiscoverResult {
  const DiscoverResult({
    required this.universeLabel,
    required this.universe,
    required this.scanning,
    required this.refreshMinutes,
    required this.rows,
    required this.note,
    this.scannedAt,
  });

  final String universeLabel;
  final List<String> universe;
  final DateTime? scannedAt;
  final bool scanning;
  final int refreshMinutes;
  final List<DiscoverRow> rows;
  final String note;

  factory DiscoverResult.fromJson(Map<String, dynamic> j) => DiscoverResult(
    universeLabel: j['universe_label'] as String? ?? '',
    universe: _strings(j['universe']),
    scannedAt: j['scanned_at'] is String
        ? DateTime.tryParse(j['scanned_at'] as String)
        : null,
    scanning: j['scanning'] as bool? ?? false,
    refreshMinutes: (j['refresh_minutes'] as num?)?.toInt() ?? 30,
    rows: [
      for (final r in j['rows'] as List? ?? const [])
        DiscoverRow.fromJson(r as Map<String, dynamic>),
    ],
    note: j['note'] as String? ?? '',
  );
}
