/// Market clock logic against real backend payloads (test/fixtures/session_*.json
/// are generated from `session_response()` in backend/app/api/market.py), so
/// these double as a contract test between the two sides.
library;

import 'dart:convert';
import 'dart:io';

import 'package:confluence/models/market_session.dart';
import 'package:confluence/state/market_clock.dart';
import 'package:confluence/widgets/market_session_widget.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

MarketSessionData fixture(String name) => MarketSessionData.fromJson(
  jsonDecode(File('test/fixtures/$name.json').readAsStringSync())
      as Map<String, dynamic>,
);

DateTime utc(int y, int mo, int d, int h, [int mi = 0, int s = 0]) =>
    DateTime.utc(y, mo, d, h, mi, s);

void main() {
  final dec = fixture('session_dec4_friday');
  final thanksgiving = fixture('session_thanksgiving');
  final dst = fixture('session_dst_march');

  group('regular week (Fri Dec 4 to Mon Dec 7, 2026)', () {
    test('regular session counts down to the close', () {
      final v = sessionViewAt(dec, utc(2026, 12, 4, 20, 30));
      expect(v.state, SessionState.regular);
      expect(v.dateText, 'Fri, Dec 4, 2026');
      expect(v.timeText, '03:30:00 PM EST');
      expect(v.countdown, 'Closes in 30m 00s');
      expect(v.lastSession, isNull);
    });

    test('after-hours names the next regular open', () {
      final v = sessionViewAt(dec, utc(2026, 12, 4, 21, 30));
      expect(v.state, SessionState.afterHours);
      expect(v.detail, 'Regular market closed');
      expect(v.countdown, 'Next open: Mon, Dec 7 · 9:30 AM');
      expect(v.lastSession, DateTime(2026, 12, 4));
    });

    test('weekend: closed, labelled, with the last session', () {
      final v = sessionViewAt(dec, utc(2026, 12, 5, 11, 6, 24));
      expect(v.state, SessionState.closed);
      expect(v.detail, 'Weekend');
      expect(v.timeText, '06:06:24 AM EST');
      expect(v.dateText, 'Sat, Dec 5, 2026');
      expect(v.countdown, 'Next open: Mon, Dec 7 · 9:30 AM');
      expect(v.lastSession, DateTime(2026, 12, 4));
    });

    test('pre-market counts down to the open', () {
      final v = sessionViewAt(dec, utc(2026, 12, 7, 13, 15, 32));
      expect(v.state, SessionState.preMarket);
      expect(v.detail, 'Regular market closed');
      expect(v.timeText, '08:15:32 AM EST');
      expect(v.countdown, 'Opens in 1h 14m');
    });

    test('mid-session Monday', () {
      final v = sessionViewAt(dec, utc(2026, 12, 7, 15, 42, 18));
      expect(v.state, SessionState.regular);
      expect(v.countdown, 'Closes in 5h 17m');
    });

    test('overnight after the extended session', () {
      final v = sessionViewAt(dec, utc(2026, 12, 8, 1, 30));
      expect(v.state, SessionState.closed);
      expect(v.detail, isNull);
      expect(v.countdown, 'Next open: Tue, Dec 8 · 9:30 AM');
      expect(v.lastSession, DateTime(2026, 12, 7));
    });

    test('boundaries are exact to the second', () {
      expect(
        sessionViewAt(dec, utc(2026, 12, 7, 14, 29, 59)).state,
        SessionState.preMarket,
      );
      expect(
        sessionViewAt(dec, utc(2026, 12, 7, 14, 30)).state,
        SessionState.regular,
      );
      expect(
        sessionViewAt(dec, utc(2026, 12, 7, 21)).state,
        SessionState.afterHours,
      );
    });
  });

  group('holidays and early closes (Thanksgiving week 2026)', () {
    test('a holiday rolled into after the fetch is still named', () {
      final v = sessionViewAt(thanksgiving, utc(2026, 11, 26, 16));
      expect(v.state, SessionState.closed);
      expect(v.detail, 'Thanksgiving Day');
      expect(v.countdown, 'Next open: Fri, Nov 27 · 9:30 AM');
      expect(v.lastSession, DateTime(2026, 11, 25));
    });

    test('early-close day says so and closes at 1:00 PM', () {
      final v = sessionViewAt(thanksgiving, utc(2026, 11, 27, 17, 30));
      expect(v.state, SessionState.regular);
      expect(v.detail, 'Early close today at 1:00 PM');
      expect(v.countdown, 'Closes in 30m 00s');
    });

    test('after-hours on an early-close day ends at 5:00 PM', () {
      expect(
        sessionViewAt(thanksgiving, utc(2026, 11, 27, 18, 30)).state,
        SessionState.afterHours,
      );
      expect(
        sessionViewAt(thanksgiving, utc(2026, 11, 27, 22, 0)).state,
        SessionState.closed,
      );
    });
  });

  group('daylight saving time (March 8, 2026)', () {
    test('the clock jumps from EST to EDT at 2:00 AM local', () {
      expect(
        sessionViewAt(dst, utc(2026, 3, 8, 6, 59)).timeText,
        '01:59:00 AM EST',
      );
      expect(
        sessionViewAt(dst, utc(2026, 3, 8, 7, 0)).timeText,
        '03:00:00 AM EDT',
      );
    });

    test('the open moves from 14:30Z to 13:30Z', () {
      expect(
        sessionViewAt(dst, utc(2026, 3, 6, 14, 30)).state,
        SessionState.regular,
      );
      expect(
        sessionViewAt(dst, utc(2026, 3, 9, 13, 29)).countdown,
        'Opens in 1m 00s',
      );
      final open = sessionViewAt(dst, utc(2026, 3, 9, 13, 30));
      expect(open.state, SessionState.regular);
      expect(open.timeText, '09:30:00 AM EDT');
    });
  });

  test('a schedule past its validity is reported as unavailable', () {
    final v = sessionViewAt(
      dec,
      dec.validUntil.add(const Duration(seconds: 1)),
    );
    expect(v.state, SessionState.unknown);
    expect(
      sessionViewAt(null, utc(2026, 12, 5, 12)).state,
      SessionState.unknown,
    );
  });

  test('countdown formatting', () {
    expect(formatCountdown(const Duration(hours: 5, minutes: 7)), '5h 07m');
    expect(formatCountdown(const Duration(minutes: 3, seconds: 4)), '3m 04s');
    expect(formatCountdown(const Duration(hours: 50)), '2d 2h');
    expect(formatCountdown(const Duration(seconds: -5)), '0m 00s');
  });

  group('MarketClock', () {
    test('corrects device clock drift against server time', () async {
      var device = utc(2026, 12, 4, 20, 25); // device is 5 minutes slow
      final clock = MarketClock(
        fetch: () async => dec, // server_time is 20:30
        clock: () => device,
      );
      addTearDown(clock.dispose);
      await clock.refresh();
      expect(clock.now, utc(2026, 12, 4, 20, 30));
      device = device.add(const Duration(seconds: 10));
      expect(clock.view.timeText, '03:30:10 PM EST');
    });

    test('a failed fetch keeps the old schedule and backs off', () async {
      var calls = 0;
      var fail = false;
      var device = utc(2026, 12, 4, 20, 30);
      final clock = MarketClock(
        fetch: () async {
          calls++;
          if (fail) throw Exception('offline');
          return dec;
        },
        clock: () => device,
      );
      addTearDown(clock.dispose);
      await clock.refresh();
      fail = true;
      device = device.add(const Duration(hours: 4)); // refresh now due
      clock.tick();
      await Future<void>.delayed(Duration.zero);
      expect(calls, 2);
      expect(clock.error, isNotNull);
      expect(clock.data, isNotNull); // still showing a valid schedule
      clock.tick(); // within the back-off: no new request
      await Future<void>.delayed(Duration.zero);
      expect(calls, 2);
    });

    testWidgets('widget shows status, clock and countdown with text labels', (
      tester,
    ) async {
      // Device clock agrees with the server at fetch time (no drift), then
      // moves on to Saturday morning.
      var device = dec.serverTime;
      final clock = MarketClock(fetch: () async => dec, clock: () => device);
      addTearDown(clock.dispose);
      await clock.refresh();
      device = utc(2026, 12, 5, 11, 6, 24);
      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(body: MarketSessionWidget(clock: clock)),
        ),
      );
      expect(find.text('US MARKET · NEW YORK'), findsOneWidget);
      expect(find.text('MARKET CLOSED'), findsOneWidget);
      expect(find.text('Sat, Dec 5, 2026  06:06:24 AM EST'), findsOneWidget);
      expect(find.text('Next open: Mon, Dec 7 · 9:30 AM'), findsOneWidget);
      expect(find.text('Last session: Fri, Dec 4'), findsOneWidget);
      expect(find.byIcon(Icons.circle_outlined), findsOneWidget);
    });
  });
}
