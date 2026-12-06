/// Visual language for Confluence.
///
/// Light, minimal and slightly futuristic: a cool blue-grey canvas, white
/// cards with a soft blue-tinted shadow, and a single blue gradient used
/// sparingly for the things you act on (selected page, primary buttons).
///
/// Direction colour is never the only signal -- every bullish/bearish cue is
/// paired with an arrow glyph and a text label, so the dashboard stays readable
/// for red/green colour blindness, which is common enough to matter in a
/// finance tool. The direction colours are deep enough to read on white.
library;

import 'package:flutter/material.dart';

/// Every colour the app uses, in one place, so screens never hard-code their
/// own shades. (The private constructor stops anyone creating an instance.)
class AppColors {
  const AppColors._();

  // Direction and status. Deep shades: legible as text on a white card.
  static const bullish = Color(0xFF059669);
  static const bearish = Color(0xFFE11D48);
  static const warning = Color(0xFFD97706);
  static const neutral = Color(0xFF64748B);

  // Brand.
  static const accent = Color(0xFF2563EB);
  static const accentDeep = Color(0xFF1D4ED8);
  static const accentBright = Color(0xFF3B82F6);
  static const accentCyan = Color(0xFF06B6D4);

  /// The one gradient: selected navigation, the logo badge, primary actions.
  static const brandGradient = LinearGradient(
    begin: Alignment.topLeft,
    end: Alignment.bottomRight,
    colors: [accentDeep, accentBright],
  );

  // Light surfaces.
  static const canvas = Color(0xFFF4F7FC);
  static const card = Colors.white;
  static const border = Color(0xFFE3E9F2);
  static const borderStrong = Color(0xFFCBD5E1);
  static const ink = Color(0xFF0F172A);
  static const inkMuted = Color(0xFF64748B);
  static const subtle = Color(0xFFF1F5FB);

  /// Blue-tinted, very soft: lifts cards off the canvas without a hard edge.
  static const cardShadow = [
    BoxShadow(color: Color(0x0F1E3A8A), blurRadius: 18, offset: Offset(0, 6)),
    BoxShadow(color: Color(0x0A0F172A), blurRadius: 2, offset: Offset(0, 1)),
  ];

  // Dark surfaces (kept for the optional dark theme).
  static const surfaceDark = Color(0xFF12141A);
  static const cardDark = Color(0xFF1A1D26);
  static const borderDark = Color(0xFF272B36);

  /// Confidence bands used by the meter and the score chip.
  static Color forConfidence(double confidence) {
    if (confidence >= 0.75) return bullish;
    if (confidence >= 0.5) return warning;
    return neutral;
  }
}

/// Builds the app's light theme: the colour scheme plus consistent styles for
/// cards, buttons, inputs, chips, tabs, dialogs, menus and so on. Individual
/// widgets inherit these, which keeps every page looking the same.
ThemeData buildLightTheme() {
  final scheme = ColorScheme.fromSeed(seedColor: AppColors.accent).copyWith(
    primary: AppColors.accent,
    onPrimary: Colors.white,
    primaryContainer: const Color(0xFFDBEAFE),
    onPrimaryContainer: AppColors.accentDeep,
    secondary: AppColors.accentCyan,
    surface: AppColors.card,
    onSurface: AppColors.ink,
    onSurfaceVariant: AppColors.inkMuted,
    surfaceContainerLowest: Colors.white,
    surfaceContainerLow: const Color(0xFFF8FAFD),
    surfaceContainer: AppColors.subtle,
    surfaceContainerHigh: const Color(0xFFEDF2F9),
    surfaceContainerHighest: const Color(0xFFE8EEF7),
    outline: AppColors.borderStrong,
    outlineVariant: AppColors.border,
    error: AppColors.bearish,
    surfaceTint: Colors.transparent,
  );

  final rounded10 = RoundedRectangleBorder(
    borderRadius: BorderRadius.circular(10),
  );
  /// Rounded text-field border in the given colour (used for the normal,
  /// focused and error states).
  OutlineInputBorder inputBorder(Color color, [double width = 1]) =>
      OutlineInputBorder(
        borderRadius: BorderRadius.circular(10),
        borderSide: BorderSide(color: color, width: width),
      );

  // Start from Material 3 defaults for this scheme, then override the parts
  // we want to look different.
  final base = ThemeData(useMaterial3: true, colorScheme: scheme);
  final text = base.textTheme.apply(
    bodyColor: AppColors.ink,
    displayColor: AppColors.ink,
  );

  return base.copyWith(
    scaffoldBackgroundColor: AppColors.canvas,
    canvasColor: AppColors.canvas,
    dividerColor: AppColors.border,
    textTheme: text.copyWith(
      headlineMedium: text.headlineMedium?.copyWith(letterSpacing: -0.4),
      headlineSmall: text.headlineSmall?.copyWith(
        fontWeight: FontWeight.w700,
        letterSpacing: -0.3,
      ),
      titleLarge: text.titleLarge?.copyWith(
        fontWeight: FontWeight.w700,
        letterSpacing: -0.2,
      ),
    ),
    dividerTheme: const DividerThemeData(
      color: AppColors.border,
      thickness: 1,
      space: 1,
    ),
    cardTheme: CardThemeData(
      color: AppColors.card,
      elevation: 3,
      shadowColor: const Color(0x331E3A8A),
      surfaceTintColor: Colors.transparent,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(14),
        side: const BorderSide(color: AppColors.border),
      ),
    ),
    appBarTheme: const AppBarTheme(
      backgroundColor: AppColors.canvas,
      foregroundColor: AppColors.ink,
      elevation: 0,
      scrolledUnderElevation: 0,
      surfaceTintColor: Colors.transparent,
      centerTitle: false,
    ),
    drawerTheme: const DrawerThemeData(
      backgroundColor: Colors.white,
      surfaceTintColor: Colors.transparent,
    ),
    filledButtonTheme: FilledButtonThemeData(
      style: FilledButton.styleFrom(
        backgroundColor: AppColors.accent,
        foregroundColor: Colors.white,
        disabledBackgroundColor: AppColors.border,
        elevation: 0,
        shadowColor: const Color(0x552563EB),
        padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 14),
        shape: rounded10,
        textStyle: const TextStyle(fontWeight: FontWeight.w600),
      ),
    ),
    outlinedButtonTheme: OutlinedButtonThemeData(
      style: OutlinedButton.styleFrom(
        foregroundColor: AppColors.accent,
        side: const BorderSide(color: Color(0xFFBFD3FB), width: 1.2),
        backgroundColor: Colors.white,
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
        shape: rounded10,
        textStyle: const TextStyle(fontWeight: FontWeight.w600),
      ),
    ),
    textButtonTheme: TextButtonThemeData(
      style: TextButton.styleFrom(
        foregroundColor: AppColors.accent,
        shape: rounded10,
        textStyle: const TextStyle(fontWeight: FontWeight.w600),
      ),
    ),
    iconButtonTheme: IconButtonThemeData(
      style: IconButton.styleFrom(foregroundColor: AppColors.inkMuted),
    ),
    segmentedButtonTheme: SegmentedButtonThemeData(
      style: SegmentedButton.styleFrom(
        backgroundColor: Colors.white,
        foregroundColor: AppColors.inkMuted,
        selectedBackgroundColor: const Color(0xFFE0EBFF),
        selectedForegroundColor: AppColors.accentDeep,
        side: const BorderSide(color: AppColors.border),
        shape: rounded10,
      ),
    ),
    inputDecorationTheme: InputDecorationTheme(
      filled: true,
      fillColor: Colors.white,
      border: inputBorder(AppColors.border),
      enabledBorder: inputBorder(AppColors.border),
      focusedBorder: inputBorder(AppColors.accent, 1.6),
      errorBorder: inputBorder(AppColors.bearish),
      focusedErrorBorder: inputBorder(AppColors.bearish, 1.6),
      labelStyle: const TextStyle(color: AppColors.inkMuted),
      hintStyle: const TextStyle(color: AppColors.inkMuted),
    ),
    chipTheme: ChipThemeData(
      backgroundColor: AppColors.subtle,
      selectedColor: const Color(0xFFE0EBFF),
      side: const BorderSide(color: AppColors.border),
      labelStyle: const TextStyle(color: AppColors.ink),
      secondaryLabelStyle: const TextStyle(color: AppColors.accentDeep),
      checkmarkColor: AppColors.accentDeep,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
    ),
    tabBarTheme: const TabBarThemeData(
      labelColor: AppColors.accent,
      unselectedLabelColor: AppColors.inkMuted,
      indicatorColor: AppColors.accent,
      dividerColor: AppColors.border,
      labelStyle: TextStyle(fontWeight: FontWeight.w600),
    ),
    listTileTheme: const ListTileThemeData(
      selectedColor: AppColors.accent,
      iconColor: AppColors.inkMuted,
    ),
    dialogTheme: DialogThemeData(
      backgroundColor: Colors.white,
      surfaceTintColor: Colors.transparent,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(18)),
    ),
    bottomSheetTheme: const BottomSheetThemeData(
      backgroundColor: Colors.white,
      surfaceTintColor: Colors.transparent,
      showDragHandle: false,
    ),
    popupMenuTheme: PopupMenuThemeData(
      color: Colors.white,
      surfaceTintColor: Colors.transparent,
      elevation: 6,
      shadowColor: const Color(0x331E3A8A),
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(12),
        side: const BorderSide(color: AppColors.border),
      ),
    ),
    menuTheme: const MenuThemeData(
      style: MenuStyle(
        backgroundColor: WidgetStatePropertyAll(Colors.white),
        surfaceTintColor: WidgetStatePropertyAll(Colors.transparent),
      ),
    ),
    tooltipTheme: TooltipThemeData(
      decoration: BoxDecoration(
        color: const Color(0xF20F172A),
        borderRadius: BorderRadius.circular(8),
      ),
      textStyle: const TextStyle(color: Colors.white, fontSize: 12),
      waitDuration: const Duration(milliseconds: 300),
    ),
    snackBarTheme: SnackBarThemeData(
      behavior: SnackBarBehavior.floating,
      backgroundColor: AppColors.ink,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
    ),
    progressIndicatorTheme: const ProgressIndicatorThemeData(
      color: AppColors.accent,
      linearTrackColor: AppColors.border,
    ),
  );
}

/// Optional dark variant. The app ships in light mode (see `main.dart`).
ThemeData buildDarkTheme() {
  final scheme = ColorScheme.fromSeed(
    seedColor: AppColors.accent,
    brightness: Brightness.dark,
  ).copyWith(surface: AppColors.surfaceDark);

  return ThemeData(
    useMaterial3: true,
    colorScheme: scheme,
    scaffoldBackgroundColor: AppColors.surfaceDark,
    cardTheme: CardThemeData(
      color: AppColors.cardDark,
      elevation: 0,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(12),
        side: const BorderSide(color: AppColors.borderDark),
      ),
    ),
    inputDecorationTheme: InputDecorationTheme(
      filled: true,
      fillColor: AppColors.cardDark,
      border: OutlineInputBorder(
        borderRadius: BorderRadius.circular(10),
        borderSide: const BorderSide(color: AppColors.borderDark),
      ),
      enabledBorder: OutlineInputBorder(
        borderRadius: BorderRadius.circular(10),
        borderSide: const BorderSide(color: AppColors.borderDark),
      ),
    ),
    chipTheme: ChipThemeData(
      side: const BorderSide(color: AppColors.borderDark),
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
    ),
    dividerColor: AppColors.borderDark,
  );
}
