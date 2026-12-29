import 'package:material_ui/material_ui.dart';

class _ButtonStyleSet {
  const _ButtonStyleSet({
    required this.filled,
    required this.outlined,
    required this.text,
    required this.icon,
    required this.elevated,
  });

  final FilledButtonThemeData filled;
  final OutlinedButtonThemeData outlined;
  final TextButtonThemeData text;
  final IconButtonThemeData icon;
  final ElevatedButtonThemeData elevated;

  static _ButtonStyleSet build({
    required Color primary,
    required Color primaryStrong,
    required Color onPrimary,
    required Color surface,
    required Color sunken,
    required Color ink,
    required Color inkMuted,
    required Color border,
    required Color borderStrong,
    required bool dark,
  }) {
    const duration = Duration(milliseconds: 160);
    final radius = RoundedRectangleBorder(
      borderRadius: BorderRadius.circular(12),
    );
    final disabledBg = sunken;
    final disabledFg = inkMuted.withValues(alpha: 0.65);

    final filledStyle = ButtonStyle(
      animationDuration: duration,
      splashFactory: InkRipple.splashFactory,
      minimumSize: const WidgetStatePropertyAll(Size(48, 46)),
      padding: const WidgetStatePropertyAll(
        EdgeInsets.symmetric(horizontal: 18, vertical: 12),
      ),
      shape: WidgetStatePropertyAll(radius),
      elevation: const WidgetStatePropertyAll(0),
      shadowColor: const WidgetStatePropertyAll(Colors.transparent),
      textStyle: const WidgetStatePropertyAll(
        TextStyle(fontWeight: FontWeight.w600, fontSize: 14, letterSpacing: 0.1),
      ),
      backgroundColor: WidgetStateProperty.resolveWith((states) {
        if (states.contains(WidgetState.disabled)) return disabledBg;
        if (states.contains(WidgetState.pressed)) return primaryStrong;
        if (states.contains(WidgetState.hovered)) {
          return Color.lerp(primary, primaryStrong, 0.45)!;
        }
        return primary;
      }),
      foregroundColor: WidgetStateProperty.resolveWith((states) {
        if (states.contains(WidgetState.disabled)) return disabledFg;
        return onPrimary;
      }),
      overlayColor: WidgetStateProperty.resolveWith((states) {
        if (states.contains(WidgetState.pressed)) {
          return onPrimary.withValues(alpha: 0.14);
        }
        if (states.contains(WidgetState.hovered) ||
            states.contains(WidgetState.focused)) {
          return onPrimary.withValues(alpha: 0.08);
        }
        return Colors.transparent;
      }),
      side: WidgetStateProperty.resolveWith((states) {
        if (states.contains(WidgetState.disabled)) {
          return BorderSide(color: border);
        }
        if (states.contains(WidgetState.focused)) {
          return BorderSide(color: ink.withValues(alpha: 0.5), width: 1.5);
        }
        return BorderSide.none;
      }),
    );

    final outlinedStyle = ButtonStyle(
      animationDuration: duration,
      splashFactory: InkRipple.splashFactory,
      minimumSize: const WidgetStatePropertyAll(Size(44, 44)),
      padding: const WidgetStatePropertyAll(
        EdgeInsets.symmetric(horizontal: 16, vertical: 10),
      ),
      shape: WidgetStatePropertyAll(radius),
      elevation: const WidgetStatePropertyAll(0),
      textStyle: const WidgetStatePropertyAll(
        TextStyle(fontWeight: FontWeight.w600, fontSize: 14),
      ),
      backgroundColor: WidgetStateProperty.resolveWith((states) {
        if (states.contains(WidgetState.disabled)) {
          return surface.withValues(alpha: 0.55);
        }
        if (states.contains(WidgetState.pressed)) return sunken;
        if (states.contains(WidgetState.hovered)) {
          return Color.lerp(surface, sunken, 0.55)!;
        }
        return surface;
      }),
      foregroundColor: WidgetStateProperty.resolveWith((states) {
        if (states.contains(WidgetState.disabled)) return disabledFg;
        if (states.contains(WidgetState.pressed)) return primaryStrong;
        return ink;
      }),
      overlayColor: WidgetStateProperty.resolveWith((states) {
        if (states.contains(WidgetState.pressed)) {
          return ink.withValues(alpha: dark ? 0.1 : 0.06);
        }
        if (states.contains(WidgetState.hovered) ||
            states.contains(WidgetState.focused)) {
          return ink.withValues(alpha: dark ? 0.06 : 0.04);
        }
        return Colors.transparent;
      }),
      side: WidgetStateProperty.resolveWith((states) {
        if (states.contains(WidgetState.disabled)) {
          return BorderSide(color: border.withValues(alpha: 0.7));
        }
        if (states.contains(WidgetState.pressed) ||
            states.contains(WidgetState.focused)) {
          return BorderSide(color: primary, width: 1.25);
        }
        if (states.contains(WidgetState.hovered)) {
          return BorderSide(color: ink.withValues(alpha: 0.35));
        }
        return BorderSide(color: borderStrong);
      }),
    );

    final textStyle = ButtonStyle(
      animationDuration: duration,
      splashFactory: InkRipple.splashFactory,
      shape: WidgetStatePropertyAll(
        RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
      ),
      textStyle: const WidgetStatePropertyAll(
        TextStyle(fontWeight: FontWeight.w600, fontSize: 13.5),
      ),
      foregroundColor: WidgetStateProperty.resolveWith((states) {
        if (states.contains(WidgetState.disabled)) return disabledFg;
        if (states.contains(WidgetState.pressed)) return primaryStrong;
        return primaryStrong;
      }),
      backgroundColor: WidgetStateProperty.resolveWith((states) {
        if (states.contains(WidgetState.pressed)) {
          return primary.withValues(alpha: dark ? 0.16 : 0.1);
        }
        if (states.contains(WidgetState.hovered)) {
          return primary.withValues(alpha: dark ? 0.1 : 0.06);
        }
        return Colors.transparent;
      }),
      overlayColor: const WidgetStatePropertyAll(Colors.transparent),
    );

    final iconStyle = ButtonStyle(
      animationDuration: duration,
      splashFactory: InkRipple.splashFactory,
      shape: WidgetStatePropertyAll(
        RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
      ),
      backgroundColor: WidgetStateProperty.resolveWith((states) {
        if (states.contains(WidgetState.pressed)) {
          return ink.withValues(alpha: dark ? 0.12 : 0.08);
        }
        if (states.contains(WidgetState.hovered)) {
          return ink.withValues(alpha: dark ? 0.07 : 0.045);
        }
        return Colors.transparent;
      }),
      foregroundColor: WidgetStateProperty.resolveWith((states) {
        if (states.contains(WidgetState.disabled)) return disabledFg;
        if (states.contains(WidgetState.pressed)) return primary;
        return ink;
      }),
      overlayColor: const WidgetStatePropertyAll(Colors.transparent),
    );

    return _ButtonStyleSet(
      filled: FilledButtonThemeData(style: filledStyle),
      outlined: OutlinedButtonThemeData(style: outlinedStyle),
      text: TextButtonThemeData(style: textStyle),
      icon: IconButtonThemeData(style: iconStyle),
      elevated: ElevatedButtonThemeData(style: filledStyle),
    );
  }
}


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
    final buttons = _ButtonStyleSet.build(
      primary: action,
      primaryStrong: actionStrong,
      onPrimary: dark ? darkPaper : paperRaised,
      surface: surface,
      sunken: sunken,
      ink: foreground,
      inkMuted: mutedForeground,
      border: border,
      borderStrong: dark ? darkRuleStrong : ruleStrong,
      dark: dark,
    );
    final scheme = ColorScheme(
      brightness: dark ? Brightness.dark : Brightness.light,
      primary: action,
      onPrimary: dark ? darkPaper : paperRaised,
      secondary: dark ? darkGilt : sage,
      onSecondary: dark ? darkPaper : paperRaised,
      error: dark ? const Color(0xFFF97A70) : const Color(0xFFB3261E),
      onError: Colors.white,
      errorContainer: dark ? const Color(0xFF4B211C) : const Color(0xFFFCE8E6),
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
      filledButtonTheme: buttons.filled,
      outlinedButtonTheme: buttons.outlined,
      textButtonTheme: buttons.text,
      iconButtonTheme: buttons.icon,
      elevatedButtonTheme: buttons.elevated,
      progressIndicatorTheme: ProgressIndicatorThemeData(
        color: action,
        linearTrackColor: sunken,
      ),
    );
  }
}

String localized(String language, String english, String amharic) =>
    language == 'am' ? amharic : english;

class ReaderPalette {
  const ReaderPalette({
    required this.brightness,
    required this.paper,
    required this.raised,
    required this.sunk,
    required this.ink,
    required this.inkSoft,
    required this.inkFaint,
    required this.heading,
    required this.inkBold,
    required this.inkItalic,
    required this.quoteBackground,
    required this.quoteText,
    required this.quoteRule,
    required this.codeInk,
    required this.codeBorder,
    required this.rule,
    required this.ruleStrong,
    required this.accent,
    required this.accentStrong,
    required this.onAccent,
    required this.secondary,
    required this.gilt,
    required this.link,
    required this.codeBackground,
  });

  final Brightness brightness;
  final Color paper;
  final Color raised;
  final Color sunk;
  final Color ink;
  final Color inkSoft;
  final Color inkFaint;
  final Color heading;
  final Color inkBold;
  final Color inkItalic;
  final Color quoteBackground;
  final Color quoteText;
  final Color quoteRule;
  final Color codeInk;
  final Color codeBorder;
  final Color rule;
  final Color ruleStrong;
  final Color accent;
  final Color accentStrong;
  final Color onAccent;
  final Color secondary;
  final Color gilt;
  final Color link;
  final Color codeBackground;

  ColorScheme get colorScheme => ColorScheme(
    brightness: brightness,
    primary: accent,
    onPrimary: onAccent,
    secondary: secondary,
    onSecondary: paper,
    tertiary: gilt,
    onTertiary: onAccent,
    error: const Color(0xFFF97A70),
    onError: const Color(0xFF180B08),
    surface: raised,
    onSurface: ink,
    onSurfaceVariant: inkSoft,
    surfaceContainerLowest: paper,
    surfaceContainerLow: raised,
    surfaceContainer: raised,
    surfaceContainerHigh: sunk,
    surfaceContainerHighest: sunk,
    outline: rule,
    shadow: Colors.black,
    inverseSurface: ink,
    onInverseSurface: paper,
    inversePrimary: accentStrong,
    surfaceTint: accent,
  );

  ThemeData get themeData {
    final scheme = colorScheme;
    final base = brightness == Brightness.dark ? AppTheme.dark : AppTheme.light;
    final buttons = _ButtonStyleSet.build(
      primary: accent,
      primaryStrong: accentStrong,
      onPrimary: onAccent,
      surface: raised,
      sunken: sunk,
      ink: ink,
      inkMuted: inkFaint,
      border: rule,
      borderStrong: ruleStrong,
      dark: brightness == Brightness.dark,
    );
    return base.copyWith(
      brightness: brightness,
      colorScheme: scheme,
      scaffoldBackgroundColor: paper,
      dividerColor: rule,
      textTheme: TextTheme(
        bodyLarge: TextStyle(color: ink, height: 1.55),
        bodyMedium: TextStyle(color: inkSoft, height: 1.5),
        bodySmall: TextStyle(color: inkSoft, height: 1.45),
        labelMedium: TextStyle(color: inkFaint),
        titleLarge: TextStyle(
          color: heading,
          fontFamily: 'serif',
          fontWeight: FontWeight.w600,
        ),
        titleMedium: TextStyle(
          color: heading,
          fontFamily: 'serif',
          fontWeight: FontWeight.w600,
        ),
        headlineSmall: TextStyle(
          color: heading,
          fontFamily: 'serif',
          fontWeight: FontWeight.w500,
        ),
      ),
      cardTheme: CardThemeData(
        color: raised,
        elevation: 0,
        margin: EdgeInsets.zero,
        shape: RoundedRectangleBorder(
          side: BorderSide(color: rule),
          borderRadius: BorderRadius.circular(16),
        ),
      ),
      filledButtonTheme: buttons.filled,
      outlinedButtonTheme: buttons.outlined,
      textButtonTheme: buttons.text,
      iconButtonTheme: buttons.icon,
      elevatedButtonTheme: buttons.elevated,
    );
  }
}

class ReaderThemes {
  static const light = ReaderPalette(
    brightness: Brightness.light,
    paper: Color(0xFFF7F3EB),
    raised: Color(0xFFFFFCF7),
    sunk: Color(0xFFECE4D5),
    ink: Color(0xFF1E1915),
    inkSoft: Color(0xFF4F453B),
    inkFaint: Color(0xFF7B6E60),
    heading: Color(0xFF38251C),
    inkBold: Color(0xFF241A14),
    inkItalic: Color(0xFF60483B),
    quoteBackground: Color(0xFFFFFCF7),
    quoteText: Color(0xFF4F453B),
    quoteRule: Color(0xFFDFD5C5),
    codeInk: Color(0xFF1E1915),
    codeBorder: Color(0xFFDFD5C5),
    rule: Color(0xFFDFD5C5),
    ruleStrong: Color(0xFFC6B9A3),
    accent: Color(0xFFB53D24),
    accentStrong: Color(0xFF922D18),
    onAccent: Color(0xFFFFFDF9),
    secondary: Color(0xFF2C6E49),
    gilt: Color(0xFF8A6518),
    link: Color(0xFFB53D24),
    codeBackground: Color(0xFFFFFCF7),
  );

  static const dark = ReaderPalette(
    brightness: Brightness.dark,
    paper: Color(0xFF14110F),
    raised: Color(0xFF1C1815),
    sunk: Color(0xFF26201C),
    ink: Color(0xFFE4DDD0),
    inkSoft: Color(0xFFC4B9AA),
    inkFaint: Color(0xFF9A8F80),
    heading: Color(0xFFEBCFAE),
    inkBold: Color(0xFFF2E9DA),
    inkItalic: Color(0xFFD9C1A7),
    quoteBackground: Color(0xFF1C1815),
    quoteText: Color(0xFFC4B9AA),
    quoteRule: Color(0xFF2E2721),
    codeInk: Color(0xFFF3EBDD),
    codeBorder: Color(0xFF46362B),
    rule: Color(0xFF2E2721),
    ruleStrong: Color(0xFF433930),
    accent: Color(0xFFE46B4F),
    accentStrong: Color(0xFFF08268),
    onAccent: Color(0xFF180B08),
    secondary: Color(0xFF6EC494),
    gilt: Color(0xFFDFB35B),
    link: Color(0xFFF08B70),
    codeBackground: Color(0xFF211A16),
  );

  static const twilight = ReaderPalette(
    brightness: Brightness.dark,
    paper: Color(0xFF171925),
    raised: Color(0xFF1E202B),
    sunk: Color(0xFF282B39),
    ink: Color(0xFFDEDBE9),
    inkSoft: Color(0xFFC8C5D4),
    inkFaint: Color(0xFFD6D4DE),
    heading: Color(0xFFECE3CC),
    inkBold: Color(0xFFECE3CC),
    inkItalic: Color(0xFFD8D1E8),
    quoteBackground: Color(0xFF463458),
    quoteText: Color(0xFFDEDBE9),
    quoteRule: Color(0xFF45485A),
    codeInk: Color(0xFFDEDBE9),
    codeBorder: Color(0xFF484B5C),
    rule: Color(0xFF383B4A),
    ruleStrong: Color(0xFF5B5E70),
    accent: Color(0xFFB6A8E8),
    accentStrong: Color(0xFFC5B8F0),
    onAccent: Color(0xFF211E31),
    secondary: Color(0xFF92C6A1),
    gilt: Color(0xFFB6A8E8),
    link: Color(0xFFC8B9F0),
    codeBackground: Color(0xFF202330),
  );

  static const aurora = ReaderPalette(
    brightness: Brightness.dark,
    paper: Color(0xFF0B1220),
    raised: Color(0xFF121B2D),
    sunk: Color(0xFF18243A),
    ink: Color(0xFFDCE8F2),
    inkSoft: Color(0xFFBCCCD9),
    inkFaint: Color(0xFFCEDBE6),
    heading: Color(0xFFE8F6F5),
    inkBold: Color(0xFFEDF8F7),
    inkItalic: Color(0xFFC5E0F0),
    quoteBackground: Color(0xFF152E3D),
    quoteText: Color(0xFFDCE8F2),
    quoteRule: Color(0xFF2A4D61),
    codeInk: Color(0xFFDCE8F2),
    codeBorder: Color(0xFF2E425E),
    rule: Color(0xFF24344D),
    ruleStrong: Color(0xFF3B5273),
    accent: Color(0xFF5EEAD4),
    accentStrong: Color(0xFF7CF3E0),
    onAccent: Color(0xFF072126),
    secondary: Color(0xFF6EE7B7),
    gilt: Color(0xFF7DD3FC),
    link: Color(0xFF7DD3FC),
    codeBackground: Color(0xFF131E30),
  );

  static const ember = ReaderPalette(
    brightness: Brightness.dark,
    paper: Color(0xFF170F16),
    raised: Color(0xFF21161F),
    sunk: Color(0xFF2C1D28),
    ink: Color(0xFFEFE2DC),
    inkSoft: Color(0xFFD6C3BC),
    inkFaint: Color(0xFFE2D3CD),
    heading: Color(0xFFFCE9CC),
    inkBold: Color(0xFFFCE9CC),
    inkItalic: Color(0xFFECD4CB),
    quoteBackground: Color(0xFF3D1E2B),
    quoteText: Color(0xFFF2E5DF),
    quoteRule: Color(0xFF6E3649),
    codeInk: Color(0xFFEFE2DC),
    codeBorder: Color(0xFF543646),
    rule: Color(0xFF422B38),
    ruleStrong: Color(0xFF664354),
    accent: Color(0xFFF7A96C),
    accentStrong: Color(0xFFFBBE8A),
    onAccent: Color(0xFF29130C),
    secondary: Color(0xFF98C9A3),
    gilt: Color(0xFFF5C26B),
    link: Color(0xFFFAB57A),
    codeBackground: Color(0xFF241721),
  );

  static const camellia = ReaderPalette(
    brightness: Brightness.light,
    paper: Color(0xFFFAF7F2),
    raised: Color(0xFFFFFFFF),
    sunk: Color(0xFFF0EAE1),
    ink: Color(0xFF26232B),
    inkSoft: Color(0xFF4C4654),
    inkFaint: Color(0xFF6E6677),
    heading: Color(0xFF1D1924),
    inkBold: Color(0xFF1D1924),
    inkItalic: Color(0xFF3E3547),
    quoteBackground: Color(0xFFF7ECE9),
    quoteText: Color(0xFF342B33),
    quoteRule: Color(0xFFE09AA3),
    codeInk: Color(0xFF26232B),
    codeBorder: Color(0xFFD8CEC0),
    rule: Color(0xFFDFD6CA),
    ruleStrong: Color(0xFFC5B8A8),
    accent: Color(0xFF4F6EC4),
    accentStrong: Color(0xFF3E5BB0),
    onAccent: Color(0xFFFFFFFF),
    secondary: Color(0xFF3D8469),
    gilt: Color(0xFFC85E70),
    link: Color(0xFF3E5BB0),
    codeBackground: Color(0xFFF2ECE3),
  );

  static const midnight = ReaderPalette(
    brightness: Brightness.dark,
    paper: Color(0xFF050914),
    raised: Color(0xFF0D1424),
    sunk: Color(0xFF141E34),
    ink: Color(0xFFDCE6F2),
    inkSoft: Color(0xFFBBC9DF),
    inkFaint: Color(0xFFB6C4DF),
    heading: Color(0xFFE8EDFF),
    inkBold: Color(0xFFEDF3FF),
    inkItalic: Color(0xFFC7D4EF),
    quoteBackground: Color(0xFF111C35),
    quoteText: Color(0xFFDCE6F2),
    quoteRule: Color(0xFF334A7C),
    codeInk: Color(0xFFDCE6F2),
    codeBorder: Color(0xFF2C3B5E),
    rule: Color(0xFF26334F),
    ruleStrong: Color(0xFF40527A),
    accent: Color(0xFF8EA9FF),
    accentStrong: Color(0xFFA8BCFF),
    onAccent: Color(0xFF0A1023),
    secondary: Color(0xFF7DD8C6),
    gilt: Color(0xFFA5B4FC),
    link: Color(0xFFA6BCFF),
    codeBackground: Color(0xFF0B1221),
  );

  static ReaderPalette of(String theme) => switch (theme) {
    'dark' => dark,
    'twilight' => twilight,
    'aurora' => aurora,
    'ember' => ember,
    'camellia' => camellia,
    'midnight' => midnight,
    _ => light,
  };

  static ThemeData themeData(String theme) => of(theme).themeData;

  static String? backgroundAsset(String theme, {required bool landscape}) {
    const themesWithBackground = {
      'twilight',
      'aurora',
      'ember',
      'camellia',
      'midnight',
    };
    if (!themesWithBackground.contains(theme)) return null;
    final variant = landscape ? 'desktop' : 'mobile';
    return 'assets/reader_themes/$theme-$variant.svg';
  }
}
