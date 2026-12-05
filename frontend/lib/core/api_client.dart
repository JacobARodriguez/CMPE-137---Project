/// HTTP client for the Confluence backend.
///
/// The client NEVER calls an external market-data provider. Every quote,
/// filing, and options print comes from our own backend, which polls each
/// ticker once and fans the result out. That rule is what keeps API costs flat
/// as users are added, so please keep it: no third-party URLs in this file.
library;

import 'dart:convert';

import 'package:http/http.dart' as http;

import '../models/alert.dart';
import '../models/dashboard.dart';
import '../models/market_session.dart';
import '../models/news.dart';
import '../models/outlook.dart';

class ApiException implements Exception {
  ApiException(this.statusCode, this.message);

  final int statusCode;
  final String message;

  bool get isUnauthorized => statusCode == 401;

  @override
  String toString() => 'ApiException($statusCode): $message';
}

class ApiClient {
  ApiClient({required this.baseUrl, http.Client? httpClient})
    : _http = httpClient ?? http.Client();

  /// e.g. http://127.0.0.1:8000
  final String baseUrl;
  final http.Client _http;

  String? _token;
  void Function()? onUnauthorized;

  bool get isAuthenticated => _token != null;

  /// Bearer token from login/register. Cleared on 401.
  set token(String? value) => _token = value;

  Map<String, String> get _headers => {
    'Content-Type': 'application/json',
    if (_token != null) 'Authorization': 'Bearer $_token',
  };

  Uri _uri(String path, [Map<String, dynamic>? query]) {
    final normalised = query?.map(
      (key, value) => MapEntry(
        key,
        value is List ? value.map((e) => e.toString()).toList() : '$value',
      ),
    );
    return Uri.parse('$baseUrl$path').replace(queryParameters: normalised);
  }

  dynamic _decode(http.Response response) {
    if (response.statusCode >= 200 && response.statusCode < 300) {
      if (response.body.isEmpty) return null;
      return jsonDecode(response.body);
    }
    if (response.statusCode == 401) {
      final hadSession = _token != null;
      _token = null;
      if (hadSession) onUnauthorized?.call();
    }

    String message = response.reasonPhrase ?? 'Request failed';
    try {
      final body = jsonDecode(response.body);
      if (body is Map && body['detail'] != null) {
        final detail = body['detail'];
        message = detail is List
            ? detail
                  .map(
                    (e) => e is Map
                        ? '${(e['loc'] as List? ?? []).join('.')}: ${e['msg']}'
                        : '$e',
                  )
                  .join('\n')
            : detail.toString();
      }
    } on FormatException {
      // Non-JSON error body; the reason phrase is the best we have.
    }
    throw ApiException(response.statusCode, message);
  }

  // ------------------------------------------------------------------ auth --

  Future<String> register(String email, String password) async {
    final body = _decode(
      await _http.post(
        _uri('/auth/register'),
        headers: _headers,
        body: jsonEncode({'email': email, 'password': password}),
      ),
    );
    return _token = body['access_token'] as String;
  }

  Future<String> login(String email, String password) async {
    final body = _decode(
      await _http.post(
        _uri('/auth/login'),
        headers: _headers,
        body: jsonEncode({'email': email, 'password': password}),
      ),
    );
    return _token = body['access_token'] as String;
  }

  void logout() => _token = null;

  // ---------------------------------------------------------------- alerts --

  /// The dashboard query. Filtering happens server-side so the client never
  /// downloads alerts it will immediately hide.
  Future<List<Alert>> fetchAlerts({
    List<String>? tickers,
    List<CatalystType>? catalystTypes,
    Direction? direction,
    double minConfidence = 0.0,
    bool confirmedOnly = true,
    String sortBy = 'confidence',
    int limit = 100,
  }) async {
    final body = _decode(
      await _http.get(
        _uri('/alerts', {
          if (tickers != null && tickers.isNotEmpty) 'tickers': tickers,
          if (catalystTypes != null && catalystTypes.isNotEmpty)
            'catalyst_types': catalystTypes.map((c) => c.wire).toList(),
          if (direction != null) 'direction': direction.name,
          'min_confidence': minConfidence,
          'confirmed_only': confirmedOnly,
          'sort_by': sortBy,
          'limit': limit,
        }),
        headers: _headers,
      ),
    );
    return (body as List)
        .map((e) => Alert.fromJson(e as Map<String, dynamic>))
        .toList();
  }

  // ------------------------------------------------------------- watchlist --

  Future<List<WatchlistItem>> fetchWatchlist() async {
    final body = _decode(
      await _http.get(_uri('/watchlist'), headers: _headers),
    );
    return (body as List)
        .map((e) => WatchlistItem.fromJson(e as Map<String, dynamic>))
        .toList();
  }

  Future<WatchlistItem> addTicker(String ticker, {String? sector}) async {
    final body = _decode(
      await _http.post(
        _uri('/watchlist'),
        headers: _headers,
        body: jsonEncode({'ticker': ticker, 'sector': sector}),
      ),
    );
    return WatchlistItem.fromJson(body as Map<String, dynamic>);
  }

  Future<void> removeTicker(String ticker) async {
    _decode(await _http.delete(_uri('/watchlist/$ticker'), headers: _headers));
  }

  /// Ticker suggestions for [query], matched by ticker prefix or company name.
  Future<List<SymbolMatch>> searchSymbols(String query, {int limit = 8}) async {
    final body = _decode(
      await _http.get(
        _uri('/market/search', {'q': query, 'limit': limit}),
        headers: _headers,
      ),
    );
    return (body as List)
        .map((e) => SymbolMatch.fromJson(e as Map<String, dynamic>))
        .toList();
  }

  // ------------------------------------------------------------- rule sets --

  Future<List<RuleSet>> fetchRuleSets() async {
    final body = _decode(
      await _http.get(_uri('/rule-sets'), headers: _headers),
    );
    return (body as List)
        .map((e) => RuleSet.fromJson(e as Map<String, dynamic>))
        .toList();
  }

  Future<RuleSet> activateRuleSet(int id) async {
    final body = _decode(
      await _http.post(_uri('/rule-sets/$id/activate'), headers: _headers),
    );
    return RuleSet.fromJson(body as Map<String, dynamic>);
  }

  Future<RuleSet> createRuleSet({
    required String name,
    required String combinator,
    required List<RuleSpec> rules,
    required bool isActive,
  }) async {
    final body = _decode(
      await _http.post(
        _uri('/rule-sets'),
        headers: _headers,
        body: jsonEncode({
          'name': name.trim(),
          'combinator': combinator,
          'rules': rules.map((rule) => rule.toJson()).toList(),
          'is_active': isActive,
        }),
      ),
    );
    return RuleSet.fromJson(body as Map<String, dynamic>);
  }

  // -------------------------------------------------------------- backtest --

  Future<Map<String, dynamic>> backtest({
    required String ticker,
    required int ruleSetId,
    Direction direction = Direction.bullish,
    int horizonBars = 15,
    int bars = 200,
  }) async {
    final body = _decode(
      await _http.post(
        _uri('/backtest'),
        headers: _headers,
        body: jsonEncode({
          'ticker': ticker,
          'rule_set_id': ruleSetId,
          'direction': direction.name,
          'horizon_bars': horizonBars,
          'bars': bars,
        }),
      ),
    );
    return body as Map<String, dynamic>;
  }

  // --------------------------------------------------------------- outlook --

  /// Next day / week / month read for one ticker (works with the market closed).
  Future<TickerOutlook> fetchOutlook(String ticker) async {
    final body = _decode(
      await _http.get(
        _uri('/outlook/${Uri.encodeComponent(ticker)}'),
        headers: _headers,
      ),
    );
    return TickerOutlook.fromJson(body as Map<String, dynamic>);
  }

  /// Recent SEC filings for a ticker (insider trades, 8-K events, reports).
  Future<List<Filing>> fetchFilings(String ticker, {int days = 120}) async {
    final body = _decode(
      await _http.get(
        _uri('/market/${Uri.encodeComponent(ticker)}/filings', {'days': days}),
        headers: _headers,
      ),
    );
    return (body as List)
        .map((e) => Filing.fromJson(e as Map<String, dynamic>))
        .toList();
  }

  Future<List<MarketIndicator>> fetchOverview() async {
    final body = _decode(
      await _http.get(_uri('/market/overview'), headers: _headers),
    );
    return [
      for (final i in body as List)
        MarketIndicator.fromJson(i as Map<String, dynamic>),
    ];
  }

  /// Overview, deterministic briefing and needs-attention items.
  Future<DashboardSummary> fetchDashboardSummary() async {
    final body = _decode(
      await _http.get(_uri('/dashboard/summary'), headers: _headers),
    );
    return DashboardSummary.fromJson(body as Map<String, dynamic>);
  }

  /// "For you" (watchlist) or market news, de-duplicated server-side.
  Future<NewsFeed> fetchNews({
    String scope = 'watchlist',
    String? ticker,
    String? sentiment,
    String? source,
    int days = 7,
  }) async {
    final body = _decode(
      await _http.get(
        _uri('/news', {
          'scope': scope,
          'days': days,
          if (ticker != null) 'ticker': ticker,
          if (sentiment != null) 'sentiment': sentiment,
          if (source != null) 'source': source,
        }),
        headers: _headers,
      ),
    );
    return NewsFeed.fromJson(body as Map<String, dynamic>);
  }

  /// Recent SEC filings for the watchlist, with Form 4 details.
  Future<FilingFeed> fetchFilingFeed({String? ticker, int days = 30}) async {
    final body = _decode(
      await _http.get(
        _uri('/filings', {'days': days, if (ticker != null) 'ticker': ticker}),
        headers: _headers,
      ),
    );
    return FilingFeed.fromJson(body as Map<String, dynamic>);
  }

  /// Latest Discover scan (and whether a newer one is running).
  Future<DiscoverResult> fetchDiscover() async {
    final body = _decode(await _http.get(_uri('/discover'), headers: _headers));
    return DiscoverResult.fromJson(body as Map<String, dynamic>);
  }

  /// US market session timeline (America/New_York) for the shared clock.
  Future<MarketSessionData> fetchMarketSession() async {
    final body = _decode(
      await _http.get(_uri('/market/session'), headers: _headers),
    );
    return MarketSessionData.fromJson(body as Map<String, dynamic>);
  }

  // ----------------------------------------------------------- preferences --

  Future<bool> fetchOnboardingCompleted() async {
    final body = _decode(
      await _http.get(_uri('/auth/me/preferences'), headers: _headers),
    );
    return (body as Map<String, dynamic>)['onboarding_completed'] == true;
  }

  Future<void> setOnboardingCompleted(bool completed) async {
    _decode(
      await _http.put(
        _uri('/auth/me/preferences'),
        headers: _headers,
        body: jsonEncode({'onboarding_completed': completed}),
      ),
    );
  }

  // ---------------------------------------------------------------- system --

  Future<Map<String, dynamic>> health() async {
    final body = _decode(await _http.get(_uri('/health')));
    return body as Map<String, dynamic>;
  }

  void dispose() => _http.close();
}
