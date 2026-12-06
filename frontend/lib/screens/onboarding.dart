/// First-run guide and disclaimer, also reachable from the Help button.
///
/// New users see this dialog right after registering. It explains, in plain
/// language, every term the app uses (bullish/bearish, score, track record,
/// RSI, VWAP...) and makes the user acknowledge that the app is educational
/// before they can continue.
library;

import 'package:flutter/material.dart';

import '../models/outlook.dart';
import '../widgets/outlook_card.dart';

/// Shared disclaimer, shown here and at the bottom of the Settings page.
const disclaimerText =
    'Confluence is an educational tool, not financial advice. Its readings are '
    'estimates from recent prices, news and filings, and they can be wrong. '
    'Past results do not guarantee future results. Never invest money you '
    'cannot afford to lose, and consider speaking with a licensed financial '
    'adviser before making decisions.';

/// Shows the guide. With [firstRun], the user must acknowledge the disclaimer
/// before closing; returns true once they have.
Future<bool> showOnboarding(
  BuildContext context, {
  required bool firstRun,
}) async {
  // On first run the dialog can't be dismissed by tapping outside it, so the
  // user has to tick the acknowledgement and press "Get started".
  final result = await showDialog<bool>(
    context: context,
    barrierDismissible: !firstRun,
    builder: (context) => OnboardingDialog(firstRun: firstRun),
  );
  return result ?? false;
}

/// The guide itself. [firstRun] adds the acknowledgement checkbox and changes
/// the title and button text.
class OnboardingDialog extends StatefulWidget {
  const OnboardingDialog({super.key, required this.firstRun});

  final bool firstRun;

  @override
  State<OnboardingDialog> createState() => _OnboardingDialogState();
}

class _OnboardingDialogState extends State<OnboardingDialog> {
  // Whether the acknowledgement checkbox is ticked (first run only).
  bool _understood = false;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Dialog(
      insetPadding: const EdgeInsets.all(20),
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 600, maxHeight: 760),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            // Header: logo icon and title.
            Padding(
              padding: const EdgeInsets.fromLTRB(24, 22, 24, 8),
              child: Row(
                children: [
                  Icon(Icons.hub, color: theme.colorScheme.primary),
                  const SizedBox(width: 10),
                  Expanded(
                    child: Text(
                      widget.firstRun
                          ? 'Welcome to Confluence'
                          : 'How to read Confluence',
                      style: theme.textTheme.titleLarge?.copyWith(
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                  ),
                ],
              ),
            ),
            // Scrollable body: one short section per concept, then the
            // highlighted disclaimer box.
            Flexible(
              child: SingleChildScrollView(
                padding: const EdgeInsets.fromLTRB(24, 8, 24, 8),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      'Confluence keeps an eye on the stocks in your watchlist. '
                      'It reads recent price charts, news, earnings and insider '
                      'trades, then tells you which way the evidence leans and why.',
                      style: theme.textTheme.bodyMedium?.copyWith(height: 1.4),
                    ),
                    const _Section(
                      icon: Icons.dashboard_outlined,
                      title: 'One card per stock',
                      body:
                          'Add stocks on the Watchlist tab and each gets a card on '
                          'the Dashboard. Remove a stock and its card goes away. '
                          'Cards work even when the market is closed: they read '
                          'the most recent trading day.',
                    ),
                    const _Section(
                      icon: Icons.trending_up,
                      title: 'Bullish, bearish or neutral',
                      body:
                          'Bullish means the evidence points to the price rising; '
                          'bearish, to it falling; neutral, that the signals are '
                          'mixed. Each card gives three separate reads, for the '
                          'next day, next week and next month, because a stock can '
                          'look weak tomorrow and strong over a month.',
                    ),
                    // Example pills, so users recognise them on the cards.
                    const Padding(
                      padding: EdgeInsets.only(left: 34, top: 6),
                      child: Wrap(
                        spacing: 8,
                        children: [
                          LeanPill(lean: Lean.bullish, dense: true),
                          LeanPill(lean: Lean.bearish, dense: true),
                          LeanPill(lean: Lean.neutral, dense: true),
                        ],
                      ),
                    ),
                    const _Section(
                      icon: Icons.speed,
                      title: 'Score and strength',
                      body:
                          'The score runs from -100 (strongly bearish) to +100 '
                          '(strongly bullish), described as Slight, Moderate or '
                          'Strong. Tap "See why" on a card to see every reason '
                          'behind it and how many points each one added or took away.',
                    ),
                    const _Section(
                      icon: Icons.history,
                      title: 'Track record',
                      body:
                          'For chart signals, Confluence checks this stock\'s own '
                          'history: when the chart looked like this before, how often '
                          'did the price actually move that way? It compares that '
                          'with a typical day. A warning icon means the signal has '
                          'not been reliable for this stock.',
                    ),
                    const _Section(
                      icon: Icons.bolt,
                      title: 'Alerts',
                      body:
                          'A confirmed alert appears when an event (news, earnings, '
                          'an insider trade or a company filing) is followed by a '
                          'matching price move. Cards with a recent alert are '
                          'highlighted and listed first.',
                    ),
                    const _Section(
                      icon: Icons.menu_book_outlined,
                      title: 'Words you may see',
                      body:
                          'Average traded price (VWAP): the average price paid for '
                          'the stock during the day, weighted by volume.\n'
                          '20-day average: the average closing price of the last 20 '
                          'trading days; price above it suggests an uptrend.\n'
                          'RSI: a 0-100 gauge of how fast the price moved; above 70 '
                          'means it rose very fast, below 30 that it fell very fast.\n'
                          'Insider: an executive, director or major shareholder.\n'
                          'Earnings beat or miss: profit above or below what '
                          'analysts expected.',
                    ),
                    const SizedBox(height: 16),
                    Container(
                      padding: const EdgeInsets.all(14),
                      decoration: BoxDecoration(
                        color: theme.colorScheme.tertiary.withValues(
                          alpha: 0.10,
                        ),
                        borderRadius: BorderRadius.circular(10),
                        border: Border.all(
                          color: theme.colorScheme.tertiary.withValues(
                            alpha: 0.4,
                          ),
                        ),
                      ),
                      child: Row(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Icon(
                            Icons.info_outline,
                            color: theme.colorScheme.tertiary,
                          ),
                          const SizedBox(width: 10),
                          Expanded(
                            child: Text(
                              disclaimerText,
                              style: theme.textTheme.bodySmall?.copyWith(
                                height: 1.4,
                              ),
                            ),
                          ),
                        ],
                      ),
                    ),
                  ],
                ),
              ),
            ),
            // Kept outside the scroll area so the acknowledgement is always
            // visible next to the button it unlocks.
            if (widget.firstRun)
              Padding(
                padding: const EdgeInsets.fromLTRB(12, 4, 24, 0),
                child: CheckboxListTile(
                  key: const Key('onboarding-understood'),
                  controlAffinity: ListTileControlAffinity.leading,
                  value: _understood,
                  onChanged: (v) => setState(() => _understood = v ?? false),
                  title: const Text(
                    'I understand this is educational, not financial advice.',
                  ),
                ),
              ),
            // "Get started" stays disabled until the box is ticked on first
            // run; later visits just show "Close". Returns true when closed.
            Padding(
              padding: const EdgeInsets.fromLTRB(24, 8, 24, 20),
              child: Row(
                mainAxisAlignment: MainAxisAlignment.end,
                children: [
                  FilledButton(
                    onPressed: widget.firstRun && !_understood
                        ? null
                        : () => Navigator.of(context).pop(true),
                    child: Text(widget.firstRun ? 'Get started' : 'Close'),
                  ),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}

/// One guide section: an icon on the left, a bold title and body text.
class _Section extends StatelessWidget {
  const _Section({required this.icon, required this.title, required this.body});

  final IconData icon;
  final String title;
  final String body;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.only(top: 18),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Icon(icon, size: 22, color: theme.colorScheme.primary),
          const SizedBox(width: 12),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  title,
                  style: theme.textTheme.titleSmall?.copyWith(
                    fontWeight: FontWeight.w700,
                  ),
                ),
                const SizedBox(height: 4),
                Text(
                  body,
                  style: theme.textTheme.bodySmall?.copyWith(height: 1.45),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}
