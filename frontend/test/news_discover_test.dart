/// News & Filings and Discover pages against a fake backend.
library;

import 'dart:convert';

import 'package:confluence/core/alert_socket.dart';
import 'package:confluence/core/api_client.dart';
import 'package:confluence/core/links.dart';
import 'package:confluence/models/alert.dart';
import 'package:confluence/models/news.dart';
import 'package:confluence/screens/discover_screen.dart';
import 'package:confluence/screens/news_screen.dart';
import 'package:confluence/state/app_state.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

Map<String, dynamic> horizon(String key, String dir, int score, String rel) => {
  'key': key,
  'direction': dir,
  'score': score,
  'signal_strength': score.abs(),
  'reliability': rel,
  'assessment': 'supported',
};

Map<String, dynamic> row(
  String t, {
  double change = 0,
  double vol = 1,
  int news = 0,
  double price = 100,
  String week = 'neutral',
  int score = 0,
  String rel = 'weak',
}) => {
  'ticker': t,
  'name': '$t Inc',
  'price': price,
  'change_pct': change,
  'relative_volume': vol,
  'horizons': [
    horizon('day', 'neutral', 0, 'weak'),
    horizon('week', week, score, rel),
    horizon('month', 'neutral', 0, 'weak'),
  ],
  'news_count': news,
  'top_headline': news > 0 ? '$t in the news' : null,
  'warnings': 0,
  'as_of': null,
};

final rows = [
  row('UPP', change: 5.2, vol: 2.4, week: 'bullish', score: 60, rel: 'strong'),
  row('DWN', change: -3.1, news: 3, week: 'bearish', score: -50),
  row('FLT', change: 0.4, price: 20),
  row('CON', change: 1.0, week: 'bullish', score: 80, rel: 'conflicting'),
];

class Backend {
  Backend({this.scanningFirst = false});

  final bool scanningFirst;
  final requests = <Uri>[];
  final watchlist = <String>['DWN'];
  int discoverCalls = 0;

  MockClient get client => MockClient((r) async {
    requests.add(r.url);
    final path = r.url.path;
    if (path == '/discover') {
      discoverCalls++;
      final scanning = scanningFirst && discoverCalls == 1;
      return _json({
        'universe_label': '4 stocks configured for scanning',
        'universe': ['UPP', 'DWN', 'FLT', 'CON'],
        'scanned_at': scanning ? null : '2026-12-05T15:00:00Z',
        'scanning': scanning,
        'refresh_minutes': 30,
        'rows': scanning ? <Object>[] : rows,
        'failed': <Object>[],
        'note': 'Rankings cover only these 4 stocks, not the whole market.',
      });
    }
    if (path == '/watchlist' && r.method == 'POST') {
      final t = jsonDecode(r.body)['ticker'] as String;
      watchlist.add(t);
      return _json({'id': watchlist.length, 'ticker': t, 'sector': null}, 201);
    }
    if (path.startsWith('/watchlist/') && r.method == 'DELETE') {
      watchlist.remove(path.split('/').last);
      return http.Response('', 204);
    }
    if (path == '/news') {
      final market = r.url.queryParameters['scope'] == 'market';
      return _json({
        'scope': market ? 'market' : 'watchlist',
        'generated_at': '2026-12-05T15:00:00Z',
        'articles': [
          {
            'id': 'a1',
            'headline': market ? 'Stocks slip ahead of CPI' : 'DWN faces probe',
            'tickers': market ? <String>[] : ['DWN'],
            'company': market ? '' : 'DWN Inc',
            'published_at': '2026-12-05T14:00:00Z',
            'source': 'Reuters',
            'provider': 'finnhub',
            'sentiment': market ? 'neutral' : 'negative',
            'relevance': market ? 'market' : 'high',
            'summary': 'Provider summary text.',
            'url': 'https://news.example/a1',
            'similar_count': market ? 0 : 2,
            'similar_sources': market ? <String>[] : ['CNBC', 'Yahoo'],
          },
        ],
        'sources': ['Reuters'],
        'note': 'Tone reflects wording, not impact.',
      });
    }
    if (path == '/filings') {
      return _json({
        'generated_at': '2026-12-05T15:00:00Z',
        'note': 'From SEC EDGAR.',
        'filings': [
          {
            'ticker': 'DWN',
            'company': 'DWN INC',
            'form': '4',
            'filed_at': '2026-12-03T21:00:00Z',
            'report_date': '',
            'accession_no': 'x1',
            'description': 'An insider reported a trade.',
            'summary': 'Form 4 insider ownership change',
            'insider': {
              'owner': 'Jane Doe',
              'role': 'CFO',
              'summary': 'Jane Doe (CFO) had 300 shares withheld to pay taxes.',
              'trades': [
                {
                  'code': 'F',
                  'kind': 'tax_withholding',
                  'label': 'Shares withheld to pay taxes (not a market sale)',
                  'shares': 300,
                  'price': 100,
                  'value_usd': 30000,
                  'acquired': false,
                  'derivative': false,
                },
              ],
            },
            'url': 'https://www.sec.gov/x1.xml',
          },
          {
            'ticker': 'DWN',
            'company': 'DWN INC',
            'form': '10-Q',
            'filed_at': '2026-11-01T21:00:00Z',
            'report_date': '2026-09-30',
            'accession_no': 'x2',
            'description': 'Quarterly financial report.',
            'summary': '10-Q quarterly report for the period ending 2026-09-30',
            'insider': null,
            'url': 'https://www.sec.gov/x2.htm',
          },
        ],
      });
    }
    return http.Response('not found', 404);
  });

  static http.Response _json(Object body, [int status = 200]) => http.Response(
    jsonEncode(body),
    status,
    headers: {'content-type': 'application/json'},
  );
}

AppState stateFor(Backend b) {
  final s = AppState(
    api: ApiClient(baseUrl: 'http://test', httpClient: b.client)..token = 't',
    socket: AlertSocket(baseUrl: 'http://127.0.0.1:1'),
  )..isAuthenticated = true;
  s.watchlist = [for (final t in b.watchlist) WatchlistItem(id: 1, ticker: t)];
  addTearDown(s.dispose);
  return s;
}

Future<void> pump(WidgetTester tester, Widget page, {Size? size}) async {
  tester.view.physicalSize = size ?? const Size(1400, 1000);
  tester.view.devicePixelRatio = 1.0;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(MaterialApp(home: Scaffold(body: page)));
  await tester.pumpAndSettle();
}

void main() {
  setUpAll(() => WidgetController.hitTestWarningShouldBeFatal = true);
  tearDownAll(() => WidgetController.hitTestWarningShouldBeFatal = false);

  group('categorize', () {
    final parsed = [for (final r in rows) DiscoverRow.fromJson(r)];
    List<String> tickers(DiscoverCategory c, [String h = 'week']) => [
      for (final (r, _) in categorize(parsed, c, h)) r.ticker,
    ];

    test('each category selects, orders and explains', () {
      expect(tickers(DiscoverCategory.gainers), ['UPP', 'CON', 'FLT']);
      expect(tickers(DiscoverCategory.losers), ['DWN']);
      expect(tickers(DiscoverCategory.unusualVolume), ['UPP']);
      expect(tickers(DiscoverCategory.bullish), ['CON', 'UPP']);
      expect(tickers(DiscoverCategory.bearish), ['DWN']);
      expect(tickers(DiscoverCategory.trending), ['DWN']);
      // Conflicting history never counts as support.
      expect(tickers(DiscoverCategory.supported), ['UPP']);
      expect(tickers(DiscoverCategory.bullish, 'day'), isEmpty);
      final reason = categorize(parsed, DiscoverCategory.unusualVolume, 'week');
      expect(reason.single.$2, 'Volume 2.4x its 20-day average');
    });
  });

  group('Discover page', () {
    testWidgets('waits for the scan, states the universe, and filters', (
      tester,
    ) async {
      final b = Backend(scanningFirst: true);
      final state = stateFor(b);
      await pump(
        tester,
        DiscoverScreen(
          state: state,
          pollEvery: const Duration(milliseconds: 10),
        ),
      );
      await tester.pump(const Duration(milliseconds: 20));
      await tester.pumpAndSettle();
      expect(b.discoverCalls, 2); // polled once the scan finished
      expect(
        find.textContaining('Scanning 4 stocks configured for scanning'),
        findsOneWidget,
      );
      expect(find.textContaining('not the whole market'), findsOneWidget);
      // Default category: top gainers.
      expect(find.byKey(const ValueKey('discover-UPP')), findsOneWidget);
      expect(find.text('Up 5.2%'), findsOneWidget);
      expect(find.byKey(const ValueKey('discover-DWN')), findsNothing);

      await tester.tap(find.byKey(const Key('category-supported')));
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('discover-UPP')), findsOneWidget);
      expect(find.byKey(const ValueKey('discover-CON')), findsNothing);

      await tester.tap(find.byKey(const Key('category-gainers')));
      await tester.pumpAndSettle();
      await tester.enterText(find.byKey(const Key('discover-max-price')), '50');
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('discover-FLT')), findsOneWidget);
      expect(find.byKey(const ValueKey('discover-UPP')), findsNothing);
    });

    testWidgets(
      'add and remove from the watchlist; tracked stocks recognised',
      (tester) async {
        final b = Backend();
        final state = stateFor(b);
        await pump(tester, DiscoverScreen(state: state));
        await tester.tap(find.byKey(const Key('category-losers')));
        await tester.pumpAndSettle();
        expect(find.text('On watchlist (remove)'), findsOneWidget); // DWN

        await tester.tap(find.byKey(const Key('category-gainers')));
        await tester.pumpAndSettle();
        await tester.tap(find.byKey(const ValueKey('watch-UPP')));
        await tester.pumpAndSettle();
        expect(b.watchlist, contains('UPP'));
        expect(
          find.descendant(
            of: find.byKey(const ValueKey('discover-UPP')),
            matching: find.text('On watchlist (remove)'),
          ),
          findsOneWidget,
        );
        await tester.tap(find.byKey(const ValueKey('watch-UPP')));
        await tester.pumpAndSettle();
        expect(b.watchlist, isNot(contains('UPP')));
      },
    );
  });

  group('News & Filings page', () {
    testWidgets('for-you news shows tone, source, grouping and links', (
      tester,
    ) async {
      final launched = <String>[];
      debugLaunchOverride = (u) async {
        launched.add(u);
        return true;
      };
      addTearDown(() => debugLaunchOverride = null);
      final b = Backend();
      await pump(tester, NewsScreen(state: stateFor(b)));
      expect(find.text('DWN faces probe'), findsOneWidget);
      expect(find.text('Negative'), findsOneWidget);
      expect(find.text('About the company'), findsOneWidget);
      expect(find.textContaining('Reuters'), findsWidgets);
      expect(find.text('+2 similar articles (CNBC, Yahoo)'), findsOneWidget);
      await tester.tap(find.text('Open article'));
      await tester.pumpAndSettle();
      expect(launched, ['https://news.example/a1']);

      await tester.tap(find.byKey(const Key('news-sentiment')));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Negative wording').last);
      await tester.pumpAndSettle();
      expect(
        b.requests.last.queryParameters,
        containsPair('sentiment', 'negative'),
      );
    });

    testWidgets('market news tab', (tester) async {
      final b = Backend();
      await pump(tester, NewsScreen(state: stateFor(b)));
      await tester.tap(find.text('Market News'));
      await tester.pumpAndSettle();
      expect(find.text('Stocks slip ahead of CPI'), findsOneWidget);
      expect(find.text('Market news'), findsOneWidget);
      expect(
        b.requests.any((u) => u.queryParameters['scope'] == 'market'),
        isTrue,
      );
    });

    testWidgets('filings explain Form 4 trades and filter by type', (
      tester,
    ) async {
      final b = Backend();
      await pump(tester, NewsScreen(state: stateFor(b)));
      await tester.tap(find.text('SEC Filings'));
      await tester.pumpAndSettle();
      expect(
        find.text('Jane Doe (CFO) had 300 shares withheld to pay taxes.'),
        findsOneWidget,
      );
      expect(find.textContaining('not a market sale'), findsOneWidget);
      expect(find.text('Quarterly financial report.'), findsOneWidget);

      await tester.tap(find.byKey(const Key('filings-form')));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Insider trades (Form 4)').last);
      await tester.pumpAndSettle();
      expect(find.text('Quarterly financial report.'), findsNothing);
      expect(find.text('An insider reported a trade.'), findsOneWidget);
    });
  });

  group('phone size', () {
    testWidgets('news and discover fit without overflow', (tester) async {
      final b = Backend();
      final state = stateFor(b);
      await pump(tester, NewsScreen(state: state), size: const Size(390, 844));
      for (final tab in ['Market News', 'SEC Filings']) {
        await tester.tap(find.text(tab));
        await tester.pumpAndSettle();
      }
      await pump(
        tester,
        DiscoverScreen(state: state),
        size: const Size(390, 844),
      );
      await tester.drag(find.byType(ListView), const Offset(0, -2000));
      await tester.pumpAndSettle();
    });
  });
}
