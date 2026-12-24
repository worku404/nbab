import 'package:material_ui/material_ui.dart';

import '../../core/api/mobile_api_client.dart';
import '../../core/storage/local_database.dart';
import 'book_cover.dart';

String localizedBookText(
  Map<String, dynamic> book,
  String field,
  String language,
) {
  final preferred = (book['${field}_$language'] as String? ?? '').trim();
  if (preferred.isNotEmpty) return preferred;
  final fallback = (book['${field}_en'] as String? ?? '').trim();
  if (fallback.isNotEmpty) return fallback;
  return (book['${field}_am'] as String? ?? '').trim();
}

String bookReadingTime(Map<String, dynamic> book, String language) {
  final value = book['read_time_$language'] ?? book['read_time_en'];
  if (value is String && value.trim().isNotEmpty) return value.trim();
  final seconds = book['total_seconds_$language'] ?? book['total_seconds_en'];
  if (seconds is! num || seconds <= 0) return '—';
  final minutes = (seconds / 60).round();
  final hours = minutes ~/ 60;
  final remaining = minutes % 60;
  if (hours == 0) return '$remaining min';
  return '$hours h ${remaining.toString().padLeft(2, '0')} min';
}

class BookCard extends StatefulWidget {
  const BookCard({
    required this.api,
    required this.database,
    required this.accountId,
    required this.book,
    required this.language,
    required this.onTap,
    super.key,
  });

  final MobileApiClient api;
  final LocalDatabase database;
  final String accountId;
  final Map<String, dynamic> book;
  final String language;
  final VoidCallback onTap;

  @override
  State<BookCard> createState() => _BookCardState();
}

class _BookCardState extends State<BookCard> {
  bool _pressed = false;

  void _setPressed(bool value) {
    if (_pressed == value) return;
    setState(() => _pressed = value);
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final book = widget.book;
    final language = widget.language;
    final slug = book['slug'] as String? ?? '';
    final title = localizedBookText(book, 'title', language);
    final author = localizedBookText(book, 'author', language);
    final progress = (book['progress_percent'] as num?)?.round() ?? 0;
    final likes = (book['likes_count'] as num?)?.toInt() ?? 0;
    final readers = (book['enrolled_count'] as num?)?.toInt() ?? 0;
    final downloaded = book['is_downloaded'] == true;
    final coverUrl = book['cover_thumb_url'] as String? ??
        book['cover_url'] as String?;

    return AnimatedScale(
      scale: _pressed ? 0.985 : 1.0,
      duration: const Duration(milliseconds: 130),
      curve: Curves.easeOutCubic,
      child: Material(
        color: colors.surface,
        borderRadius: BorderRadius.circular(16),
        child: InkWell(
          borderRadius: BorderRadius.circular(16),
          splashFactory: InkRipple.splashFactory,
          highlightColor: colors.onSurface.withValues(alpha: 0.03),
          onHighlightChanged: _setPressed,
          onTap: widget.onTap,
          child: AnimatedContainer(
            duration: const Duration(milliseconds: 150),
            curve: Curves.easeOutCubic,
            decoration: BoxDecoration(
              border: Border.all(
                color: _pressed
                    ? colors.primary.withValues(alpha: 0.45)
                    : colors.outline,
              ),
              borderRadius: BorderRadius.circular(16),
              boxShadow: [
                BoxShadow(
                  color: colors.shadow.withValues(alpha: _pressed ? 0.02 : 0.04),
                  blurRadius: _pressed ? 2 : 6,
                  offset: Offset(0, _pressed ? 1 : 2),
                ),
              ],
            ),
            clipBehavior: Clip.antiAlias,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                AspectRatio(
                  aspectRatio: 4 / 3.4,
                  child: Container(
                    decoration: BoxDecoration(
                      gradient: RadialGradient(
                        center: const Alignment(0, -0.25),
                        radius: 1.15,
                        colors: [
                          colors.surface,
                          colors.surfaceContainerHighest,
                        ],
                      ),
                      border: Border(bottom: BorderSide(color: colors.outline)),
                    ),
                    padding: const EdgeInsets.all(11),
                    child: Stack(
                      fit: StackFit.expand,
                      children: [
                        BookCover(
                          key: ValueKey('${slug}_${downloaded}_$coverUrl'),
                          api: widget.api,
                          database: widget.database,
                          accountId: widget.accountId,
                          bookSlug: slug,
                          remoteUrl: coverUrl,
                          width: double.infinity,
                          height: double.infinity,
                          fit: BoxFit.contain,
                        ),
                      if (progress > 0)
                        Positioned(
                          top: 0,
                          right: 0,
                          child: Container(
                            padding: const EdgeInsets.symmetric(
                              horizontal: 8,
                              vertical: 3,
                            ),
                            decoration: BoxDecoration(
                              color: colors.secondary,
                              borderRadius: BorderRadius.circular(999),
                            ),
                            child: Text(
                              '$progress%',
                              style: TextStyle(
                                color: colors.onSecondary,
                                fontSize: 10,
                                fontWeight: FontWeight.w700,
                              ),
                            ),
                          ),
                        ),
                      if (downloaded)
                        Positioned(
                          bottom: 0,
                          right: 0,
                          child: Icon(
                            Icons.download_done_rounded,
                            color: colors.secondary,
                            size: 19,
                          ),
                        ),
                    ],
                  ),
                ),
              ),
              Padding(
                padding: const EdgeInsets.fromLTRB(10, 9, 10, 8),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      title.isEmpty ? 'Untitled book' : title,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: theme.textTheme.titleMedium?.copyWith(
                        fontSize: 14,
                        height: 1.3,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                    const SizedBox(height: 3),
                    Text(
                      author,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: theme.textTheme.bodySmall?.copyWith(
                        fontSize: 11.5,
                        color: colors.onSurfaceVariant,
                      ),
                    ),
                    const SizedBox(height: 8),
                    Divider(height: 1, color: colors.outline),
                    const SizedBox(height: 7),
                    Wrap(
                      spacing: 8,
                      runSpacing: 5,
                      children: [
                        _MetaItem(
                          icon: Icons.schedule_outlined,
                          label: bookReadingTime(book, language),
                        ),
                        _MetaItem(
                          icon: Icons.favorite_border_rounded,
                          label: '$likes',
                        ),
                        _MetaItem(
                          icon: Icons.people_outline_rounded,
                          label: '$readers',
                        ),
                      ],
                    ),
                  ],
                ),
              ),
            ],
          ),
        ),
      ),
      ),
    );
  }
}

class _MetaItem extends StatelessWidget {
  const _MetaItem({required this.icon, required this.label});

  final IconData icon;
  final String label;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        Icon(icon, size: 14, color: theme.colorScheme.onSurfaceVariant),
        const SizedBox(width: 3),
        Text(
          label,
          style: theme.textTheme.labelMedium?.copyWith(
            fontSize: 10.5,
            fontFeatures: const [FontFeature.tabularFigures()],
          ),
        ),
      ],
    );
  }
}
