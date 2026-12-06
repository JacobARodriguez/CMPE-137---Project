import 'dart:async';
import 'dart:convert';

import 'package:confluence/core/alert_socket.dart';
import 'package:confluence/core/api_client.dart';
import 'package:confluence/models/alert.dart';
import 'package:confluence/screens/rules_screen.dart';
import 'package:confluence/state/app_state.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

Map<String, dynamic> saved({
  int id = 1,
  String name = 'Default',
  bool active = true,
}) => {
  'id': id,
  'name': name,
  'combinator': 'or',
  'is_active': active,
  'rules': [
    {
      'type': 'orb',
      'params': {'minutes': 15, 'threshold_pct': 0.1},
      'enabled': true,
    },
  ],
};

AppState makeState(Future<http.Response> Function(http.Request) handler) {
  final api = ApiClient(baseUrl: 'http://test', httpClient: MockClient(handler))
    ..token = 'test-token';
  final state = AppState(
    api: api,
    socket: AlertSocket(baseUrl: 'http://test'),
  )..isAuthenticated = true;
  addTearDown(state.dispose);
  return state;
}

Future<void> openEditor(WidgetTester tester, AppState state) async {
  await tester.pumpWidget(
    MaterialApp(
      home: Scaffold(body: RulesScreen(state: state)),
    ),
  );
  await tester.tap(find.text('Create rule set'));
  await tester.pumpAndSettle();
}

Future<void> fill(WidgetTester tester, String key, String value) async {
  final field = find.byKey(ValueKey(key));
  await tester.ensureVisible(field);
  await tester.enterText(field, value);
}

void main() {
  test('invalid login still shows the server error', () async {
    final state = makeState(
      (_) async => http.Response('{"detail":"Invalid credentials"}', 401),
    );
    await state.logout();
    expect(await state.login('owner@example.com', 'wrong'), false);
    expect(state.errorMessage, 'Invalid credentials');
  });

  testWidgets('narrow form remains usable and network failure retains input', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(360, 740);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final state = makeState((_) async => throw http.ClientException('offline'));
    await openEditor(tester, state);
    await fill(tester, 'rule_name', 'Offline strategy');
    await tester.tap(find.text('Save rule set'));
    await tester.pumpAndSettle();
    expect(
      find.text('Could not reach the server. Please try again.'),
      findsOneWidget,
    );
    expect(find.text('Offline strategy'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets(
    'requires name, positive numbers, integer periods and ordered EMAs',
    (tester) async {
      var requests = 0;
      final state = makeState((_) async {
        requests++;
        return http.Response('{}', 500);
      });
      await openEditor(tester, state);
      await fill(tester, 'rule_name', '   ');
      await tester.tap(find.text('Save rule set'));
      await tester.pumpAndSettle();
      expect(find.text('Enter a rule-set name.'), findsOneWidget);
      await fill(tester, 'rule_name', 'Valid');
      for (final value in ['0', '-1', '1.5', 'abc']) {
        await fill(tester, 'minutes', value);
        await tester.tap(find.text('Save rule set'));
        await tester.pumpAndSettle();
        expect(
          find.text('Enter a whole number greater than zero.'),
          findsOneWidget,
        );
      }
      await fill(tester, 'minutes', '15');
      await fill(tester, 'threshold_pct', 'NaN');
      await tester.tap(find.text('Save rule set'));
      await tester.pumpAndSettle();
      expect(
        find.text('Enter a finite number greater than zero.'),
        findsOneWidget,
      );
      await fill(tester, 'threshold_pct', '0.2');
      await fill(tester, 'fast', '21');
      await tester.tap(find.text('Save rule set'));
      await tester.pumpAndSettle();
      expect(
        find.text('Fast EMA period must be lower than slow EMA period.'),
        findsOneWidget,
      );
      expect(requests, 0);
    },
  );

  testWidgets('requires an enabled rule and Cancel makes no request', (
    tester,
  ) async {
    var requests = 0;
    final state = makeState((_) async {
      requests++;
      return http.Response('{}', 500);
    });
    await openEditor(tester, state);
    await fill(tester, 'rule_name', 'All off');
    for (final type in RuleType.values) {
      final toggle = find.byKey(ValueKey(type.wire));
      await tester.ensureVisible(toggle);
      await tester.tap(toggle);
      await tester.pumpAndSettle();
    }
    await tester.tap(find.text('Save rule set'));
    await tester.pumpAndSettle();
    expect(find.text('Enable at least one rule.'), findsOneWidget);
    await tester.tap(find.text('Cancel'));
    await tester.pumpAndSettle();
    expect(find.text('No saved rule sets yet.'), findsOneWidget);
    expect(requests, 0);
  });

  testWidgets(
    'saves all fields, refreshes the list, and can activate saved profile',
    (tester) async {
      final requests = <String>[];
      Map<String, dynamic>? payload;
      var rows = [saved()];
      final state = makeState((request) async {
        requests.add('${request.method} ${request.url.path}');
        expect(request.headers['Authorization'], 'Bearer test-token');
        if (request.method == 'POST' && request.url.path == '/rule-sets') {
          payload = jsonDecode(request.body) as Map<String, dynamic>;
          rows.add({'id': 2, ...payload!});
          return http.Response(jsonEncode(rows.last), 201);
        }
        if (request.url.path.endsWith('/activate')) {
          rows = [
            for (final row in rows) {...row, 'is_active': row['id'] == 2},
          ];
          return http.Response(jsonEncode(rows.last), 200);
        }
        return http.Response(jsonEncode(rows), 200);
      });
      state.ruleSets = [RuleSet.fromJson(rows.first)];
      await openEditor(tester, state);
      await fill(tester, 'rule_name', ' My strategy ');
      await tester.ensureVisible(find.text('AND'));
      await tester.tap(find.text('AND'));
      for (final entry in {
        'minutes': '10',
        'threshold_pct': '0.3',
        'fast': '5',
        'slow': '13',
        'volume_lookback': '25',
        'multiple': '3.5',
        'vwap_lookback': '40',
      }.entries) {
        await fill(tester, entry.key, entry.value);
      }
      await tester.ensureVisible(find.byKey(const ValueKey('ema_cross')));
      await tester.tap(find.byKey(const ValueKey('ema_cross')));
      await tester.ensureVisible(find.text('Make active'));
      await tester.tap(find.text('Make active'));
      await tester.tap(find.text('Save rule set'));
      await tester.pumpAndSettle();
      expect(payload!['name'], 'My strategy');
      expect(payload!['combinator'], 'and');
      expect(payload!['is_active'], false);
      expect(payload!['rules'], [
        {
          'type': 'orb',
          'enabled': true,
          'params': {'minutes': 10, 'threshold_pct': 0.3},
        },
        {
          'type': 'ema_cross',
          'enabled': false,
          'params': {'fast': 5, 'slow': 13},
        },
        {
          'type': 'volume_spike',
          'enabled': true,
          'params': {'lookback': 25, 'multiple': 3.5},
        },
        {
          'type': 'vwap_reclaim',
          'enabled': true,
          'params': {'lookback': 40},
        },
      ]);
      expect(find.text('My strategy'), findsOneWidget);
      expect(requests, ['POST /rule-sets', 'GET /rule-sets']);
      await tester.tap(find.text('Use this'));
      await tester.pumpAndSettle();
      expect(state.ruleSets.singleWhere((r) => r.isActive).id, 2);
    },
  );

  testWidgets(
    'keeps form and shows API error; saving prevents duplicate POSTs',
    (tester) async {
      final response = Completer<http.Response>();
      var calls = 0;
      final state = makeState((_) {
        calls++;
        return response.future;
      });
      await openEditor(tester, state);
      await fill(tester, 'rule_name', 'Retry me');
      await tester.tap(find.text('Save rule set'));
      await tester.pump();
      expect(
        tester
            .widget<FilledButton>(find.widgetWithText(FilledButton, 'Saving…'))
            .onPressed,
        isNull,
      );
      response.complete(
        http.Response('{"detail":"Could not save profile"}', 500),
      );
      await tester.pumpAndSettle();
      expect(find.text('Could not save profile'), findsOneWidget);
      expect(find.text('Retry me'), findsOneWidget);
      expect(calls, 1);
    },
  );

  test(
    'successful POST survives failed refresh without prompting duplicate save',
    () async {
      final state = makeState(
        (request) async => request.method == 'POST'
            ? http.Response(jsonEncode(saved(id: 2, name: 'Saved')), 201)
            : http.Response('unavailable', 503),
      );
      state.ruleSets = [RuleSet.fromJson(saved())];
      expect(
        await state.createRuleSet(
          name: 'Saved',
          combinator: 'or',
          rules: [],
          isActive: true,
        ),
        true,
      );
      expect(state.ruleSets.singleWhere((r) => r.isActive).id, 2);
      expect(state.errorMessage, contains('Could not load rule sets'));
    },
  );

  test('formats FastAPI field errors clearly', () async {
    final state = makeState(
      (_) async => http.Response(
        jsonEncode({
          'detail': [
            {
              'loc': ['body', 'rules', 0, 'params'],
              'msg': 'minutes must be positive',
            },
          ],
        }),
        422,
      ),
    );
    expect(
      await state.createRuleSet(
        name: 'Test',
        combinator: 'or',
        rules: [],
        isActive: true,
      ),
      false,
    );
    expect(state.errorMessage, 'body.rules.0.params: minutes must be positive');
  });

  for (final path in ['/watchlist', '/rule-sets', '/alerts', '/backtest']) {
    test(
      '401 from $path clears authenticated state and private data',
      () async {
        final state = makeState(
          (_) async => http.Response('{"detail":"Not authenticated"}', 401),
        );
        state.ruleSets = [RuleSet.fromJson(saved())];
        state.watchlist = [const WatchlistItem(id: 1, ticker: 'AAPL')];
        state.filters = const AlertFilters(tickers: ['AAPL']);
        try {
          switch (path) {
            case '/watchlist':
              await state.refreshWatchlist();
            case '/rule-sets':
              await state.refreshRuleSets();
            case '/alerts':
              await state.refreshAlerts();
            case '/backtest':
              await state.api.backtest(ticker: 'AAPL', ruleSetId: 1);
          }
        } on ApiException {
          /* Backtest caller renders the error. */
        }
        expect(state.isAuthenticated, false);
        expect(state.api.isAuthenticated, false);
        expect(state.ruleSets, isEmpty);
        expect(state.watchlist, isEmpty);
        expect(state.filters.isActive, false);
        expect(state.errorMessage, contains('session expired'));
      },
    );
  }

  test('late refresh cannot repopulate data after session expiry', () async {
    final delayed = Completer<http.Response>();
    final state = makeState(
      (request) async => request.url.path == '/rule-sets'
          ? delayed.future
          : http.Response('{}', 401),
    );
    final loading = state.refreshRuleSets();
    await state.refreshWatchlist();
    delayed.complete(http.Response(jsonEncode([saved()]), 200));
    await loading;
    expect(state.ruleSets, isEmpty);
    expect(state.isAuthenticated, false);
  });

  testWidgets('editing prefills the form and saves with PUT', (tester) async {
    tester.view.physicalSize = const Size(1000, 2400);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    Map<String, dynamic>? sent;
    var current = saved(id: 7, name: 'Momentum');
    final state = makeState((request) async {
      if (request.method == 'PUT') {
        expect(request.url.path, '/rule-sets/7');
        sent = jsonDecode(request.body) as Map<String, dynamic>;
        current = {...current, ...sent!};
        return http.Response(jsonEncode(current), 200);
      }
      return http.Response(jsonEncode([current]), 200);
    });
    await state.refreshRuleSets();
    await tester.pumpWidget(
      MaterialApp(home: Scaffold(body: RulesScreen(state: state))),
    );
    await tester.tap(find.byKey(const ValueKey('edit_rule_set_7')));
    await tester.pumpAndSettle();

    expect(find.text('Edit rule set'), findsOneWidget);
    expect(find.text('Make active'), findsNothing);
    expect(find.widgetWithText(TextFormField, 'Momentum'), findsOneWidget);
    // Rules the profile never saved start switched off.
    final ema = tester.widget<SwitchListTile>(
      find.byKey(const ValueKey('ema_cross')),
    );
    expect(ema.value, false);

    await fill(tester, 'rule_name', 'Momentum v2');
    await fill(tester, 'minutes', '30');
    await tester.tap(find.text('Save changes'));
    await tester.pumpAndSettle();

    expect(sent!['name'], 'Momentum v2');
    expect(sent!.containsKey('is_active'), false);
    final rules = (sent!['rules'] as List).cast<Map<String, dynamic>>();
    final orb = rules.firstWhere((r) => r['type'] == 'orb');
    expect(orb['params']['minutes'], 30);
    expect(rules.firstWhere((r) => r['type'] == 'ema_cross')['enabled'], false);
    expect(find.text('Momentum v2'), findsOneWidget);
    expect(find.text('Edit rule set'), findsNothing);
  });

  testWidgets('delete asks first and is blocked for the active set', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(1000, 1200);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final deleted = <String>[];
    final state = makeState((request) async {
      if (request.method == 'DELETE') {
        deleted.add(request.url.path);
        return http.Response('', 204);
      }
      return http.Response(
        jsonEncode([
          saved(),
          saved(id: 2, name: 'Spare', active: false),
        ]),
        200,
      );
    });
    await state.refreshRuleSets();
    await tester.pumpWidget(
      MaterialApp(home: Scaffold(body: RulesScreen(state: state))),
    );

    final activeDelete = tester.widget<IconButton>(
      find.byKey(const ValueKey('delete_rule_set_1')),
    );
    expect(activeDelete.onPressed, isNull);

    await tester.tap(find.byKey(const ValueKey('delete_rule_set_2')));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Cancel'));
    await tester.pumpAndSettle();
    expect(deleted, isEmpty);
    expect(find.text('Spare'), findsOneWidget);

    await tester.tap(find.byKey(const ValueKey('delete_rule_set_2')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const ValueKey('confirm_delete')));
    await tester.pumpAndSettle();
    expect(deleted, ['/rule-sets/2']);
    expect(find.text('Spare'), findsNothing);
    expect(state.ruleSets.map((r) => r.id), [1]);
  });
}
