/// Settings: data sources explained, market calendar source, the guide, and
/// sign-out.
library;

import 'package:flutter/material.dart';

import '../state/app_state.dart';
import 'onboarding.dart';

/// Plain description of each backend data source, by provider id.
///
/// The backend's /health endpoint reports, for each service, which provider
/// is live (e.g. market_data -> "alpaca" or "mock"). This turns that pair into
/// one readable sentence such as "Prices and charts: Alpaca (free plan ...)".
String describeSource(String service, String provider) {
  // What the service is used for in the app.
  final what = switch (service) {
    'market_data' => 'Prices and charts',
    'fundamentals' => 'Earnings, company profile and company news',
    'filings' => 'SEC filings and insider trades',
    'options_flow' => 'Options activity',
    'materiality' => 'News importance scoring',
    'execution' => 'Trade execution',
    _ => service,
  };
  // Where the data actually comes from.
  final how = switch (provider) {
    'alpaca' => 'Alpaca (free plan: delayed, single-exchange prices)',
    'finnhub' => 'Finnhub (free plan)',
    'sec_edgar' => 'SEC EDGAR (official filings)',
    'paper_mock' => 'Simulated only, never sends orders',
    'mock' => 'Simulated data (no key configured)',
    _ => provider,
  };
  return '$what: $how';
}

/// The Settings page: lists the live data sources, explains where market
/// hours come from, and offers the onboarding guide and sign-out.
class SettingsScreen extends StatelessWidget {
  const SettingsScreen({
    super.key,
    required this.state,
    required this.onOpenGuide,
  });

  final AppState state;
  // Supplied by the shell; reopens the welcome guide.
  final VoidCallback onOpenGuide;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final muted = theme.colorScheme.onSurfaceVariant;
    // Rebuild when either the app state (provider list) or the market clock
    // (calendar source) changes.
    return ListenableBuilder(
      listenable: Listenable.merge([state, state.clock]),
      builder: (context, _) {
        final calendarSource = state.clock.data?.source;
        // Provider list sorted by service name so the order is stable.
        final sources = state.providerSelection.entries.toList()
          ..sort((a, b) => a.key.compareTo(b.key));
        return Align(
          alignment: Alignment.topCenter,
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 760),
            child: ListView(
              padding: const EdgeInsets.all(16),
              children: [
                Text(
                  'Settings',
                  style: theme.textTheme.headlineSmall?.copyWith(
                    fontWeight: FontWeight.w700,
                  ),
                ),
                const SizedBox(height: 16),
                // Card 1: data sources, one row per service. A flask icon
                // marks simulated data; a cloud icon marks a real provider.
                Card(
                  margin: EdgeInsets.zero,
                  child: Padding(
                    padding: const EdgeInsets.all(16),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          'Data sources',
                          style: theme.textTheme.titleMedium,
                        ),
                        const SizedBox(height: 8),
                        if (sources.isEmpty)
                          Text(
                            'Data source status is not available right now.',
                            style: theme.textTheme.bodySmall?.copyWith(
                              color: muted,
                            ),
                          ),
                        for (final e in sources)
                          Padding(
                            padding: const EdgeInsets.symmetric(vertical: 3),
                            child: Row(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Icon(
                                  e.value == 'mock' || e.value == 'paper_mock'
                                      ? Icons.science_outlined
                                      : Icons.cloud_done_outlined,
                                  size: 16,
                                  color: muted,
                                ),
                                const SizedBox(width: 8),
                                Expanded(
                                  child: Text(
                                    describeSource(e.key, e.value),
                                    style: theme.textTheme.bodySmall,
                                  ),
                                ),
                              ],
                            ),
                          ),
                        const SizedBox(height: 10),
                        // Which calendar decides open/closed/holiday status.
                        Text(
                          'Market hours come from '
                          '${switch (calendarSource) {
                            'alpaca' => "Alpaca's exchange calendar, which includes holidays, early closes and special closures.",
                            'rules' => "the NYSE's published holiday rules (no exchange calendar key is set, so unscheduled closures cannot be shown).",
                            _ => 'the exchange calendar (loading).',
                          }}',
                          style: theme.textTheme.bodySmall?.copyWith(
                            color: muted,
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
                const SizedBox(height: 12),
                // Card 2: reopen the guide, or sign out (clears the session).
                Card(
                  margin: EdgeInsets.zero,
                  child: Column(
                    children: [
                      ListTile(
                        leading: const Icon(Icons.menu_book_outlined),
                        title: const Text('How to read Confluence'),
                        subtitle: const Text(
                          'Signals, scores, reliability and the words used',
                        ),
                        onTap: onOpenGuide,
                      ),
                      const Divider(height: 1),
                      ListTile(
                        leading: const Icon(Icons.logout),
                        title: const Text('Sign out'),
                        onTap: state.logout,
                      ),
                    ],
                  ),
                ),
                const SizedBox(height: 16),
                // "Educational, not financial advice" disclaimer.
                Text(
                  disclaimerText,
                  style: theme.textTheme.bodySmall?.copyWith(color: muted),
                ),
              ],
            ),
          ),
        );
      },
    );
  }
}
