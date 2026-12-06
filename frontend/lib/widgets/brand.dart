/// Small brand pieces shared by the shell and the sign-in screen.
library;

import 'package:flutter/material.dart';

import '../core/theme.dart';

/// The logo: a hub glyph on the brand gradient, with a soft blue glow.
class BrandMark extends StatelessWidget {
  const BrandMark({super.key, this.size = 30});

  final double size;

  @override
  Widget build(BuildContext context) {
    return Container(
      width: size,
      height: size,
      decoration: BoxDecoration(
        gradient: AppColors.brandGradient,
        borderRadius: BorderRadius.circular(size * 0.3),
        boxShadow: [
          BoxShadow(
            color: AppColors.accent.withValues(alpha: 0.35),
            blurRadius: size * 0.5,
            offset: Offset(0, size * 0.12),
          ),
        ],
      ),
      child: Icon(Icons.hub, size: size * 0.6, color: Colors.white),
    );
  }
}

/// Canvas with two faint blue glows, for full-screen pages like sign-in.
class GlowBackdrop extends StatelessWidget {
  const GlowBackdrop({super.key, required this.child});

  final Widget child;

  @override
  Widget build(BuildContext context) {
    // A soft circular glow that fades to transparent at its edge.
    // IgnorePointer stops it from blocking taps on the content above.
    Widget glow(Color color, double size) => IgnorePointer(
      child: Container(
        width: size,
        height: size,
        decoration: BoxDecoration(
          shape: BoxShape.circle,
          gradient: RadialGradient(
            colors: [color.withValues(alpha: 0.18), color.withValues(alpha: 0)],
          ),
        ),
      ),
    );
    return DecoratedBox(
      decoration: const BoxDecoration(
        gradient: LinearGradient(
          begin: Alignment.topCenter,
          end: Alignment.bottomCenter,
          colors: [Color(0xFFF7F9FE), AppColors.canvas],
        ),
      ),
      // The glows are placed partly off-screen (negative offsets) so only
      // their soft edges show in the corners; the content sits on top.
      child: Stack(
        children: [
          Positioned(
            top: -160,
            right: -120,
            child: glow(AppColors.accentBright, 520),
          ),
          Positioned(
            bottom: -200,
            left: -160,
            child: glow(AppColors.accentCyan, 560),
          ),
          Positioned.fill(child: child),
        ],
      ),
    );
  }
}
