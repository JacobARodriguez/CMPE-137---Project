/// Persistent US market session + New York clock, and the separate data-status
/// chip. Both live in the app shell header, so they appear on every page.
library;

import 'package:flutter/material.dart';
import 'package:intl/intl.dart';

import '../core/alert_socket.dart';
import '../core/theme.dart';
import '../models/market_session.dart';
import '../state/app_state.dart';
import '../state/market_clock.dart';

// Status colours: green = market open, amber = pre-market/after-hours,
// grey = closed, red = status unknown.
const _amber = AppColors.warning;
const _green = AppColors.bullish;
const _gray = AppColors.neutral;
const _red = AppColors.bearish;

/// Colour for each market session state.
Color sessionColor(SessionState state) => switch (state) {
  SessionState.regular => _green,
  SessionState.preMarket || SessionState.afterHours => _amber,
  SessionState.closed => _gray,
  SessionState.unknown => _red,
};

/// Rebuilds once a second from the shared [MarketClock]; nothing else on the
/// page rebuilds with it.
class MarketSessionWidget extends StatelessWidget {
  const MarketSessionWidget({super.key, required this.clock});

  final MarketClock clock;

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(
      listenable: clock,
      builder: (context, _) {
        final view = clock.view;
        final theme = Theme.of(context);
        final muted = theme.colorScheme.onSurfaceVariant;
        final color = sessionColor(view.state);
        final open = view.state == SessionState.regular;
        final small = theme.textTheme.labelSmall?.copyWith(color: muted);
        return Semantics(
          container: true,
          label: 'US market, New York: ${view.state.label}',
          // Label, open/closed status, New York date and time, extra detail
          // (e.g. holiday name), countdown to the next open/close, and the
          // date of the last completed session.
          child: Wrap(
            key: const Key('market-session'),
            spacing: 14,
            runSpacing: 4,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              Text(
                'US MARKET · NEW YORK',
                style: small?.copyWith(
                  letterSpacing: 0.8,
                  fontWeight: FontWeight.w700,
                ),
              ),
              Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Icon(
                    open
                        ? Icons.circle
                        : view.state == SessionState.unknown
                        ? Icons.error_outline
                        : Icons.circle_outlined,
                    size: 11,
                    color: color,
                  ),
                  const SizedBox(width: 6),
                  Text(
                    view.state.label,
                    style: TextStyle(
                      color: color,
                      fontSize: 12,
                      fontWeight: FontWeight.w800,
                      letterSpacing: 0.4,
                    ),
                  ),
                ],
              ),
              if (view.nyWallClock != null)
                Text(
                  '${view.dateText}  ${view.timeText}',
                  key: const Key('market-clock'),
                  style: theme.textTheme.labelMedium?.copyWith(
                    fontFeatures: const [FontFeature.tabularFigures()],
                    fontWeight: FontWeight.w600,
                  ),
                ),
              if (view.detail != null) Text(view.detail!, style: small),
              if (view.countdown.isNotEmpty)
                Text(
                  view.countdown,
                  style: theme.textTheme.labelMedium?.copyWith(color: color),
                ),
              if (view.lastSession != null)
                Text(
                  'Last session: '
                  '${DateFormat('EEE, MMM d').format(view.lastSession!)}',
                  style: small,
                ),
            ],
          ),
        );
      },
    );
  }
}

/// Data-provider status, independent of the exchange's session: the market
/// can be open while a provider is down, and closed while data is fine.
class DataStatusChip extends StatelessWidget {
  const DataStatusChip({super.key, required this.state});

  final AppState state;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    // Count real vs simulated providers to pick the chip's wording:
    // "Mock data" (all simulated), "Live data" (all real) or
    // "Live data (partial)" (a mix).
    final selection = state.providerSelection;
    final live = selection.values.where(
      (v) => v != 'mock' && v != 'paper_mock',
    );
    final mocked = selection.values.where(
      (v) => v == 'mock' || v == 'paper_mock',
    );
    final (IconData icon, String label, Color color) = selection.isEmpty
        ? (Icons.cloud_off, 'Data status unknown', _gray)
        : live.isEmpty
        ? (Icons.science_outlined, 'Mock data', _gray)
        : mocked.isEmpty
        ? (Icons.cloud_done_outlined, 'Live data', _green)
        : (Icons.cloud_queue, 'Live data (partial)', _amber);
    // The tooltip lists every provider plus any recent data error.
    final problem = state.dataError;
    final updated = state.lastDataUpdate;
    final detail =
        (selection.entries.toList()..sort((a, b) => a.key.compareTo(b.key)))
            .map((e) => '${e.key}: ${e.value}')
            .join('\n');
    final (socketColor, socketLabel) = switch (state.socketStatus) {
      SocketStatus.connected => (_green, 'Alerts live'),
      SocketStatus.connecting => (_amber, 'Alerts connecting'),
      SocketStatus.disconnected => (_gray, 'Alerts offline'),
    };
    final small = theme.textTheme.labelSmall;
    return Tooltip(
      message: [
        if (detail.isNotEmpty) 'Data sources\n$detail',
        'Prices from free feeds are delayed, never real-time.',
      ].join('\n\n'),
      child: Wrap(
        key: const Key('data-status'),
        spacing: 12,
        runSpacing: 4,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: [
          // Icon and text together: status is never conveyed by colour alone.
          Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              Icon(icon, size: 14, color: color),
              const SizedBox(width: 5),
              Text(label, style: small?.copyWith(color: color)),
            ],
          ),
          if (problem != null)
            Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                const Icon(Icons.error_outline, size: 14, color: _red),
                const SizedBox(width: 4),
                Text(problem, style: small?.copyWith(color: _red)),
              ],
            )
          else if (updated != null)
            Text(
              'Updated ${DateFormat('h:mm a').format(updated.toLocal())}',
              style: small?.copyWith(color: theme.colorScheme.onSurfaceVariant),
            ),
          Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              Container(
                width: 7,
                height: 7,
                decoration: BoxDecoration(
                  color: socketColor,
                  shape: BoxShape.circle,
                ),
              ),
              const SizedBox(width: 5),
              Text(socketLabel, style: small),
            ],
          ),
        ],
      ),
    );
  }
}
