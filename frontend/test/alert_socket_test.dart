import 'dart:async';

import 'package:fake_async/fake_async.dart';

import 'package:confluence/core/alert_socket.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:web_socket_channel/web_socket_channel.dart';

class FakeSink implements WebSocketSink {
  int closes = 0;
  Completer<void>? closing;
  @override
  Future<void> close([int? code, String? reason]) async {
    closes++;
    await closing?.future;
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class FakeChannel implements WebSocketChannel {
  final frames = StreamController<dynamic>(onCancel: () async {});
  final handshake = Completer<void>();
  @override
  final FakeSink sink = FakeSink();
  @override
  Stream<dynamic> get stream => frames.stream;
  @override
  Future<void> get ready => handshake.future;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

void main() {
  test('rapid connect calls wait for the previous socket to close', () {
    fakeAsync((clock) {
      final channels = <FakeChannel>[];
      final socket = AlertSocket(
        baseUrl: 'http://test',
        connector: (_) {
          final channel = FakeChannel();
          channels.add(channel);
          return channel;
        },
      );
      socket.connect('one');
      clock.flushMicrotasks();
      channels.first.handshake.complete();
      channels.first.sink.closing = Completer<void>();
      clock.flushMicrotasks();
      socket.connect('two');
      clock.flushMicrotasks();
      socket.connect('three');
      clock.flushMicrotasks();
      expect(channels.length, 1);
      channels.first.sink.closing!.complete();
      clock.flushMicrotasks();
      expect(channels.length, 2);
      channels.last.handshake.complete();
      clock.flushMicrotasks();
      unawaited(socket.dispose());
      clock.flushMicrotasks();
      expect(clock.pendingTimers, isEmpty);
    });
  });
  test(
    'replacement closes old socket and stale handshake cannot reconnect',
    () => fakeAsync((clock) {
      final channels = <FakeChannel>[];
      final socket = AlertSocket(
        baseUrl: 'http://test',
        connector: (_) {
          final channel = FakeChannel();
          channels.add(channel);
          return channel;
        },
      );
      final states = <SocketStatus>[];
      final subscription = socket.status.listen(states.add);
      socket.connect('first');
      clock.flushMicrotasks();
      expect(states, [SocketStatus.connecting]);
      socket.connect('second');
      clock.flushMicrotasks();
      expect(channels.length, 2);
      expect(channels.first.sink.closes, 1);
      channels.first.handshake.completeError(Exception('stale failure'));
      channels.last.handshake.complete();
      clock.flushMicrotasks();
      expect(states.last, SocketStatus.connected);
      clock.elapse(const Duration(seconds: 31));
      expect(channels.length, 2);
      unawaited(socket.dispose());
      clock.flushMicrotasks();

      unawaited(subscription.cancel());
    }),
  );

  test(
    'handshake and stream errors schedule one retry with increasing backoff',
    () => fakeAsync((clock) {
      final channels = <FakeChannel>[];
      final socket = AlertSocket(
        baseUrl: 'http://test',
        connector: (_) {
          final channel = FakeChannel();
          channels.add(channel);
          return channel;
        },
      );
      socket.connect('token');
      clock.flushMicrotasks();
      channels[0].frames.addError(Exception('stream failed'));
      channels[0].handshake.completeError(Exception('handshake failed'));
      clock.flushMicrotasks();
      clock.elapse(const Duration(seconds: 1));
      expect(channels.length, 2);
      channels[1].handshake.completeError(Exception('failed again'));
      clock.flushMicrotasks();
      clock.elapse(const Duration(seconds: 1));
      expect(channels.length, 2);
      clock.elapse(const Duration(seconds: 1));
      expect(channels.length, 3);
      unawaited(socket.disconnect());
      channels[2].handshake.completeError(Exception('late failure'));
      clock.elapse(const Duration(seconds: 31));
      expect(channels.length, 3);
      unawaited(socket.dispose());
      clock.flushMicrotasks();
    }),
  );

  test(
    'explicit connect cancels pending retry and disposal cancels timers',
    () => fakeAsync((clock) {
      final channels = <FakeChannel>[];
      final socket = AlertSocket(
        baseUrl: 'http://test',
        connector: (_) {
          final channel = FakeChannel();
          channels.add(channel);
          return channel;
        },
      );
      socket.connect('first');
      clock.flushMicrotasks();
      channels.first.handshake.completeError(Exception('offline'));
      clock.flushMicrotasks();
      socket.connect('new-token');
      clock.flushMicrotasks();
      channels.last.handshake.complete();
      clock.elapse(const Duration(seconds: 31));
      expect(channels.length, 2);
      channels.last.frames.addError(Exception('offline'));
      clock.flushMicrotasks();
      unawaited(socket.dispose());
      clock.flushMicrotasks();

      clock.elapse(const Duration(seconds: 31));
      expect(channels.length, 2);
    }),
  );
}
