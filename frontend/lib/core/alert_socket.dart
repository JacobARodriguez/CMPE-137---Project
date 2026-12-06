/// Realtime alerts with one connection attempt and one retry timer at a time.
///
/// The backend pushes each new confirmed alert over a WebSocket
/// (`/ws/alerts`). This class owns that connection: it connects with the
/// user's login token, decodes incoming alerts, and reconnects automatically
/// with exponential back-off (1 s, 2 s, 4 s ... up to 30 s) if it drops.
library;

import 'dart:async';
import 'dart:convert';

import 'package:web_socket_channel/web_socket_channel.dart';

import '../models/alert.dart';

/// Connection state, exposed so the UI could show a live/offline indicator.
enum SocketStatus { disconnected, connecting, connected }

/// Manages the alert WebSocket for the signed-in user.
class AlertSocket {
  AlertSocket({
    required this.baseUrl,
    WebSocketChannel Function(Uri)? connector,
  }) : _connector = connector ?? WebSocketChannel.connect;

  final String baseUrl;
  // How to open a socket. Tests pass a fake here instead of a real network
  // connection.
  final WebSocketChannel Function(Uri) _connector;
  WebSocketChannel? _channel;
  StreamSubscription<dynamic>? _subscription;
  Timer? _reconnectTimer;
  String? _token;
  bool _disposed = false;
  // Incremented on every connect/disconnect/failure. Callbacks from an older
  // connection compare their generation with this and ignore themselves if
  // it changed, so a stale socket can never deliver alerts or trigger a retry.
  int _generation = 0;
  // Consecutive failed attempts; sets the back-off delay.
  int _attempt = 0;
  // Chain of pending close operations, so old sockets close in order.
  Future<void> _cleanup = Future<void>.value();
  // Broadcast streams the app listens to for alerts and status changes.
  final _alerts = StreamController<Alert>.broadcast();
  final _status = StreamController<SocketStatus>.broadcast();
  Stream<Alert> get alerts => _alerts.stream;
  Stream<SocketStatus> get status => _status.stream;

  /// Starts (or restarts) the connection for [token]. Called after login.
  void connect(String token) {
    if (_disposed) return;
    final generation = ++_generation;
    _token = token;
    _attempt = 0;
    _reconnectTimer?.cancel();
    _reconnectTimer = null;
    unawaited(_replace(generation));
  }

  /// Closes any existing socket, then opens a new one if still current.
  Future<void> _replace(int generation) async {
    await _release();
    if (generation == _generation && !_disposed && _token != null) {
      await _open(generation);
    }
  }

  /// Detaches the current socket and queues it to be closed.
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

  /// Opens the socket. The http(s) base URL becomes ws(s), and the token is
  /// sent as a query parameter so the server knows whose alerts to send.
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
      // Wait for the handshake; a success resets the back-off counter.
      await channel.ready;
      if (generation != _generation || _disposed) return;
      _attempt = 0;
      _status.add(SocketStatus.connected);
    } on Exception {
      _failed(generation);
    }
  }

  /// Handles one message. Only `{"type": "alert", "data": {...}}` frames are
  /// used; anything else is ignored.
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

  /// Called when the socket closes or errors: schedules a reconnect after an
  /// exponentially growing delay (capped at 30 seconds).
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

  /// Closes the connection and stops reconnecting. Called on sign-out.
  Future<void> disconnect() async {
    ++_generation;
    _token = null;
    _reconnectTimer?.cancel();
    _reconnectTimer = null;
    if (!_disposed) _status.add(SocketStatus.disconnected);
    await _release();
  }

  /// Permanently shuts the socket down and closes its streams.
  Future<void> dispose() async {
    if (_disposed) return;
    _disposed = true;
    await disconnect();
    await _alerts.close();
    await _status.close();
  }
}
