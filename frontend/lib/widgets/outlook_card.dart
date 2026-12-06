/// Dashboard card for one watchlist ticker, plus the small pieces it shares
/// with other pages (direction pill, price change, score bar, sparkline,
/// reliability chip, warning strip).
library;

import 'package:flutter/material.dart';

import '../core/theme.dart';
import '../models/outlook.dart';
import '../state/app_state.dart';

// Colours used across the outlook widgets (defined centrally in theme.dart).
const _neutralColor = AppColors.neutral;
const warningColor = AppColors.warning;

/// Green for bullish, red for bearish, grey for neutral.
Color leanColor(Lean lean) => switch (lean) {
  Lean.bullish => AppColors.bullish,
  Lean.bearish => AppColors.bearish,
  Lean.neutral => _neutralColor,
};

/// Up, down or flat arrow for a direction.
IconData leanIcon(Lean lean) => switch (lean) {
  Lean.bullish => Icons.trending_up,
  Lean.bearish => Icons.trending_down,
  Lean.neutral => Icons.trending_flat,
};

// Tooltip texts that explain the numbers on the cards in plain language.
const scoreExplanation =
    'The score runs from -100 (strongly bearish) to +100 (strongly bullish) '
    'and weighs every factor. It is not a probability: +60 does not mean a 60% '
    'chance of a rise. Between -15 and +15 the evidence is too mixed to call.';

const strengthExplanation =
    'Signal strength (0-100) measures how strongly the chart indicators point '
    'the same way. It is not a probability and says nothing about whether '
    'similar signals worked before; see Historical reliability for that.';

const reliabilityExplanation =
    'Historical reliability compares how often similar past chart setups on '
    'this stock were followed by a move in the signalled direction with how '
    'often the price moved that way on a typical day. It accounts for sample '
    'size. Past results do not guarantee future results.';

/// Score with an explicit sign, e.g. "+42" or "-17".
String formatScore(int score) => score > 0 ? '+$score' : '$score';

/// Bullish / Bearish / Neutral as colour plus an arrow plus a word, never
/// colour alone.
class LeanPill extends StatelessWidget {
  const LeanPill({super.key, required this.lean, this.dense = false});

  final Lean lean;
  final bool dense;

  @override
  Widget build(BuildContext context) {
    final color = leanColor(lean);
    return Container(
      padding: EdgeInsets.symmetric(horizontal: dense ? 6 : 8, vertical: 3),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.14),
        borderRadius: BorderRadius.circular(6),
        border: Border.all(color: color.withValues(alpha: 0.4)),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Icon(leanIcon(lean), size: dense ? 13 : 15, color: color),
          const SizedBox(width: 4),
          Text(
            lean.label,
            style: TextStyle(
              color: color,
              fontSize: dense ? 11.5 : 12.5,
              fontWeight: FontWeight.w600,
            ),
          ),
        ],
      ),
    );
  }
}

/// Historical reliability as icon + words (never colour alone).
class ReliabilityChip extends StatelessWidget {
  const ReliabilityChip({
    super.key,
    required this.reliability,
    this.long = false,
  });

  final Reliability reliability;
  final bool long;

  @override
  Widget build(BuildContext context) {
    final muted = Theme.of(context).colorScheme.onSurfaceVariant;
    final (IconData icon, Color color) = switch (reliability) {
      Reliability.strong => (Icons.verified, AppColors.bullish),
      Reliability.moderate => (Icons.check_circle_outline, AppColors.bullish),
      Reliability.weak => (Icons.remove_circle_outline, muted),
      Reliability.conflicting => (Icons.warning_amber_rounded, warningColor),
      Reliability.insufficient => (Icons.help_outline, muted),
      Reliability.untested => (Icons.horizontal_rule, muted),
    };
    return Tooltip(
      message: '${reliability.label}.\n\n$reliabilityExplanation',
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Icon(icon, size: 14, color: color),
          const SizedBox(width: 4),
          Flexible(
            child: Text(
              long ? reliability.label : reliability.short,
              style: TextStyle(fontSize: 11.5, color: color),
              overflow: TextOverflow.ellipsis,
            ),
          ),
        ],
      ),
    );
  }
}

/// Price change with arrow, sign and colour.
class PriceChange extends StatelessWidget {
  const PriceChange({super.key, required this.changePct, this.style});

  final double changePct;
  final TextStyle? style;

  @override
  Widget build(BuildContext context) {
    final lean = changePct > 0
        ? Lean.bullish
        : changePct < 0
        ? Lean.bearish
        : Lean.neutral;
    final color = leanColor(lean);
    final sign = changePct > 0 ? '+' : '';
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        Icon(
          changePct > 0
              ? Icons.arrow_drop_up
              : changePct < 0
              ? Icons.arrow_drop_down
              : Icons.remove,
          color: color,
          size: 18,
        ),
        Text(
          '$sign${changePct.toStringAsFixed(2)}%',
          style: (style ?? const TextStyle(fontSize: 12.5)).copyWith(
            color: color,
            fontWeight: FontWeight.w600,
          ),
        ),
      ],
    );
  }
}

/// A -100..100 score as a centred bar: right and green for bullish, left and
/// red for bearish. The number is always printed next to it.
class ScoreBar extends StatelessWidget {
  const ScoreBar({super.key, required this.score});

  final int score;

  @override
  Widget build(BuildContext context) {
    // Colour follows the sign; the bar's length is |score| / 100 of half the
    // width, drawn rightwards from the centre for positive scores and
    // leftwards for negative ones.
    final lean = score > 0
        ? Lean.bullish
        : score < 0
        ? Lean.bearish
        : Lean.neutral;
    final color = leanColor(lean);
    final fraction = (score.abs() / 100).clamp(0.0, 1.0);
    return Semantics(
      label: 'Score $score out of 100',
      child: SizedBox(
        height: 8,
        child: LayoutBuilder(
          builder: (context, constraints) {
            final half = constraints.maxWidth / 2;
            return Stack(
              children: [
                Container(
                  decoration: BoxDecoration(
                    color: Theme.of(context).dividerColor,
                    borderRadius: BorderRadius.circular(4),
                  ),
                ),
                Positioned(
                  left: score >= 0 ? half : half - half * fraction,
                  width: half * fraction,
                  top: 0,
                  bottom: 0,
                  child: Container(
                    decoration: BoxDecoration(
                      color: color,
                      borderRadius: BorderRadius.circular(4),
                    ),
                  ),
                ),
                Positioned(
                  left: half - 1,
                  width: 2,
                  top: 0,
                  bottom: 0,
                  child: Container(
                    color: Theme.of(context).colorScheme.onSurfaceVariant,
                  ),
                ),
              ],
            );
          },
        ),
      ),
    );
  }
}

/// A small line chart of recent closes. Colour follows the period's change.
class Sparkline extends StatelessWidget {
  const Sparkline({super.key, required this.values, this.height = 30});

  final List<double> values;
  final double height;

  @override
  Widget build(BuildContext context) {
    if (values.length < 2) return SizedBox(height: height);
    final up = values.last >= values.first;
    return Semantics(
      label:
          '${values.length}-session price trend, ${up ? 'up' : 'down'} overall',
      child: SizedBox(
        height: height,
        width: double.infinity,
        child: CustomPaint(
          painter: _SparklinePainter(
            values,
            leanColor(up ? Lean.bullish : Lean.bearish),
          ),
        ),
      ),
    );
  }
}

/// Draws the sparkline directly on a canvas.
class _SparklinePainter extends CustomPainter {
  _SparklinePainter(this.values, this.color);

  final List<double> values;
  final Color color;

  @override
  void paint(Canvas canvas, Size size) {
    // Scale the prices so the lowest sits at the bottom and the highest at
    // the top. `span` can't be zero (a flat line would divide by zero).
    final low = values.reduce((a, b) => a < b ? a : b);
    final high = values.reduce((a, b) => a > b ? a : b);
    final span = high - low == 0 ? 1.0 : high - low;
    // One point per price, spread evenly across the width.
    final path = Path();
    for (var i = 0; i < values.length; i++) {
      final x = size.width * i / (values.length - 1);
      final y = size.height - (values[i] - low) / span * (size.height - 2) - 1;
      i == 0 ? path.moveTo(x, y) : path.lineTo(x, y);
    }
    // A soft fade under the line, then the line itself.
    final area = Path.from(path)
      ..lineTo(size.width, size.height)
      ..lineTo(0, size.height)
      ..close();
    canvas.drawPath(
      area,
      Paint()
        ..shader = LinearGradient(
          begin: Alignment.topCenter,
          end: Alignment.bottomCenter,
          colors: [color.withValues(alpha: 0.18), color.withValues(alpha: 0)],
        ).createShader(Offset.zero & size),
    );
    canvas.drawPath(
      path,
      Paint()
        ..color = color
        ..strokeWidth = 1.8
        ..strokeCap = StrokeCap.round
        ..strokeJoin = StrokeJoin.round
        ..style = PaintingStyle.stroke,
    );
  }

  // Only repaint when the data or colour actually changed.
  @override
  bool shouldRepaint(_SparklinePainter old) =>
      old.values != values || old.color != color;
}

/// The most important warning, in full, plus a count of the rest. Shown on
/// the card itself: significant warnings must not hide behind a tooltip.
class WarningStrip extends StatelessWidget {
  const WarningStrip({super.key, required this.warnings, this.maxLines = 2});

  final List<OutlookWarning> warnings;
  final int maxLines;

  @override
  Widget build(BuildContext context) {
    if (warnings.isEmpty) return const SizedBox.shrink();
    final top = warnings.first;
    final more = warnings.length - 1;
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 6),
      decoration: BoxDecoration(
        color: warningColor.withValues(alpha: 0.10),
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: warningColor.withValues(alpha: 0.35)),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Icon(
            top.isContradiction
                ? Icons.warning_amber_rounded
                : Icons.info_outline,
            size: 15,
            color: warningColor,
          ),
          const SizedBox(width: 6),
          Expanded(
            child: Text(
              '${top.isContradiction ? 'Conflicting evidence: ' : ''}'
              '${top.message}${more > 0 ? ' (+$more more)' : ''}',
              style: const TextStyle(fontSize: 11.5, height: 1.3),
              maxLines: maxLines,
              overflow: TextOverflow.ellipsis,
            ),
          ),
        ],
      ),
    );
  }
}

/// The dashboard card for one watchlist stock: name, price and change,
/// sparkline, the highlighted horizon's direction, score and reliability, a
/// compact row for each horizon, any warnings, and a "View analysis" button.
/// While the data loads (or after an error) a placeholder is shown instead.
class OutlookCard extends StatelessWidget {
  const OutlookCard({
    super.key,
    required this.ticker,
    required this.entry,
    required this.focusHorizon,
    required this.onOpen,
    required this.onRetry,
  });

  final String ticker;
  final OutlookEntry? entry;

  /// Which horizon's summary the card shows.
  final String focusHorizon;
  final VoidCallback onOpen;
  final VoidCallback onRetry;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final data = entry?.data;
    return Card(
      key: ValueKey('outlook-card-$ticker'),
      margin: EdgeInsets.zero,
      clipBehavior: Clip.antiAlias,
      child: InkWell(
        onTap: data == null ? null : onOpen,
        child: Padding(
          padding: const EdgeInsets.fromLTRB(14, 12, 14, 8),
          child: data == null ? _placeholder(theme) : _content(theme, data),
        ),
      ),
    );
  }

  /// Loading spinner, or the error message with a Retry button.
  Widget _placeholder(ThemeData theme) {
    final error = entry?.error;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          ticker,
          style: theme.textTheme.titleMedium?.copyWith(
            fontWeight: FontWeight.w800,
          ),
        ),
        const SizedBox(height: 16),
        if (error == null) ...[
          const LinearProgressIndicator(),
          const SizedBox(height: 10),
          Text(
            'Reading charts and news...',
            style: theme.textTheme.bodySmall?.copyWith(
              color: theme.colorScheme.onSurfaceVariant,
            ),
          ),
        ] else ...[
          Row(
            children: [
              Icon(
                Icons.error_outline,
                size: 18,
                color: theme.colorScheme.error,
              ),
              const SizedBox(width: 6),
              Expanded(
                child: Text(
                  "Couldn't load $ticker. $error",
                  style: theme.textTheme.bodySmall,
                  maxLines: 3,
                  overflow: TextOverflow.ellipsis,
                ),
              ),
            ],
          ),
          const SizedBox(height: 8),
          OutlinedButton.icon(
            onPressed: onRetry,
            icon: const Icon(Icons.refresh, size: 16),
            label: const Text('Retry'),
          ),
        ],
      ],
    );
  }

  /// The full card once data has arrived.
  Widget _content(ThemeData theme, TickerOutlook data) {
    // The horizon chosen in the dashboard filters is shown large; the
    // others appear as compact rows underneath.
    final focus = data.horizon(focusHorizon) ?? data.horizons.firstOrNull;
    final muted = theme.colorScheme.onSurfaceVariant;
    final small = theme.textTheme.labelSmall?.copyWith(color: muted);
    final warnings = data.allWarnings
        .where((w) => w.severity != 'info')
        .toList();
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    data.ticker,
                    style: theme.textTheme.titleMedium?.copyWith(
                      fontWeight: FontWeight.w800,
                    ),
                  ),
                  Text(
                    data.name.isEmpty ? ' ' : data.name,
                    style: small,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                  ),
                ],
              ),
            ),
            if (data.price != null)
              Column(
                crossAxisAlignment: CrossAxisAlignment.end,
                children: [
                  Text(
                    '\$${data.price!.toStringAsFixed(2)}',
                    style: theme.textTheme.titleSmall?.copyWith(
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                  if (data.changePct != null)
                    PriceChange(changePct: data.changePct!),
                ],
              ),
            if (entry?.loading ?? false) ...[
              const SizedBox(width: 8),
              const SizedBox.square(
                dimension: 14,
                child: CircularProgressIndicator(strokeWidth: 2),
              ),
            ],
          ],
        ),
        const SizedBox(height: 4),
        Sparkline(values: data.sparkline, height: 26),
        Row(
          children: [
            Expanded(
              child: Text(
                data.priceLabel,
                style: small,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
              ),
            ),
            if (data.latestAlert != null)
              Tooltip(
                message: data.latestAlert!.why,
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Icon(
                      Icons.bolt,
                      size: 14,
                      color: leanColor(data.latestAlert!.direction),
                    ),
                    Text(
                      'Alert',
                      style: small?.copyWith(
                        color: leanColor(data.latestAlert!.direction),
                      ),
                    ),
                  ],
                ),
              ),
          ],
        ),
        const SizedBox(height: 6),
        for (final h in data.horizons) _HorizonRow(horizon: h),
        const SizedBox(height: 6),
        if (warnings.isNotEmpty)
          WarningStrip(warnings: warnings)
        else if (focus != null)
          Text(
            focus.summary,
            style: theme.textTheme.bodySmall?.copyWith(height: 1.3),
            maxLines: 2,
            overflow: TextOverflow.ellipsis,
          ),
        const Spacer(),
        Row(
          children: [
            if (data.usesMockData)
              Tooltip(
                message:
                    'Some of this data is simulated: no provider key is set.',
                child: Row(
                  children: [
                    Icon(Icons.science_outlined, size: 13, color: muted),
                    const SizedBox(width: 4),
                    Text('Simulated data', style: small),
                  ],
                ),
              ),
            const Spacer(),
            TextButton.icon(
              onPressed: onOpen,
              iconAlignment: IconAlignment.end,
              icon: const Icon(Icons.chevron_right, size: 18),
              label: const Text('View analysis'),
            ),
          ],
        ),
      ],
    );
  }
}

/// One compact line on the card: horizon name, direction pill and score.
class _HorizonRow extends StatelessWidget {
  const _HorizonRow({required this.horizon});

  final HorizonOutlook horizon;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 2.5),
      child: Row(
        children: [
          SizedBox(
            width: 78,
            child: Tooltip(
              message: horizon.definition,
              child: Text(horizon.label, style: theme.textTheme.bodySmall),
            ),
          ),
          // The pill keeps its natural size; the text after it shrinks
          // instead, so large text settings cannot overflow the row.
          LeanPill(lean: horizon.direction, dense: true),
          const SizedBox(width: 6),
          Flexible(
            child: Tooltip(
              message: strengthExplanation,
              child: Text(
                'Strength ${horizon.signalStrength}',
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: theme.textTheme.labelSmall?.copyWith(
                  color: theme.colorScheme.onSurfaceVariant,
                ),
              ),
            ),
          ),
          const SizedBox(width: 8),
          Expanded(child: ReliabilityChip(reliability: horizon.reliability)),
          if (horizon.hasContradiction)
            const Tooltip(
              message: 'Conflicting evidence for this horizon',
              child: Icon(
                Icons.warning_amber_rounded,
                size: 15,
                color: warningColor,
                semanticLabel: 'Conflicting evidence',
              ),
            ),
        ],
      ),
    );
  }
}
