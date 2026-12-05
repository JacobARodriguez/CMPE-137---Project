/// Responsive app shell: sectioned navigation, the persistent header (market
/// session clock + data status), and a nested navigator for page content.
///
/// The nested navigator is what keeps the header on every page: a stock's
/// detail page is pushed inside the content area, under the header, instead
/// of covering the whole window. Only implemented pages are listed.
library;

import 'package:flutter/material.dart';

import '../state/app_state.dart';
import '../widgets/market_session_widget.dart';
import 'backtest_screen.dart';
import 'dashboard_screen.dart';
import 'discover_screen.dart';
import 'news_screen.dart';
import 'onboarding.dart';
import 'rules_screen.dart';
import 'settings_screen.dart';
import 'watchlist_screen.dart';

/// Below this width the navigation moves into a drawer.
const double kWideLayoutBreakpoint = 900;

class _Destination {
  const _Destination(this.section, this.icon, this.selectedIcon, this.label);

  final String section;
  final IconData icon;
  final IconData selectedIcon;
  final String label;
}

class AppShell extends StatefulWidget {
  const AppShell({super.key, required this.state});

  final AppState state;

  @override
  State<AppShell> createState() => _AppShellState();
}

class _AppShellState extends State<AppShell> {
  int _index = 0;
  final _navigatorKeys = <int, GlobalKey<NavigatorState>>{};
  final _scaffoldKey = GlobalKey<ScaffoldState>();

  /// Guards against opening the first-run guide twice while it is showing.
  bool _onboardingOpen = false;

  static const _destinations = [
    _Destination(
      'MAIN',
      Icons.dashboard_outlined,
      Icons.dashboard,
      'Dashboard',
    ),
    _Destination('MAIN', Icons.explore_outlined, Icons.explore, 'Discover'),
    _Destination(
      'MAIN',
      Icons.newspaper_outlined,
      Icons.newspaper,
      'News & Filings',
    ),
    _Destination('MAIN', Icons.list_alt_outlined, Icons.list_alt, 'Watchlist'),
    _Destination(
      'ADVANCED TOOLS',
      Icons.rule_outlined,
      Icons.rule,
      'Rules & Strategies',
    ),
    _Destination(
      'ADVANCED TOOLS',
      Icons.query_stats_outlined,
      Icons.query_stats,
      'Backtest',
    ),
    _Destination('SYSTEM', Icons.settings_outlined, Icons.settings, 'Settings'),
  ];

  int _indexOf(String label) =>
      _destinations.indexWhere((d) => d.label == label);

  @override
  void initState() {
    super.initState();
    widget.state.clock.start();
    widget.state.addListener(_maybeShowOnboarding);
    WidgetsBinding.instance.addPostFrameCallback((_) => _maybeShowOnboarding());
  }

  @override
  void dispose() {
    widget.state.removeListener(_maybeShowOnboarding);
    widget.state.clock.stop();
    super.dispose();
  }

  /// First run only: shown once the backend confirms this user has not seen
  /// it (unknown never triggers it), and must be acknowledged to close.
  Future<void> _maybeShowOnboarding() async {
    if (_onboardingOpen ||
        !mounted ||
        widget.state.onboardingCompleted != false) {
      return;
    }
    _onboardingOpen = true;
    final acknowledged = await showOnboarding(context, firstRun: true);
    _onboardingOpen = false;
    if (acknowledged) await widget.state.completeOnboarding();
  }

  void _openHelp() => showOnboarding(context, firstRun: false);

  void _select(int index) {
    if (_scaffoldKey.currentState?.isDrawerOpen ?? false) {
      Navigator.of(context).pop();
    }
    if (index == _index) {
      // Re-selecting a page returns it to its top level.
      _navigatorKeys[index]?.currentState?.popUntil((r) => r.isFirst);
      return;
    }
    setState(() => _index = index);
  }

  Widget _page(int index) {
    final state = widget.state;
    return switch (_destinations[index].label) {
      'Discover' => DiscoverScreen(state: state),
      'News & Filings' => NewsScreen(state: state),
      'Watchlist' => WatchlistScreen(state: state),
      'Rules & Strategies' => RulesScreen(state: state),
      'Backtest' => BacktestScreen(state: state),
      'Settings' => SettingsScreen(state: state, onOpenGuide: _openHelp),
      _ => DashboardScreen(
        state: state,
        onOpenWatchlist: () => _select(_indexOf('Watchlist')),
      ),
    };
  }

  Widget _content() {
    final key = _navigatorKeys.putIfAbsent(
      _index,
      () => GlobalKey<NavigatorState>(),
    );
    // Android back pops the page stack before leaving the app.
    return NavigatorPopHandler(
      onPopWithResult: (_) => key.currentState?.maybePop(),
      child: Navigator(
        key: key,
        onGenerateRoute: (settings) => MaterialPageRoute<void>(
          settings: settings,
          builder: (_) => Scaffold(body: SafeArea(child: _page(_index))),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final isWide = MediaQuery.sizeOf(context).width >= kWideLayoutBreakpoint;
    final header = _GlobalHeader(state: widget.state, onOpenHelp: _openHelp);
    final nav = _SideNav(
      destinations: _destinations,
      selected: _index,
      onSelect: _select,
      onSignOut: widget.state.logout,
    );

    if (isWide) {
      return Scaffold(
        key: _scaffoldKey,
        body: Row(
          children: [
            SizedBox(width: 236, child: nav),
            const VerticalDivider(width: 1),
            Expanded(
              child: Column(
                children: [
                  SafeArea(bottom: false, child: header),
                  const Divider(height: 1),
                  Expanded(child: _content()),
                ],
              ),
            ),
          ],
        ),
      );
    }

    return Scaffold(
      key: _scaffoldKey,
      appBar: AppBar(title: Text(_destinations[_index].label)),
      drawer: Drawer(child: SafeArea(child: nav)),
      body: Column(
        children: [
          header,
          const Divider(height: 1),
          Expanded(child: _content()),
        ],
      ),
    );
  }
}

class _GlobalHeader extends StatelessWidget {
  const _GlobalHeader({required this.state, required this.onOpenHelp});

  final AppState state;
  final VoidCallback onOpenHelp;

  @override
  Widget build(BuildContext context) {
    return Material(
      color: Theme.of(context).colorScheme.surface,
      child: Padding(
        padding: const EdgeInsets.fromLTRB(16, 8, 8, 8),
        child: Row(
          children: [
            Expanded(
              child: Wrap(
                alignment: WrapAlignment.spaceBetween,
                crossAxisAlignment: WrapCrossAlignment.center,
                spacing: 16,
                runSpacing: 6,
                children: [
                  MarketSessionWidget(clock: state.clock),
                  ListenableBuilder(
                    listenable: state,
                    builder: (context, _) => DataStatusChip(state: state),
                  ),
                ],
              ),
            ),
            IconButton(
              tooltip: 'How to read this',
              onPressed: onOpenHelp,
              icon: const Icon(Icons.help_outline),
            ),
          ],
        ),
      ),
    );
  }
}

class _SideNav extends StatelessWidget {
  const _SideNav({
    required this.destinations,
    required this.selected,
    required this.onSelect,
    required this.onSignOut,
  });

  final List<_Destination> destinations;
  final int selected;
  final ValueChanged<int> onSelect;
  final VoidCallback onSignOut;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final children = <Widget>[
      Padding(
        padding: const EdgeInsets.fromLTRB(20, 20, 20, 12),
        child: Row(
          children: [
            Icon(Icons.hub, color: theme.colorScheme.primary),
            const SizedBox(width: 10),
            Text(
              'CONFLUENCE',
              style: theme.textTheme.titleSmall?.copyWith(
                fontWeight: FontWeight.w800,
                letterSpacing: 1.2,
              ),
            ),
          ],
        ),
      ),
    ];
    String? section;
    for (final (i, d) in destinations.indexed) {
      if (d.section != section) {
        section = d.section;
        children.add(
          Padding(
            padding: const EdgeInsets.fromLTRB(20, 16, 20, 6),
            child: Text(
              d.section,
              style: theme.textTheme.labelSmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant,
                letterSpacing: 1,
                fontWeight: FontWeight.w700,
              ),
            ),
          ),
        );
      }
      final isSelected = i == selected;
      children.add(
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 1),
          child: ListTile(
            key: Key('nav-${d.label}'),
            dense: true,
            selected: isSelected,
            selectedTileColor: theme.colorScheme.primary.withValues(
              alpha: 0.12,
            ),
            shape: RoundedRectangleBorder(
              borderRadius: BorderRadius.circular(10),
            ),
            leading: Icon(isSelected ? d.selectedIcon : d.icon, size: 20),
            title: Text(d.label),
            onTap: () => onSelect(i),
          ),
        ),
      );
    }
    return Material(
      color: theme.colorScheme.surface,
      child: Column(
        children: [
          Expanded(child: ListView(children: children)),
          Padding(
            padding: const EdgeInsets.fromLTRB(10, 0, 10, 12),
            child: ListTile(
              dense: true,
              leading: const Icon(Icons.logout, size: 20),
              title: const Text('Sign out'),
              onTap: onSignOut,
            ),
          ),
        ],
      ),
    );
  }
}
