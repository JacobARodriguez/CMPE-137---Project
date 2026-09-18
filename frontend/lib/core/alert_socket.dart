/// Realtime alerts with one connection attempt and one retry timer at a time.
library;

import 'dart:async';
import 'dart:convert';

import 'package:web_socket_channel/web_socket_channel.dart';

import '../models/alert.dart';

enum SocketStatus { disconnected, connecting, connected }

class AlertSocket {
  AlertSocket({
    required this.baseUrl,
    WebSocketChannel Function(Uri)? connector,
  }) : _connector = connector ?? WebSocketChannel.connect;

  final String baseUrl;
  final WebSocketChannel Function(Uri) _connector;
  WebSocketChannel? _channel;
  StreamSubscription<dynamic>? _subscription;
  Timer? _reconnectTimer;
  String? _token;
  bool _disposed = false;
  int _generation = 0;
  int _attempt = 0;
  Future<void> _cleanup = Future<void>.value();
  final _alerts = StreamController<Alert>.broadcast();
  final _status = StreamController<SocketStatus>.broadcast();
  Stream<Alert> get alerts => _alerts.stream;
  Stream<SocketStatus> get status => _status.stream;

  void connect(String token) {
    if (_disposed) return;
    final generation = ++_generation;
    _token = token;
    _attempt = 0;
    _reconnectTimer?.cancel();
    _reconnectTimer = null;
    unawaited(_replace(generation));
  }

  Future<void> _replace(int generation) async {
    await _release();
    if (generation == _generation && !_disposed && _token != null) {
      await _open(generation);
    }
  }

  Future<void> _release() {
    final subscription = _subscription;
    final channel = _channel;
    _subscription = null;
    _channel = null;
    final previous = _cleanup;
    return _cleanup = () async {
      await previous;
      try {
        await subscription?.cancel();
      } finally {
        await channel?.sink.close();
      }
    }();
  }

  Future<void> _open(int generation) async {
    _status.add(SocketStatus.connecting);
    try {
      final base = Uri.parse(baseUrl);
      final channel = _connector(
        base.replace(
          scheme: base.scheme == 'https' ? 'wss' : 'ws',
          path: '/ws/alerts',
          queryParameters: {'token': _token!},
        ),
      );
      _channel = channel;
      _subscription = channel.stream.listen(
        (raw) {
          if (generation == _generation) _onMessage(raw);
        },
        onDone: () => _failed(generation),
        onError: (_) => _failed(generation),
        cancelOnError: true,
      );
      await channel.ready;
      if (generation != _generation || _disposed) return;
      _attempt = 0;
      _status.add(SocketStatus.connected);
    } on Exception {
      _failed(generation);
    }
  }

  void _onMessage(dynamic raw) {
    try {
      final decoded = jsonDecode(raw as String);
      if (decoded is Map<String, dynamic> && decoded['type'] == 'alert') {
        _alerts.add(Alert.fromJson(decoded['data'] as Map<String, dynamic>));
      }
    } on FormatException {
      // Ignore malformed frames without losing the connection.
    } on TypeError {
      // Ignore unsupported payload shapes as well as invalid JSON.
    }
  }

  void _failed(int generation) {
    if (generation != _generation || _disposed || _token == null) return;
    final retryGeneration = ++_generation; // invalidate ready/onDone/onError
    _status.add(SocketStatus.disconnected);
    final seconds = (1 << _attempt).clamp(1, 30);
    _attempt = (_attempt + 1).clamp(0, 5);
    _reconnectTimer?.cancel();
    unawaited(
      _release().then((_) {
        if (retryGeneration != _generation || _disposed || _token == null) {
          return;
        }
        _reconnectTimer = Timer(Duration(seconds: seconds), () {
          _reconnectTimer = null;
          if (retryGeneration == _generation) unawaited(_open(retryGeneration));
        });
      }),
    );
  }

  Future<void> disconnect() async {
    ++_generation;
    _token = null;
    _reconnectTimer?.cancel();
    _reconnectTimer = null;
    if (!_disposed) _status.add(SocketStatus.disconnected);
    await _release();
  }

  Future<void> dispose() async {
    if (_disposed) return;
    _disposed = true;
    await disconnect();
    await _alerts.close();
    await _status.close();
  }
}
