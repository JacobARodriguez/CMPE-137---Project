/// Responsive app shell: sectioned navigation, the persistent header (market
/// session clock + data status), and a nested navigator for page content.
///
/// The nested navigator is what keeps the header on every page: a stock's
/// detail page is pushed inside the content area, under the header, instead
/// of covering the whole window. Only implemented pages are listed.
library;

import 'package:flutter/material.dart';

import '../core/theme.dart';
import '../state/app_state.dart';
import '../widgets/brand.dart';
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

/// One entry in the side navigation: its section heading (MAIN, RESEARCH
/// ...), icons for the normal and selected states, and its label.
class _Destination {
  const _Destination(this.section, this.icon, this.selectedIcon, this.label);

  final String section;
  final IconData icon;
  final IconData selectedIcon;
  final String label;
}

/// The main window shown after sign-in. Holds the navigation, the header and
/// whichever page is selected.
class AppShell extends StatefulWidget {
  const AppShell({super.key, required this.state});

  final AppState state;

  @override
  State<AppShell> createState() => _AppShellState();
}

class _AppShellState extends State<AppShell> {
  // Index of the selected page in [_destinations].
  int _index = 0;
  // One nested navigator per page, so each page keeps its own back stack.
  final _navigatorKeys = <int, GlobalKey<NavigatorState>>{};
  // Used to close the drawer on narrow layouts.
  final _scaffoldKey = GlobalKey<ScaffoldState>();

  /// Guards against opening the first-run guide twice while it is showing.
  bool _onboardingOpen = false;

  // Every page in navigation order. The label also selects the screen in
  // _page() and builds the "nav-<label>" keys used by tests.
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

  /// Position of the page called [label].
  int _indexOf(String label) =>
      _destinations.indexWhere((d) => d.label == label);

  // Start the once-a-second market clock, and check after the first frame
  // (and on every state change) whether the onboarding guide should appear.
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

  /// The "?" button: reopens the guide (no acknowledgement needed).
  void _openHelp() => showOnboarding(context, firstRun: false);

  /// Switches to page [index] from the navigation.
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

  /// Builds the screen widget for page [index].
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

  /// The content area: the selected page inside its own navigator, so pages
  /// pushed from it (like a stock's detail) stay below the header.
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
    // Wide windows: sidebar always visible. Narrow windows: sidebar becomes
    // a drawer opened from a menu button.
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

/// The header bar on every page: market session clock, data-status chip and
/// the help button.
class _GlobalHeader extends StatelessWidget {
  const _GlobalHeader({required this.state, required this.onOpenHelp});

  final AppState state;
  final VoidCallback onOpenHelp;

  @override
  Widget build(BuildContext context) {
    return Material(
      color: Colors.white.withValues(alpha: 0.85),
      child: Padding(
        padding: const EdgeInsets.fromLTRB(20, 8, 12, 8),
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

/// The sidebar: logo, pages grouped under section headings, and Sign out.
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
            const BrandMark(size: 30),
            const SizedBox(width: 12),
            Flexible(
              child: Text(
                'CONFLUENCE',
                maxLines: 1,
                softWrap: false,
                overflow: TextOverflow.fade,
                style: theme.textTheme.titleSmall?.copyWith(
                  fontWeight: FontWeight.w800,
                  letterSpacing: 1.6,
                ),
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
            padding: const EdgeInsets.fromLTRB(22, 18, 20, 6),
            child: Text(
              d.section,
              style: theme.textTheme.labelSmall?.copyWith(
                color: theme.colorScheme.onSurfaceVariant.withValues(
                  alpha: 0.8,
                ),
                letterSpacing: 1.4,
                fontWeight: FontWeight.w700,
              ),
            ),
          ),
        );
      }
      final isSelected = i == selected;
      children.add(
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 2),
          // The selected page sits on the brand gradient with a soft glow.
          child: AnimatedContainer(
            duration: const Duration(milliseconds: 180),
            curve: Curves.easeOut,
            decoration: BoxDecoration(
              gradient: isSelected ? AppColors.brandGradient : null,
              borderRadius: BorderRadius.circular(10),
              boxShadow: isSelected
                  ? [
                      BoxShadow(
                        color: AppColors.accent.withValues(alpha: 0.30),
                        blurRadius: 14,
                        offset: const Offset(0, 4),
                      ),
                    ]
                  : null,
            ),
            child: Material(
              type: MaterialType.transparency,
              child: ListTile(
                key: Key('nav-${d.label}'),
                dense: true,
                selected: isSelected,
                selectedColor: Colors.white,
                textColor: AppColors.ink,
                iconColor: AppColors.inkMuted,
                shape: RoundedRectangleBorder(
                  borderRadius: BorderRadius.circular(10),
                ),
                leading: Icon(isSelected ? d.selectedIcon : d.icon, size: 20),
                title: Text(
                  d.label,
                  style: TextStyle(
                    fontWeight: isSelected ? FontWeight.w600 : FontWeight.w500,
                  ),
                ),
                onTap: () => onSelect(i),
              ),
            ),
          ),
        ),
      );
    }
    return Material(
      color: Colors.transparent,
      child: DecoratedBox(
        decoration: const BoxDecoration(
          gradient: LinearGradient(
            begin: Alignment.topCenter,
            end: Alignment.bottomCenter,
            colors: [Colors.white, Color(0xFFF2F6FD)],
          ),
          border: Border(right: BorderSide(color: AppColors.border)),
        ),
        child: Column(
          children: [
            Expanded(child: ListView(children: children)),
            Padding(
              padding: const EdgeInsets.fromLTRB(10, 0, 10, 12),
              child: ListTile(
                dense: true,
                leading: const Icon(Icons.logout, size: 20),
                title: const Text('Sign out'),
                shape: RoundedRectangleBorder(
                  borderRadius: BorderRadius.circular(10),
                ),
                onTap: onSignOut,
              ),
            ),
          ],
        ),
      ),
    );
  }
}
