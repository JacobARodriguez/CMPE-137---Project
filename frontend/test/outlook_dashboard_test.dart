/// Watchlist-driven dashboard, outlook cards, filters, detail page and
/// onboarding, all against a fake backend (no network).
library;

import 'dart:convert';

import 'package:confluence/core/alert_socket.dart';
import 'package:confluence/core/api_client.dart';
import 'package:confluence/core/links.dart';
import 'package:confluence/models/alert.dart';
import 'package:confluence/models/outlook.dart';
import 'package:confluence/screens/dashboard_screen.dart';
import 'package:confluence/screens/shell.dart';
import 'package:confluence/screens/ticker_detail_screen.dart';
import 'package:confluence/state/app_state.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

Map<String, dynamic> horizonJson(
  String key,
  String label,
  String direction,
  int score, {
  bool unreliable = false,
}) => {
  'key': key,
  'label': label,
  'days': {'day': 1, 'week': 5, 'month': 21}[key],
  'direction': direction,
  'score': score,
  'strength': direction == 'neutral' ? 'mixed' : 'moderate',
  'summary':
      'Leaning $direction for the ${label.toLowerCase()}. Because reasons.',
  'factors': [
    {
      'name': '20-day trend',
      'detail': 'Price is 3.0% above its 20-day average (uptrend).',
      'contribution': score.toDouble(),
      'kind': 'chart',
    },
  ],
  'definition': {
    'day': 'Next trading session',
    'week': 'Next 5 trading sessions',
    'month': 'Next 21 trading sessions (about one month)',
  }[key],
  'technical_direction': direction,
  'signal_strength': score.abs(),
  'reliability': unreliable ? 'conflicting' : 'moderate',
  'assessment': unreliable ? 'conflicting' : 'supported',
  'assessment_label': unreliable
      ? 'Conflicting evidence'
      : 'Supported by history',
  'warnings': unreliable
      ? [
          {
            'kind': 'historical_contradiction',
            'severity': 'warning',
            'message':
                'Similar setups on this stock have more often been followed '
                'by a move the other way.',
          },
        ]
      : <Object>[],
  'track_record': {
    'direction': direction == 'neutral' ? 'bullish' : direction,
    'effective_samples': 16.0,
    'reliability': unreliable ? 'conflicting' : 'moderate',
    'samples': 80,
    'hit_rate': unreliable ? 0.3 : 0.6,
    'base_rate': 0.5,
    'edge': unreliable ? -0.2 : 0.1,
    'summary': unreliable
        ? 'After 80 similar chart setups ... not been reliable.'
        : 'After 80 similar chart setups, the price was higher 60% of the time.',
  },
};

Map<String, dynamic> outlookJson(
  String ticker, {
  String day = 'bullish',
  int dayScore = 40,
  String week = 'neutral',
  int weekScore = 5,
  String month = 'bearish',
  int monthScore = -30,
  bool alert = false,
  bool unreliableMonth = false,
}) => {
  'ticker': ticker,
  'name': '$ticker Corporation',
  'as_of': '2026-12-04T20:59:00Z',
  'session_date': '2026-12-04',
  'market_open': false,
  'price': 123.45,
  'change_pct': -1.5,
  'horizons': [
    horizonJson('day', 'Next day', day, dayScore),
    horizonJson('week', 'Next week', week, weekScore),
    horizonJson(
      'month',
      'Next month',
      month,
      monthScore,
      unreliable: unreliableMonth,
    ),
  ],
  'headlines': [
    {
      'headline': '$ticker beats estimates',
      'published_at': '2026-12-04T15:00:00Z',
      'url': 'https://news.example/$ticker',
      'provider': 'alpaca',
      'tone': 'positive',
    },
  ],
  'upcoming_earnings': {
    'report_date': '2026-12-17',
    'hour': 'amc',
    'period': '2027Q1',
    'eps_estimate': 1.25,
  },
  'notes': [
    'The market is closed: this reads the session of Fri Dec 04, 2026.',
  ],
  'disclaimer': 'Educational estimate. Not financial advice.',
  'latest_alert': alert
      ? {
          'direction': 'bullish',
          'confidence': 0.72,
          'why': 'News confirmed by a breakout.',
          'catalyst_type': 'news',
          'created_at': '2026-12-04T15:30:00Z',
        }
      : null,
  'providers': {
    'market_data': 'alpaca',
    'fundamentals': 'finnhub',
    'filings': 'sec_edgar',
  },
  'warnings': <Object>[],
  'sparkline': [for (var i = 0; i < 30; i++) 100.0 + i],
  'relative_volume': 1.1,
  'price_label': 'Last session close · IEX data',
  'industry': 'Semiconductors',
};

Map<String, dynamic> summaryJson() => {
  'generated_at': '2026-12-05T12:00:00Z',
  'market_open': false,
  'briefing': [
    'In the last session, the S&P 500 fell 1.5% (measured with ETFs).',
    '2 developments need your attention.',
  ],
  'attention': [
    {
      'id': 'move:NVDA',
      'kind': 'price_move',
      'severity': 3,
      'ticker': 'NVDA',
      'title': 'NVDA fell 7.9%',
      'detail': 'NVDA fell 7.9% in its latest session.',
      'at': '2026-12-04T21:00:00Z',
      'link_kind': 'stock',
      'url': null,
    },
    {
      'id': 'filing:1',
      'kind': 'filing',
      'severity': 1,
      'ticker': 'NVDA',
      'title': 'NVDA filed an insider trade report (Form 4)',
      'detail': 'Form 4 insider ownership change',
      'at': '2026-12-03T21:00:00Z',
      'link_kind': 'filing',
      'url': 'https://www.sec.gov/Archives/edgar/data/1/x.xml',
    },
  ],
  'overview': [
    for (final (k, n, sym) in [
      ('sp500', 'S&P 500', 'SPY'),
      ('nasdaq', 'Nasdaq-100', 'QQQ'),
      ('dow', 'Dow Jones', 'DIA'),
      ('volatility', 'Volatility (VIX)', 'VIXY'),
    ])
      {
        'key': k,
        'name': n,
        'symbol': sym,
        'proxy': 'Measured with $sym',
        'value': k == 'dow' ? null : 100.0,
        'change_pct': k == 'dow' ? null : -1.5,
        'basis': k == 'dow' ? 'unavailable' : 'last session',
        'as_of': null,
        'data_label': k == 'dow' ? 'Data unavailable' : 'Last session close',
        'provider': 'alpaca',
      },
  ],
};

/// A minimal schedule around the real current time: closed for 8 days, so
/// shell tests have a working clock without depending on the date.
Map<String, dynamic> sessionJson() {
  final now = DateTime.now().toUtc();
  final start = now.subtract(const Duration(hours: 1)).toIso8601String();
  final end = now.add(const Duration(days: 8)).toIso8601String();
  return {
    'server_time': now.toIso8601String(),
    'timezone': 'America/New_York',
    'market': 'US equities',
    'state': 'closed',
    'closed_reason': 'weekend',
    'holiday_name': null,
    'early_close_today': false,
    'last_completed_session': null,
    'next_open': null,
    'next_close': null,
    'segments': [
      {'start': start, 'end': end, 'state': 'closed'},
    ],
    'offsets': [
      {'start': start, 'offset_seconds': -18000, 'abbreviation': 'EST'},
    ],
    'trading_days': <Object>[],
    'closures': <Object>[],
    'valid_until': end,
    'source': 'rules',
  };
}

class FakeBackend {
  FakeBackend({
    required this.watchlist,
    Map<String, Map<String, dynamic>>? outlooks,
    this.onboardingCompleted = true,
  }) : outlooks = outlooks ?? {};

  List<String> watchlist;
  final Map<String, Map<String, dynamic>> outlooks;
  bool onboardingCompleted;
  final failing = <String>{};
  final requests = <String>[];

  MockClient get client => MockClient((request) async {
    final path = request.url.path;
    requests.add('${request.method} $path');
    if (path == '/watchlist' && request.method == 'GET') {
      return _json([
        for (final (i, t) in watchlist.indexed)
          {'id': i + 1, 'ticker': t, 'sector': null},
      ]);
    }
    if (path == '/watchlist' && request.method == 'POST') {
      final ticker = jsonDecode(request.body)['ticker'] as String;
      watchlist = [...watchlist, ticker];
      return _json({
        'id': watchlist.length,
        'ticker': ticker,
        'sector': null,
      }, 201);
    }
    if (path.startsWith('/watchlist/') && request.method == 'DELETE') {
      watchlist = watchlist.where((t) => t != path.split('/').last).toList();
      return http.Response('', 204);
    }
    if (path.startsWith('/outlook/')) {
      final ticker = path.split('/').last;
      if (failing.contains(ticker)) {
        return _json({'detail': 'provider exploded'}, 500);
      }
      return _json(outlooks[ticker] ?? outlookJson(ticker));
    }
    if (path.endsWith('/filings')) {
      return _json([
        {
          'ticker': 'X',
          'provider': 'sec_edgar',
          'form': '10-Q',
          'items': <String>[],
          'summary': '10-Q quarterly report for the period ending 2026-09-27',
          'filed_at': '2026-10-30T20:00:00Z',
          'report_date': '2026-09-27',
          'accession_no': '0000000000-26-000001',
          'url': 'https://sec.example/doc.htm',
        },
      ]);
    }
    if (path == '/auth/me/preferences') {
      if (request.method == 'PUT') {
        onboardingCompleted =
            jsonDecode(request.body)['onboarding_completed'] as bool;
      }
      return _json({'onboarding_completed': onboardingCompleted});
    }
    if (path == '/health') {
      return _json({
        'status': 'ok',
        'environment': 'dev',
        'services': {'market_data': 'alpaca'},
        'window_store': 'x',
      });
    }
    if (path == '/market/session') return _json(sessionJson());
    if (path == '/dashboard/summary') return _json(summaryJson());
    if (path == '/discover') {
      return _json({
        'universe_label': '1 stock',
        'universe': ['NVDA'],
        'scanned_at': null,
        'scanning': false,
        'refresh_minutes': 30,
        'rows': <Object>[],
        'failed': <Object>[],
        'note': 'n',
      });
    }
    if (path == '/news') {
      return _json({
        'scope': 'watchlist',
        'generated_at': '2026-12-05T12:00:00Z',
        'articles': <Object>[],
        'sources': <Object>[],
        'note': 'n',
      });
    }
    if (path == '/filings') {
      return _json({
        'generated_at': '2026-12-05T12:00:00Z',
        'filings': <Object>[],
        'note': 'n',
      });
    }
    if (path == '/alerts' || path == '/rule-sets') return _json([]);
    return http.Response('not found', 404);
  });

  static http.Response _json(Object body, [int status = 200]) => http.Response(
    jsonEncode(body),
    status,
    headers: {'content-type': 'application/json'},
  );
}

AppState makeState(FakeBackend backend) {
  final state = AppState(
    api: ApiClient(baseUrl: 'http://test', httpClient: backend.client)
      ..token = 't',
    socket: AlertSocket(baseUrl: 'http://127.0.0.1:1'),
  )..isAuthenticated = true;
  addTearDown(state.dispose);
  return state;
}

Future<void> useLargeScreen(WidgetTester tester) async {
  tester.view.physicalSize = const Size(1700, 1300);
  tester.view.devicePixelRatio = 1.0;
  addTearDown(tester.view.reset);
}

Future<AppState> pumpDashboard(WidgetTester tester, FakeBackend backend) async {
  await useLargeScreen(tester);
  final state = makeState(backend);
  await tester.pumpWidget(
    MaterialApp(
      home: Scaffold(body: DashboardScreen(state: state)),
    ),
  );
  await state.refreshWatchlist();
  await state.refreshOutlooks();
  await state.refreshSummary();
  await tester.pumpAndSettle();
  return state;
}

Finder card(String ticker) => find.byKey(ValueKey('outlook-card-$ticker'));

void main() {
  // A tap that lands on nothing (off-screen, covered) fails the test instead
  // of printing a warning: that is how hidden buttons get caught.
  setUpAll(() => WidgetController.hitTestWarningShouldBeFatal = true);
  tearDownAll(() => WidgetController.hitTestWarningShouldBeFatal = false);

  group('model', () {
    test('parses an outlook and tolerates missing optional parts', () {
      final full = TickerOutlook.fromJson(
        outlookJson('NVDA', alert: true, unreliableMonth: true),
      );
      expect(full.horizon('day')!.direction, Lean.bullish);
      expect(full.horizon('month')!.trackRecord!.isUnreliable, isTrue);
      expect(full.horizon('day')!.trackRecord!.isReliable, isTrue);
      expect(full.latestAlert!.confidence, 0.72);
      expect(full.upcomingEarnings!.timing, 'after the market closes');
      expect(full.usesMockData, isFalse);

      final sparse = TickerOutlook.fromJson({
        'ticker': 'ANT',
        'horizons': [
          {'key': 'day', 'direction': 'sideways', 'track_record': null},
        ],
        'providers': {'market_data': 'mock'},
      });
      expect(sparse.horizon('day')!.direction, Lean.neutral);
      expect(sparse.price, isNull);
      expect(sparse.latestAlert, isNull);
      expect(sparse.usesMockData, isTrue);
    });
  });

  group('dashboard follows the watchlist', () {
    testWidgets('one card per watchlist ticker, and nothing else', (
      tester,
    ) async {
      final backend = FakeBackend(watchlist: ['NVDA', 'MU']);
      await pumpDashboard(tester, backend);
      expect(card('NVDA'), findsOneWidget);
      expect(card('MU'), findsOneWidget);
      expect(card('AAPL'), findsNothing);
      expect(find.text('2 stocks on your watchlist'), findsOneWidget);
    });

    testWidgets('removing a ticker removes its card; adding shows a new one', (
      tester,
    ) async {
      final backend = FakeBackend(watchlist: ['NVDA', 'AAPL']);
      final state = await pumpDashboard(tester, backend);
      state.alerts = [
        Alert(
          id: 1,
          ticker: 'AAPL',
          direction: Direction.bearish,
          confidence: 0.5,
          why: 'x',
          catalystType: CatalystType.news,
          ruleTags: const [],
          status: AlertStatus.confirmed,
          createdAt: DateTime(2026, 12, 4),
        ),
      ];

      await state.removeTicker('AAPL');
      await tester.pumpAndSettle();
      expect(card('AAPL'), findsNothing);
      expect(state.outlooks.containsKey('AAPL'), isFalse);
      expect(state.alerts, isEmpty);

      await state.addTicker('MU');
      await tester.pumpAndSettle();
      expect(card('MU'), findsOneWidget);
      expect(backend.requests, contains('GET /outlook/MU'));
    });

    testWidgets('a card shows price, three horizons and a caution icon', (
      tester,
    ) async {
      final backend = FakeBackend(
        watchlist: ['NVDA'],
        outlooks: {'NVDA': outlookJson('NVDA', unreliableMonth: true)},
      );
      await pumpDashboard(tester, backend);
      final inCard = find.descendant(
        of: card('NVDA'),
        matching: find.byType(Text),
      );
      final texts = tester.widgetList<Text>(inCard).map((t) => t.data).toList();
      expect(
        texts,
        containsAll(['NVDA', 'NVDA Corporation', '\$123.45', '-1.50%']),
      );
      expect(texts, containsAll(['Next day', 'Next week', 'Next month']));
      expect(texts, containsAll(['Bullish', 'Neutral', 'Bearish']));
      expect(
        find.descendant(
          of: card('NVDA'),
          matching: find.byIcon(Icons.warning_amber_rounded),
        ),
        findsWidgets,
      );
    });

    testWidgets('a failed card says so and can retry', (tester) async {
      final backend = FakeBackend(watchlist: ['BAD'])..failing.add('BAD');
      await pumpDashboard(tester, backend);
      expect(find.textContaining("Couldn't load BAD"), findsOneWidget);
      backend.failing.clear();
      await tester.tap(find.text('Retry'));
      await tester.pumpAndSettle();
      expect(find.text('BAD Corporation'), findsOneWidget);
    });

    testWidgets('alerts first, then the strongest signal', (tester) async {
      final backend = FakeBackend(
        watchlist: ['AAA', 'BBB', 'CCC'],
        outlooks: {
          'AAA': outlookJson('AAA', dayScore: 20),
          'BBB': outlookJson('BBB', day: 'bearish', dayScore: -80),
          'CCC': outlookJson('CCC', dayScore: 10, alert: true),
        },
      );
      final state = await pumpDashboard(tester, backend);
      expect(state.dashboardTickers, ['CCC', 'BBB', 'AAA']);
      state.updateDashboardFilters(
        state.dashboardFilters.copyWith(sort: OutlookSort.alphabetical),
      );
      expect(state.dashboardTickers, ['AAA', 'BBB', 'CCC']);
    });

    testWidgets('filters live behind a button and can be cleared', (
      tester,
    ) async {
      final backend = FakeBackend(
        watchlist: ['UP', 'DOWN'],
        outlooks: {
          'UP': outlookJson('UP', week: 'bullish', weekScore: 50),
          'DOWN': outlookJson('DOWN', week: 'bearish', weekScore: -50),
        },
      );
      await pumpDashboard(tester, backend);
      expect(find.text('Min confidence'), findsNothing); // old clutter is gone

      await tester.tap(find.byKey(const Key('dashboard-filters')));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Next week').last);
      await tester.tap(find.byKey(const Key('filter-bearish')));
      await tester.tap(find.byKey(const Key('filters-apply')));
      await tester.pumpAndSettle();

      expect(card('DOWN'), findsOneWidget);
      expect(card('UP'), findsNothing);
      expect(find.text('Filters (on)'), findsOneWidget);

      await tester.tap(find.text('Clear'));
      await tester.pumpAndSettle();
      expect(card('UP'), findsOneWidget);
    });
  });

  group('detail page', () {
    Future<void> tab(WidgetTester tester, String name) async {
      await tester.tap(find.widgetWithText(Tab, name));
      await tester.pumpAndSettle();
    }

    testWidgets('tabs show evidence, metrics, reasons, reliability, news, '
        'filings and events', (tester) async {
      final backend = FakeBackend(
        watchlist: ['NVDA'],
        outlooks: {
          'NVDA': outlookJson('NVDA', alert: true, unreliableMonth: true),
        },
      );
      await pumpDashboard(tester, backend);
      await tester.tap(card('NVDA'));
      await tester.pumpAndSettle();

      expect(find.text('NVDA · NVDA Corporation'), findsOneWidget);
      // Overview: contradictions at the top, evidence for and against.
      expect(find.byKey(const Key('contradictions')), findsOneWidget);
      expect(find.text('Conflicting evidence'), findsWidgets);
      expect(find.text('BULLISH EVIDENCE'), findsOneWidget);
      expect(find.text('BEARISH EVIDENCE'), findsOneWidget);
      expect(find.textContaining('Confirmed alert'), findsOneWidget);
      expect(find.text('Market closed'), findsOneWidget);

      await tab(tester, 'Forecasts');
      expect(find.text('Signal strength'), findsNWidgets(3));
      expect(find.text('40 / 100'), findsOneWidget); // next day
      expect(find.text('30 / 100'), findsOneWidget); // next month
      expect(find.text('Historical reliability'), findsNWidgets(3));
      expect(find.text('Conflicting historical evidence'), findsOneWidget);
      expect(find.text('60%'), findsNWidgets(2)); // moved as signalled
      // Never presented as a probability of a rise.
      expect(find.textContaining('chance'), findsNothing);

      await tab(tester, 'Technical');
      expect(find.byKey(const ValueKey('horizon-day')), findsOneWidget);
      expect(find.text("What's behind it"), findsNWidgets(3));

      await tab(tester, 'Reliability');
      expect(find.text('How historical reliability works'), findsOneWidget);
      expect(find.textContaining('not been reliable'), findsWidgets);

      await tab(tester, 'News');
      expect(find.text('NVDA beats estimates'), findsOneWidget);
      expect(find.text('Positive'), findsOneWidget);

      await tab(tester, 'SEC Filings');
      expect(find.text('Quarterly financial report.'), findsOneWidget);
      expect(backend.requests, contains('GET /market/NVDA/filings'));

      await tab(tester, 'Events');
      expect(find.textContaining('Thursday, Dec 17'), findsOneWidget);
    });

    testWidgets('a stock not on the watchlist loads its own analysis', (
      tester,
    ) async {
      final backend = FakeBackend(watchlist: []);
      await useLargeScreen(tester);
      final state = makeState(backend);
      await tester.pumpWidget(
        MaterialApp(
          home: TickerDetailScreen(state: state, ticker: 'MU'),
        ),
      );
      await tester.pumpAndSettle();
      expect(find.text('MU · MU Corporation'), findsOneWidget);
      expect(backend.requests, contains('GET /outlook/MU'));
    });
  });

  group('dashboard sections', () {
    testWidgets('overview labels proxies and never invents missing values', (
      tester,
    ) async {
      final backend = FakeBackend(watchlist: ['NVDA']);
      await pumpDashboard(tester, backend);
      expect(find.text('via SPY'), findsOneWidget);
      expect(find.text('VIX futures fund, not the VIX index'), findsOneWidget);
      final dow = find.byKey(const ValueKey('indicator-dow'));
      expect(
        find.descendant(of: dow, matching: find.text('Not available')),
        findsOneWidget,
      );
    });

    testWidgets('briefing and needs attention render and link correctly', (
      tester,
    ) async {
      final launched = <String>[];
      debugLaunchOverride = (url) async {
        launched.add(url);
        return true;
      };
      addTearDown(() => debugLaunchOverride = null);
      final backend = FakeBackend(watchlist: ['NVDA']);
      await pumpDashboard(tester, backend);

      expect(find.text('YOUR MARKET BRIEFING'), findsOneWidget);
      expect(find.text('2 developments need your attention.'), findsOneWidget);
      expect(find.text('NVDA fell 7.9%'), findsOneWidget);

      await tester.tap(find.byKey(const ValueKey('attention-filing:1')));
      await tester.pumpAndSettle();
      expect(launched, ['https://www.sec.gov/Archives/edgar/data/1/x.xml']);

      await tester.tap(find.byKey(const ValueKey('attention-move:NVDA')));
      await tester.pumpAndSettle();
      expect(find.text('NVDA · NVDA Corporation'), findsOneWidget);
    });

    testWidgets('cards show reliability and warnings as visible text', (
      tester,
    ) async {
      final backend = FakeBackend(
        watchlist: ['NVDA'],
        outlooks: {'NVDA': outlookJson('NVDA', unreliableMonth: true)},
      );
      await pumpDashboard(tester, backend);
      final inCard = find.descendant(
        of: card('NVDA'),
        matching: find.byType(Text),
      );
      final texts = tester.widgetList<Text>(inCard).map((t) => t.data).toList();
      expect(texts, contains('Strength 40'));
      expect(texts, containsAll(['Moderate', 'Conflicting']));
      expect(texts, contains('Last session close · IEX data'));
      expect(
        texts.any((t) => t != null && t.startsWith('Conflicting evidence: ')),
        isTrue,
      );
    });

    testWidgets('the default order puts supported signals above conflicting '
        'ones, and the sort menu changes it', (tester) async {
      final backend = FakeBackend(
        watchlist: ['AAA', 'BBB'],
        outlooks: {
          // Stronger but historically conflicting...
          'AAA': outlookJson(
            'AAA',
            month: 'bullish',
            monthScore: 90,
            unreliableMonth: true,
          ),
          // ...versus weaker but supported.
          'BBB': outlookJson('BBB', month: 'bullish', monthScore: 30),
        },
      );
      final state = await pumpDashboard(tester, backend);
      state.updateDashboardFilters(
        state.dashboardFilters.copyWith(horizon: 'month'),
      );
      await tester.pumpAndSettle();
      expect(state.dashboardTickers, ['BBB', 'AAA']);
      expect(find.text('Sorted by: Recommended'), findsOneWidget);

      await tester.tap(find.byKey(const Key('dashboard-sort')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('sort-strength')));
      await tester.pumpAndSettle();
      expect(find.text('Sorted by: Signal strength'), findsOneWidget);
      expect(state.dashboardTickers, ['AAA', 'BBB']);
    });
  });

  group('onboarding', () {
    Future<AppState> pumpShell(WidgetTester tester, FakeBackend backend) async {
      await useLargeScreen(tester);
      final state = makeState(backend);
      await tester.pumpWidget(MaterialApp(home: AppShell(state: state)));
      await state.refreshAll();
      await tester.pumpAndSettle();
      return state;
    }

    testWidgets('first run requires acknowledging the disclaimer', (
      tester,
    ) async {
      final backend = FakeBackend(watchlist: [], onboardingCompleted: false);
      final state = await pumpShell(tester, backend);

      expect(find.text('Welcome to Confluence'), findsOneWidget);
      final start = find.widgetWithText(FilledButton, 'Get started');
      expect(tester.widget<FilledButton>(start).onPressed, isNull);

      await tester.tap(find.byKey(const Key('onboarding-understood')));
      await tester.pump();
      await tester.tap(start);
      await tester.pumpAndSettle();

      expect(find.text('Welcome to Confluence'), findsNothing);
      expect(state.onboardingCompleted, isTrue);
      expect(backend.onboardingCompleted, isTrue);
      expect(backend.requests, contains('PUT /auth/me/preferences'));

      // It does not come back on the next refresh.
      await state.refreshAll();
      await tester.pumpAndSettle();
      expect(find.text('Welcome to Confluence'), findsNothing);
    });

    testWidgets('not shown once completed; Help reopens it', (tester) async {
      final backend = FakeBackend(watchlist: [], onboardingCompleted: true);
      await pumpShell(tester, backend);
      expect(find.text('Welcome to Confluence'), findsNothing);
      expect(find.text('Your watchlist is empty'), findsOneWidget);

      await tester.tap(find.byTooltip('How to read this'));
      await tester.pumpAndSettle();
      expect(find.text('How to read Confluence'), findsOneWidget);
      expect(find.byKey(const Key('onboarding-understood')), findsNothing);
      await tester.tap(find.widgetWithText(FilledButton, 'Close'));
      await tester.pumpAndSettle();
      expect(find.text('How to read Confluence'), findsNothing);
    });

    testWidgets('empty dashboard button jumps to the watchlist tab', (
      tester,
    ) async {
      final backend = FakeBackend(watchlist: [], onboardingCompleted: true);
      await pumpShell(tester, backend);
      await tester.tap(find.text('Add stocks'));
      await tester.pumpAndSettle();
      expect(find.text('Add ticker'), findsOneWidget);
    });
  });

  group('app shell', () {
    Future<AppState> pumpShellAt(
      WidgetTester tester,
      Size size,
      FakeBackend backend,
    ) async {
      tester.view.physicalSize = size;
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);
      final state = makeState(backend);
      await tester.pumpWidget(MaterialApp(home: AppShell(state: state)));
      await state.refreshAll();
      await tester.pumpAndSettle();
      return state;
    }

    testWidgets('the market clock is on every page, including stock details', (
      tester,
    ) async {
      final backend = FakeBackend(watchlist: ['NVDA']);
      await pumpShellAt(tester, const Size(1500, 1000), backend);
      final session = find.byKey(const Key('market-session'));
      expect(session, findsOneWidget);
      expect(find.text('US MARKET · NEW YORK'), findsOneWidget);
      expect(backend.requests, contains('GET /market/session'));

      for (final page in [
        'Discover',
        'News & Filings',
        'Watchlist',
        'Rules & Strategies',
        'Backtest',
        'Settings',
        'Dashboard',
      ]) {
        await tester.tap(find.byKey(Key('nav-$page')));
        await tester.pumpAndSettle();
        expect(session, findsOneWidget, reason: page);
      }

      await tester.tap(card('NVDA'));
      await tester.pumpAndSettle();
      expect(find.text('NVDA · NVDA Corporation'), findsOneWidget);
      expect(session, findsOneWidget); // detail page sits under the header

      // The clock fetched its schedule once; navigation did not refetch it.
      expect(
        backend.requests.where((r) => r == 'GET /market/session').length,
        1,
      );
    });

    testWidgets('settings explains the data sources', (tester) async {
      final backend = FakeBackend(watchlist: []);
      await pumpShellAt(tester, const Size(1500, 1000), backend);
      await tester.tap(find.byKey(const Key('nav-Settings')));
      await tester.pumpAndSettle();
      expect(find.textContaining('Prices and charts: Alpaca'), findsOneWidget);
      expect(
        find.textContaining("NYSE's published holiday rules"),
        findsOneWidget,
      );
    });

    testWidgets('on a phone the navigation is a drawer and nothing overflows', (
      tester,
    ) async {
      final backend = FakeBackend(watchlist: ['NVDA']);
      await pumpShellAt(tester, const Size(390, 844), backend);
      expect(find.byKey(const Key('market-session')), findsOneWidget);
      await tester.tap(find.byTooltip('Open navigation menu'));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('nav-Watchlist')));
      await tester.pumpAndSettle();
      expect(find.text('Add ticker'), findsOneWidget);
      expect(find.byKey(const Key('market-session')), findsOneWidget);
    });
  });

  group('small screens', () {
    testWidgets('card and detail page fit a phone without overflow', (
      tester,
    ) async {
      tester.view.physicalSize = const Size(390, 844);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);
      final backend = FakeBackend(
        watchlist: ['GOOGL'],
        outlooks: {
          'GOOGL': outlookJson(
            'GOOGL',
            alert: true,
            unreliableMonth: true,
            month: 'bearish',
            monthScore: -100,
          ),
        },
      );
      final state = makeState(backend)
        ..providerSelection = const {
          'market_data': 'alpaca',
          'options_flow': 'mock',
        };
      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(body: DashboardScreen(state: state)),
        ),
      );
      await state.refreshWatchlist();
      await state.refreshOutlooks();
      await tester.pumpAndSettle();
      expect(card('GOOGL'), findsOneWidget);

      // The filter sheet's long segment labels must fit too.
      await tester.tap(find.byKey(const Key('dashboard-filters')));
      await tester.pumpAndSettle();
      expect(find.text('Time frame'), findsOneWidget);
      await tester.tap(find.byKey(const Key('filters-apply')));
      await tester.pumpAndSettle();

      await tester.tap(card('GOOGL'));
      await tester.pumpAndSettle();
      // Every tab, scrolled to the bottom: any overflow fails the test.
      for (final name in [
        'Overview',
        'Forecasts',
        'Technical',
        'Reliability',
        'News',
        'SEC Filings',
        'Events',
      ]) {
        await tester.ensureVisible(find.widgetWithText(Tab, name));
        await tester.pumpAndSettle();
        await tester.tap(find.widgetWithText(Tab, name));
        await tester.pumpAndSettle();
        await tester.drag(find.byType(ListView).last, const Offset(0, -3000));
        await tester.pumpAndSettle();
      }
      expect(find.textContaining('Thursday, Dec 17'), findsOneWidget);
    });
  });

  group('plain English', () {
    test('rule and catalyst labels avoid jargon and explain themselves', () {
      expect(RuleType.labelFor('orb'), 'Early breakout');
      expect(
        RuleType.descriptionFor('vwap_reclaim'),
        contains('average traded price'),
      );
      expect(CatalystType.filing8k.label, 'Company event');
      for (final type in CatalystType.values) {
        expect(type.description, isNotEmpty);
      }
    });
  });
}
