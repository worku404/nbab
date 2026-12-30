import 'dart:async';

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
              const SizedBox(width: 8),
            ],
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

class PlatformBottomNav extends StatelessWidget {
  const PlatformBottomNav({
    required this.selectedIndex,
    required this.onSelected,
    required this.language,
    required this.isDark,
    required this.onThemeChanged,
    required this.onLanguageChanged,
    this.isPro = false,
    this.isAdmin = false,
    this.onOpenBookmarks,
    this.onOpenPro,
    this.onOpenAdmin,
    super.key,
  });

  final int selectedIndex;
  final ValueChanged<int> onSelected;
  final String language;
  final bool isDark;
  final VoidCallback onThemeChanged;
  final ValueChanged<String> onLanguageChanged;
  final bool isPro;
  final bool isAdmin;
  final VoidCallback? onOpenBookmarks;
  final VoidCallback? onOpenPro;
  final VoidCallback? onOpenAdmin;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    return SafeArea(
      top: false,
      child: Padding(
        padding: const EdgeInsets.fromLTRB(12, 0, 12, 10),
        child: Stack(
          clipBehavior: Clip.none,
          alignment: Alignment.center,
          children: [
            Container(
              height: 62,
              padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 4),
              decoration: BoxDecoration(
                color: colors.surface,
                border: Border.all(color: colors.outline),
                borderRadius: BorderRadius.circular(999),
                boxShadow: [
                  BoxShadow(
                    color: Colors.black.withValues(alpha: 0.14),
                    blurRadius: 16,
                    offset: const Offset(0, 6),
                  ),
                ],
              ),
              child: Row(
                children: [
                  Expanded(
                    child: _BottomNavItem(
                      active: selectedIndex == 0,
                      outlineIcon: Icons.home_outlined,
                      filledIcon: Icons.home_rounded,
                      label: localized(language, 'Home', 'መነሻ'),
                      onTap: () => onSelected(0),
                    ),
                  ),
                  Expanded(
                    child: _BottomNavItem(
                      active: selectedIndex == 1,
                      outlineIcon: Icons.menu_book_outlined,
                      filledIcon: Icons.menu_book_rounded,
                      label: localized(language, 'Library', 'መጻሕፍት'),
                      onTap: () => onSelected(1),
                    ),
                  ),
                  const SizedBox(width: 62),
                  Expanded(
                    child: _BottomNavItem(
                      active: selectedIndex == 3,
                      outlineIcon: Icons.bar_chart_outlined,
                      filledIcon: Icons.bar_chart_rounded,
                      label: localized(language, 'Stats', 'ስታቲስቲክስ'),
                      onTap: () => onSelected(3),
                    ),
                  ),
                  Expanded(
                    child: _BottomNavMoreButton(
                      language: language,
                      isDark: isDark,
                      isPro: isPro,
                      isAdmin: isAdmin,
                      onThemeChanged: onThemeChanged,
                      onLanguageChanged: onLanguageChanged,
                      onOpenBookmarks: onOpenBookmarks,
                      onOpenPro: onOpenPro,
                      onOpenAdmin: onOpenAdmin,
                    ),
                  ),
                ],
              ),
            ),
            Positioned(
              top: -14,
              child: Material(
                color: colors.primary,
                shape: const CircleBorder(),
                elevation: 4,
                child: InkWell(
                  customBorder: const CircleBorder(),
                  onTap: () => onSelected(2),
                  child: SizedBox(
                    width: 54,
                    height: 54,
                    child: Icon(
                      Icons.add_rounded,
                      size: 28,
                      color: colors.onPrimary,
                    ),
                  ),
                ),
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
    required this.active,
    required this.outlineIcon,
    required this.filledIcon,
    required this.label,
    required this.onTap,
  });

  final bool active;
  final IconData outlineIcon;
  final IconData filledIcon;
  final String label;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final colors = Theme.of(context).colorScheme;
    final color = active ? colors.onSurface : colors.onSurfaceVariant;
    return Material(
      color: active ? colors.surfaceContainerHighest : Colors.transparent,
      borderRadius: BorderRadius.circular(999),
      child: InkWell(
        borderRadius: BorderRadius.circular(999),
        onTap: onTap,
        child: SizedBox(
          height: 52,
          child: Column(
            mainAxisAlignment: MainAxisAlignment.center,
            children: [
              Icon(active ? filledIcon : outlineIcon, size: 20, color: color),
              const SizedBox(height: 2),
              Text(
                label,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  color: color,
                  fontSize: 10.5,
                  fontWeight: active ? FontWeight.w600 : FontWeight.w500,
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

Future<void> showNebabProDialog(
  BuildContext context, {
  required String language,
  VoidCallback? onOpenPro,
}) => showDialog<void>(
  context: context,
  builder: (dialogContext) => AlertDialog(
    icon: const Icon(Icons.bookmark_rounded),
    title: Text(localized(language, 'Nebab Pro', 'ንባብ Pro')),
    content: Text(
      localized(
        language,
        'Unlock My Bookmarks, reading themes, fonts, and Pro tools with Nebab Pro.',
        'ዕልባቶችን እና ሌሎች የPro አገልግሎቶችን ለመክፈት Nebab Pro ይቀላቀሉ።',
      ),
    ),
    actions: [
      TextButton(
        onPressed: () => Navigator.of(dialogContext).pop(),
        child: Text(localized(language, 'Close', 'ዝጋ')),
      ),
      if (onOpenPro != null)
        FilledButton(
          onPressed: () {
            Navigator.of(dialogContext).pop();
            onOpenPro();
          },
          child: Text(
            localized(
              language,
              'Nebab Pro — Plans & Pricing',
              'ንባብ Pro — ዕቅዶች እና ዋጋ',
            ),
          ),
        ),
    ],
  ),
);

class _BottomNavMoreButton extends StatelessWidget {
  const _BottomNavMoreButton({
    required this.language,
    required this.isDark,
    required this.isPro,
    required this.isAdmin,
    required this.onThemeChanged,
    required this.onLanguageChanged,
    this.onOpenBookmarks,
    this.onOpenPro,
    this.onOpenAdmin,
  });

  final String language;
  final bool isDark;
  final bool isPro;
  final bool isAdmin;
  final VoidCallback onThemeChanged;
  final ValueChanged<String> onLanguageChanged;
  final VoidCallback? onOpenBookmarks;
  final VoidCallback? onOpenPro;
  final VoidCallback? onOpenAdmin;

  @override
  Widget build(BuildContext context) {
    final colors = Theme.of(context).colorScheme;
    return PopupMenuButton<String>(
      tooltip: localized(language, 'More', 'ተጨማሪ'),
      offset: const Offset(0, -196),
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(18)),
      onSelected: (value) {
        if (value == 'bookmarks') {
          if (isPro) {
            onOpenBookmarks?.call();
          } else {
            unawaited(
              showNebabProDialog(
                context,
                language: language,
                onOpenPro: onOpenPro,
              ),
            );
          }
        } else if (value == 'admin') {
          onOpenAdmin?.call();
        } else if (value == 'theme') {
          onThemeChanged();
        } else if (value == 'lang') {
          onLanguageChanged(language == 'en' ? 'am' : 'en');
        }
      },
      itemBuilder: (context) => [
        PopupMenuItem<String>(
          value: 'bookmarks',
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              const Icon(Icons.bookmark_outline_rounded, size: 20),
              if (!isPro) ...[
                const SizedBox(width: 8),
                Text(
                  'Pro',
                  style: TextStyle(
                    color: colors.primary,
                    fontSize: 11,
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ],
            ],
          ),
        ),
        if (isAdmin)
          const PopupMenuItem<String>(
            value: 'admin',
            child: Icon(Icons.admin_panel_settings_outlined, size: 20),
          ),
        PopupMenuItem<String>(
          value: 'theme',
          child: Icon(
            isDark ? Icons.light_mode_outlined : Icons.dark_mode_outlined,
            size: 20,
          ),
        ),
        PopupMenuItem<String>(
          value: 'lang',
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              const Icon(Icons.language_rounded, size: 20),
              const SizedBox(width: 6),
              Text(
                language == 'en' ? 'EN' : 'አማ',
                style: const TextStyle(
                  fontSize: 11,
                  fontWeight: FontWeight.w700,
                ),
              ),
            ],
          ),
        ),
      ],
      child: SizedBox(
        height: 52,
        child: Column(
          mainAxisAlignment: MainAxisAlignment.center,
          children: [
            Icon(
              Icons.more_horiz_rounded,
              size: 20,
              color: colors.onSurfaceVariant,
            ),
            const SizedBox(height: 2),
            Text(
              localized(language, 'More', 'ተጨማሪ'),
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(
                color: colors.onSurfaceVariant,
                fontSize: 10.5,
                fontWeight: FontWeight.w500,
              ),
            ),
          ],
        ),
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
