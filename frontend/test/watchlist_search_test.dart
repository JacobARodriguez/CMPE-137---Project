/// Watchlist ticker search: suggestions by ticker or company name, debounced,
/// and adding the ticker the user picked. Runs offline against a fake backend.
library;

import 'dart:convert';

import 'package:confluence/core/alert_socket.dart';
import 'package:confluence/core/api_client.dart';
import 'package:confluence/screens/watchlist_screen.dart';
import 'package:confluence/state/app_state.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

const _universe = [
  {'symbol': 'MU', 'name': 'Micron Technology, Inc.', 'exchange': 'NASDAQ'},
  {'symbol': 'MCRN', 'name': 'Micron Solutions Inc', 'exchange': 'NYSE'},
  {'symbol': 'NVDA', 'name': 'NVIDIA Corporation', 'exchange': 'NASDAQ'},
];

class _FakeBackend {
  _FakeBackend({this.searchFails = false});

  final bool searchFails;
  final searches = <String>[];
  final added = <String>[];

  MockClient get client => MockClient((request) async {
    if (request.url.path == '/market/search') {
      final q = request.url.queryParameters['q']!.toLowerCase();
      searches.add(q);
      if (searchFails) return http.Response('{"detail":"down"}', 503);
      final hits = _universe.where(
        (s) =>
            s['symbol']!.toLowerCase().startsWith(q) ||
            s['name']!.toLowerCase().contains(q),
      );
      return http.Response(
        jsonEncode([
          for (final s in hits) {...s, 'provider': 'mock'},
        ]),
        200,
      );
    }
    if (request.url.path == '/watchlist' && request.method == 'POST') {
      final ticker = jsonDecode(request.body)['ticker'] as String;
      added.add(ticker);
      return http.Response(
        jsonEncode({'id': added.length, 'ticker': ticker, 'sector': null}),
        201,
      );
    }
    return http.Response('not found', 404);
  });
}

Future<_FakeBackend> _pumpScreen(
  WidgetTester tester, {
  bool searchFails = false,
}) async {
  final backend = _FakeBackend(searchFails: searchFails);
  final state = AppState(
    api: ApiClient(baseUrl: 'http://test', httpClient: backend.client),
    socket: AlertSocket(baseUrl: 'http://127.0.0.1:1'),
  );
  await tester.pumpWidget(
    MaterialApp(
      home: Scaffold(body: WatchlistScreen(state: state)),
    ),
  );
  return backend;
}

final _field = find.byKey(const Key('watchlist-search'));

Future<void> _type(WidgetTester tester, String text) async {
  await tester.enterText(_field, text);
  await tester.pump(const Duration(milliseconds: 300)); // past the debounce
  await tester.pumpAndSettle();
}

void main() {
  testWidgets('typing a company name suggests its ticker', (tester) async {
    await _pumpScreen(tester);
    await _type(tester, 'micron');

    expect(find.byKey(const Key('suggestion-MU')), findsOneWidget);
    expect(find.byKey(const Key('suggestion-MCRN')), findsOneWidget);
    expect(find.text('NASDAQ'), findsOneWidget);
    expect(find.byKey(const Key('suggestion-NVDA')), findsNothing);
  });

  testWidgets('tapping a suggestion adds that ticker and clears the field', (
    tester,
  ) async {
    final backend = await _pumpScreen(tester);
    await _type(tester, 'micron');
    await tester.tap(find.byKey(const Key('suggestion-MU')));
    await tester.pumpAndSettle();

    expect(backend.added, ['MU']);
    expect(tester.widget<TextField>(_field).controller!.text, isEmpty);
    expect(find.byKey(const Key('suggestion-MU')), findsNothing);
    // The watchlist below the field now lists it.
    expect(find.text('MU'), findsOneWidget);
  });

  testWidgets('Enter adds the top suggestion for a typed name', (tester) async {
    final backend = await _pumpScreen(tester);
    await _type(tester, 'nvidia');
    await tester.testTextInput.receiveAction(TextInputAction.done);
    await tester.pumpAndSettle();
    expect(backend.added, ['NVDA']);
  });

  testWidgets('the Add button resolves a name to its ticker', (tester) async {
    final backend = await _pumpScreen(tester);
    await _type(tester, 'micron');
    await tester.tap(find.widgetWithText(FilledButton, 'Add'));
    await tester.pumpAndSettle();
    expect(backend.added, ['MU']);
  });

  testWidgets('fast typing sends one search, not one per keystroke', (
    tester,
  ) async {
    final backend = await _pumpScreen(tester);
    for (final text in ['m', 'mi', 'mic', 'micr', 'micro', 'micron']) {
      await tester.enterText(_field, text);
      await tester.pump(const Duration(milliseconds: 50));
    }
    await tester.pump(const Duration(milliseconds: 300));
    await tester.pumpAndSettle();
    expect(backend.searches, ['micron']);
  });

  testWidgets('if search is down, a typed ticker can still be added', (
    tester,
  ) async {
    final backend = await _pumpScreen(tester, searchFails: true);
    await _type(tester, 'xyz');
    expect(find.byType(ListTile), findsNothing);
    await tester.tap(find.widgetWithText(FilledButton, 'Add'));
    await tester.pumpAndSettle();
    expect(backend.added, ['XYZ']);
  });

  testWidgets('text that matches nothing and is not a ticker is refused', (
    tester,
  ) async {
    final backend = await _pumpScreen(tester);
    await _type(tester, 'no such company');
    await tester.tap(find.widgetWithText(FilledButton, 'Add'));
    await tester.pumpAndSettle();
    expect(backend.added, isEmpty);
    expect(
      find.text('No ticker or company matches "no such company"'),
      findsOneWidget,
    );
  });
}
