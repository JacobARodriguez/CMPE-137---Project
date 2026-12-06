/// The dashboard: market overview, daily briefing, needs-attention items, and
/// one card per watchlist ticker. Only watchlist tickers appear.
library;

import 'package:flutter/material.dart';
import 'package:intl/intl.dart';

import '../core/links.dart';
import '../models/dashboard.dart';
import '../models/outlook.dart';
import '../state/app_state.dart';
import '../widgets/outlook_card.dart';
import 'onboarding.dart';
import 'ticker_detail_screen.dart';

/// Display names for the three forecast horizons.
const _horizonLabels = {
  'day': 'Next day',
  'week': 'Next week',
  'month': 'Next month',
};

/// Opens the full analysis page for one stock. Shared with other screens.
void openStock(BuildContext context, AppState state, String ticker) {
  Navigator.of(context).push(
    MaterialPageRoute<void>(
      builder: (_) => TickerDetailScreen(state: state, ticker: ticker),
    ),
  );
}

/// The Dashboard page, built top to bottom as:
///  1. header (title, stock count, refresh button),
///  2. market overview (S&P 500, Nasdaq ... measured through ETFs),
///  3. "Your market briefing" and "Needs attention" cards,
///  4. the watchlist toolbar (sort, filters),
///  5. a responsive grid with one outlook card per stock,
///  6. the disclaimer.
/// All data comes from [AppState]; this widget only lays it out.
class DashboardScreen extends StatelessWidget {
  const DashboardScreen({super.key, required this.state, this.onOpenWatchlist});

  final AppState state;

  /// Switches to the Watchlist tab (from the empty state).
  final VoidCallback? onOpenWatchlist;

  /// Card columns by width.
  int _columnsFor(double width) {
    if (width >= 1500) return 4;
    if (width >= 1100) return 3;
    if (width >= 720) return 2;
    return 1;
  }

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(
      listenable: state,
      builder: (context, _) {
        // Watchlist tickers after the user's sort and filter choices.
        final tickers = state.dashboardTickers;
        return RefreshIndicator(
          onRefresh: state.refreshDashboard,
          // A CustomScrollView of "slivers" lets the fixed sections and the
          // card grid scroll together as one page.
          child: CustomScrollView(
            slivers: [
              SliverToBoxAdapter(child: _Header(state: state)),
              if (state.errorMessage != null)
                SliverToBoxAdapter(
                  child: _ErrorBanner(message: state.errorMessage!),
                ),
              SliverToBoxAdapter(child: _MarketOverview(state: state)),
              if (state.watchlist.isNotEmpty)
                SliverToBoxAdapter(child: _BriefingAndAttention(state: state)),
              if (state.watchlist.isNotEmpty)
                SliverToBoxAdapter(child: _WatchlistToolbar(state: state)),
              // Three possible bodies: an empty watchlist prompt, a "no
              // matches" message when filters hide every stock, or the grid.
              if (state.watchlist.isEmpty)
                SliverFillRemaining(
                  hasScrollBody: false,
                  child: _EmptyWatchlist(onOpenWatchlist: onOpenWatchlist),
                )
              else if (tickers.isEmpty)
                SliverFillRemaining(
                  hasScrollBody: false,
                  child: _NoMatches(onClear: state.clearDashboardFilters),
                )
              else
                SliverPadding(
                  padding: const EdgeInsets.fromLTRB(16, 8, 16, 16),
                  sliver: SliverLayoutBuilder(
                    builder: (context, constraints) => SliverGrid(
                      gridDelegate: SliverGridDelegateWithFixedCrossAxisCount(
                        crossAxisCount: _columnsFor(
                          constraints.crossAxisExtent,
                        ),
                        mainAxisSpacing: 12,
                        crossAxisSpacing: 12,
                        mainAxisExtent: 340,
                      ),
                      // Cards are built lazily as they scroll into view.
                      delegate: SliverChildBuilderDelegate((context, index) {
                        final ticker = tickers[index];
                        return OutlookCard(
                          ticker: ticker,
                          entry: state.outlooks[ticker],
                          focusHorizon: state.dashboardFilters.horizon,
                          onOpen: () => openStock(context, state, ticker),
                          onRetry: () => state.loadOutlook(ticker),
                        );
                      }, childCount: tickers.length),
                    ),
                  ),
                ),
              SliverToBoxAdapter(
                child: Padding(
                  padding: const EdgeInsets.fromLTRB(16, 0, 16, 20),
                  child: Text(
                    disclaimerText,
                    style: Theme.of(context).textTheme.labelSmall?.copyWith(
                      color: Theme.of(context).colorScheme.onSurfaceVariant,
                    ),
                  ),
                ),
              ),
            ],
          ),
        );
      },
    );
  }
}

/// Page title, number of watched stocks, a spinner while anything is
/// loading, and the refresh button.
class _Header extends StatelessWidget {
  const _Header({required this.state});

  final AppState state;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final count = state.watchlist.length;
    final loading =
        state.summaryLoading || state.outlooks.values.any((e) => e.loading);
    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 16, 8, 4),
      child: Row(
        children: [
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  'Dashboard',
                  style: theme.textTheme.headlineSmall?.copyWith(
                    fontWeight: FontWeight.w700,
                  ),
                ),
                Text(
                  '$count stock${count == 1 ? '' : 's'} on your watchlist',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                  ),
                ),
              ],
            ),
          ),
          if (loading)
            const Padding(
              padding: EdgeInsets.only(right: 8),
              child: SizedBox.square(
                dimension: 16,
                child: CircularProgressIndicator(strokeWidth: 2),
              ),
            ),
          IconButton.outlined(
            tooltip: 'Refresh',
            style: IconButton.styleFrom(
              backgroundColor: Colors.white,
              foregroundColor: theme.colorScheme.primary,
              side: BorderSide(color: theme.colorScheme.outlineVariant),
              shape: RoundedRectangleBorder(
                borderRadius: BorderRadius.circular(10),
              ),
            ),
            onPressed: loading ? null : state.refreshDashboard,
            icon: const Icon(Icons.refresh),
          ),
        ],
      ),
    );
  }
}

/// Row of market indicator cards. The number of columns adapts to the
/// window width (4, 2 or 1).
class _MarketOverview extends StatelessWidget {
  const _MarketOverview({required this.state});

  final AppState state;

  @override
  Widget build(BuildContext context) {
    final items = state.summary?.overview ?? const <MarketIndicator>[];
    final theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 8, 16, 4),
      child: LayoutBuilder(
        builder: (context, constraints) {
          final columns = constraints.maxWidth >= 900
              ? 4
              : constraints.maxWidth >= 480
              ? 2
              : 1;
          final width = (constraints.maxWidth - 10 * (columns - 1)) / columns;
          if (items.isEmpty) {
            return Text(
              state.summaryError ??
                  (state.summaryLoading
                      ? 'Loading market overview...'
                      : 'Market overview unavailable.'),
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            );
          }
          return Wrap(
            spacing: 10,
            runSpacing: 10,
            children: [
              for (final i in items)
                SizedBox(
                  width: width,
                  child: _IndicatorCard(item: i),
                ),
            ],
          );
        },
      ),
    );
  }
}

/// One market indicator, e.g. "S&P 500 via SPY": price, daily change, and
/// whether the figure is live or from the last close.
class _IndicatorCard extends StatelessWidget {
  const _IndicatorCard({required this.item});

  final MarketIndicator item;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final muted = theme.colorScheme.onSurfaceVariant;
    final small = theme.textTheme.labelSmall?.copyWith(color: muted);
    return Card(
      key: ValueKey('indicator-${item.key}'),
      margin: EdgeInsets.zero,
      child: Tooltip(
        message: item.proxy ?? item.name,
        child: Padding(
          padding: const EdgeInsets.all(12),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  Expanded(
                    child: Text(
                      item.name,
                      style: theme.textTheme.labelLarge?.copyWith(
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                  ),
                  Text('via ${item.symbol}', style: small),
                ],
              ),
              const SizedBox(height: 4),
              if (item.available)
                Row(
                  children: [
                    Text(
                      '\$${item.value!.toStringAsFixed(2)}',
                      style: theme.textTheme.titleMedium?.copyWith(
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                    const SizedBox(width: 6),
                    if (item.changePct != null)
                      PriceChange(changePct: item.changePct!),
                  ],
                )
              else
                Text('Not available', style: theme.textTheme.titleSmall),
              Text(
                '${item.basis == 'unavailable' ? '' : '${item.basis[0].toUpperCase()}${item.basis.substring(1)} · '}'
                '${item.dataLabel}',
                style: small,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
              ),
              if (item.key == 'volatility')
                Text(
                  'VIX futures fund, not the VIX index',
                  style: small,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                ),
            ],
          ),
        ),
      ),
    );
  }
}

/// Places the briefing and needs-attention cards side by side on wide
/// windows, or stacked on narrow ones.
class _BriefingAndAttention extends StatelessWidget {
  const _BriefingAndAttention({required this.state});

  final AppState state;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 8, 16, 4),
      child: LayoutBuilder(
        builder: (context, constraints) {
          final briefing = _BriefingCard(state: state);
          final attention = _AttentionCard(state: state);
          if (constraints.maxWidth < 900) {
            return Column(
              children: [briefing, const SizedBox(height: 10), attention],
            );
          }
          return IntrinsicHeight(
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Expanded(child: briefing),
                const SizedBox(width: 10),
                Expanded(child: attention),
              ],
            ),
          );
        },
      ),
    );
  }
}

/// "Your market briefing": a few sentences generated by the backend from real
/// numbers (market moves, biggest mover, unusual volume, upcoming earnings).
class _BriefingCard extends StatelessWidget {
  const _BriefingCard({required this.state});

  final AppState state;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final muted = theme.colorScheme.onSurfaceVariant;
    final summary = state.summary;
    return Card(
      key: const Key('briefing'),
      margin: EdgeInsets.zero,
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Icon(
                  Icons.article_outlined,
                  size: 18,
                  color: theme.colorScheme.primary,
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    'YOUR MARKET BRIEFING',
                    overflow: TextOverflow.ellipsis,
                    style: theme.textTheme.labelMedium?.copyWith(
                      fontWeight: FontWeight.w800,
                      letterSpacing: 0.6,
                    ),
                  ),
                ),
                if (summary != null)
                  Text(
                    DateFormat('h:mm a').format(summary.generatedAt.toLocal()),
                    style: theme.textTheme.labelSmall?.copyWith(color: muted),
                  ),
              ],
            ),
            const SizedBox(height: 8),
            if (summary == null)
              Text(
                state.summaryError ?? 'Preparing your briefing...',
                style: theme.textTheme.bodySmall?.copyWith(color: muted),
              )
            else
              for (final s in summary.briefing)
                Padding(
                  padding: const EdgeInsets.only(bottom: 5),
                  child: Text(
                    s,
                    style: theme.textTheme.bodySmall?.copyWith(height: 1.4),
                  ),
                ),
          ],
        ),
      ),
    );
  }
}

/// "Needs attention": a ranked list of specific events in the watchlist
/// (big moves, unusual volume, signal flips, conflicting evidence, earnings
/// soon, new filings). The backend sorts them by severity, then recency.
class _AttentionCard extends StatefulWidget {
  const _AttentionCard({required this.state});

  final AppState state;

  @override
  State<_AttentionCard> createState() => _AttentionCardState();
}

class _AttentionCardState extends State<_AttentionCard> {
  // Only the top five items are shown until the user taps "Show all".
  bool _all = false;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final muted = theme.colorScheme.onSurfaceVariant;
    final items = widget.state.summary?.attention ?? const <AttentionItem>[];
    final shown = _all ? items : items.take(5).toList();
    return Card(
      key: const Key('needs-attention'),
      margin: EdgeInsets.zero,
      child: Padding(
        padding: const EdgeInsets.fromLTRB(14, 14, 14, 6),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                const Icon(Icons.priority_high, size: 18, color: warningColor),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    'NEEDS ATTENTION',
                    overflow: TextOverflow.ellipsis,
                    style: theme.textTheme.labelMedium?.copyWith(
                      fontWeight: FontWeight.w800,
                      letterSpacing: 0.6,
                    ),
                  ),
                ),
                if (items.isNotEmpty)
                  Text('${items.length}', style: theme.textTheme.labelMedium),
              ],
            ),
            const SizedBox(height: 4),
            if (widget.state.summary == null)
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 8),
                child: Text(
                  widget.state.summaryError ?? 'Checking your watchlist...',
                  style: theme.textTheme.bodySmall?.copyWith(color: muted),
                ),
              )
            else if (items.isEmpty)
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 8),
                child: Text(
                  'Nothing needs your attention right now.',
                  style: theme.textTheme.bodySmall?.copyWith(color: muted),
                ),
              ),
            for (final item in shown)
              _AttentionTile(state: widget.state, item: item),
            if (items.length > 5)
              TextButton(
                onPressed: () => setState(() => _all = !_all),
                child: Text(_all ? 'Show fewer' : 'Show all ${items.length}'),
              ),
          ],
        ),
      ),
    );
  }
}

/// One attention item. The coloured dot shows severity; tapping opens the
/// stock's page, or the article/filing in the browser for external links.
class _AttentionTile extends StatelessWidget {
  const _AttentionTile({required this.state, required this.item});

  final AppState state;
  final AttentionItem item;

  IconData get _icon => switch (item.kind) {
    'price_move' => Icons.swap_vert,
    'unusual_volume' => Icons.bar_chart,
    'reversal' => Icons.u_turn_left,
    'conflict' => Icons.warning_amber_rounded,
    'news' => Icons.newspaper,
    'filing' => Icons.description_outlined,
    'earnings' => Icons.event,
    _ => Icons.error_outline,
  };

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final severity = switch (item.severity) {
      3 => ('High', theme.colorScheme.error),
      2 => ('Medium', warningColor),
      _ => ('Low', theme.colorScheme.onSurfaceVariant),
    };
    final external = item.linkKind != 'stock' && item.url != null;
    return InkWell(
      key: ValueKey('attention-${item.id}'),
      borderRadius: BorderRadius.circular(8),
      onTap: () => external
          ? openLink(context, item.url!)
          : openStock(context, state, item.ticker),
      child: Padding(
        padding: const EdgeInsets.symmetric(vertical: 6),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Icon(_icon, size: 18, color: severity.$2),
            const SizedBox(width: 10),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    item.title,
                    style: theme.textTheme.bodySmall?.copyWith(
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                  Text(
                    item.detail,
                    style: theme.textTheme.labelSmall?.copyWith(
                      color: theme.colorScheme.onSurfaceVariant,
                    ),
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                  ),
                ],
              ),
            ),
            const SizedBox(width: 6),
            Text(
              severity.$1,
              style: theme.textTheme.labelSmall?.copyWith(color: severity.$2),
            ),
            Icon(
              external ? Icons.open_in_new : Icons.chevron_right,
              size: 16,
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ],
        ),
      ),
    );
  }
}

/// "Your watchlist" heading with the sort menu, the Filters button, a summary
/// of the active filters, and a Clear button when any filter hides stocks.
class _WatchlistToolbar extends StatelessWidget {
  const _WatchlistToolbar({required this.state});

  final AppState state;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final f = state.dashboardFilters;
    // Text summary of the current filters, e.g. "Next week · Bullish only".
    final parts = <String>[
      _horizonLabels[f.horizon]!,
      if (f.direction != null) '${f.direction!.label} only',
      if (f.alertsOnly) 'with alerts only',
    ];
    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 16, 16, 0),
      child: Wrap(
        spacing: 10,
        runSpacing: 8,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: [
          Text(
            'Your watchlist',
            style: theme.textTheme.titleMedium?.copyWith(
              fontWeight: FontWeight.w700,
            ),
          ),
          PopupMenuButton<OutlookSort>(
            key: const Key('dashboard-sort'),
            tooltip: 'Sort the watchlist',
            initialValue: f.sort,
            onSelected: (s) =>
                state.updateDashboardFilters(f.copyWith(sort: s)),
            itemBuilder: (context) => [
              for (final s in OutlookSort.values)
                PopupMenuItem(
                  value: s,
                  key: Key('sort-${s.name}'),
                  child: ListTile(
                    dense: true,
                    contentPadding: EdgeInsets.zero,
                    leading: Icon(
                      s == f.sort
                          ? Icons.radio_button_checked
                          : Icons.radio_button_off,
                      size: 18,
                    ),
                    title: Text(s.label),
                    subtitle: Text(s.description),
                  ),
                ),
            ],
            child: Chip(
              avatar: const Icon(Icons.sort, size: 16, color: Colors.white),
              label: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Flexible(
                    child: Text(
                      'Sorted by: ${f.sort.label}',
                      overflow: TextOverflow.ellipsis,
                    ),
                  ),
                  const SizedBox(width: 4),
                  const Icon(Icons.expand_more, size: 18, color: Colors.white),
                ],
              ),
              labelStyle: const TextStyle(
                color: Colors.white,
                fontWeight: FontWeight.w600,
              ),
              backgroundColor: theme.colorScheme.primary,
              side: BorderSide.none,
            ),
          ),
          FilledButton.icon(
            key: const Key('dashboard-filters'),
            style: FilledButton.styleFrom(
              padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
            ),
            onPressed: () => _showFilters(context, state),
            icon: const Icon(Icons.tune, size: 18),
            label: Text(f.hidesTickers ? 'Filters (on)' : 'Filters'),
          ),
          Text(
            parts.join(' · '),
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
          if (f.hidesTickers)
            TextButton(
              onPressed: state.clearDashboardFilters,
              child: const Text('Clear'),
            ),
        ],
      ),
    );
  }
}

/// Opens the Filters bottom sheet. Changes are made to a local [draft] copy
/// and only applied to [AppState] when the user presses Apply, so closing the
/// sheet without applying leaves the dashboard unchanged.
Future<void> _showFilters(BuildContext context, AppState state) {
  var draft = state.dashboardFilters;
  return showModalBottomSheet<void>(
    context: context,
    showDragHandle: true,
    // Lets the sheet grow past the default half-height on small screens.
    isScrollControlled: true,
    constraints: BoxConstraints(
      maxHeight: MediaQuery.sizeOf(context).height * 0.85,
    ),
    builder: (context) => StatefulBuilder(
      builder: (context, setSheet) {
        final theme = Theme.of(context);
        Widget label(String text) => Padding(
          padding: const EdgeInsets.only(top: 14, bottom: 6),
          child: Text(text, style: theme.textTheme.labelLarge),
        );
        return SafeArea(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Flexible(
                child: SingleChildScrollView(
                  padding: const EdgeInsets.fromLTRB(20, 0, 20, 8),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text('Filters', style: theme.textTheme.titleLarge),
                      label('Time frame'),
                      SegmentedButton<String>(
                        segments: [
                          for (final e in _horizonLabels.entries)
                            ButtonSegment(value: e.key, label: Text(e.value)),
                        ],
                        selected: {draft.horizon},
                        onSelectionChanged: (v) => setSheet(
                          () => draft = draft.copyWith(horizon: v.first),
                        ),
                      ),
                      label('Show'),
                      Wrap(
                        spacing: 8,
                        children: [
                          ChoiceChip(
                            label: const Text('All'),
                            selected: draft.direction == null,
                            onSelected: (_) => setSheet(
                              () =>
                                  draft = draft.copyWith(clearDirection: true),
                            ),
                          ),
                          for (final lean in Lean.values)
                            ChoiceChip(
                              key: Key('filter-${lean.name}'),
                              avatar: Icon(leanIcon(lean), size: 16),
                              label: Text(lean.label),
                              selected: draft.direction == lean,
                              onSelected: (_) => setSheet(
                                () => draft = draft.copyWith(direction: lean),
                              ),
                            ),
                        ],
                      ),
                      SwitchListTile(
                        contentPadding: EdgeInsets.zero,
                        title: const Text(
                          'Only stocks with a recent confirmed alert',
                        ),
                        value: draft.alertsOnly,
                        onChanged: (v) => setSheet(
                          () => draft = draft.copyWith(alertsOnly: v),
                        ),
                      ),
                    ],
                  ),
                ),
              ),
              // Fixed footer: Apply stays visible however small the screen.
              Padding(
                padding: const EdgeInsets.fromLTRB(20, 8, 20, 16),
                child: Row(
                  mainAxisAlignment: MainAxisAlignment.end,
                  children: [
                    TextButton(
                      onPressed: () => setSheet(
                        () => draft = DashboardFilters(sort: draft.sort),
                      ),
                      child: const Text('Reset'),
                    ),
                    const SizedBox(width: 8),
                    FilledButton(
                      key: const Key('filters-apply'),
                      onPressed: () {
                        state.updateDashboardFilters(draft);
                        Navigator.of(context).pop();
                      },
                      child: const Text('Apply'),
                    ),
                  ],
                ),
              ),
            ],
          ),
        );
      },
    ),
  );
}

/// Red banner shown at the top when a request fails.
class _ErrorBanner extends StatelessWidget {
  const _ErrorBanner({required this.message});

  final String message;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.fromLTRB(16, 0, 16, 8),
      child: Container(
        padding: const EdgeInsets.all(12),
        decoration: BoxDecoration(
          color: Theme.of(context).colorScheme.errorContainer,
          borderRadius: BorderRadius.circular(8),
        ),
        child: Row(
          children: [
            const Icon(Icons.error_outline, size: 18),
            const SizedBox(width: 8),
            Expanded(child: Text(message)),
          ],
        ),
      ),
    );
  }
}

/// Shown when the watchlist is empty: explains what to do and links to the
/// Watchlist tab.
class _EmptyWatchlist extends StatelessWidget {
  const _EmptyWatchlist({this.onOpenWatchlist});

  final VoidCallback? onOpenWatchlist;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(32),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(
              Icons.playlist_add,
              size: 44,
              color: theme.colorScheme.onSurfaceVariant,
            ),
            const SizedBox(height: 12),
            Text('Your watchlist is empty', style: theme.textTheme.titleMedium),
            const SizedBox(height: 6),
            Text(
              'Add a stock by ticker or company name, and its outlook for the '
              'next day, week and month will appear here.',
              textAlign: TextAlign.center,
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
            if (onOpenWatchlist != null) ...[
              const SizedBox(height: 14),
              FilledButton.icon(
                onPressed: onOpenWatchlist,
                icon: const Icon(Icons.add),
                label: const Text('Add stocks'),
              ),
            ],
          ],
        ),
      ),
    );
  }
}

/// Shown when the active filters hide every stock, with a button to clear
/// them.
class _NoMatches extends StatelessWidget {
  const _NoMatches({required this.onClear});

  final VoidCallback onClear;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Center(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          Icon(
            Icons.filter_alt_off,
            size: 40,
            color: theme.colorScheme.onSurfaceVariant,
          ),
          const SizedBox(height: 10),
          Text(
            'No stocks match these filters',
            style: theme.textTheme.titleMedium,
          ),
          const SizedBox(height: 10),
          OutlinedButton(
            onPressed: onClear,
            child: const Text('Clear filters'),
          ),
        ],
      ),
    );
  }
}
