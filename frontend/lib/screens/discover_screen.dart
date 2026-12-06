/// Discover: explore a scanned, limited universe of stocks by category.
/// A research aid, not a recommendation list or a market-wide ranking.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:intl/intl.dart';

import '../core/api_client.dart';
import '../models/news.dart';
import '../models/outlook.dart';
import '../state/app_state.dart';
import '../widgets/outlook_card.dart';
import 'ticker_detail_screen.dart';

/// The category chips across the top of the page. Each has a short label and
/// a tooltip description of what qualifies a stock for it.
enum DiscoverCategory {
  gainers('Top gainers', 'Biggest rises in the latest session'),
  losers('Top losers', 'Biggest falls in the latest session'),
  unusualVolume('Unusual volume', 'Trading at 1.5x or more of normal volume'),
  bullish('Bullish signals', 'Bullish read for the chosen time frame'),
  bearish('Bearish signals', 'Bearish read for the chosen time frame'),
  trending('Trending in news', 'Two or more company headlines in a day'),
  supported(
    'With historical support',
    'Signals that worked before on this stock',
  );

  const DiscoverCategory(this.label, this.description);
  final String label;
  final String description;
}

/// Options for the "Reliability" dropdown:
///  any            - no filtering,
///  supported      - only Strong or Moderate historical support,
///  notConflicting - hide stocks whose track record is "Conflicting".
enum ReliabilityFilter { any, supported, notConflicting }

/// The rows of [rows] in [category], best first, each with the reason it
/// appears. Pure, so it is unit-tested directly.
List<(DiscoverRow, String)> categorize(
  List<DiscoverRow> rows,
  DiscoverCategory category,
  String horizon,
) {
  // Formats a percentage without its sign (the text says "Up" or "Down").
  String pct(double v) => '${v.abs().toStringAsFixed(1)}%';
  final label = switch (horizon) {
    'day' => 'next day',
    'month' => 'next month',
    _ => 'next week',
  };
  // Each match is stored as (row, reason text, sort key). The sort key is
  // whatever "best" means for the category, e.g. the size of the rise for
  // gainers or the score for bullish signals.
  final out = <(DiscoverRow, String, num)>[];
  for (final r in rows) {
    final h = r.horizon(horizon);
    switch (category) {
      case DiscoverCategory.gainers when (r.changePct ?? 0) > 0:
        out.add((r, 'Up ${pct(r.changePct!)}', r.changePct!));
      case DiscoverCategory.losers when (r.changePct ?? 0) < 0:
        out.add((r, 'Down ${pct(r.changePct!)}', -r.changePct!));
      case DiscoverCategory.unusualVolume when (r.relativeVolume ?? 0) >= 1.5:
        out.add((
          r,
          'Volume ${r.relativeVolume!.toStringAsFixed(1)}x its 20-day average',
          r.relativeVolume!,
        ));
      case DiscoverCategory.bullish when h?.direction == Lean.bullish:
        out.add((r, 'Bullish $label, strength ${h!.signalStrength}', h.score));
      case DiscoverCategory.bearish when h?.direction == Lean.bearish:
        out.add((r, 'Bearish $label, strength ${h!.signalStrength}', -h.score));
      case DiscoverCategory.trending when r.newsCount >= 2:
        out.add((r, '${r.newsCount} headlines in the past day', r.newsCount));
      // Historical support: a non-neutral signal whose track record is Strong
      // or Moderate. Strong ranks above Moderate, then by signal strength.
      case DiscoverCategory.supported
          when h != null &&
              h.direction != Lean.neutral &&
              (h.reliability == Reliability.strong ||
                  h.reliability == Reliability.moderate):
        out.add((
          r,
          '${h.reliability.label} for a ${h.direction.label.toLowerCase()} '
              '$label signal',
          h.reliability.rank * 1000 + h.signalStrength,
        ));
      // The row doesn't qualify for this category.
      default:
        break;
    }
  }
  // Highest sort key first; ties broken alphabetically by ticker so the order
  // never jumps around between rebuilds.
  out.sort((a, b) {
    final c = b.$3.compareTo(a.$3);
    return c != 0 ? c : a.$1.ticker.compareTo(b.$1.ticker);
  });
  return [for (final (row, reason, _) in out) (row, reason)];
}

/// The Discover page. Shows the backend's periodic scan of a fixed list of
/// large US stocks, grouped by the selected category and narrowed by filters.
class DiscoverScreen extends StatefulWidget {
  const DiscoverScreen({super.key, required this.state, this.pollEvery});

  final AppState state;

  /// How often to re-check while a scan is running.
  final Duration? pollEvery;

  @override
  State<DiscoverScreen> createState() => _DiscoverScreenState();
}

class _DiscoverScreenState extends State<DiscoverScreen> {
  // Latest scan from the server (null until the first response).
  DiscoverResult? _result;
  String? _error;
  // Re-fetch timer, used only while the server says a scan is still running.
  Timer? _poll;
  // Current filter choices.
  DiscoverCategory _category = DiscoverCategory.gainers;
  String _horizon = 'week';
  Lean? _direction;
  ReliabilityFilter _reliability = ReliabilityFilter.any;
  double _minVolume = 0;
  final _minPrice = TextEditingController();
  final _maxPrice = TextEditingController();

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _poll?.cancel();
    _minPrice.dispose();
    _maxPrice.dispose();
    super.dispose();
  }

  /// Fetches the scan. If the server is still scanning, schedule another
  /// fetch in a few seconds so results appear without a manual refresh.
  Future<void> _load() async {
    try {
      final r = await widget.state.api.fetchDiscover();
      if (!mounted) return;
      setState(() {
        _result = r;
        _error = null;
      });
      _poll?.cancel();
      if (r.scanning) {
        _poll = Timer(
          widget.pollEvery ?? const Duration(seconds: 4),
          () => _load(),
        );
      }
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    } on Exception {
      if (mounted) setState(() => _error = 'Could not reach the server.');
    }
  }

  /// Applies the filter controls (price range, direction, volume,
  /// reliability), then picks and ranks the rows for the chosen category.
  List<(DiscoverRow, String)> _visible() {
    final rows = _result?.rows ?? const <DiscoverRow>[];
    final min = double.tryParse(_minPrice.text);
    final max = double.tryParse(_maxPrice.text);
    final filtered = rows.where((r) {
      final h = r.horizon(_horizon);
      if (min != null && (r.price ?? 0) < min) return false;
      if (max != null && (r.price ?? double.infinity) > max) return false;
      if (_direction != null && h?.direction != _direction) return false;
      if ((r.relativeVolume ?? 0) < _minVolume) return false;
      final rel = h?.reliability;
      return switch (_reliability) {
        ReliabilityFilter.any => true,
        ReliabilityFilter.supported =>
          rel == Reliability.strong || rel == Reliability.moderate,
        ReliabilityFilter.notConflicting => rel != Reliability.conflicting,
      };
    }).toList();
    return categorize(filtered, _category, _horizon);
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final muted = theme.colorScheme.onSurfaceVariant;
    final result = _result;
    return ListenableBuilder(
      listenable: widget.state,
      builder: (context, _) {
        final visible = _visible();
        return RefreshIndicator(
          onRefresh: _load,
          child: ListView(
            padding: const EdgeInsets.all(16),
            children: [
              Text(
                'Discover',
                style: theme.textTheme.headlineSmall?.copyWith(
                  fontWeight: FontWeight.w700,
                ),
              ),
              const SizedBox(height: 4),
              // Which stocks were scanned and when; plus the "research, not
              // recommendations" note from the server.
              if (result != null) ...[
                Text(
                  'Scanning ${result.universeLabel}. '
                  '${result.scannedAt == null ? 'First scan in progress.' : 'Last scan ${DateFormat('MMM d, h:mm a').format(result.scannedAt!.toLocal())}; refreshes every ${result.refreshMinutes} min.'}',
                  key: const Key('discover-universe'),
                  style: theme.textTheme.bodySmall,
                ),
                const SizedBox(height: 2),
                Text(
                  result.note,
                  style: theme.textTheme.labelSmall?.copyWith(color: muted),
                ),
              ],
              const SizedBox(height: 12),
              // Category chips (only one can be selected).
              Wrap(
                spacing: 8,
                runSpacing: 8,
                children: [
                  for (final c in DiscoverCategory.values)
                    Tooltip(
                      message: c.description,
                      child: ChoiceChip(
                        key: Key('category-${c.name}'),
                        label: Text(c.label),
                        selected: _category == c,
                        onSelected: (_) => setState(() => _category = c),
                      ),
                    ),
                ],
              ),
              const SizedBox(height: 12),
              // Filter row: time frame, direction, reliability, minimum
              // volume and a min/max price range.
              Wrap(
                spacing: 10,
                runSpacing: 10,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: [
                  SegmentedButton<String>(
                    segments: const [
                      ButtonSegment(value: 'day', label: Text('Day')),
                      ButtonSegment(value: 'week', label: Text('Week')),
                      ButtonSegment(value: 'month', label: Text('Month')),
                    ],
                    selected: {_horizon},
                    onSelectionChanged: (v) =>
                        setState(() => _horizon = v.first),
                  ),
                  _SmallDropdown<Lean?>(
                    label: 'Direction',
                    value: _direction,
                    items: const {
                      null: 'Any direction',
                      Lean.bullish: 'Bullish',
                      Lean.bearish: 'Bearish',
                      Lean.neutral: 'Neutral',
                    },
                    onChanged: (v) => setState(() => _direction = v),
                  ),
                  _SmallDropdown<ReliabilityFilter>(
                    key: const Key('discover-reliability'),
                    label: 'Reliability',
                    value: _reliability,
                    items: const {
                      ReliabilityFilter.any: 'Any reliability',
                      ReliabilityFilter.supported: 'Historically supported',
                      ReliabilityFilter.notConflicting:
                          'No conflicting history',
                    },
                    onChanged: (v) => setState(
                      () => _reliability = v ?? ReliabilityFilter.any,
                    ),
                  ),
                  _SmallDropdown<double>(
                    label: 'Volume',
                    value: _minVolume,
                    items: {
                      0: 'Any volume',
                      1.5: '1.5x normal or more',
                      2: '2x normal or more',
                    },
                    onChanged: (v) => setState(() => _minVolume = v ?? 0),
                  ),
                  SizedBox(
                    width: 100,
                    child: TextField(
                      key: const Key('discover-min-price'),
                      controller: _minPrice,
                      keyboardType: TextInputType.number,
                      decoration: const InputDecoration(
                        labelText: 'Min \$',
                        isDense: true,
                      ),
                      onChanged: (_) => setState(() {}),
                    ),
                  ),
                  SizedBox(
                    width: 100,
                    child: TextField(
                      key: const Key('discover-max-price'),
                      controller: _maxPrice,
                      keyboardType: TextInputType.number,
                      decoration: const InputDecoration(
                        labelText: 'Max \$',
                        isDense: true,
                      ),
                      onChanged: (_) => setState(() {}),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 12),
              // Thin progress bar while a scan is running.
              if (result?.scanning ?? false)
                const Padding(
                  padding: EdgeInsets.only(bottom: 8),
                  child: LinearProgressIndicator(),
                ),
              // Body: an error, a loading spinner, an empty-state message, or
              // one tile per matching stock.
              if (_error != null)
                Text("Couldn't load Discover. $_error")
              else if (result == null)
                const Center(child: CircularProgressIndicator())
              else if (result.rows.isEmpty)
                Text(
                  result.scanning
                      ? 'Scanning... results appear when the first scan finishes.'
                      : 'No results from the last scan.',
                  style: theme.textTheme.bodySmall?.copyWith(color: muted),
                )
              else if (visible.isEmpty)
                Text(
                  'No stocks in "${_category.label}" match these filters.',
                  style: theme.textTheme.bodySmall?.copyWith(color: muted),
                )
              else
                for (final (row, reason) in visible)
                  _DiscoverTile(
                    state: widget.state,
                    row: row,
                    reason: reason,
                    horizon: _horizon,
                  ),
            ],
          ),
        );
      },
    );
  }
}

/// One stock in the results: ticker, name and price on top, the reason it
/// matched the category, small indicator chips, and two actions (add/remove
/// from watchlist, open the full analysis).
class _DiscoverTile extends StatelessWidget {
  const _DiscoverTile({
    required this.state,
    required this.row,
    required this.reason,
    required this.horizon,
  });

  final AppState state;
  final DiscoverRow row;
  final String reason;
  final String horizon;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final muted = theme.colorScheme.onSurfaceVariant;
    final h = row.horizon(horizon);
    // Decides whether the button says "Add" or "On watchlist (remove)".
    final watched = state.watchlist.any((w) => w.ticker == row.ticker);
    return Card(
      key: ValueKey('discover-${row.ticker}'),
      margin: const EdgeInsets.only(bottom: 10),
      child: Padding(
        padding: const EdgeInsets.fromLTRB(14, 12, 8, 8),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        row.ticker,
                        style: theme.textTheme.titleMedium?.copyWith(
                          fontWeight: FontWeight.w800,
                        ),
                      ),
                      Text(
                        row.name,
                        style: theme.textTheme.labelSmall?.copyWith(
                          color: muted,
                        ),
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                      ),
                    ],
                  ),
                ),
                if (row.price != null)
                  Column(
                    crossAxisAlignment: CrossAxisAlignment.end,
                    children: [
                      Text(
                        '\$${row.price!.toStringAsFixed(2)}',
                        style: theme.textTheme.titleSmall,
                      ),
                      if (row.changePct != null)
                        PriceChange(changePct: row.changePct!),
                    ],
                  ),
              ],
            ),
            const SizedBox(height: 6),
            Row(
              children: [
                Icon(
                  Icons.label_important_outline,
                  size: 15,
                  color: theme.colorScheme.primary,
                ),
                const SizedBox(width: 6),
                Expanded(
                  child: Text(
                    reason,
                    style: theme.textTheme.bodySmall?.copyWith(
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                ),
              ],
            ),
            const SizedBox(height: 6),
            // Indicators: direction pill, strength, reliability, relative
            // volume, number of headlines and a conflicting-evidence warning.
            Wrap(
              spacing: 12,
              runSpacing: 6,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                if (h != null) LeanPill(lean: h.direction, dense: true),
                if (h != null)
                  Tooltip(
                    message: strengthExplanation,
                    child: Text(
                      'Strength ${h.signalStrength}',
                      style: theme.textTheme.labelSmall?.copyWith(color: muted),
                    ),
                  ),
                if (h != null) ReliabilityChip(reliability: h.reliability),
                if (row.relativeVolume != null)
                  Text(
                    'Volume ${row.relativeVolume!.toStringAsFixed(1)}x',
                    style: theme.textTheme.labelSmall?.copyWith(color: muted),
                  ),
                if (row.newsCount > 0)
                  Tooltip(
                    message: row.topHeadline ?? '',
                    child: Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Icon(Icons.newspaper, size: 14, color: muted),
                        const SizedBox(width: 3),
                        Text(
                          '${row.newsCount}',
                          style: theme.textTheme.labelSmall?.copyWith(
                            color: muted,
                          ),
                        ),
                      ],
                    ),
                  ),
                if (row.warnings > 0)
                  const Tooltip(
                    message: 'Has conflicting evidence: open for details',
                    child: Icon(
                      Icons.warning_amber_rounded,
                      size: 15,
                      color: warningColor,
                    ),
                  ),
              ],
            ),
            // Wrap so the two actions stack on a phone instead of overflowing.
            Wrap(
              alignment: WrapAlignment.end,
              children: [
                TextButton.icon(
                  key: ValueKey('watch-${row.ticker}'),
                  onPressed: () => watched
                      ? state.removeTicker(row.ticker)
                      : state.addTicker(row.ticker),
                  icon: Icon(watched ? Icons.check : Icons.add, size: 16),
                  label: Text(
                    watched ? 'On watchlist (remove)' : 'Add to watchlist',
                  ),
                ),
                TextButton.icon(
                  onPressed: () => Navigator.of(context).push(
                    MaterialPageRoute<void>(
                      builder: (_) =>
                          TickerDetailScreen(state: state, ticker: row.ticker),
                    ),
                  ),
                  iconAlignment: IconAlignment.end,
                  icon: const Icon(Icons.chevron_right, size: 18),
                  label: const Text('View analysis'),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }
}

/// Compact labelled dropdown used by the filter row. [items] maps each value
/// to the text shown for it.
class _SmallDropdown<T> extends StatelessWidget {
  const _SmallDropdown({
    super.key,
    required this.label,
    required this.value,
    required this.items,
    required this.onChanged,
  });

  final String label;
  final T value;
  final Map<T, String> items;
  final ValueChanged<T?> onChanged;

  @override
  Widget build(BuildContext context) {
    return SizedBox(
      width: 190,
      child: DropdownButtonFormField<T>(
        initialValue: value,
        isExpanded: true,
        isDense: true,
        decoration: InputDecoration(
          labelText: label,
          contentPadding: const EdgeInsets.symmetric(
            horizontal: 10,
            vertical: 8,
          ),
        ),
        items: [
          for (final e in items.entries)
            DropdownMenuItem<T>(
              value: e.key,
              child: Text(e.value, overflow: TextOverflow.ellipsis),
            ),
        ],
        onChanged: onChanged,
      ),
    );
  }
}
