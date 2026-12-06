/// Client mirrors of the outlook and filing schemas in `backend/app/schemas.py`
/// (`TickerOutlookResponse`, `FilingResponse`). Field names must match.
library;

/// Which way a horizon leans. Parsed leniently: anything unknown is neutral.
enum Lean {
  bullish('Bullish'),
  bearish('Bearish'),
  neutral('Neutral');

  const Lean(this.label);
  final String label;

  /// Converts the server's "bullish"/"bearish" string; anything else is neutral.
  static Lean fromWire(String? value) => switch (value) {
    'bullish' => Lean.bullish,
    'bearish' => Lean.bearish,
    _ => Lean.neutral,
  };
}

/// JSON helpers: a number as double, or an ISO timestamp as DateTime (null if
/// missing or invalid).
double? _toDouble(Object? value) => value is num ? value.toDouble() : null;

DateTime? _toDate(Object? value) =>
    value is String ? DateTime.tryParse(value) : null;

/// A contradiction or risk shown next to a forecast (never only in a tooltip).
class OutlookWarning {
  const OutlookWarning({
    required this.kind,
    required this.severity,
    required this.message,
  });

  final String kind;

  /// "warning" (contradiction) | "caution" (risk) | "info".
  final String severity;
  final String message;

  bool get isContradiction => severity == 'warning';

  factory OutlookWarning.fromJson(Map<String, dynamic> json) => OutlookWarning(
    kind: json['kind'] as String? ?? '',
    severity: json['severity'] as String? ?? 'info',
    message: json['message'] as String? ?? '',
  );
}

/// Parses a JSON list of warnings (empty if missing).
List<OutlookWarning> _warnings(Object? raw) => [
  for (final w in raw as List? ?? const [])
    OutlookWarning.fromJson(w as Map<String, dynamic>),
];

/// Historical reliability of a chart signal, best first.
enum Reliability {
  strong('Strong', 'Strong historical support'),
  moderate('Moderate', 'Moderate historical support'),
  weak('Weak', 'Weak historical support'),
  untested('No signal', 'No chart signal to test'),
  insufficient('Too little data', 'Insufficient historical data'),
  conflicting('Conflicting', 'Conflicting historical evidence');

  const Reliability(this.short, this.label);
  final String short;
  final String label;

  /// Higher is better supported; conflicting history ranks lowest.
  int get rank => switch (this) {
    Reliability.strong => 5,
    Reliability.moderate => 4,
    Reliability.weak => 3,
    Reliability.untested => 2,
    Reliability.insufficient => 1,
    Reliability.conflicting => 0,
  };

  /// Converts the server's reliability string into the enum.
  static Reliability fromWire(String? v) => Reliability.values.firstWhere(
    (r) => r.name == v,
    orElse: () => Reliability.untested,
  );
}

/// One reason behind a score, e.g. "Price is 3% above its 20-day average",
/// with how many points it added (+) or removed (-). The contributions of all
/// factors add up to the horizon's score.
class OutlookFactor {
  const OutlookFactor({
    required this.name,
    required this.detail,
    required this.contribution,
    required this.kind,
  });

  final String name;
  final String detail;

  /// Points this factor adds to (positive) or takes from (negative) the score.
  final double contribution;

  /// "chart" | "news" | "earnings" | "insider".
  final String kind;

  factory OutlookFactor.fromJson(Map<String, dynamic> json) => OutlookFactor(
    name: json['name'] as String? ?? '',
    detail: json['detail'] as String? ?? '',
    contribution: _toDouble(json['contribution']) ?? 0,
    kind: json['kind'] as String? ?? 'chart',
  );
}

/// How similar chart setups on this stock played out historically: the hit
/// rate, the typical-day base rate it is compared with, the sample size, and
/// the resulting reliability label.
class TrackRecord {
  const TrackRecord({
    required this.direction,
    required this.samples,
    required this.summary,
    this.hitRate,
    this.baseRate,
    this.edge,
    this.effectiveSamples = 0,
  });

  final Lean direction;
  final int samples;

  /// Samples adjusted for overlapping outcome windows.
  final double effectiveSamples;
  final double? hitRate;
  final double? baseRate;

  /// hitRate - baseRate. Negative means the signal did worse than a typical day.
  final double? edge;
  final String summary;

  /// True when this signal has historically done clearly worse than chance.
  bool get isUnreliable => edge != null && edge! <= -0.05;
  bool get isReliable => edge != null && edge! >= 0.05;

  factory TrackRecord.fromJson(Map<String, dynamic> json) => TrackRecord(
    direction: Lean.fromWire(json['direction'] as String?),
    samples: (json['samples'] as num?)?.toInt() ?? 0,
    hitRate: _toDouble(json['hit_rate']),
    baseRate: _toDouble(json['base_rate']),
    edge: _toDouble(json['edge']),
    summary: json['summary'] as String? ?? '',
    effectiveSamples: _toDouble(json['effective_samples']) ?? 0,
  );
}

/// The reading for one horizon (next day, week or month): direction, score
/// (-100..100), strength, the factors behind it, warnings, track record and an
/// overall assessment.
class HorizonOutlook {
  const HorizonOutlook({
    required this.key,
    required this.label,
    required this.days,
    required this.direction,
    required this.score,
    required this.strength,
    required this.summary,
    required this.factors,
    this.trackRecord,
    this.definition = '',
    this.technicalDirection = Lean.neutral,
    this.signalStrength = 0,
    this.reliability = Reliability.untested,
    this.assessment = 'mixed',
    this.assessmentLabel = '',
    this.warnings = const [],
  });

  /// Exact horizon, e.g. "Next 5 trading sessions".
  final String definition;

  /// What the chart alone says (the part the track record tests).
  final Lean technicalDirection;

  /// 0..100: how strongly the chart indicators agree. Not a probability.
  final int signalStrength;
  final Reliability reliability;

  /// "supported" | "unconfirmed" | "conflicting" | "mixed" | "insufficient".
  final String assessment;
  final String assessmentLabel;
  final List<OutlookWarning> warnings;

  bool get hasContradiction => warnings.any((w) => w.isContradiction);

  /// "day" | "week" | "month".
  final String key;
  final String label;
  final int days;
  final Lean direction;

  /// -100 (strongly bearish) .. 100 (strongly bullish).
  final int score;

  /// "slight" | "moderate" | "strong" | "mixed".
  final String strength;
  final String summary;
  final List<OutlookFactor> factors;
  final TrackRecord? trackRecord;

  String get strengthLabel => switch (strength) {
    'strong' => 'Strong',
    'moderate' => 'Moderate',
    'slight' => 'Slight',
    _ => 'Mixed',
  };

  factory HorizonOutlook.fromJson(Map<String, dynamic> json) => HorizonOutlook(
    key: json['key'] as String? ?? '',
    label: json['label'] as String? ?? '',
    days: (json['days'] as num?)?.toInt() ?? 0,
    direction: Lean.fromWire(json['direction'] as String?),
    score: (json['score'] as num?)?.toInt() ?? 0,
    strength: json['strength'] as String? ?? 'mixed',
    summary: json['summary'] as String? ?? '',
    factors: [
      for (final f in json['factors'] as List? ?? const [])
        OutlookFactor.fromJson(f as Map<String, dynamic>),
    ],
    trackRecord: json['track_record'] is Map<String, dynamic>
        ? TrackRecord.fromJson(json['track_record'] as Map<String, dynamic>)
        : null,
    definition: json['definition'] as String? ?? '',
    technicalDirection: Lean.fromWire(json['technical_direction'] as String?),
    signalStrength: (json['signal_strength'] as num?)?.toInt() ?? 0,
    reliability: Reliability.fromWire(json['reliability'] as String?),
    assessment: json['assessment'] as String? ?? 'mixed',
    assessmentLabel: json['assessment_label'] as String? ?? '',
    warnings: _warnings(json['warnings']),
  );
}

/// A recent headline used in the outlook, with its tone.
class OutlookHeadline {
  const OutlookHeadline({
    required this.headline,
    required this.publishedAt,
    required this.provider,
    required this.tone,
    this.url,
  });

  final String headline;
  final DateTime publishedAt;
  final String? url;
  final String provider;

  /// "positive" | "negative" | "neutral".
  final String tone;

  factory OutlookHeadline.fromJson(Map<String, dynamic> json) =>
      OutlookHeadline(
        headline: json['headline'] as String? ?? '',
        publishedAt: _toDate(json['published_at']) ?? DateTime.now(),
        url: json['url'] as String?,
        provider: json['provider'] as String? ?? '',
        tone: json['tone'] as String? ?? 'neutral',
      );
}

/// The next scheduled earnings report and analysts' estimates.
class UpcomingEarnings {
  const UpcomingEarnings({
    required this.reportDate,
    required this.hour,
    this.epsEstimate,
  });

  final DateTime reportDate;

  /// "bmo" (before open) | "amc" (after close) | "" (unknown).
  final String hour;
  final double? epsEstimate;

  String get timing => switch (hour) {
    'bmo' => 'before the market opens',
    'amc' => 'after the market closes',
    _ => 'time not announced',
  };

  factory UpcomingEarnings.fromJson(Map<String, dynamic> json) =>
      UpcomingEarnings(
        reportDate: DateTime.parse(json['report_date'] as String),
        hour: json['hour'] as String? ?? '',
        epsEstimate: _toDouble(json['eps_estimate']),
      );
}

/// The most recent confirmed alert for the stock, if any (last 7 days).
class LatestAlert {
  const LatestAlert({
    required this.direction,
    required this.confidence,
    required this.why,
    required this.createdAt,
  });

  final Lean direction;
  final double confidence;
  final String why;
  final DateTime createdAt;

  factory LatestAlert.fromJson(Map<String, dynamic> json) => LatestAlert(
    direction: Lean.fromWire(json['direction'] as String?),
    confidence: _toDouble(json['confidence']) ?? 0,
    why: json['why'] as String? ?? '',
    createdAt: _toDate(json['created_at']) ?? DateTime.now(),
  );
}

/// Everything the backend computes for one stock: price, change, sparkline
/// data, the three horizons, headlines, upcoming earnings, the latest alert
/// and which data providers were used.
class TickerOutlook {
  const TickerOutlook({
    required this.ticker,
    required this.name,
    required this.marketOpen,
    required this.horizons,
    required this.headlines,
    required this.notes,
    required this.disclaimer,
    required this.providers,
    this.asOf,
    this.sessionDate,
    this.price,
    this.changePct,
    this.upcomingEarnings,
    this.latestAlert,
    this.warnings = const [],
    this.sparkline = const [],
    this.relativeVolume,
    this.priceLabel = '',
    this.industry = '',
  });

  /// Ticker-level warnings, e.g. horizons pointing different ways.
  final List<OutlookWarning> warnings;

  /// Recent daily closes, oldest first.
  final List<double> sparkline;
  final double? relativeVolume;

  /// What the price is: "Last session close · IEX data", "Delayed ...".
  final String priceLabel;
  final String industry;

  /// Every warning on the ticker and its horizons, contradictions first.
  List<OutlookWarning> get allWarnings {
    final seen = <String>{};
    final all = [
      ...warnings,
      for (final h in horizons) ...h.warnings,
    ].where((w) => seen.add(w.message)).toList();
    all.sort(
      (a, b) => (b.isContradiction ? 1 : 0) - (a.isContradiction ? 1 : 0),
    );
    return all;
  }

  final String ticker;
  final String name;
  final DateTime? asOf;
  final DateTime? sessionDate;
  final bool marketOpen;
  final double? price;
  final double? changePct;
  final List<HorizonOutlook> horizons;
  final List<OutlookHeadline> headlines;
  final UpcomingEarnings? upcomingEarnings;
  final List<String> notes;
  final String disclaimer;
  final LatestAlert? latestAlert;
  final Map<String, String> providers;

  /// True when any source this outlook used was synthetic mock data.
  bool get usesMockData => providers.values.contains('mock');

  /// The horizon called [key] ("day", "week" or "month"), or null.
  HorizonOutlook? horizon(String key) {
    for (final h in horizons) {
      if (h.key == key) return h;
    }
    return null;
  }

  factory TickerOutlook.fromJson(Map<String, dynamic> json) => TickerOutlook(
    ticker: json['ticker'] as String,
    name: json['name'] as String? ?? '',
    asOf: _toDate(json['as_of']),
    sessionDate: _toDate(json['session_date']),
    marketOpen: json['market_open'] as bool? ?? false,
    price: _toDouble(json['price']),
    changePct: _toDouble(json['change_pct']),
    horizons: [
      for (final h in json['horizons'] as List? ?? const [])
        HorizonOutlook.fromJson(h as Map<String, dynamic>),
    ],
    headlines: [
      for (final h in json['headlines'] as List? ?? const [])
        OutlookHeadline.fromJson(h as Map<String, dynamic>),
    ],
    upcomingEarnings: json['upcoming_earnings'] is Map<String, dynamic>
        ? UpcomingEarnings.fromJson(
            json['upcoming_earnings'] as Map<String, dynamic>,
          )
        : null,
    notes: [for (final n in json['notes'] as List? ?? const []) n.toString()],
    disclaimer: json['disclaimer'] as String? ?? '',
    latestAlert: json['latest_alert'] is Map<String, dynamic>
        ? LatestAlert.fromJson(json['latest_alert'] as Map<String, dynamic>)
        : null,
    providers: {
      for (final e in (json['providers'] as Map? ?? const {}).entries)
        e.key.toString(): e.value.toString(),
    },
    warnings: _warnings(json['warnings']),
    sparkline: [
      for (final v in json['sparkline'] as List? ?? const [])
        (v as num).toDouble(),
    ],
    relativeVolume: _toDouble(json['relative_volume']),
    priceLabel: json['price_label'] as String? ?? '',
    industry: json['industry'] as String? ?? '',
  );
}

/// An SEC filing from `GET /market/{ticker}/filings`.
class Filing {
  const Filing({
    required this.form,
    required this.summary,
    required this.filedAt,
    this.url,
  });

  final String form;
  final String summary;
  final DateTime filedAt;
  final String? url;

  /// Plain-English meaning of the form type, for people new to SEC filings.
  String get plainMeaning => switch (form.split('/').first) {
    '4' =>
      'An insider (executive, director or big shareholder) bought or sold shares.',
    '8-K' =>
      'The company reported a major event, such as results, a deal or a leadership change.',
    '10-Q' => 'Quarterly financial report.',
    '10-K' => 'Annual financial report, the most detailed yearly filing.',
    _ => 'An official filing with the SEC.',
  };

  factory Filing.fromJson(Map<String, dynamic> json) => Filing(
    form: json['form'] as String? ?? '',
    summary: json['summary'] as String? ?? '',
    filedAt: _toDate(json['filed_at']) ?? DateTime.now(),
    url: json['url'] as String?,
  );
}
