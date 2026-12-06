/// Watchlist management: add and remove tickers.
library;

import 'package:flutter/material.dart';

import '../models/alert.dart';
import '../state/app_state.dart';

/// Matches the backend's `normalize_ticker`: letters/digits plus an optional
/// class suffix ("BRK.B"). Used only when search has no suggestion to offer.
final _tickerPattern = RegExp(r'^[A-Z][A-Z0-9]{0,6}([.\-][A-Z0-9]{1,3})?$');

/// The Watchlist page: a search box with company-name autocomplete, and the
/// list of watched tickers with a remove button each. Every other page is
/// driven by this list.
class WatchlistScreen extends StatefulWidget {
  const WatchlistScreen({
    super.key,
    required this.state,
    this.searchDebounce = const Duration(milliseconds: 250),
  });

  final AppState state;

  /// Pause after the last keystroke before searching, so typing "micron"
  /// sends one request rather than six.
  final Duration searchDebounce;

  @override
  State<WatchlistScreen> createState() => _WatchlistScreenState();
}

class _WatchlistScreenState extends State<WatchlistScreen> {
  final _controller = TextEditingController();
  final _focusNode = FocusNode();

  // Latest suggestions and the query they answer. A response for an older
  // query is discarded, so slow requests cannot overwrite newer ones.
  List<SymbolMatch> _options = const [];
  String _optionsQuery = '';
  int _queryVersion = 0;
  String? _fieldError;

  @override
  void dispose() {
    _controller.dispose();
    _focusNode.dispose();
    super.dispose();
  }

  /// Supplies autocomplete suggestions for the typed text: waits for the
  /// user to pause, then asks the backend's symbol search.
  Future<Iterable<SymbolMatch>> _buildOptions(TextEditingValue value) async {
    final query = value.text.trim();
    final version = ++_queryVersion;
    if (_fieldError != null) setState(() => _fieldError = null);
    if (query.isEmpty) {
      _options = const [];
      _optionsQuery = '';
      return const [];
    }
    await Future<void>.delayed(widget.searchDebounce);
    if (version != _queryVersion) return _options;
    final results = await widget.state.searchSymbols(query);
    if (version != _queryVersion) return _options;
    _options = results;
    _optionsQuery = query;
    return results;
  }

  /// The ticker the typed text refers to, or null with an error shown.
  Future<String?> _resolve(String text) async {
    final query = text.trim();
    if (query.isEmpty) return null;
    final options = query == _optionsQuery
        ? _options
        : await widget.state.searchSymbols(query);
    final upper = query.toUpperCase();
    for (final option in options) {
      if (option.symbol == upper) return option.symbol;
    }
    if (options.isNotEmpty) return options.first.symbol;
    // No suggestion: search may be offline or the universe small (mock mode),
    // so accept anything shaped like a ticker and let the backend decide.
    if (_tickerPattern.hasMatch(upper)) return upper;
    setState(() => _fieldError = 'No ticker or company matches "$query"');
    return null;
  }

  /// Adds [ticker] through AppState and clears the search box.
  Future<void> _add(String ticker) async {
    _queryVersion++; // drop any in-flight search for the old text
    await widget.state.addTicker(ticker);
    _controller.clear();
    _options = const [];
    _optionsQuery = '';
  }

  /// Enter / Add button: work out which ticker was meant, then add it.
  Future<void> _submit() async {
    final ticker = await _resolve(_controller.text);
    if (ticker != null) await _add(ticker);
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return ListenableBuilder(
      listenable: widget.state,
      builder: (context, _) {
        final watchlist = widget.state.watchlist;
        return Padding(
          padding: const EdgeInsets.all(16),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                'Watchlist',
                style: theme.textTheme.headlineSmall?.copyWith(
                  fontWeight: FontWeight.w700,
                ),
              ),
              const SizedBox(height: 4),
              Text(
                'The backend polls each of these once per interval, no matter '
                'how many people watch it.',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
              const SizedBox(height: 16),
              Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Expanded(child: _searchField(theme)),
                  const SizedBox(width: 8),
                  Padding(
                    padding: const EdgeInsets.only(top: 8),
                    child: FilledButton(
                      onPressed: _submit,
                      child: const Text('Add'),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 16),
              Expanded(
                child: watchlist.isEmpty
                    ? Center(
                        child: Text(
                          'No tickers yet. Add one above to start receiving alerts.',
                          style: theme.textTheme.bodyMedium,
                        ),
                      )
                    : ListView.separated(
                        itemCount: watchlist.length,
                        separatorBuilder: (context, index) =>
                            const Divider(height: 1),
                        itemBuilder: (context, i) {
                          final item = watchlist[i];
                          return ListTile(
                            leading: CircleAvatar(
                              child: Text(
                                item.ticker.substring(0, 1),
                                style: const TextStyle(fontSize: 14),
                              ),
                            ),
                            title: Text(
                              item.ticker,
                              style: const TextStyle(
                                fontWeight: FontWeight.w700,
                              ),
                            ),
                            subtitle: item.sector == null
                                ? null
                                : Text(item.sector!),
                            trailing: IconButton(
                              tooltip: 'Remove',
                              icon: const Icon(Icons.delete_outline),
                              onPressed: () =>
                                  widget.state.removeTicker(item.ticker),
                            ),
                          );
                        },
                      ),
              ),
            ],
          ),
        );
      },
    );
  }

  /// The search box plus its dropdown of suggestions (ticker, company name,
  /// exchange), with the matching part of each suggestion in bold.
  Widget _searchField(ThemeData theme) {
    return LayoutBuilder(
      builder: (context, constraints) => RawAutocomplete<SymbolMatch>(
        textEditingController: _controller,
        focusNode: _focusNode,
        displayStringForOption: (option) => option.symbol,
        optionsBuilder: _buildOptions,
        onSelected: (option) => _add(option.symbol),
        fieldViewBuilder: (context, controller, focusNode, onFieldSubmitted) {
          return TextField(
            key: const Key('watchlist-search'),
            controller: controller,
            focusNode: focusNode,
            textCapitalization: TextCapitalization.characters,
            decoration: InputDecoration(
              labelText: 'Add ticker',
              hintText: 'Ticker or company, e.g. MU or Micron',
              prefixIcon: const Icon(Icons.search),
              errorText: _fieldError,
            ),
            onSubmitted: (_) {
              // Suggestions on screen for this exact text: Enter takes the
              // highlighted one (arrow keys move it). Otherwise resolve now.
              if (_optionsQuery == controller.text.trim() &&
                  _options.isNotEmpty) {
                onFieldSubmitted();
              } else {
                _submit();
              }
            },
          );
        },
        optionsViewBuilder: (context, onSelected, options) {
          final highlighted = AutocompleteHighlightedOption.of(context);
          final query = _controller.text.trim();
          return Align(
            alignment: Alignment.topLeft,
            child: Material(
              elevation: 6,
              borderRadius: BorderRadius.circular(12),
              clipBehavior: Clip.antiAlias,
              child: ConstrainedBox(
                constraints: BoxConstraints(
                  maxHeight: 360,
                  maxWidth: constraints.maxWidth,
                ),
                child: ListView.builder(
                  padding: EdgeInsets.zero,
                  shrinkWrap: true,
                  itemCount: options.length,
                  itemBuilder: (context, i) {
                    final option = options.elementAt(i);
                    return ListTile(
                      key: Key('suggestion-${option.symbol}'),
                      selected: i == highlighted,
                      selectedTileColor: theme.colorScheme.primary.withValues(
                        alpha: 0.08,
                      ),
                      leading: SizedBox(
                        width: 72,
                        child: _Highlighted(
                          text: option.symbol,
                          query: query,
                          style: theme.textTheme.titleSmall!.copyWith(
                            fontWeight: FontWeight.w700,
                          ),
                        ),
                      ),
                      title: _Highlighted(
                        text: option.name,
                        query: query,
                        style: theme.textTheme.bodyMedium!,
                      ),
                      trailing: Text(
                        option.exchange,
                        style: theme.textTheme.labelSmall?.copyWith(
                          color: theme.colorScheme.onSurfaceVariant,
                        ),
                      ),
                      onTap: () => onSelected(option),
                    );
                  },
                ),
              ),
            ),
          );
        },
      ),
    );
  }
}

/// [text] with the first case-insensitive occurrence of [query] emphasised.
class _Highlighted extends StatelessWidget {
  const _Highlighted({
    required this.text,
    required this.query,
    required this.style,
  });

  final String text;
  final String query;
  final TextStyle style;

  @override
  Widget build(BuildContext context) {
    final start = query.isEmpty
        ? -1
        : text.toLowerCase().indexOf(query.toLowerCase());
    if (start < 0) {
      return Text(
        text,
        style: style,
        maxLines: 1,
        overflow: TextOverflow.ellipsis,
      );
    }
    final end = start + query.length;
    return Text.rich(
      TextSpan(
        style: style,
        children: [
          TextSpan(text: text.substring(0, start)),
          TextSpan(
            text: text.substring(start, end),
            style: TextStyle(color: Theme.of(context).colorScheme.primary),
          ),
          TextSpan(text: text.substring(end)),
        ],
      ),
      maxLines: 1,
      overflow: TextOverflow.ellipsis,
    );
  }
}
