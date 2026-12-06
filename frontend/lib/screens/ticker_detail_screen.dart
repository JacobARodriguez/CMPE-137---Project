/// Everything about one stock, in tabs: an overview with the evidence for and
/// against, the forecasts with their reliability, the technical detail, news,
/// SEC filings and upcoming events. Contradictions are shown at the top.
library;

import 'package:flutter/material.dart';
import 'package:intl/intl.dart';

import '../core/api_client.dart';
import '../core/links.dart';
import '../core/theme.dart';
import '../models/outlook.dart';
import '../state/app_state.dart';
import '../widgets/outlook_card.dart';
import 'onboarding.dart';

/// Full analysis page for one stock, opened from "View analysis" on a card,
/// from Discover, News, or a Needs-attention item.
class TickerDetailScreen extends StatefulWidget {
  const TickerDetailScreen({
    super.key,
    required this.state,
    required this.ticker,
  });

  final AppState state;
  final String ticker;

  @override
  State<TickerDetailScreen> createState() => _TickerDetailScreenState();
}

class _TickerDetailScreenState extends State<TickerDetailScreen> {
  // SEC filings are loaded separately because they come from another source.
  List<Filing>? _filings;
  String? _filingsError;

  // For stocks not on the watchlist (opened from Discover or News), the page
  // loads its own outlook; watchlist stocks share the dashboard's copy.
  TickerOutlook? _own;
  String? _ownError;
  bool _ownLoading = false;
  // Horizon shown on the Overview tab ("day", "week" or "month").
  String _horizon = 'week';

  // True if this stock's outlook is already kept up to date by the dashboard.
  bool get _onWatchlist =>
      widget.state.watchlist.any((w) => w.ticker == widget.ticker);

  @override
  void initState() {
    super.initState();
    _loadFilings();
    if (!_onWatchlist) _loadOwn();
  }

  /// Loads the outlook for a stock that isn't on the watchlist.
  Future<void> _loadOwn() async {
    setState(() {
      _ownLoading = true;
      _ownError = null;
    });
    try {
      final o = await widget.state.api.fetchOutlook(widget.ticker);
      if (mounted) setState(() => _own = o);
    } on ApiException catch (e) {
      if (mounted) setState(() => _ownError = e.message);
    } on Exception {
      if (mounted) setState(() => _ownError = 'Could not reach the server.');
    } finally {
      if (mounted) setState(() => _ownLoading = false);
    }
  }

  /// Loads this stock's recent SEC filings for the "SEC Filings" tab.
  Future<void> _loadFilings() async {
    setState(() => _filingsError = null);
    try {
      final filings = await widget.state.api.fetchFilings(widget.ticker);
      if (mounted) setState(() => _filings = filings);
    } on ApiException catch (e) {
      if (mounted) setState(() => _filingsError = e.message);
    } on Exception {
      if (mounted) {
        setState(() => _filingsError = 'Could not reach the server.');
      }
    }
  }

  /// Refresh button: reloads the outlook from the right place, then filings.
  void _refresh() {
    if (_onWatchlist) {
      widget.state.loadOutlook(widget.ticker);
    } else {
      _loadOwn();
    }
    _loadFilings();
  }

  // Tab titles, in the same order as the TabBarView children in build().
  static const _tabs = [
    'Overview',
    'Forecasts',
    'Technical',
    'Reliability',
    'News',
    'SEC Filings',
    'Events',
  ];

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(
      listenable: widget.state,
      builder: (context, _) {
        // Prefer the dashboard's shared copy; otherwise use our own load.
        final entry = widget.state.outlooks[widget.ticker];
        final data = entry?.data ?? _own;
        final loading = (entry?.loading ?? false) || _ownLoading;
        final error = entry?.error ?? _ownError;
        return DefaultTabController(
          length: _tabs.length,
          child: Scaffold(
            appBar: AppBar(
              title: Text(
                data != null && data.name.isNotEmpty
                    ? '${widget.ticker} · ${data.name}'
                    : widget.ticker,
              ),
              actions: [
                IconButton(
                  tooltip: 'Refresh',
                  onPressed: loading ? null : _refresh,
                  icon: const Icon(Icons.refresh),
                ),
              ],
              bottom: data == null
                  ? null
                  : TabBar(
                      isScrollable: true,
                      tabAlignment: TabAlignment.start,
                      tabs: [for (final t in _tabs) Tab(text: t)],
                    ),
            ),
            body: data == null
                ? Center(
                    child: error != null
                        ? Text("Couldn't load ${widget.ticker}. $error")
                        : const CircularProgressIndicator(),
                  )
                : TabBarView(
                    children: [
                      // Overview: price, warnings, a horizon picker, the
                      // overall assessment and the evidence for/against.
                      _page([
                        _PriceHeader(data: data),
                        _ContradictionsBanner(data: data),
                        _HorizonPicker(
                          value: _horizon,
                          onChanged: (h) => setState(() => _horizon = h),
                        ),
                        if (data.horizon(_horizon) case final h?) ...[
                          _AssessmentCard(horizon: h),
                          _EvidenceCard(horizon: h),
                        ],
                      ]),
                      // Forecasts: one summary card per horizon.
                      _page([
                        for (final h in data.horizons)
                          _ForecastCard(horizon: h),
                      ]),
                      // Technical: every factor behind each horizon's score.
                      _page([
                        for (final h in data.horizons)
                          _HorizonSection(horizon: h),
                      ]),
                      // Reliability: how the track record works, then each
                      // horizon's historical hit rate.
                      _page([
                        const _ReliabilityExplainer(),
                        for (final h in data.horizons)
                          _SectionCard(
                            title: '${h.label} · ${h.definition}',
                            child: _TrackRecordBox(record: h.trackRecord),
                          ),
                      ]),
                      // News, SEC Filings and Events tabs.
                      _page([_NewsCard(headlines: data.headlines)]),
                      _page([
                        _FilingsCard(
                          filings: _filings,
                          error: _filingsError,
                          onRetry: _loadFilings,
                        ),
                      ]),
                      _page([
                        if (data.upcomingEarnings != null)
                          _EarningsCard(earnings: data.upcomingEarnings!)
                        else
                          const _SectionCard(
                            title: 'Upcoming events',
                            child: Text(
                              'No scheduled earnings date in the next five '
                              'weeks. Companies announce dates on their own '
                              'schedule; none is shown until one is published.',
                            ),
                          ),
                      ]),
                    ],
                  ),
          ),
        );
      },
    );
  }

  /// Wraps one tab's content: a scrollable column, at most 900 px wide,
  /// with the disclaimer at the bottom.
  Widget _page(List<Widget> children) {
    return Align(
      alignment: Alignment.topCenter,
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 900),
        child: ListView(
          padding: const EdgeInsets.all(16),
          children: [
            for (final c in children) ...[c, const SizedBox(height: 12)],
            Text(
              disclaimerText,
              style: Theme.of(context).textTheme.bodySmall?.copyWith(
                color: Theme.of(context).colorScheme.onSurfaceVariant,
              ),
            ),
          ],
        ),
      ),
    );
  }
}

/// Day / Week / Month selector for the Overview tab.
class _HorizonPicker extends StatelessWidget {
  const _HorizonPicker({required this.value, required this.onChanged});

  final String value;
  final ValueChanged<String> onChanged;

  @override
  Widget build(BuildContext context) {
    return Align(
      alignment: Alignment.centerLeft,
      child: SegmentedButton<String>(
        segments: const [
          ButtonSegment(value: 'day', label: Text('Day')),
          ButtonSegment(value: 'week', label: Text('Week')),
          ButtonSegment(value: 'month', label: Text('Month')),
        ],
        selected: {value},
        onSelectionChanged: (v) => onChanged(v.first),
      ),
    );
  }
}

/// Every contradiction and risk, in full, near the top of the page.
class _ContradictionsBanner extends StatelessWidget {
  const _ContradictionsBanner({required this.data});

  final TickerOutlook data;

  @override
  Widget build(BuildContext context) {
    final warnings = data.allWarnings
        .where((w) => w.severity != 'info')
        .toList();
    if (warnings.isEmpty) return const SizedBox.shrink();
    final theme = Theme.of(context);
    return Container(
      key: const Key('contradictions'),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: warningColor.withValues(alpha: 0.10),
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: warningColor.withValues(alpha: 0.4)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              const Icon(Icons.warning_amber_rounded, color: warningColor),
              const SizedBox(width: 8),
              Text(
                warnings.any((w) => w.isContradiction)
                    ? 'Conflicting evidence'
                    : 'Things to be aware of',
                style: theme.textTheme.titleSmall?.copyWith(
                  fontWeight: FontWeight.w700,
                ),
              ),
            ],
          ),
          const SizedBox(height: 6),
          for (final w in warnings)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Icon(
                    w.isContradiction ? Icons.compare_arrows : Icons.schedule,
                    size: 16,
                    color: warningColor,
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Text(w.message, style: theme.textTheme.bodySmall),
                  ),
                ],
              ),
            ),
        ],
      ),
    );
  }
}

/// Overall verdict for one horizon: "Supported by history" (green check),
/// "Conflicting evidence" (amber warning), or a neutral note, with the
/// reasoning text from the backend.
class _AssessmentCard extends StatelessWidget {
  const _AssessmentCard({required this.horizon});

  final HorizonOutlook horizon;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final (IconData icon, Color color) = switch (horizon.assessment) {
      'supported' => (Icons.verified_outlined, AppColors.bullish),
      'conflicting' => (Icons.warning_amber_rounded, warningColor),
      _ => (Icons.info_outline, theme.colorScheme.onSurfaceVariant),
    };
    return _SectionCard(
      title: '${horizon.label}: overall assessment',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 10,
            runSpacing: 6,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              LeanPill(lean: horizon.direction),
              Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Icon(icon, size: 18, color: color),
                  const SizedBox(width: 6),
                  Text(
                    horizon.assessmentLabel,
                    style: TextStyle(color: color, fontWeight: FontWeight.w700),
                  ),
                ],
              ),
              Text(
                horizon.definition,
                style: theme.textTheme.labelSmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ],
          ),
          const SizedBox(height: 8),
          Text(horizon.summary, style: theme.textTheme.bodyMedium),
        ],
      ),
    );
  }
}

/// Bullish and bearish evidence side by side, in plain words.
class _EvidenceCard extends StatelessWidget {
  const _EvidenceCard({required this.horizon});

  final HorizonOutlook horizon;

  @override
  Widget build(BuildContext context) {
    final bullish = <String>[
      for (final f in horizon.factors)
        if (f.contribution > 0) f.detail,
    ];
    final bearish = <String>[
      for (final f in horizon.factors)
        if (f.contribution < 0) f.detail,
    ];
    final r = horizon.reliability;
    final tech = horizon.technicalDirection;
    if (r == Reliability.strong || r == Reliability.moderate) {
      final line =
          'Similar chart setups have worked better than usual on this stock.';
      (tech == Lean.bullish ? bullish : bearish).add(line);
    } else if (r == Reliability.conflicting) {
      final line =
          'Similar chart setups have more often been followed by the opposite move.';
      (tech == Lean.bullish ? bearish : bullish).add(line);
    }
    Widget column(String title, List<String> items, Lean lean) {
      final color = leanColor(lean);
      return Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Icon(leanIcon(lean), size: 16, color: color),
              const SizedBox(width: 6),
              Flexible(
                child: Text(
                  title,
                  style: TextStyle(
                    color: color,
                    fontWeight: FontWeight.w800,
                    fontSize: 12,
                    letterSpacing: 0.5,
                  ),
                ),
              ),
            ],
          ),
          const SizedBox(height: 6),
          if (items.isEmpty)
            Text(
              'None',
              style: Theme.of(context).textTheme.bodySmall?.copyWith(
                color: Theme.of(context).colorScheme.onSurfaceVariant,
              ),
            ),
          for (final item in items)
            Padding(
              padding: const EdgeInsets.only(bottom: 6),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    lean == Lean.bullish ? '+ ' : '- ',
                    style: TextStyle(color: color, fontWeight: FontWeight.w800),
                  ),
                  Expanded(
                    child: Text(
                      item,
                      style: Theme.of(context).textTheme.bodySmall,
                    ),
                  ),
                ],
              ),
            ),
        ],
      );
    }

    return _SectionCard(
      title: 'Evidence for and against',
      // Side by side when there is room; stacked on a phone.
      child: LayoutBuilder(
        builder: (context, constraints) {
          final bull = column('BULLISH EVIDENCE', bullish, Lean.bullish);
          final bear = column('BEARISH EVIDENCE', bearish, Lean.bearish);
          if (constraints.maxWidth < 520) {
            return Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [bull, const SizedBox(height: 12), bear],
            );
          }
          return Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Expanded(child: bull),
              const SizedBox(width: 16),
              Expanded(child: bear),
            ],
          );
        },
      ),
    );
  }
}

/// One horizon's metrics, each a separate number: direction, strength,
/// reliability and track record are never folded into one "probability".
class _ForecastCard extends StatelessWidget {
  const _ForecastCard({required this.horizon});

  final HorizonOutlook horizon;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final r = horizon.trackRecord;
    final moved = r?.direction == Lean.bearish ? 'fell' : 'rose';
    String pct(double? v) =>
        v == null ? 'Not enough data' : '${(v * 100).round()}%';
    final rows = <(String, Widget, String?)>[
      (
        'Overall direction',
        LeanPill(lean: horizon.direction, dense: true),
        null,
      ),
      (
        'Technical direction',
        LeanPill(lean: horizon.technicalDirection, dense: true),
        'What the price chart alone says.',
      ),
      (
        'Signal strength',
        Text('${horizon.signalStrength} / 100'),
        strengthExplanation,
      ),
      (
        'Historical reliability',
        ReliabilityChip(reliability: horizon.reliability, long: true),
        reliabilityExplanation,
      ),
      (
        'Comparable past setups',
        Text(
          r == null || r.samples == 0
              ? 'None'
              : '${r.samples} (about ${r.effectiveSamples.round()} independent periods)',
        ),
        'Overlapping time windows share most of their outcome, so they are '
            'counted as fewer independent periods.',
      ),
      (
        'Price $moved as signalled',
        Text(pct(r?.hitRate)),
        'Share of similar past setups followed by a move in the signalled '
            'direction. Not a forecast probability.',
      ),
      (
        'On a typical day',
        Text(pct(r?.baseRate)),
        'How often the price moved that way on any day.',
      ),
      ('Overall assessment', Text(horizon.assessmentLabel), null),
    ];
    return _SectionCard(
      title: '${horizon.label} · ${horizon.definition}',
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          for (final (label, value, help) in rows)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 4),
              child: Row(
                children: [
                  SizedBox(
                    width: 190,
                    child: Row(
                      children: [
                        Flexible(
                          child: Text(
                            label,
                            style: theme.textTheme.bodySmall?.copyWith(
                              color: theme.colorScheme.onSurfaceVariant,
                            ),
                          ),
                        ),
                        if (help != null) ...[
                          const SizedBox(width: 4),
                          Tooltip(
                            message: help,
                            child: Icon(
                              Icons.help_outline,
                              size: 14,
                              color: theme.colorScheme.onSurfaceVariant,
                            ),
                          ),
                        ],
                      ],
                    ),
                  ),
                  Expanded(
                    child: Align(alignment: Alignment.centerLeft, child: value),
                  ),
                ],
              ),
            ),
          const SizedBox(height: 8),
          Text(horizon.summary, style: theme.textTheme.bodySmall),
          if (horizon.warnings.isNotEmpty) ...[
            const SizedBox(height: 8),
            WarningStrip(warnings: horizon.warnings, maxLines: 4),
          ],
        ],
      ),
    );
  }
}

/// Expandable explanation of how the historical reliability check works.
class _ReliabilityExplainer extends StatelessWidget {
  const _ReliabilityExplainer();

  @override
  Widget build(BuildContext context) {
    return const _SectionCard(
      title: 'How historical reliability works',
      child: Text(
        'For each time frame, Confluence looks back over about three years of '
        'this stock\'s prices for days when the chart looked like it does now. '
        'It counts how often the price then moved the signalled way (up for a '
        'bullish signal, down for a bearish one) and compares that with how '
        'often it moved that way on a typical day. A signal only counts as '
        'supported if it clearly beat the typical day, allowing for how many '
        'truly separate examples there were. This uses chart data only; news '
        'and filings are not part of the test. Past results do not guarantee '
        'future results.',
      ),
    );
  }
}

/// Short "how long ago" text, e.g. "12 min ago", "3 h ago", "2 d ago".
String _ago(DateTime when) {
  final diff = DateTime.now().difference(when.toLocal());
  if (diff.inMinutes < 1) return 'just now';
  if (diff.inMinutes < 60) return '${diff.inMinutes} min ago';
  if (diff.inHours < 24) return '${diff.inHours} h ago';
  return '${diff.inDays} d ago';
}

/// A titled card used as the container for most sections on this page.
class _SectionCard extends StatelessWidget {
  const _SectionCard({required this.title, required this.child, this.trailing});

  final String title;
  final Widget child;
  final Widget? trailing;

  @override
  Widget build(BuildContext context) {
    return Card(
      margin: EdgeInsets.zero,
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Expanded(
                  child: Text(
                    title,
                    style: Theme.of(context).textTheme.titleMedium?.copyWith(
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ),
                if (trailing != null) trailing!,
              ],
            ),
            const SizedBox(height: 10),
            child,
          ],
        ),
      ),
    );
  }
}

/// Top of the Overview tab: price, daily change, market status, data
/// freshness, and the latest confirmed alert if there is one.
class _PriceHeader extends StatelessWidget {
  const _PriceHeader({required this.data});

  final TickerOutlook data;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final muted = theme.colorScheme.onSurfaceVariant;
    return Card(
      margin: EdgeInsets.zero,
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            // Wrap, not Row: on a phone the market chip drops to a new line
            // instead of overflowing.
            Wrap(
              spacing: 10,
              runSpacing: 8,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                if (data.price != null)
                  Text(
                    '\$${data.price!.toStringAsFixed(2)}',
                    style: theme.textTheme.headlineMedium?.copyWith(
                      fontWeight: FontWeight.w800,
                    ),
                  ),
                if (data.changePct != null)
                  PriceChange(
                    changePct: data.changePct!,
                    style: const TextStyle(fontSize: 15),
                  ),
                Chip(
                  avatar: Icon(
                    data.marketOpen ? Icons.circle : Icons.nightlight_round,
                    size: 14,
                    color: data.marketOpen ? Colors.green : muted,
                  ),
                  label: Text(
                    data.marketOpen ? 'Market open' : 'Market closed',
                  ),
                ),
              ],
            ),
            if (data.asOf != null)
              Text(
                'Last price ${DateFormat('MMM d, h:mm a').format(data.asOf!.toLocal())}',
                style: theme.textTheme.bodySmall?.copyWith(color: muted),
              ),
            if (data.latestAlert != null) ...[
              const SizedBox(height: 12),
              _LatestAlert(alert: data.latestAlert!),
            ],
            if (data.notes.isNotEmpty) ...[
              const SizedBox(height: 12),
              for (final note in data.notes)
                Padding(
                  padding: const EdgeInsets.only(bottom: 4),
                  child: Row(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Icon(Icons.info_outline, size: 15, color: muted),
                      const SizedBox(width: 6),
                      Expanded(
                        child: Text(
                          note,
                          style: theme.textTheme.bodySmall?.copyWith(
                            color: muted,
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
            ],
          ],
        ),
      ),
    );
  }
}

/// Highlighted box for the most recent confirmed alert on this stock: when it
/// fired, its direction and confidence, and why.
class _LatestAlert extends StatelessWidget {
  const _LatestAlert({required this.alert});

  final LatestAlert alert;

  @override
  Widget build(BuildContext context) {
    final color = leanColor(alert.direction);
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.10),
        borderRadius: BorderRadius.circular(10),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Icon(Icons.bolt, color: color),
          const SizedBox(width: 8),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  'Confirmed alert ${_ago(alert.createdAt)}: '
                  '${alert.direction.label}, '
                  '${(alert.confidence * 100).round()}% confidence',
                  style: TextStyle(color: color, fontWeight: FontWeight.w700),
                ),
                const SizedBox(height: 4),
                Text(alert.why, style: Theme.of(context).textTheme.bodySmall),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

/// Technical tab: one horizon's score and every factor that went into it,
/// with how many points each added or removed.
class _HorizonSection extends StatelessWidget {
  const _HorizonSection({required this.horizon});

  final HorizonOutlook horizon;

  // Icon for each factor type: news, earnings, insider trades or chart.
  IconData _kindIcon(String kind) => switch (kind) {
    'news' => Icons.newspaper,
    'earnings' => Icons.request_quote_outlined,
    'insider' => Icons.person_outline,
    _ => Icons.show_chart,
  };

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final muted = theme.colorScheme.onSurfaceVariant;
    return Card(
      key: ValueKey('horizon-${horizon.key}'),
      margin: EdgeInsets.zero,
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Expanded(
                  child: Wrap(
                    spacing: 10,
                    runSpacing: 6,
                    crossAxisAlignment: WrapCrossAlignment.center,
                    children: [
                      Text(
                        horizon.label,
                        style: theme.textTheme.titleMedium?.copyWith(
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                      LeanPill(lean: horizon.direction),
                      Text(
                        '${horizon.strengthLabel} · score '
                        '${formatScore(horizon.score)}',
                        style: theme.textTheme.bodySmall?.copyWith(
                          color: muted,
                        ),
                      ),
                    ],
                  ),
                ),
                Tooltip(
                  message: scoreExplanation,
                  child: Icon(Icons.help_outline, size: 18, color: muted),
                ),
              ],
            ),
            const SizedBox(height: 10),
            ScoreBar(score: horizon.score),
            const SizedBox(height: 4),
            Row(
              mainAxisAlignment: MainAxisAlignment.spaceBetween,
              children: [
                Text(
                  'Bearish',
                  style: theme.textTheme.labelSmall?.copyWith(color: muted),
                ),
                Text(
                  'Bullish',
                  style: theme.textTheme.labelSmall?.copyWith(color: muted),
                ),
              ],
            ),
            const SizedBox(height: 10),
            Text(
              horizon.summary,
              style: theme.textTheme.bodyMedium?.copyWith(height: 1.4),
            ),
            const SizedBox(height: 14),
            Text(
              "What's behind it",
              style: theme.textTheme.labelLarge?.copyWith(
                fontWeight: FontWeight.w700,
              ),
            ),
            const SizedBox(height: 6),
            for (final f in horizon.factors)
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 5),
                child: Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Icon(_kindIcon(f.kind), size: 18, color: muted),
                    const SizedBox(width: 10),
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            f.name,
                            style: theme.textTheme.bodySmall?.copyWith(
                              fontWeight: FontWeight.w700,
                            ),
                          ),
                          Text(f.detail, style: theme.textTheme.bodySmall),
                        ],
                      ),
                    ),
                    const SizedBox(width: 10),
                    SizedBox(
                      width: 56,
                      child: Text(
                        f.contribution == 0
                            ? '0'
                            : '${f.contribution > 0 ? '+' : ''}'
                                  '${f.contribution.toStringAsFixed(1)}',
                        textAlign: TextAlign.right,
                        style: TextStyle(
                          fontWeight: FontWeight.w700,
                          color: f.contribution > 0
                              ? leanColor(Lean.bullish)
                              : f.contribution < 0
                              ? leanColor(Lean.bearish)
                              : muted,
                        ),
                      ),
                    ),
                  ],
                ),
              ),
          ],
        ),
      ),
    );
  }
}

/// Shows a horizon's track record: green check when history supports the
/// signal, warning when it doesn't, or a note when there is nothing to test.
class _TrackRecordBox extends StatelessWidget {
  const _TrackRecordBox({required this.record});

  final TrackRecord? record;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final r = record;
    final (IconData icon, Color color, String text) = r == null
        ? (
            Icons.history,
            theme.colorScheme.onSurfaceVariant,
            'The chart signals are mixed right now, so there is no track record to show.',
          )
        : r.isUnreliable
        ? (Icons.warning_amber_rounded, theme.colorScheme.tertiary, r.summary)
        : r.isReliable
        ? (Icons.verified_outlined, AppColors.bullish, r.summary)
        : (Icons.history, theme.colorScheme.onSurfaceVariant, r.summary);
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.08),
        borderRadius: BorderRadius.circular(10),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Icon(icon, size: 18, color: color),
          const SizedBox(width: 8),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  'Track record',
                  style: theme.textTheme.labelMedium?.copyWith(
                    fontWeight: FontWeight.w700,
                  ),
                ),
                const SizedBox(height: 2),
                Text(
                  text,
                  style: theme.textTheme.bodySmall?.copyWith(height: 1.4),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

/// Events tab: the next scheduled earnings date and analysts' estimates.
class _EarningsCard extends StatelessWidget {
  const _EarningsCard({required this.earnings});

  final UpcomingEarnings earnings;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return _SectionCard(
      title: 'Upcoming earnings',
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Icon(Icons.event, color: theme.colorScheme.primary),
          const SizedBox(width: 10),
          Expanded(
            child: Text(
              '${DateFormat('EEEE, MMM d').format(earnings.reportDate)} '
              '(${earnings.timing})'
              '${earnings.epsEstimate != null ? '. Analysts expect '
                        '\$${earnings.epsEstimate!.toStringAsFixed(2)} per share' : ''}. '
              'Prices often move sharply around earnings, in either direction.',
              style: theme.textTheme.bodySmall?.copyWith(height: 1.4),
            ),
          ),
        ],
      ),
    );
  }
}

/// News tab: recent headlines for this stock with their tone.
class _NewsCard extends StatelessWidget {
  const _NewsCard({required this.headlines});

  final List<OutlookHeadline> headlines;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final muted = theme.colorScheme.onSurfaceVariant;
    return _SectionCard(
      title: 'Recent news',
      trailing: Tooltip(
        message:
            'Tone comes from a simple reading of cue words in each headline '
            '(for example "beats" or "lawsuit"), so treat it as a rough guide.',
        child: Icon(Icons.help_outline, size: 18, color: muted),
      ),
      child: headlines.isEmpty
          ? Text(
              'No recent headlines mention this company.',
              style: theme.textTheme.bodySmall?.copyWith(color: muted),
            )
          : Column(
              children: [
                for (final h in headlines)
                  Padding(
                    padding: const EdgeInsets.symmetric(vertical: 6),
                    child: Row(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        _ToneChip(tone: h.tone),
                        const SizedBox(width: 10),
                        Expanded(
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text(
                                h.headline,
                                style: theme.textTheme.bodySmall,
                              ),
                              Text(
                                '${_ago(h.publishedAt)} · ${h.provider}',
                                style: theme.textTheme.labelSmall?.copyWith(
                                  color: muted,
                                ),
                              ),
                            ],
                          ),
                        ),
                        if (h.url != null)
                          IconButton(
                            tooltip: 'Open article',
                            visualDensity: VisualDensity.compact,
                            icon: const Icon(Icons.open_in_new, size: 18),
                            onPressed: () => openLink(context, h.url!),
                          ),
                      ],
                    ),
                  ),
              ],
            ),
    );
  }
}

/// Small coloured label for a headline's tone (positive/negative/neutral).
class _ToneChip extends StatelessWidget {
  const _ToneChip({required this.tone});

  final String tone;

  @override
  Widget build(BuildContext context) {
    final lean = switch (tone) {
      'positive' => Lean.bullish,
      'negative' => Lean.bearish,
      _ => Lean.neutral,
    };
    final label = switch (tone) {
      'positive' => 'Positive',
      'negative' => 'Negative',
      _ => 'Neutral',
    };
    final color = leanColor(lean);
    return Container(
      constraints: const BoxConstraints(minWidth: 74),
      padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 3),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.12),
        borderRadius: BorderRadius.circular(5),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        mainAxisAlignment: MainAxisAlignment.center,
        children: [
          Icon(leanIcon(lean), size: 12, color: color),
          const SizedBox(width: 3),
          Text(label, style: TextStyle(fontSize: 11, color: color)),
        ],
      ),
    );
  }
}

/// SEC Filings tab: this stock's recent filings with links to sec.gov, or an
/// error with a retry button.
class _FilingsCard extends StatelessWidget {
  const _FilingsCard({
    required this.filings,
    required this.error,
    required this.onRetry,
  });

  final List<Filing>? filings;
  final String? error;
  final VoidCallback onRetry;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final muted = theme.colorScheme.onSurfaceVariant;
    final Widget body;
    if (error != null) {
      body = Row(
        children: [
          Expanded(
            child: Text(
              "Couldn't load filings. $error",
              style: theme.textTheme.bodySmall,
            ),
          ),
          TextButton(onPressed: onRetry, child: const Text('Retry')),
        ],
      );
    } else if (filings == null) {
      body = const LinearProgressIndicator();
    } else if (filings!.isEmpty) {
      body = Text(
        'No filings in the last 4 months.',
        style: theme.textTheme.bodySmall?.copyWith(color: muted),
      );
    } else {
      body = Column(
        children: [
          for (final f in filings!.take(12))
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 6),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Tooltip(
                    message: f.plainMeaning,
                    child: Container(
                      constraints: const BoxConstraints(minWidth: 64),
                      padding: const EdgeInsets.symmetric(
                        horizontal: 6,
                        vertical: 3,
                      ),
                      decoration: BoxDecoration(
                        color: theme.colorScheme.primary.withValues(
                          alpha: 0.12,
                        ),
                        borderRadius: BorderRadius.circular(5),
                      ),
                      child: Text(
                        f.form,
                        textAlign: TextAlign.center,
                        style: TextStyle(
                          fontSize: 11,
                          fontWeight: FontWeight.w700,
                          color: theme.colorScheme.primary,
                        ),
                      ),
                    ),
                  ),
                  const SizedBox(width: 10),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(f.plainMeaning, style: theme.textTheme.bodySmall),
                        Text(
                          '${DateFormat('MMM d, yyyy').format(f.filedAt.toLocal())} · ${f.summary}',
                          style: theme.textTheme.labelSmall?.copyWith(
                            color: muted,
                          ),
                          maxLines: 2,
                          overflow: TextOverflow.ellipsis,
                        ),
                      ],
                    ),
                  ),
                  if (f.url != null)
                    IconButton(
                      tooltip: 'Open the filing on sec.gov',
                      visualDensity: VisualDensity.compact,
                      icon: const Icon(Icons.open_in_new, size: 18),
                      onPressed: () => openLink(context, f.url!),
                    ),
                ],
              ),
            ),
        ],
      );
    }
    return _SectionCard(title: 'SEC filings', child: body);
  }
}
