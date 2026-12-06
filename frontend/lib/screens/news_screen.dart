/// News & Filings: watchlist news, market news and SEC filings in one place.
///
/// The page has three tabs:
///  * For You     - news about the stocks on the user's watchlist,
///  * Market News - general market headlines,
///  * SEC Filings - official filings (8-K, 10-K, Form 4 ...) for watched stocks.
/// Each tab loads its own data from the backend and has its own filters.
library;

import 'package:flutter/material.dart';
import 'package:intl/intl.dart';

import '../core/api_client.dart';
import '../core/links.dart';
import '../models/news.dart';
import '../models/outlook.dart';
import '../state/app_state.dart';
import '../widgets/outlook_card.dart';
import 'ticker_detail_screen.dart';

/// Human-friendly age of a timestamp: "just now", "5 min ago", "3 h ago", or
/// a short date once it is more than a day old.
String timeAgo(DateTime when) {
  final diff = DateTime.now().difference(when.toLocal());
  if (diff.inMinutes < 1) return 'just now';
  if (diff.inMinutes < 60) return '${diff.inMinutes} min ago';
  if (diff.inHours < 24) return '${diff.inHours} h ago';
  return DateFormat('MMM d').format(when.toLocal());
}

/// Opens the full analysis page for [ticker] (used by the ticker chips).
void _openStock(BuildContext context, AppState state, String ticker) {
  Navigator.of(context).push(
    MaterialPageRoute<void>(
      builder: (_) => TickerDetailScreen(state: state, ticker: ticker),
    ),
  );
}

/// The page shell: title, tab bar and the three tab bodies.
class NewsScreen extends StatelessWidget {
  const NewsScreen({super.key, required this.state});

  final AppState state;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return DefaultTabController(
      length: 3,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 16, 16, 0),
            child: Text(
              'News & Filings',
              style: theme.textTheme.headlineSmall?.copyWith(
                fontWeight: FontWeight.w700,
              ),
            ),
          ),
          const TabBar(
            isScrollable: true,
            tabAlignment: TabAlignment.start,
            tabs: [
              Tab(text: 'For You'),
              Tab(text: 'Market News'),
              Tab(text: 'SEC Filings'),
            ],
          ),
          Expanded(
            child: TabBarView(
              children: [
                _NewsTab(state: state, scope: 'watchlist'),
                _NewsTab(state: state, scope: 'market'),
                _FilingsTab(state: state),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

/// A news list with filters. [scope] is "watchlist" (For You tab) or
/// "market" (Market News tab); the backend chooses articles accordingly.
class _NewsTab extends StatefulWidget {
  const _NewsTab({required this.state, required this.scope});

  final AppState state;
  final String scope;

  @override
  State<_NewsTab> createState() => _NewsTabState();
}

// AutomaticKeepAliveClientMixin keeps this tab alive when the user switches
// tabs, so it doesn't reload (and lose its filters) every time.
class _NewsTabState extends State<_NewsTab> with AutomaticKeepAliveClientMixin {
  NewsFeed? _feed;
  String? _error;
  bool _loading = false;
  // Filter values; null means "any". They are sent to the server as query
  // parameters, so filtering happens on the backend.
  String? _ticker;
  String? _sentiment;
  String? _source;
  int _days = 3;

  @override
  bool get wantKeepAlive => true;

  @override
  void initState() {
    super.initState();
    _load();
  }

  /// Requests the news feed with the current filters.
  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final feed = await widget.state.api.fetchNews(
        scope: widget.scope,
        ticker: _ticker,
        sentiment: _sentiment,
        source: _source,
        days: _days,
      );
      if (mounted) setState(() => _feed = feed);
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    } on Exception {
      if (mounted) setState(() => _error = 'Could not reach the server.');
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  /// Applies a filter change and reloads the list.
  void _set(VoidCallback change) {
    setState(change);
    _load();
  }

  @override
  Widget build(BuildContext context) {
    super.build(context);
    final theme = Theme.of(context);
    final muted = theme.colorScheme.onSurfaceVariant;
    final feed = _feed;
    final watchlist = widget.state.watchlist.map((w) => w.ticker).toList();
    // Source dropdown options: providers in the feed, plus the currently
    // selected one so it never disappears from its own dropdown.
    final sources = {...?feed?.sources, ?_source}.toList()..sort();
    return RefreshIndicator(
      onRefresh: _load,
      child: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          // Filters: stock (For You tab only), tone, source and time range.
          Wrap(
            spacing: 8,
            runSpacing: 8,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              if (widget.scope == 'watchlist')
                _Dropdown<String?>(
                  key: const Key('news-ticker'),
                  label: 'Stock',
                  value: _ticker,
                  items: {
                    null: 'All my stocks',
                    for (final t in watchlist) t: t,
                  },
                  onChanged: (v) => _set(() => _ticker = v),
                ),
              _Dropdown<String?>(
                key: const Key('news-sentiment'),
                label: 'Tone',
                value: _sentiment,
                items: const {
                  null: 'Any tone',
                  'positive': 'Positive wording',
                  'negative': 'Negative wording',
                  'neutral': 'Neutral',
                  'uncertain': 'Uncertain (mixed)',
                },
                onChanged: (v) => _set(() => _sentiment = v),
              ),
              _Dropdown<String?>(
                key: const Key('news-source'),
                label: 'Source',
                value: _source,
                items: {null: 'All sources', for (final s in sources) s: s},
                onChanged: (v) => _set(() => _source = v),
              ),
              _Dropdown<int>(
                key: const Key('news-days'),
                label: 'Published',
                value: _days,
                items: const {
                  1: 'Last 24 hours',
                  3: 'Last 3 days',
                  7: 'Last 7 days',
                },
                onChanged: (v) => _set(() => _days = v ?? 3),
              ),
              if (_loading)
                const SizedBox.square(
                  dimension: 16,
                  child: CircularProgressIndicator(strokeWidth: 2),
                ),
            ],
          ),
          const SizedBox(height: 8),
          if (feed != null)
            Text(
              feed.note,
              style: theme.textTheme.labelSmall?.copyWith(color: muted),
            ),
          const SizedBox(height: 8),
          // Body: error, loading, empty watchlist, no matches, or the cards.
          if (_error != null)
            _Message(
              icon: Icons.error_outline,
              text: "Couldn't load news. $_error",
            )
          else if (feed == null)
            const Padding(
              padding: EdgeInsets.all(24),
              child: Center(child: CircularProgressIndicator()),
            )
          else if (widget.scope == 'watchlist' && watchlist.isEmpty)
            const _Message(
              icon: Icons.playlist_add,
              text: 'Add stocks to your watchlist to see news about them here.',
            )
          else if (feed.articles.isEmpty)
            const _Message(
              icon: Icons.newspaper,
              text: 'No articles match these filters.',
            )
          else
            for (final a in feed.articles)
              _ArticleCard(state: widget.state, article: a),
        ],
      ),
    );
  }
}

/// One article: headline, ticker chips, tone and relevance, source and age,
/// a short summary, a count of merged duplicates, and an "Open article" link.
class _ArticleCard extends StatelessWidget {
  const _ArticleCard({required this.state, required this.article});

  final AppState state;
  final NewsArticle article;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final muted = theme.colorScheme.onSurfaceVariant;
    final a = article;
    return Card(
      key: ValueKey('article-${a.id}'),
      margin: const EdgeInsets.only(bottom: 10),
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              a.headline,
              style: theme.textTheme.titleSmall?.copyWith(
                fontWeight: FontWeight.w700,
              ),
            ),
            const SizedBox(height: 6),
            Wrap(
              spacing: 8,
              runSpacing: 6,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                for (final t in a.tickers)
                  ActionChip(
                    key: ValueKey('ticker-chip-$t'),
                    visualDensity: VisualDensity.compact,
                    label: Text(t),
                    tooltip: 'Open $t',
                    onPressed: () => _openStock(context, state, t),
                  ),
                SentimentChip(sentiment: a.sentiment),
                Text(switch (a.relevance) {
                  'high' => 'About the company',
                  'medium' => 'Mentions the company',
                  _ => 'Market news',
                }, style: theme.textTheme.labelSmall?.copyWith(color: muted)),
              ],
            ),
            const SizedBox(height: 6),
            Text(
              [
                if (a.company.isNotEmpty) a.company,
                if (a.source.isNotEmpty) a.source,
                timeAgo(a.publishedAt),
              ].join(' · '),
              style: theme.textTheme.labelSmall?.copyWith(color: muted),
            ),
            if (a.summary.isNotEmpty) ...[
              const SizedBox(height: 6),
              Text(
                a.summary,
                style: theme.textTheme.bodySmall,
                maxLines: 3,
                overflow: TextOverflow.ellipsis,
              ),
            ],
            Row(
              children: [
                if (a.similarCount > 0)
                  Expanded(
                    child: Text(
                      '+${a.similarCount} similar article'
                      '${a.similarCount == 1 ? '' : 's'}'
                      '${a.similarSources.isEmpty ? '' : ' (${a.similarSources.take(3).join(', ')})'}',
                      style: theme.textTheme.labelSmall?.copyWith(color: muted),
                    ),
                  )
                else
                  const Spacer(),
                if (a.url != null)
                  TextButton.icon(
                    onPressed: () => openLink(context, a.url!),
                    icon: const Icon(Icons.open_in_new, size: 16),
                    label: const Text('Open article'),
                  ),
              ],
            ),
          ],
        ),
      ),
    );
  }
}

/// News tone as icon + words. Describes wording, not market impact.
class SentimentChip extends StatelessWidget {
  const SentimentChip({super.key, required this.sentiment});

  final String sentiment;

  @override
  Widget build(BuildContext context) {
    // Map the tone to a colour family, label and icon. "Uncertain" uses the
    // amber warning colour because the wording points both ways.
    final (Lean? lean, String label, IconData icon) = switch (sentiment) {
      'positive' => (Lean.bullish, 'Positive', Icons.trending_up),
      'negative' => (Lean.bearish, 'Negative', Icons.trending_down),
      'uncertain' => (null, 'Uncertain', Icons.help_outline),
      _ => (Lean.neutral, 'Neutral', Icons.trending_flat),
    };
    final color = lean == null ? warningColor : leanColor(lean);
    return Tooltip(
      message:
          'Tone of the headline wording, from a simple reading of cue words. '
          'It does not measure market impact. "Uncertain" means the wording '
          'points both ways.',
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 3),
        decoration: BoxDecoration(
          color: color.withValues(alpha: 0.12),
          borderRadius: BorderRadius.circular(6),
        ),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(icon, size: 13, color: color),
            const SizedBox(width: 4),
            Text(label, style: TextStyle(fontSize: 11.5, color: color)),
          ],
        ),
      ),
    );
  }
}

/// The SEC Filings tab: filings for watched stocks, filterable by stock,
/// form type and age.
class _FilingsTab extends StatefulWidget {
  const _FilingsTab({required this.state});

  final AppState state;

  @override
  State<_FilingsTab> createState() => _FilingsTabState();
}

class _FilingsTabState extends State<_FilingsTab>
    with AutomaticKeepAliveClientMixin {
  FilingFeed? _feed;
  String? _error;
  bool _loading = false;
  // Stock and age filters are sent to the server; the form-type group filter
  // (_group) is applied locally in build().
  String? _ticker;
  String? _group;
  int _days = 30;

  @override
  bool get wantKeepAlive => true;

  @override
  void initState() {
    super.initState();
    _load();
  }

  /// Requests filings for the selected stock and time range.
  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final feed = await widget.state.api.fetchFilingFeed(
        ticker: _ticker,
        days: _days,
      );
      if (mounted) setState(() => _feed = feed);
    } on ApiException catch (e) {
      if (mounted) setState(() => _error = e.message);
    } on Exception {
      if (mounted) setState(() => _error = 'Could not reach the server.');
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    super.build(context);
    final theme = Theme.of(context);
    final feed = _feed;
    final watchlist = widget.state.watchlist.map((w) => w.ticker).toList();
    // Filings that match the selected form-type group.
    final shown = [
      for (final f in feed?.filings ?? const <FilingItem>[])
        if (_group == null || f.group == _group) f,
    ];
    return RefreshIndicator(
      onRefresh: _load,
      child: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          Wrap(
            spacing: 8,
            runSpacing: 8,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              _Dropdown<String?>(
                key: const Key('filings-ticker'),
                label: 'Stock',
                value: _ticker,
                items: {null: 'All my stocks', for (final t in watchlist) t: t},
                onChanged: (v) {
                  setState(() => _ticker = v);
                  _load();
                },
              ),
              _Dropdown<String?>(
                key: const Key('filings-form'),
                label: 'Type',
                value: _group,
                items: const {
                  null: 'All filing types',
                  'Form 4': 'Insider trades (Form 4)',
                  '8-K': 'Major events (8-K)',
                  '10-K / 10-Q': 'Financial reports (10-K/10-Q)',
                  'S-1 / S-3': 'Share registrations (S-1/S-3)',
                  '13D / 13G': 'Big owners (13D/13G)',
                },
                onChanged: (v) => setState(() => _group = v),
              ),
              _Dropdown<int>(
                key: const Key('filings-days'),
                label: 'Filed',
                value: _days,
                items: const {
                  7: 'Last 7 days',
                  30: 'Last 30 days',
                  90: 'Last 90 days',
                },
                onChanged: (v) {
                  setState(() => _days = v ?? 30);
                  _load();
                },
              ),
              if (_loading)
                const SizedBox.square(
                  dimension: 16,
                  child: CircularProgressIndicator(strokeWidth: 2),
                ),
            ],
          ),
          const SizedBox(height: 8),
          if (feed != null)
            Text(
              feed.note,
              style: theme.textTheme.labelSmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
              ),
            ),
          const SizedBox(height: 8),
          if (_error != null)
            _Message(
              icon: Icons.error_outline,
              text: "Couldn't load filings. $_error",
            )
          else if (feed == null)
            const Padding(
              padding: EdgeInsets.all(24),
              child: Center(child: CircularProgressIndicator()),
            )
          else if (watchlist.isEmpty)
            const _Message(
              icon: Icons.playlist_add,
              text:
                  'Add stocks to your watchlist to see their SEC filings here.',
            )
          else if (shown.isEmpty)
            const _Message(
              icon: Icons.description_outlined,
              text: 'No filings match these filters.',
            )
          else
            for (final f in shown) _FilingCard(state: widget.state, filing: f),
        ],
      ),
    );
  }
}

/// One filing: form badge, ticker, company and date, a plain-English
/// description of the form, and, for Form 4, the insider's trades.
class _FilingCard extends StatelessWidget {
  const _FilingCard({required this.state, required this.filing});

  final AppState state;
  final FilingItem filing;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final muted = theme.colorScheme.onSurfaceVariant;
    final f = filing;
    final insider = f.insider;
    return Card(
      margin: const EdgeInsets.only(bottom: 10),
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Wrap(
              spacing: 10,
              runSpacing: 6,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                Container(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 8,
                    vertical: 3,
                  ),
                  decoration: BoxDecoration(
                    color: theme.colorScheme.primary.withValues(alpha: 0.12),
                    borderRadius: BorderRadius.circular(5),
                  ),
                  child: Text(
                    f.form,
                    style: TextStyle(
                      fontWeight: FontWeight.w800,
                      fontSize: 12,
                      color: theme.colorScheme.primary,
                    ),
                  ),
                ),
                ActionChip(
                  visualDensity: VisualDensity.compact,
                  label: Text(f.ticker),
                  tooltip: 'Open ${f.ticker}',
                  onPressed: () => _openStock(context, state, f.ticker),
                ),
                if (f.company.isNotEmpty)
                  Text(f.company, style: theme.textTheme.labelMedium),
                Text(
                  DateFormat('MMM d, y').format(f.filedAt.toLocal()),
                  style: theme.textTheme.labelSmall?.copyWith(color: muted),
                ),
              ],
            ),
            const SizedBox(height: 8),
            Text(f.description, style: theme.textTheme.bodySmall),
            const SizedBox(height: 4),
            Text(
              f.summary,
              style: theme.textTheme.labelSmall?.copyWith(color: muted),
            ),
            // Insider (Form 4) details. A filled bullet marks a real open-
            // market trade; a hollow one marks grants, exercises and the like.
            // At most six trades are listed.
            if (insider != null) ...[
              const SizedBox(height: 8),
              Container(
                padding: const EdgeInsets.all(10),
                decoration: BoxDecoration(
                  color: theme.colorScheme.surfaceContainerHighest.withValues(
                    alpha: 0.4,
                  ),
                  borderRadius: BorderRadius.circular(8),
                ),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(insider.summary, style: theme.textTheme.bodySmall),
                    const SizedBox(height: 6),
                    for (final t in insider.trades.take(6))
                      Text(
                        '${t.isMarketTrade ? '•' : '◦'} ${t.label}'
                        '${t.shares == null ? '' : ': ${NumberFormat.decimalPattern().format(t.shares)} shares'}'
                        '${t.price == null || t.price == 0 ? '' : ' at \$${t.price!.toStringAsFixed(2)}'}'
                        '${t.derivative ? ' (options/derivatives)' : ''}',
                        style: theme.textTheme.labelSmall,
                      ),
                    if (insider.trades.length > 6)
                      Text(
                        '+${insider.trades.length - 6} more transactions',
                        style: theme.textTheme.labelSmall?.copyWith(
                          color: muted,
                        ),
                      ),
                  ],
                ),
              ),
            ],
            if (f.url != null)
              Align(
                alignment: Alignment.centerRight,
                child: TextButton.icon(
                  onPressed: () => openLink(context, f.url!),
                  icon: const Icon(Icons.open_in_new, size: 16),
                  label: const Text('Open on SEC.gov'),
                ),
              ),
          ],
        ),
      ),
    );
  }
}

/// Compact labelled dropdown used by the filter rows.
class _Dropdown<T> extends StatelessWidget {
  const _Dropdown({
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
      width: 210,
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

/// An icon with a short message, for empty and error states.
class _Message extends StatelessWidget {
  const _Message({required this.icon, required this.text});

  final IconData icon;
  final String text;

  @override
  Widget build(BuildContext context) {
    final muted = Theme.of(context).colorScheme.onSurfaceVariant;
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 32),
      child: Column(
        children: [
          Icon(icon, size: 36, color: muted),
          const SizedBox(height: 8),
          Text(
            text,
            textAlign: TextAlign.center,
            style: TextStyle(color: muted),
          ),
        ],
      ),
    );
  }
}
