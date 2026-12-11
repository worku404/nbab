import 'package:material_ui/material_ui.dart';

class AppTheme {
  static const paper = Color(0xFFF7F3EB);
  static const paperRaised = Color(0xFFFFFCF7);
  static const paperSunk = Color(0xFFECE4D5);
  static const paperTint = Color(0xFFF2ECE0);
  static const ink = Color(0xFF1E1915);
  static const inkSoft = Color(0xFF4F453B);
  static const inkFaint = Color(0xFF7B6E60);
  static const rule = Color(0xFFDFD5C5);
  static const ruleStrong = Color(0xFFC6B9A3);
  static const accent = Color(0xFFB53D24);
  static const accentStrong = Color(0xFF922D18);
  static const gilt = Color(0xFF8A6518);
  static const sage = Color(0xFF2C6E49);

  static const darkPaper = Color(0xFF14110F);
  static const darkRaised = Color(0xFF1C1815);
  static const darkSunk = Color(0xFF26201C);
  static const darkInk = Color(0xFFF2ECE1);
  static const darkInkSoft = Color(0xFFC4B9AA);
  static const darkInkFaint = Color(0xFF8F8476);
  static const darkRule = Color(0xFF2E2721);
  static const darkRuleStrong = Color(0xFF433930);
  static const darkAccent = Color(0xFFE46B4F);
  static const darkAccentStrong = Color(0xFFF08268);
  static const darkGilt = Color(0xFFDFB35B);

  static ThemeData get light => _build(dark: false);
  static ThemeData get dark => _build(dark: true);

  static ThemeData _build({required bool dark}) {
    final surface = dark ? darkRaised : paperRaised;
    final background = dark ? darkPaper : paper;
    final sunken = dark ? darkSunk : paperSunk;
    final foreground = dark ? darkInk : ink;
    final secondaryForeground = dark ? darkInkSoft : inkSoft;
    final mutedForeground = dark ? darkInkFaint : inkFaint;
    final border = dark ? darkRule : rule;
    final action = dark ? darkAccent : accent;
    final actionStrong = dark ? darkAccentStrong : accentStrong;
    final scheme = ColorScheme(
      brightness: dark ? Brightness.dark : Brightness.light,
      primary: action,
      onPrimary: dark ? darkPaper : paperRaised,
      secondary: dark ? darkGilt : sage,
      onSecondary: dark ? darkPaper : paperRaised,
      error: dark ? const Color(0xFFF97A70) : const Color(0xFFB3261E),
      onError: Colors.white,
      errorContainer: dark
          ? const Color(0xFF4B211C)
          : const Color(0xFFFCE8E6),
      onErrorContainer: dark
          ? const Color(0xFFF7B8AA)
          : const Color(0xFF5F1411),
      surface: surface,
      onSurface: foreground,
      onSurfaceVariant: mutedForeground,
      surfaceContainerLowest: background,
      surfaceContainerLow: surface,
      surfaceContainer: surface,
      surfaceContainerHigh: sunken,
      surfaceContainerHighest: sunken,
      outline: border,
      shadow: Colors.black,
      inverseSurface: foreground,
      onInverseSurface: background,
      inversePrimary: dark ? accent : const Color(0xFFFFB59F),
      surfaceTint: action,
    );

    return ThemeData(
      useMaterial3: true,
      colorScheme: scheme,
      brightness: dark ? Brightness.dark : Brightness.light,
      scaffoldBackgroundColor: background,
      fontFamily: 'sans-serif',
      appBarTheme: AppBarTheme(
        backgroundColor: background,
        foregroundColor: foreground,
        surfaceTintColor: Colors.transparent,
        elevation: 0,
      ),
      cardTheme: CardThemeData(
        color: surface,
        elevation: 0,
        margin: EdgeInsets.zero,
        shape: RoundedRectangleBorder(
          side: BorderSide(color: border),
          borderRadius: BorderRadius.circular(16),
        ),
      ),
      dividerColor: border,
      textTheme: TextTheme(
        bodyLarge: TextStyle(color: foreground, height: 1.55),
        bodyMedium: TextStyle(color: secondaryForeground, height: 1.5),
        bodySmall: TextStyle(color: secondaryForeground, height: 1.45),
        labelMedium: TextStyle(color: mutedForeground),
        titleLarge: TextStyle(
          color: foreground,
          fontFamily: 'serif',
          fontWeight: FontWeight.w600,
        ),
        titleMedium: TextStyle(
          color: foreground,
          fontFamily: 'serif',
          fontWeight: FontWeight.w600,
        ),
        headlineSmall: TextStyle(
          color: foreground,
          fontFamily: 'serif',
          fontWeight: FontWeight.w500,
        ),
      ),
      inputDecorationTheme: InputDecorationTheme(
        filled: true,
        fillColor: surface,
        hintStyle: TextStyle(color: mutedForeground),
        labelStyle: TextStyle(color: secondaryForeground),
        border: OutlineInputBorder(
          borderRadius: BorderRadius.circular(999),
          borderSide: BorderSide(color: dark ? darkRuleStrong : ruleStrong),
        ),
        enabledBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(999),
          borderSide: BorderSide(color: dark ? darkRuleStrong : ruleStrong),
        ),
        focusedBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(999),
          borderSide: BorderSide(color: action, width: 1.5),
        ),
      ),
      filledButtonTheme: FilledButtonThemeData(
        style: FilledButton.styleFrom(
          backgroundColor: action,
          foregroundColor: dark ? darkPaper : paperRaised,
          minimumSize: const Size(48, 46),
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(12),
          ),
          textStyle: const TextStyle(fontWeight: FontWeight.w700),
        ),
      ),
      outlinedButtonTheme: OutlinedButtonThemeData(
        style: OutlinedButton.styleFrom(
          foregroundColor: foreground,
          side: BorderSide(color: dark ? darkRuleStrong : ruleStrong),
          minimumSize: const Size(44, 42),
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(12),
          ),
        ),
      ),
      textButtonTheme: TextButtonThemeData(
        style: TextButton.styleFrom(foregroundColor: actionStrong),
      ),
      progressIndicatorTheme: ProgressIndicatorThemeData(
        color: action,
        linearTrackColor: sunken,
      ),
    );
  }
}

String localized(String language, String english, String amharic) =>
    language == 'am' ? amharic : english;
