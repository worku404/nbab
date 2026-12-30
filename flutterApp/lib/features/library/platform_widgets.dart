import 'package:material_ui/material_ui.dart';
import 'package:url_launcher/url_launcher.dart';

import '../../app/app_theme.dart';

String _truncateAccountName(String? accountName) {
  final name = accountName?.trim() ?? '';
  final codePoints = name.runes;
  if (codePoints.length <= 5) return name;
  return '${String.fromCharCodes(codePoints.take(5))}...';
}

class PlatformHeader extends StatelessWidget {
  const PlatformHeader({
    required this.language,
    required this.onLanguageChanged,
    required this.isDark,
    required this.onThemeChanged,
    required this.accountName,
    required this.onOpenPro,
    this.isPro = false,
    required this.onSignIn,
    required this.onSignOut,
    super.key,
  });

  final String language;
  final ValueChanged<String> onLanguageChanged;
  final bool isDark;
  final VoidCallback onThemeChanged;
  final String? accountName;
  final VoidCallback onOpenPro;
  final bool isPro;
  final VoidCallback onSignIn;
  final VoidCallback onSignOut;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final border = colors.outline;
    final selected = colors.onSurface;
    final displayName = _truncateAccountName(accountName);

    return SafeArea(
      bottom: false,
      child: Container(
        height: 58,
        padding: const EdgeInsets.symmetric(horizontal: 14),
        decoration: BoxDecoration(
          color: theme.scaffoldBackgroundColor,
          border: Border(bottom: BorderSide(color: border)),
        ),
        child: Row(
          children: [
            Container(
              width: 30,
              height: 30,
              decoration: BoxDecoration(
                color: const Color(0xFF293F99),
                borderRadius: BorderRadius.circular(8),
              ),
              child: const Icon(
                Icons.menu_book_rounded,
                size: 19,
                color: Colors.white,
              ),
            ),
            if (MediaQuery.sizeOf(context).width >= 365) ...[
              const SizedBox(width: 8),
              Text(
                localized(language, 'Nebab', 'ንባብ'),
                style: theme.textTheme.titleMedium?.copyWith(
                  fontSize: 18,
                  fontWeight: FontWeight.w700,
                  letterSpacing: -0.3,
                ),
              ),
            ],
            const Spacer(),
            if (!isPro) ...[
              FilledButton.tonal(
                onPressed: onOpenPro,
                style: FilledButton.styleFrom(
                  minimumSize: const Size(54, 38),
                  padding: const EdgeInsets.symmetric(horizontal: 14),
                  textStyle: const TextStyle(
                    fontWeight: FontWeight.w800,
                    letterSpacing: 0.2,
                  ),
                ),
                child: const Text('Pro'),
              ),
              const SizedBox(width: 4),
            ],
            _LanguageSelector(language: language, onChanged: onLanguageChanged),
            const SizedBox(width: 8),
            PopupMenuButton<String>(
              tooltip: displayName.isEmpty
                  ? localized(language, 'Sign in', 'ግባ')
                  : displayName,
              onSelected: (value) {
                if (value == 'theme') onThemeChanged();
                if (value == 'signin') onSignIn();
                if (value == 'signout') onSignOut();
              },
              itemBuilder: (context) => [
                PopupMenuItem<String>(
                  enabled: false,
                  value: 'account',
                  child: Text(
                    displayName.isEmpty
                        ? localized(
                            language,
                            'Browsing as guest',
                            'እንደ እንግዳ ይቃኙ',
                          )
                        : displayName,
                  ),
                ),
                PopupMenuItem<String>(
                  value: 'theme',
                  child: Row(
                    children: [
                      Icon(
                        isDark
                            ? Icons.light_mode_outlined
                            : Icons.dark_mode_outlined,
                        size: 20,
                      ),
                      const SizedBox(width: 12),
                      Text(
                        localized(
                          language,
                          isDark ? 'Light mode' : 'Dark mode',
                          isDark ? 'ብርሃን ሁነታ' : 'ጨለማ ሁነታ',
                        ),
                      ),
                    ],
                  ),
                ),
                PopupMenuItem<String>(
                  value: displayName.isEmpty ? 'signin' : 'signout',
                  child: Text(
                    displayName.isEmpty
                        ? localized(language, 'Sign in', 'ግባ')
                        : localized(language, 'Sign out', 'ውጣ'),
                  ),
                ),
              ],
              child: Container(
                constraints: BoxConstraints(
                  maxWidth: MediaQuery.sizeOf(context).width < 380 ? 78 : 112,
                  minHeight: 40,
                ),
                padding: const EdgeInsets.symmetric(horizontal: 12),
                decoration: BoxDecoration(
                  color: colors.surface,
                  border: Border.all(color: border),
                  borderRadius: BorderRadius.circular(999),
                ),
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Flexible(
                      child: Text(
                        displayName.isEmpty
                            ? localized(language, 'Sign in', 'ግባ')
                            : displayName,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: theme.textTheme.bodyMedium?.copyWith(
                          color: selected,
                          fontWeight: FontWeight.w600,
                          fontSize: 13,
                        ),
                      ),
                    ),
                    const SizedBox(width: 4),
                    Icon(Icons.keyboard_arrow_down, size: 18, color: selected),
                  ],
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _LanguageSelector extends StatelessWidget {
  const _LanguageSelector({required this.language, required this.onChanged});

  final String language;
  final ValueChanged<String> onChanged;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    return Container(
      height: 40,
      padding: const EdgeInsets.all(3),
      decoration: BoxDecoration(
        color: colors.surface,
        border: Border.all(color: colors.outline),
        borderRadius: BorderRadius.circular(999),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          _languageOption(context, 'am', 'አማ'),
          _languageOption(context, 'en', 'EN'),
        ],
      ),
    );
  }

  Widget _languageOption(BuildContext context, String value, String label) {
    final theme = Theme.of(context);
    final selected = value == language;
    final colors = theme.colorScheme;
    return InkWell(
      borderRadius: BorderRadius.circular(999),
      splashFactory: InkRipple.splashFactory,
      onTap: () => onChanged(value),
      child: AnimatedContainer(
        duration: const Duration(milliseconds: 180),
        curve: Curves.easeOutCubic,
        constraints: const BoxConstraints(minWidth: 34, minHeight: 32),
        padding: const EdgeInsets.symmetric(horizontal: 10),
        alignment: Alignment.center,
        decoration: BoxDecoration(
          color: selected ? colors.onSurface : Colors.transparent,
          borderRadius: BorderRadius.circular(999),
          border: Border.all(
            color: selected ? colors.onSurface : Colors.transparent,
          ),
        ),
        child: AnimatedDefaultTextStyle(
          duration: const Duration(milliseconds: 160),
          curve: Curves.easeOutCubic,
          style: (theme.textTheme.labelMedium ?? const TextStyle()).copyWith(
            color: selected ? colors.surface : colors.onSurfaceVariant,
            fontWeight: selected ? FontWeight.w600 : FontWeight.w500,
            fontSize: 12,
          ),
          child: Text(label),
        ),
      ),
    );
  }
}

class PlatformBottomNav extends StatelessWidget {
  const PlatformBottomNav({
    required this.selectedIndex,
    required this.onSelected,
    required this.language,
    super.key,
  });

  final int selectedIndex;
  final ValueChanged<int> onSelected;
  final String language;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final items = [
      (Icons.home_outlined, Icons.home_filled, 'Home', 'መነሻ'),
      (Icons.menu_book_outlined, Icons.menu_book, 'Books', 'መጻሕፍት'),
      (Icons.cloud_upload_outlined, Icons.cloud_upload, 'Upload', 'ጫን'),
    ];
    return SafeArea(
      top: false,
      child: Container(
        height: 62,
        decoration: BoxDecoration(
          color: colors.surface.withValues(alpha: 0.97),
          border: Border(top: BorderSide(color: colors.outline)),
        ),
        child: Row(
          children: [
            for (var index = 0; index < items.length; index++)
              Expanded(
                child: _BottomNavItem(
                  index: index,
                  selectedIndex: selectedIndex,
                  item: items[index],
                  language: language,
                  onSelected: onSelected,
                ),
              ),
          ],
        ),
      ),
    );
  }
}

class _BottomNavItem extends StatelessWidget {
  const _BottomNavItem({
    required this.index,
    required this.selectedIndex,
    required this.item,
    required this.language,
    required this.onSelected,
  });

  final int index;
  final int selectedIndex;
  final (IconData, IconData, String, String) item;
  final String language;
  final ValueChanged<int> onSelected;

  @override
  Widget build(BuildContext context) {
    final active = index == selectedIndex;
    final colors = Theme.of(context).colorScheme;
    final color = active ? colors.primary : colors.onSurfaceVariant;
    return InkWell(
      splashFactory: InkRipple.splashFactory,
      highlightColor: colors.primary.withValues(alpha: 0.06),
      onTap: () => onSelected(index),
      child: Stack(
        alignment: Alignment.topCenter,
        children: [
          AnimatedContainer(
            duration: const Duration(milliseconds: 200),
            curve: Curves.easeOutCubic,
            width: active ? 28 : 0,
            height: 3,
            decoration: BoxDecoration(
              color: active ? colors.primary : Colors.transparent,
              borderRadius: const BorderRadius.vertical(
                bottom: Radius.circular(3),
              ),
            ),
          ),
          Padding(
            padding: const EdgeInsets.only(top: 8, bottom: 4),
            child: Column(
              mainAxisAlignment: MainAxisAlignment.center,
              children: [
                AnimatedScale(
                  scale: active ? 1.05 : 1.0,
                  duration: const Duration(milliseconds: 160),
                  curve: Curves.easeOutCubic,
                  child: Icon(
                    active ? item.$2 : item.$1,
                    size: 21,
                    color: color,
                  ),
                ),
                const SizedBox(height: 2),
                AnimatedDefaultTextStyle(
                  duration: const Duration(milliseconds: 160),
                  curve: Curves.easeOutCubic,
                  style: TextStyle(
                    color: color,
                    fontSize: 11,
                    fontWeight: active ? FontWeight.w600 : FontWeight.w500,
                  ),
                  child: Text(localized(language, item.$3, item.$4)),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

class PlatformFooter extends StatelessWidget {
  const PlatformFooter({
    required this.onBooks,
    required this.language,
    super.key,
  });

  final VoidCallback onBooks;
  final String language;

  @override
  Widget build(BuildContext context) {
    final colors = Theme.of(context).colorScheme;
    final labelStyle = Theme.of(context).textTheme.labelMedium
        ?.copyWith(fontSize: 11);
    return Container(
      margin: const EdgeInsets.only(top: 34),
      padding: const EdgeInsets.symmetric(vertical: 18),
      decoration: BoxDecoration(
        border: Border(top: BorderSide(color: colors.outline)),
      ),
      child: Row(
        children: [
          InkWell(
            borderRadius: BorderRadius.circular(6),
            onTap: () =>
                launchUrl(Uri.parse('https://workuwondoson.vercel.app')),
            child: Padding(
              padding: const EdgeInsets.symmetric(vertical: 8),
              child: Text('@worku404', style: labelStyle),
            ),
          ),
          const Spacer(),
          TextButton(
            onPressed: onBooks,
            style: TextButton.styleFrom(
              foregroundColor: colors.onSurfaceVariant,
              padding: const EdgeInsets.symmetric(horizontal: 8),
              minimumSize: const Size(32, 38),
            ),
            child: Text(localized(language, 'All books', 'ሁሉም መጻሕፍት')),
          ),
          TextButton(
            onPressed: () async {
              await launchUrl(Uri.parse('https://github.com/worku404'));
            },
            style: TextButton.styleFrom(
              foregroundColor: colors.onSurfaceVariant,
              padding: const EdgeInsets.symmetric(horizontal: 8),
              minimumSize: const Size(32, 38),
            ),
            child: const Text('GitHub'),
          ),
          TextButton(
            onPressed: () async {
              await launchUrl(Uri.parse('https://t.me/worku404'));
            },
            style: TextButton.styleFrom(
              foregroundColor: colors.onSurfaceVariant,
              padding: const EdgeInsets.symmetric(horizontal: 8),
              minimumSize: const Size(32, 38),
            ),
            child: const Text('Telegram'),
          ),
        ],
      ),
    );
  }
}
