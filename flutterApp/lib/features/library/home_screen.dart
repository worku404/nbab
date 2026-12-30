import 'package:material_ui/material_ui.dart';

import '../../app/app_theme.dart';
import '../../core/api/mobile_api_client.dart';
import '../../core/storage/local_database.dart';
import 'book_card.dart';
import 'book_cover.dart';
import 'mobile_announcement_banner.dart';
import 'platform_widgets.dart';

class HomeScreen extends StatelessWidget {
  const HomeScreen({
    required this.api,
    required this.database,
    required this.accountId,
    required this.language,
    required this.signedIn,
    required this.onSignIn,
    required this.books,
    required this.recentBooks,
    required this.loading,
    required this.onOpenBook,
    required this.onContinueBook,
    required this.onBrowse,
    required this.onOpenBookmarks,
    required this.onUpload,
    required this.onRefresh,
    super.key,
  });

  final MobileApiClient api;
  final LocalDatabase database;
  final String accountId;
  final String language;
  final bool signedIn;
  final VoidCallback onSignIn;
  final List<Map<String, dynamic>> books;
  final List<Map<String, dynamic>> recentBooks;
  final bool loading;
  final ValueChanged<Map<String, dynamic>> onOpenBook;
  final ValueChanged<Map<String, dynamic>> onContinueBook;
  final VoidCallback onBrowse;
  final VoidCallback onOpenBookmarks;
  final VoidCallback onUpload;
  final Future<void> Function() onRefresh;

  List<Map<String, dynamic>> get _recommendedBooks {
    final unread = books.where((book) => book['enrolled'] != true).toList();
    final pool = unread.isNotEmpty ? unread : List.of(books);
    pool.sort(
      (left, right) =>
          _recommendationScore(right).compareTo(_recommendationScore(left)),
    );
    return pool.take(6).toList(growable: false);
  }

  double _recommendationScore(Map<String, dynamic> book) {
    final likes = (book['likes_count'] as num?)?.toDouble() ?? 0;
    final readers = (book['enrolled_count'] as num?)?.toDouble() ?? 0;
    final secondsAm = (book['total_seconds_am'] as num?)?.toDouble() ?? 0;
    final secondsEn = (book['total_seconds_en'] as num?)?.toDouble() ?? 0;
    final seconds = secondsAm > 0 ? secondsAm : secondsEn;
    final quickBonus = seconds > 0 && seconds <= 3600
        ? 4.0
        : seconds <= 12000
        ? 2.0
        : 0.0;
    return likes * 3 + readers * 2 + quickBonus;
  }

  @override
  Widget build(BuildContext context) {
    final recommendations = _recommendedBooks;
    final featured = recentBooks.isNotEmpty
        ? recentBooks.first
        : recommendations.isNotEmpty
        ? recommendations.first
        : null;
    final hasRecent = recentBooks.isNotEmpty;

    return RefreshIndicator(
      onRefresh: onRefresh,
      child: CustomScrollView(
        physics: const AlwaysScrollableScrollPhysics(),
        slivers: [
          SliverPadding(
            padding: const EdgeInsets.fromLTRB(16, 20, 16, 32),
            sliver: SliverList.list(
              children: [
                if (signedIn)
                  Align(
                    alignment: AlignmentDirectional.centerEnd,
                    child: OutlinedButton.icon(
                      onPressed: onOpenBookmarks,
                      icon: const Icon(Icons.bookmarks_outlined, size: 18),
                      label: Text(localized(language, 'My bookmarks', 'ዕልባቶቼ')),
                    ),
                  ),
                if (signedIn) const SizedBox(height: 10),
                MobileAnnouncementBanner(
                  api: api,
                  database: database,
                  language: language,
                ),
                if (featured != null)
                  _FeaturePanel(
                    book: featured,
                    api: api,
                    database: database,
                    accountId: accountId,
                    language: language,
                    continuing: hasRecent,
                    showSignIn: !signedIn,
                    onPrimary: hasRecent
                        ? () => onContinueBook(featured)
                        : onBrowse,
                    onSignIn: onSignIn,
                    onUpload: onUpload,
                  )
                else
                  _EmptyFeature(
                    language: language,
                    loading: loading,
                    onUpload: onUpload,
                  ),
                if (recentBooks.isNotEmpty) ...[
                  const SizedBox(height: 36),
                  _SectionHeader(
                    title: localized(language, 'Recently opened', 'በቅርቡ ያነበቡት'),
                    subtitle: localized(
                      language,
                      'Return to your last chapter',
                      'ወደ ቀጣዩ ምዕራፍ ይመለሱ',
                    ),
                    action: localized(language, 'View all books', 'ሁሉንም ይመልከቱ'),
                    onAction: onBrowse,
                  ),
                  const SizedBox(height: 14),
                  SizedBox(
                    height: 274,
                    child: ListView.separated(
                      scrollDirection: Axis.horizontal,
                      itemCount: recentBooks.length,
                      separatorBuilder: (_, _) => const SizedBox(width: 16),
                      itemBuilder: (context, index) {
                        final book = recentBooks[index];
                        return _RecentBookCard(
                          api: api,
                          database: database,
                          accountId: accountId,
                          language: language,
                          book: book,
                          onTap: () => onContinueBook(book),
                        );
                      },
                    ),
                  ),
                ],
                const SizedBox(height: 26),
                _SectionHeader(
                  title: localized(
                    language,
                    'Choose your next book',
                    'ለማንበብ የሚመከሩ',
                  ),
                  subtitle: localized(
                    language,
                    'A selection from the library',
                    'ከቤተ-መጻሕፍቱ የተመረጡ መጽሐፍት',
                  ),
                  action: localized(language, 'All books', 'ሁሉም መጽሐፍት'),
                  onAction: onBrowse,
                ),
                if (books.isNotEmpty) ...[
                  const SizedBox(height: 14),
                  SizedBox(
                    height: 264,
                    child: ListView.separated(
                      scrollDirection: Axis.horizontal,
                      itemCount: recommendations.length,
                      separatorBuilder: (_, _) => const SizedBox(width: 16),
                      itemBuilder: (context, index) {
                        final book = recommendations[index];
                        return _NextBookShelfCard(
                          api: api,
                          database: database,
                          accountId: accountId,
                          language: language,
                          book: book,
                          onTap: () => onOpenBook(book),
                        );
                      },
                    ),
                  ),
                ] else if (!loading)
                  Padding(
                    padding: const EdgeInsets.symmetric(vertical: 20),
                    child: Text(
                      localized(
                        language,
                        'There are no books to show yet.',
                        'በአሁኑ ጊዜ መጽሐፍት የሉም።',
                      ),
                      style: Theme.of(context).textTheme.bodyMedium,
                    ),
                  ),
                PlatformFooter(onBooks: onBrowse, language: language),
                Padding(
                  padding: const EdgeInsets.only(top: 12),
                  child: Text(
                    localized(
                      language,
                      'Usage counts use a random install ID (stored as a hash) to count installations and app opens. They do not include your account name or reading activity.',
                      'የአጠቃቀም ቁጥሮች ጭነቶችን እና የመተግበሪያ መክፈቻዎችን ለመቁጠር በዘፈቀደ የተፈጠረ መለያን (በሃሽ መልክ የተቀመጠ) ይጠቀማሉ። የመለያ ስምዎን ወይም የሚያነቡትን አንመዘግብም።',
                    ),
                    textAlign: TextAlign.center,
                    style: Theme.of(context).textTheme.labelSmall?.copyWith(
                      color: Theme.of(context).colorScheme.onSurfaceVariant,
                    ),
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

class _FeaturePanel extends StatelessWidget {
  const _FeaturePanel({
    required this.book,
    required this.api,
    required this.database,
    required this.accountId,
    required this.language,
    required this.continuing,
    required this.showSignIn,
    required this.onPrimary,
    required this.onSignIn,
    required this.onUpload,
  });

  final Map<String, dynamic> book;
  final MobileApiClient api;
  final LocalDatabase database;
  final String accountId;
  final String language;
  final bool continuing;
  final bool showSignIn;
  final VoidCallback onPrimary;
  final VoidCallback onSignIn;
  final VoidCallback onUpload;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final gilt = theme.brightness == Brightness.dark
        ? AppTheme.darkGilt
        : AppTheme.gilt;
    final title = localizedBookText(book, 'title', language);
    final slug = book['slug'] as String? ?? '';
    final imageUrl =
        book['cover_url'] as String? ?? book['cover_thumb_url'] as String?;

    return Container(
      decoration: BoxDecoration(
        border: Border.all(color: colors.outline, width: 1.2),
        borderRadius: BorderRadius.circular(24),
        color: colors.surface,
        boxShadow: [
          BoxShadow(
            color: colors.shadow.withValues(alpha: 0.055),
            blurRadius: 12,
            offset: const Offset(0, 3),
          ),
        ],
      ),
      clipBehavior: Clip.antiAlias,
      child: Stack(
        children: [
          Positioned.fill(
            child: IgnorePointer(
              child: DecoratedBox(
                decoration: BoxDecoration(
                  gradient: RadialGradient(
                    center: const Alignment(0.92, -0.9),
                    radius: 1.25,
                    colors: [gilt.withValues(alpha: 0.1), Colors.transparent],
                  ),
                ),
              ),
            ),
          ),
          Positioned.fill(
            child: IgnorePointer(
              child: DecoratedBox(
                decoration: BoxDecoration(
                  gradient: RadialGradient(
                    center: const Alignment(-0.92, 1.1),
                    radius: 1.25,
                    colors: [
                      colors.primary.withValues(alpha: 0.08),
                      Colors.transparent,
                    ],
                  ),
                ),
              ),
            ),
          ),
          Padding(
            padding: const EdgeInsets.fromLTRB(18, 20, 18, 20),
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.center,
              children: [
                Expanded(
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      SizedBox(
                        width: 140,
                        height: 140,
                        child: Stack(
                          alignment: Alignment.center,
                          children: [
                            SizedBox.expand(
                              child: CircularProgressIndicator(
                                value: ((book['_progress_percent'] ??
                                                book['progress_percent'] ??
                                                0)
                                            as num)
                                        .clamp(0, 100) /
                                    100,
                                strokeWidth: 11,
                                strokeCap: StrokeCap.round,
                                backgroundColor:
                                    colors.surfaceContainerHighest,
                                color: colors.primary,
                              ),
                            ),
                            Text(
                              '${((book['_progress_percent'] ?? book['progress_percent'] ?? 0) as num).toInt().clamp(0, 100)}%',
                              style: theme.textTheme.headlineMedium?.copyWith(
                                fontWeight: FontWeight.w700,
                              ),
                            ),
                          ],
                        ),
                      ),
                      const SizedBox(height: 14),
                      FilledButton(
                        onPressed: onPrimary,
                        child: Text(
                          continuing
                              ? localized(
                                  language,
                                  'Continue reading',
                                  'ማንበብ ይቀጥሉ',
                                )
                              : localized(
                                  language,
                                  'Browse the library',
                                  'መጽሐፍትን ይመልከቱ',
                                ),
                        ),
                      ),
                      if (showSignIn) ...[
                        const SizedBox(height: 8),
                        OutlinedButton(
                          onPressed: onSignIn,
                          child: Text(
                            localized(
                              language,
                              'Log in to save progress',
                              'እድገትን ለማስቀመጥ ይግቡ',
                            ),
                          ),
                        ),
                      ],
                    ],
                  ),
                ),
                const SizedBox(width: 14),
                Expanded(
                  child: InkWell(
                    onTap: onPrimary,
                    borderRadius: BorderRadius.circular(12),
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        BookCover(
                          key: ValueKey('feature-$slug-$imageUrl'),
                          api: api,
                          database: database,
                          accountId: accountId,
                          bookSlug: slug,
                          remoteUrl: imageUrl,
                          width: 136,
                          height: 176,
                          fit: BoxFit.cover,
                        ),
                        const SizedBox(height: 10),
                        Text(
                          title.isEmpty ? 'Nebab' : title,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          textAlign: TextAlign.center,
                          style: theme.textTheme.titleMedium?.copyWith(
                            fontWeight: FontWeight.w700,
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

class _EmptyFeature extends StatelessWidget {
  const _EmptyFeature({
    required this.language,
    required this.loading,
    required this.onUpload,
  });

  final String language;
  final bool loading;
  final VoidCallback onUpload;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(24),
      decoration: BoxDecoration(
        color: theme.colorScheme.surface,
        border: Border.all(color: theme.colorScheme.outline),
        borderRadius: BorderRadius.circular(22),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            localized(language, 'BILINGUAL READING ROOM', 'ንባብ ቤተ-መጻሕፍት'),
            style: theme.textTheme.labelMedium?.copyWith(
              color: theme.colorScheme.primary,
              fontWeight: FontWeight.w800,
              letterSpacing: 1,
            ),
          ),
          const SizedBox(height: 12),
          Text(
            localized(
              language,
              'Read books in your language',
              'መጽሐፍትን በራስዎ ቋንቋ ያንብቡ',
            ),
            style: theme.textTheme.headlineSmall?.copyWith(fontSize: 28),
          ),
          const SizedBox(height: 8),
          Text(
            loading
                ? localized(
                    language,
                    'Loading the library…',
                    'ቤተ-መጻሕፍቱን በመጫን ላይ…',
                  )
                : localized(
                    language,
                    'A growing library of Amharic and English books',
                    'የአማርኛና የእንግሊዝኛ መጽሐፍት በአንድ ቦታ',
                  ),
          ),
          const SizedBox(height: 18),
          FilledButton(
            onPressed: loading ? null : onUpload,
            child: Text(localized(language, 'Upload a PDF', 'PDF ይጫኑ')),
          ),
          if (loading) ...[
            const SizedBox(height: 20),
            const LinearProgressIndicator(),
          ],
        ],
      ),
    );
  }
}

class _SectionHeader extends StatelessWidget {
  const _SectionHeader({
    required this.title,
    required this.subtitle,
    required this.action,
    required this.onAction,
  });

  final String title;
  final String subtitle;
  final String action;
  final VoidCallback onAction;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    return Row(
      crossAxisAlignment: CrossAxisAlignment.end,
      children: [
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                title,
                style: theme.textTheme.titleLarge?.copyWith(
                  fontSize: 23,
                  height: 1.2,
                ),
              ),
              const SizedBox(height: 5),
              Text(
                subtitle,
                style: theme.textTheme.bodyMedium?.copyWith(
                  color: colors.onSurfaceVariant,
                  fontSize: 13,
                ),
              ),
            ],
          ),
        ),
        TextButton(
          onPressed: onAction,
          style: TextButton.styleFrom(
            padding: const EdgeInsets.symmetric(horizontal: 0),
            minimumSize: const Size(36, 36),
          ),
          child: Text(
            action,
            style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 12),
          ),
        ),
      ],
    );
  }
}

class _RecentBookCard extends StatelessWidget {
  const _RecentBookCard({
    required this.api,
    required this.database,
    required this.accountId,
    required this.language,
    required this.book,
    required this.onTap,
  });

  final MobileApiClient api;
  final LocalDatabase database;
  final String accountId;
  final String language;
  final Map<String, dynamic> book;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final percent = ((book['_progress_percent'] ?? book['progress_percent'] ?? 0)
            as num)
        .toInt()
        .clamp(0, 100);
    final slug = book['slug'] as String? ?? '';

    return SizedBox(
      width: 148,
      child: InkWell(
        onTap: onTap,
        borderRadius: BorderRadius.circular(12),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            BookCover(
              api: api,
              database: database,
              accountId: accountId,
              bookSlug: slug,
              remoteUrl:
                  book['cover_thumb_url'] as String? ??
                  book['cover_url'] as String?,
              width: 148,
              height: 192,
              fit: BoxFit.cover,
            ),
            const SizedBox(height: 10),
            Row(
              children: [
                Expanded(
                  child: ClipRRect(
                    borderRadius: BorderRadius.circular(999),
                    child: LinearProgressIndicator(
                      value: percent / 100,
                      minHeight: 10,
                      backgroundColor: colors.surfaceContainerHighest,
                      color: colors.primary,
                    ),
                  ),
                ),
                const SizedBox(width: 8),
                Text(
                  '$percent%',
                  style: theme.textTheme.labelMedium?.copyWith(
                    color: colors.onSurface,
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ],
            ),
            const SizedBox(height: 6),
            Text(
              localizedBookText(book, 'title', language),
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: theme.textTheme.titleSmall?.copyWith(
                fontWeight: FontWeight.w700,
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _NextBookShelfCard extends StatelessWidget {
  const _NextBookShelfCard({
    required this.api,
    required this.database,
    required this.accountId,
    required this.language,
    required this.book,
    required this.onTap,
  });

  final MobileApiClient api;
  final LocalDatabase database;
  final String accountId;
  final String language;
  final Map<String, dynamic> book;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final slug = book['slug'] as String? ?? '';

    return SizedBox(
      width: 148,
      child: InkWell(
        onTap: onTap,
        borderRadius: BorderRadius.circular(12),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            BookCover(
              api: api,
              database: database,
              accountId: accountId,
              bookSlug: slug,
              remoteUrl:
                  book['cover_thumb_url'] as String? ??
                  book['cover_url'] as String?,
              width: 148,
              height: 192,
              fit: BoxFit.cover,
            ),
            const SizedBox(height: 10),
            Text(
              localizedBookText(book, 'title', language),
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: theme.textTheme.titleSmall?.copyWith(
                fontWeight: FontWeight.w700,
              ),
            ),
            const SizedBox(height: 2),
            Text(
              localizedBookText(book, 'author', language),
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: theme.textTheme.bodySmall?.copyWith(
                color: colors.onSurfaceVariant,
              ),
            ),
          ],
        ),
      ),
    );
  }
}
