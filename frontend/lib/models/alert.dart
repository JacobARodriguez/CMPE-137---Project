/// Client-side mirrors of the backend's Pydantic schemas.
///
/// Field names here must match `backend/app/schemas.py` exactly. Renaming a
/// field on either side is a breaking change.
library;

/// Which way an alert expects the price to move.
enum Direction { bullish, bearish }

/// Lifecycle of a catalyst: waiting for confirmation, confirmed, or expired
/// (its confirmation window closed without a matching signal).
enum AlertStatus { pending, confirmed, expired }

/// The kinds of real-world event (catalyst) that can start an alert. Each
/// has the backend's wire value, a short label and a tooltip explanation.
enum CatalystType {
  earningsSurprise(
    'earnings_surprise',
    'Earnings',
    'The company reported profits that beat or missed what analysts expected.',
  ),
  insiderBuy(
    'insider_buy',
    'Insider buy',
    'An executive or director bought shares with their own money.',
  ),
  insiderSell(
    'insider_sell',
    'Insider sell',
    'An executive or director sold shares. This is common for personal reasons.',
  ),
  optionsFlow(
    'options_flow',
    'Options flow',
    'Unusually large bets in the options market on where the price will go.',
  ),
  filing8k(
    'filing_8k',
    'Company event',
    'An 8-K filing: the company reported a major event to the SEC.',
  ),
  news('news', 'News', 'A news story that may move the price.');

  const CatalystType(this.wire, this.label, this.description);

  /// The value used on the wire; matches the backend enum.
  final String wire;

  /// Human-readable label for chips and filters.
  final String label;

  /// One-sentence plain-English explanation, shown as a tooltip.
  final String description;

  /// Looks up a catalyst type by its backend value (falls back to news).
  static CatalystType fromWire(String value) => CatalystType.values.firstWhere(
    (t) => t.wire == value,
    orElse: () => CatalystType.news,
  );
}

/// The four technical confirmation rules, with plain-English labels and
/// explanations used in the rule editor, alert tags and tooltips.
enum RuleType {
  orb(
    'orb',
    'Early breakout',
    'Opening-range breakout: the price broke above or below its range from '
        'the first minutes of trading.',
  ),
  emaCross(
    'ema_cross',
    'Trend shift',
    'EMA cross: a short-term average price crossed a longer-term one, a sign '
        'the trend may be turning.',
  ),
  volumeSpike(
    'volume_spike',
    'Volume spike',
    'Far more shares traded than usual, showing strong interest in the move.',
  ),
  vwapReclaim(
    'vwap_reclaim',
    'Average-price reclaim',
    "VWAP reclaim: the price moved back above (or below) the day's average "
        'traded price.',
  );

  const RuleType(this.wire, this.label, this.description);

  final String wire;
  final String label;

  /// One-sentence plain-English explanation, shown as a tooltip.
  final String description;

  /// Looks up a rule by its backend value (falls back to ORB).
  static RuleType _of(String wire) => RuleType.values.firstWhere(
    (r) => r.wire == wire,
    orElse: () => RuleType.orb,
  );

  /// Display label for a backend rule value, e.g. "orb" -> "Early breakout".
  static String labelFor(String wire) => _of(wire).label;

  /// Tooltip explanation for a backend rule value.
  static String descriptionFor(String wire) => _of(wire).description;
}

/// One confirmed signal -- a dashboard card.
class Alert {
  const Alert({
    required this.id,
    required this.ticker,
    required this.direction,
    required this.confidence,
    required this.why,
    required this.catalystType,
    required this.ruleTags,
    required this.status,
    required this.createdAt,
  });

  final int id;
  final String ticker;
  final Direction direction;

  /// 0..1 ranking score.
  final double confidence;

  /// Plain-English explanation built by the backend ranker.
  final String why;
  final CatalystType catalystType;
  final List<String> ruleTags;
  final AlertStatus status;
  final DateTime createdAt;

  bool get isBullish => direction == Direction.bullish;

  /// Confidence as a rounded whole percentage, for display.
  int get confidencePercent => (confidence * 100).round();

  factory Alert.fromJson(Map<String, dynamic> json) {
    return Alert(
      id: json['id'] as int,
      ticker: json['ticker'] as String,
      direction: json['direction'] == 'bearish'
          ? Direction.bearish
          : Direction.bullish,
      confidence: (json['confidence'] as num).toDouble(),
      why: json['why'] as String? ?? '',
      catalystType: CatalystType.fromWire(json['catalyst_type'] as String),
      ruleTags: (json['rule_tags'] as List<dynamic>? ?? const [])
          .map((e) => e.toString())
          .toList(),
      status: switch (json['status']) {
        'pending' => AlertStatus.pending,
        'expired' => AlertStatus.expired,
        _ => AlertStatus.confirmed,
      },
      createdAt:
          DateTime.tryParse(json['created_at'] as String? ?? '')?.toLocal() ??
          DateTime.now(),
    );
  }
}

/// One ticker on the user's watchlist.
class WatchlistItem {
  const WatchlistItem({
    required this.id,
    required this.ticker,
    this.sector,
  });

  final int id;
  final String ticker;
  final String? sector;

  factory WatchlistItem.fromJson(Map<String, dynamic> json) => WatchlistItem(
    id: json['id'] as int,
    ticker: json['ticker'] as String,
    sector: json['sector'] as String?,
  );
}

/// A ticker suggestion from `GET /market/search` (matched by ticker or name).
class SymbolMatch {
  const SymbolMatch({
    required this.symbol,
    required this.name,
    required this.exchange,
  });

  final String symbol;
  final String name;
  final String exchange;

  factory SymbolMatch.fromJson(Map<String, dynamic> json) => SymbolMatch(
    symbol: json['symbol'] as String,
    name: json['name'] as String? ?? '',
    exchange: json['exchange'] as String? ?? '',
  );
}

/// A saved technical rule profile.
class RuleSet {
  const RuleSet({
    required this.id,
    required this.name,
    required this.combinator,
    required this.isActive,
    required this.rules,
  });

  final int id;
  final String name;

  /// "and" or "or".
  final String combinator;
  final bool isActive;
  final List<RuleSpec> rules;

  factory RuleSet.fromJson(Map<String, dynamic> json) => RuleSet(
    id: json['id'] as int,
    name: json['name'] as String,
    combinator: json['combinator'] as String,
    isActive: json['is_active'] as bool? ?? false,
    rules: (json['rules'] as List<dynamic>? ?? const [])
        .map((e) => RuleSpec.fromJson(e as Map<String, dynamic>))
        .toList(),
  );
}

/// One rule inside a rule set: its type, its parameters (e.g. minutes and
/// threshold for ORB) and whether it is switched on.
class RuleSpec {
  const RuleSpec({
    required this.type,
    required this.params,
    required this.enabled,
  });

  final String type;
  final Map<String, dynamic> params;
  final bool enabled;

  /// Display label for this rule type.
  String get label => RuleType.labelFor(type);

  factory RuleSpec.fromJson(Map<String, dynamic> json) => RuleSpec(
    type: json['type'] as String,
    params: Map<String, dynamic>.from(json['params'] as Map? ?? const {}),
    enabled: json['enabled'] as bool? ?? true,
  );

  /// Converts back to JSON for create/update requests.
  Map<String, dynamic> toJson() => {
    'type': type,
    'params': params,
    'enabled': enabled,
  };
}
