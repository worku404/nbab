import 'dart:async';

import 'package:material_ui/material_ui.dart';
import 'package:url_launcher/url_launcher.dart';

import '../../app/app_theme.dart';
import '../../core/api/api_error_message.dart';
import '../../core/api/mobile_api_client.dart';
import '../../core/books/book_repository.dart';
import '../../core/books/chapter_edit_service.dart';
import '../../core/storage/local_database.dart';
import '../reader/reader_screen.dart';
import 'book_cover.dart';
import 'book_card.dart';
import 'platform_widgets.dart';

class BookDetailScreen extends StatefulWidget {
  const BookDetailScreen({
    required this.api,
    required this.database,
    required this.accountId,
    required this.username,
    required this.book,
    this.isPro = false,
    required this.chapterEditService,
    required this.language,
    required this.isDark,
    required this.onLanguageChanged,
    required this.onThemeChanged,
    required this.onSignIn,
    required this.onSignOut,
    required this.onTabSelected,
    super.key,
  });

  final MobileApiClient api;
  final LocalDatabase database;
  final String accountId;
  final String? username;
  final Map<String, dynamic> book;
  final bool isPro;
  final ChapterEditService chapterEditService;
  final String language;
  final bool isDark;
  final ValueChanged<String> onLanguageChanged;
  final VoidCallback onThemeChanged;
  final VoidCallback onSignIn;
  final VoidCallback onSignOut;
  final ValueChanged<int> onTabSelected;

  @override
  State<BookDetailScreen> createState() => _BookDetailScreenState();
}

class _BookDetailScreenState extends State<BookDetailScreen> {
  late final BookRepository _repository;
  final TextEditingController _tocFilter = TextEditingController();
  Map<String, dynamic>? _manifest;
  String? _error;
  String? _selectedLanguage;
  Set<int> _completedChapters = {};
  bool _loading = true;
  bool _downloading = false;
  bool _downloaded = false;
  int _downloadedCount = 0;
  int _downloadTotal = 0;
  int _downloadedAssetCount = 0;
  int _downloadAssetTotal = 0;

  @override
  void initState() {
    super.initState();
    _repository = BookRepository(api: widget.api, database: widget.database);
    _downloaded = widget.book['is_downloaded'] == true;
    _tocFilter.addListener(_refreshUi);
    _loadManifest();
  }

  @override
  void didUpdateWidget(covariant BookDetailScreen oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.language != widget.language &&
        _languages.contains(widget.language) &&
        _selectedLanguage != widget.language) {
      _selectedLanguage = widget.language;
      _completedChapters = {};
      _loadProgress();
    }
  }

  @override
  void dispose() {
    _tocFilter
      ..removeListener(_refreshUi)
      ..dispose();
    super.dispose();
  }

  void _refreshUi() {
    if (mounted) setState(() {});
  }

  Future<void> _openProComparison() async {
    await launchUrl(
      widget.api.resolveUri('/pro'),
      mode: LaunchMode.externalApplication,
    );
  }

  Future<void> _loadManifest() async {
    final slug = widget.book['slug'] as String;
    final cached = await _repository.cachedManifest(widget.accountId, slug);
    if (mounted && cached != null) _applyManifest(cached);
    if (!widget.api.isConfigured) {
      if (mounted) setState(() => _loading = false);
      return;
    }
    try {
      final manifest = await _repository.refreshManifest(
        widget.accountId,
        slug,
      );
      if (mounted) _applyManifest(manifest);
    } on Exception catch (error) {
      if (mounted) {
        setState(() {
          _error = _manifest == null
              ? friendlyApiError(error, widget.language)
              : null;
        });
      }
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  void _applyManifest(Map<String, dynamic> manifest) {
    final book = manifest['book'];
    final languages = book is Map<String, dynamic> && book['languages'] is List
        ? (book['languages'] as List).whereType<String>().toList()
        : <String>[];
    setState(() {
      _manifest = manifest;
      if (_selectedLanguage == null || !languages.contains(_selectedLanguage)) {
        _selectedLanguage = languages.contains(widget.language)
            ? widget.language
            : languages.contains('am')
            ? 'am'
            : languages.isEmpty
            ? null
            : languages.first;
      }
      _error = null;
    });
    _loadProgress();
  }

  Future<void> _loadProgress() async {
    final language = _selectedLanguage;
    if (language == null) return;
    final progress = await widget.database.getProgress(
      widget.accountId,
      widget.book['slug'] as String,
      language,
    );
    if (!mounted) return;
    final completed = progress?['completed_chapters'];
    setState(() {
      _completedChapters = completed is Set<int> ? completed : <int>{};
    });
  }

  List<Map<String, dynamic>> get _allChapters {
    final raw = _manifest?['chapters'];
    if (raw is! List) return const [];
    return raw.whereType<Map<String, dynamic>>().toList(growable: false);
  }

  List<Map<String, dynamic>> get _chapters => _allChapters
      .where((chapter) => chapter['language'] == _selectedLanguage)
      .toList(growable: false);

  List<String> get _languages {
    final book = _manifest?['book'];
    if (book is! Map<String, dynamic> || book['languages'] is! List) {
      final raw = widget.book['languages'];
      return raw is List ? raw.whereType<String>().toList() : const [];
    }
    return (book['languages'] as List).whereType<String>().toList();
  }

  Future<void> _download() async {
    setState(() {
      _downloading = true;
      _downloadedCount = 0;
      _downloadTotal = 0;
      _downloadedAssetCount = 0;
      _downloadAssetTotal = 0;
      _error = null;
    });
    try {
      await _repository.downloadBook(
        accountId: widget.accountId,
        slug: widget.book['slug'] as String,
        onProgress: (completed, total) {
          if (!mounted) return;
          setState(() {
            _downloadedCount = completed;
            _downloadTotal = total;
          });
        },
        onAssetProgress: (completed, total) {
          if (!mounted) return;
          setState(() {
            _downloadedAssetCount = completed;
            _downloadAssetTotal = total;
          });
        },
      );
      if (!mounted) return;
      final freshBook = await widget.database.getBook(
        widget.accountId,
        widget.book['slug'] as String,
      );
      final freshManifest = await _repository.cachedManifest(
        widget.accountId,
        widget.book['slug'] as String,
      );
      if (!mounted) return;
      setState(() => _downloaded = freshBook?['is_downloaded'] == true);
      if (freshManifest != null) _applyManifest(freshManifest);
      _showMessage(
        localized(
          widget.language,
          'Book saved for offline reading.',
          'መጽሐፉ ከመስመር ውጭ ለማንበብ ተቀምጧል።',
        ),
      );
    } on Exception catch (error) {
      if (mounted) {
        setState(
          () => _error = friendlyApiError(
            error,
            widget.language,
            hasCachedData: _downloaded,
          ),
        );
      }
    } finally {
      if (mounted) setState(() => _downloading = false);
    }
  }

  Future<void> _openChapter(Map<String, dynamic> selected) async {
    await Navigator.of(context).push<void>(
      MaterialPageRoute<void>(
        builder: (_) => ReaderScreen(
          api: widget.api,
          database: widget.database,
          accountId: widget.accountId,
          bookSlug: widget.book['slug'] as String,
          bookMetadata: widget.book,
          bookTitle: _bookTitle,
          canEdit: widget.book['can_edit'] == true,
          isDownloaded: _downloaded,
          supportedLanguages: _languages,
          chapters: _allChapters,
          initialChapter: selected,
          chapterEditService: widget.chapterEditService,
          language: widget.language,
          onLanguageChanged: _onReaderLanguageChanged,
          isDark: widget.isDark,
          onThemeChanged: widget.onThemeChanged,
          onAllBooks: () => widget.onTabSelected(1),
          username: widget.username,
        ),
      ),
    );
    await _loadProgress();
  }

  Future<void> _continueReading() async {
    final language = _selectedLanguage;
    if (language == null) return;
    final progress = await widget.database.getProgress(
      widget.accountId,
      widget.book['slug'] as String,
      language,
    );
    final chapters = _chapters;
    if (chapters.isEmpty) return;
    final savedId = progress?['last_chapter_id'];
    final chapter = chapters.cast<Map<String, dynamic>?>().firstWhere(
      (item) => item?['id'] == savedId,
      orElse: () => chapters.first,
    );
    if (chapter != null) await _openChapter(chapter);
  }

  String get _bookTitle =>
      localizedBookText(widget.book, 'title', widget.language).isEmpty
      ? 'Nebab'
      : localizedBookText(widget.book, 'title', widget.language);

  String get _description =>
      localizedBookText(widget.book, 'description', widget.language);

  void _showMessage(String message) {
    ScaffoldMessenger.of(context)
        .showSnackBar(SnackBar(content: Text(message)));
  }

  void _onReaderLanguageChanged(String language) {
    widget.onLanguageChanged(language);
    if (_languages.contains(language) && _selectedLanguage != language) {
      setState(() {
        _selectedLanguage = language;
        _completedChapters = {};
      });
      _loadProgress();
    }
  }

  Future<void> _selectLanguage(String? language) async {
    if (language == null || language == _selectedLanguage) return;
    setState(() {
      _selectedLanguage = language;
      _completedChapters = {};
    });
    await _loadProgress();
  }

  @override
  Widget build(BuildContext context) {
    final colors = Theme.of(context).colorScheme;
    final chapters = _chapters;
    final filteredChapters = _filteredChapters(chapters);
    final titleAm = (widget.book['title_am'] as String? ?? '').trim();
    final titleEn = (widget.book['title_en'] as String? ?? '').trim();
    final author = localizedBookText(widget.book, 'author', widget.language);
    final total = chapters.length;
    final completed = _completedChapters.length;
    final progressPercent = total == 0
        ? 0
        : ((completed / total) * 100).round();
    final rawStats = widget.book['stats'];
    final stats = rawStats is Map<String, dynamic>
        ? rawStats
        : const <String, dynamic>{};
    final enrolled = (widget.book['enrolled_count'] as num?)?.toInt() ?? 0;

    return Scaffold(
      body: Column(
        children: [
          PlatformHeader(
            language: widget.language,
            onLanguageChanged: widget.onLanguageChanged,
            isDark: widget.isDark,
            onThemeChanged: widget.onThemeChanged,
            accountName: widget.username,
            isPro: widget.isPro,
            onOpenPro: _openProComparison,
            onSignIn: widget.onSignIn,
            onSignOut: widget.onSignOut,
          ),
          Expanded(
            child: RefreshIndicator(
              onRefresh: _loadManifest,
              child: CustomScrollView(
                physics: const AlwaysScrollableScrollPhysics(),
                slivers: [
                  SliverPadding(
                    padding: const EdgeInsets.fromLTRB(14, 12, 14, 12),
                    sliver: SliverToBoxAdapter(
                      child: TextButton.icon(
                        onPressed: () => Navigator.of(context).maybePop(),
                        icon: const Icon(Icons.arrow_back, size: 18),
                        label: Text(
                          localized(
                            widget.language,
                            'Back to books',
                            'ወደ መጻሕፍት ተመለስ',
                          ),
                        ),
                        style: TextButton.styleFrom(
                          alignment: Alignment.centerLeft,
                          padding: EdgeInsets.zero,
                        ),
                      ),
                    ),
                  ),
                  SliverPadding(
                    padding: const EdgeInsets.symmetric(horizontal: 14),
                    sliver: SliverToBoxAdapter(
                      child: Container(
                        padding: const EdgeInsets.all(14),
                        decoration: BoxDecoration(
                          color: colors.surface,
                          border: Border.all(color: colors.outline),
                          borderRadius: BorderRadius.circular(22),
                          boxShadow: [
                            BoxShadow(
                              color: colors.shadow.withValues(alpha: 0.04),
                              blurRadius: 9,
                              offset: const Offset(0, 2),
                            ),
                          ],
                        ),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Row(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Container(
                                  width: 118,
                                  height: 158,
                                  padding: const EdgeInsets.all(5),
                                  decoration: BoxDecoration(
                                    color: colors.surfaceContainerHighest,
                                    border: Border.all(color: colors.outline),
                                    borderRadius: BorderRadius.circular(10),
                                  ),
                                  child: BookCover(
                                    api: widget.api,
                                    database: widget.database,
                                    accountId: widget.accountId,
                                    bookSlug: widget.book['slug'] as String,
                                    remoteUrl:
                                        widget.book['cover_url'] as String? ??
                                        widget.book['cover_thumb_url']
                                            as String?,
                                    width: 108,
                                    height: 148,
                                    fit: BoxFit.contain,
                                  ),
                                ),
                                const SizedBox(width: 13),
                                Expanded(
                                  child: Column(
                                    crossAxisAlignment:
                                        CrossAxisAlignment.start,
                                    children: [
                                      Wrap(
                                        spacing: 5,
                                        runSpacing: 5,
                                        children: [
                                          for (final language in _languages)
                                            _LanguageBadge(language: language),
                                        ],
                                      ),
                                      const SizedBox(height: 9),
                                      Text(
                                        widget.language == 'en' &&
                                                titleEn.isNotEmpty
                                            ? titleEn
                                            : titleAm.isNotEmpty
                                            ? titleAm
                                            : titleEn,
                                        maxLines: 4,
                                        overflow: TextOverflow.ellipsis,
                                        style: Theme.of(context)
                                            .textTheme
                                            .titleLarge
                                            ?.copyWith(
                                              fontSize: 21,
                                              height: widget.language == 'am'
                                                  ? 1.38
                                                  : 1.15,
                                              fontWeight: FontWeight.w600,
                                            ),
                                      ),
                                      const SizedBox(height: 5),
                                      Text(
                                        author,
                                        maxLines: 2,
                                        overflow: TextOverflow.ellipsis,
                                        style: Theme.of(context)
                                            .textTheme
                                            .bodyMedium
                                            ?.copyWith(
                                              color: colors.onSurfaceVariant,
                                            ),
                                      ),
                                    ],
                                  ),
                                ),
                              ],
                            ),
                            if (_description.isNotEmpty) ...[
                              const SizedBox(height: 14),
                              Text(
                                _description,
                                maxLines: 5,
                                overflow: TextOverflow.ellipsis,
                                style: Theme.of(context).textTheme.bodyMedium
                                    ?.copyWith(height: 1.65),
                              ),
                            ],
                            const SizedBox(height: 14),
                            Divider(height: 1, color: colors.outline),
                            Padding(
                              padding: const EdgeInsets.symmetric(vertical: 12),
                              child: Row(
                                children: [
                                  Expanded(
                                    child: _BookStat(
                                      label: localized(
                                        widget.language,
                                        'Reading time',
                                        'የንባብ ጊዜ',
                                      ),
                                      value: bookReadingTime(
                                        widget.book,
                                        widget.language,
                                      ),
                                    ),
                                  ),
                                  Expanded(
                                    child: _BookStat(
                                      label: localized(
                                        widget.language,
                                        'Chapters',
                                        'ምዕራፎች',
                                      ),
                                      value: '$total',
                                    ),
                                  ),
                                  Expanded(
                                    child: _BookStat(
                                      label: localized(
                                        widget.language,
                                        'Readers',
                                        'አንባቢዎች',
                                      ),
                                      value: '$enrolled',
                                    ),
                                  ),
                                ],
                              ),
                            ),
                            if (stats['progress_percent'] is num ||
                                total > 0) ...[
                              ClipRRect(
                                borderRadius: BorderRadius.circular(999),
                                child: LinearProgressIndicator(
                                  value: total == 0 ? 0 : completed / total,
                                  minHeight: 7,
                                  backgroundColor:
                                      colors.surfaceContainerHighest,
                                ),
                              ),
                              const SizedBox(height: 5),
                              Text(
                                '$completed / $total · $progressPercent%',
                                style: Theme.of(context).textTheme.labelMedium
                                    ?.copyWith(fontSize: 11),
                              ),
                            ],
                            const SizedBox(height: 13),
                            Row(
                              children: [
                                Expanded(
                                  child: FilledButton(
                                    onPressed: chapters.isEmpty || _loading
                                        ? null
                                        : _continueReading,
                                    child: Text(
                                      completed > 0
                                          ? localized(
                                              widget.language,
                                              'Continue',
                                              'ቀጥል',
                                            )
                                          : localized(
                                              widget.language,
                                              'Start reading',
                                              'ንባብ ጀምር',
                                            ),
                                    ),
                                  ),
                                ),
                                const SizedBox(width: 8),
                                OutlinedButton.icon(
                                  onPressed:
                                      _downloading ||
                                          _loading ||
                                          !widget.api.isConfigured
                                      ? null
                                      : _download,
                                  icon: _downloading
                                      ? const SizedBox.square(
                                          dimension: 16,
                                          child: CircularProgressIndicator(
                                            strokeWidth: 2,
                                          ),
                                        )
                                      : Icon(
                                          _downloaded
                                              ? Icons.download_done
                                              : Icons
                                                    .download_for_offline_outlined,
                                        ),
                                  label: Text(
                                    _downloading
                                        ? _downloadAssetTotal > 0
                                              ? '$_downloadedAssetCount/$_downloadAssetTotal'
                                              : _downloadTotal > 0
                                              ? '$_downloadedCount/$_downloadTotal'
                                              : localized(
                                                  widget.language,
                                                  'Saving',
                                                  'በማስቀመጥ ላይ',
                                                )
                                        : _downloaded
                                        ? localized(
                                            widget.language,
                                            'Offline',
                                            'ከመስመር ውጭ',
                                          )
                                        : localized(
                                            widget.language,
                                            'Download',
                                            'አውርድ',
                                          ),
                                  ),
                                  style: OutlinedButton.styleFrom(
                                    padding: const EdgeInsets.symmetric(
                                      horizontal: 10,
                                    ),
                                    textStyle: const TextStyle(fontSize: 12),
                                  ),
                                ),
                              ],
                            ),
                            if (_error != null) ...[
                              const SizedBox(height: 10),
                              Text(
                                _error!,
                                style: TextStyle(
                                  color: colors.error,
                                  fontSize: 12,
                                ),
                              ),
                            ],
                          ],
                        ),
                      ),
                    ),
                  ),
                  SliverPadding(
                    padding: const EdgeInsets.fromLTRB(14, 25, 14, 10),
                    sliver: SliverToBoxAdapter(
                      child: Row(
                        children: [
                          Expanded(
                            child: Text(
                              localized(
                                widget.language,
                                'Table of contents',
                                'የመጽሐፉ ይዘት',
                              ),
                              style: Theme.of(context).textTheme.titleLarge
                                  ?.copyWith(fontSize: 21),
                            ),
                          ),
                          if (_languages.length > 1)
                            SegmentedButton<String>(
                              segments: [
                                for (final language in _languages)
                                  ButtonSegment<String>(
                                    value: language,
                                    label: Text(language.toUpperCase()),
                                  ),
                              ],
                              selected: {_selectedLanguage ?? _languages.first},
                              showSelectedIcon: false,
                              onSelectionChanged: (selection) =>
                                  _selectLanguage(selection.first),
                              style: ButtonStyle(
                                visualDensity: VisualDensity.compact,
                                textStyle: const WidgetStatePropertyAll(
                                  TextStyle(fontSize: 11),
                                ),
                              ),
                            ),
                        ],
                      ),
                    ),
                  ),
                  if (chapters.length > 6)
                    SliverPadding(
                      padding: const EdgeInsets.fromLTRB(14, 0, 14, 10),
                      sliver: SliverToBoxAdapter(
                        child: TextField(
                          controller: _tocFilter,
                          decoration: InputDecoration(
                            hintText: localized(
                              widget.language,
                              'Jump to chapter…',
                              'ምዕራፍ ይፈልጉ…',
                            ),
                            prefixIcon: const Icon(Icons.search, size: 18),
                            isDense: true,
                            contentPadding: const EdgeInsets.symmetric(
                              horizontal: 14,
                              vertical: 11,
                            ),
                          ),
                        ),
                      ),
                    ),
                  if (_loading && chapters.isEmpty)
                    const SliverToBoxAdapter(
                      child: Padding(
                        padding: EdgeInsets.all(24),
                        child: Center(child: CircularProgressIndicator()),
                      ),
                    )
                  else if (chapters.isEmpty)
                    SliverToBoxAdapter(
                      child: Padding(
                        padding: const EdgeInsets.all(18),
                        child: Text(
                          localized(
                            widget.language,
                            'No chapters are available offline.',
                            'ከመስመር ውጭ የሚገኙ ምዕራፎች የሉም።',
                          ),
                          textAlign: TextAlign.center,
                        ),
                      ),
                    )
                  else
                    SliverPadding(
                      padding: const EdgeInsets.fromLTRB(14, 0, 14, 10),
                      sliver: SliverList.separated(
                        itemCount: filteredChapters.length,
                        separatorBuilder: (_, _) =>
                            Divider(height: 1, color: colors.outline),
                        itemBuilder: (context, index) {
                          final chapter = filteredChapters[index];
                          final id = chapter['id'];
                          final title = (chapter['title'] as String? ?? '')
                              .trim();
                          final label = (chapter['label'] as String? ?? '')
                              .trim();
                          final done =
                              id is int && _completedChapters.contains(id);
                          return Material(
                            color: colors.surface,
                            child: InkWell(
                              onTap: () => _openChapter(chapter),
                              child: Padding(
                                padding: const EdgeInsets.symmetric(
                                  horizontal: 12,
                                  vertical: 12,
                                ),
                                child: Row(
                                  children: [
                                    SizedBox(
                                      width: 32,
                                      child: Text(
                                        '$id',
                                        style: Theme.of(context)
                                            .textTheme
                                            .labelMedium
                                            ?.copyWith(
                                              fontWeight: FontWeight.w700,
                                              fontFeatures: const [
                                                FontFeature.tabularFigures(),
                                              ],
                                            ),
                                      ),
                                    ),
                                    Expanded(
                                      child: Column(
                                        crossAxisAlignment:
                                            CrossAxisAlignment.start,
                                        children: [
                                          Text(
                                            title.isEmpty
                                                ? localized(
                                                    widget.language,
                                                    'Coming soon',
                                                    'በቅርቡ',
                                                  )
                                                : title,
                                            maxLines: 2,
                                            overflow: TextOverflow.ellipsis,
                                            style: Theme.of(context)
                                                .textTheme
                                                .bodyLarge
                                                ?.copyWith(
                                                  fontFamily: 'serif',
                                                  fontSize: 14,
                                                ),
                                          ),
                                          if (label.isNotEmpty) ...[
                                            const SizedBox(height: 3),
                                            Text(
                                              label,
                                              style: Theme.of(context)
                                                  .textTheme
                                                  .labelMedium,
                                            ),
                                          ],
                                        ],
                                      ),
                                    ),
                                    if (done)
                                      Icon(
                                        Icons.check_circle,
                                        color: colors.secondary,
                                        size: 18,
                                      )
                                    else
                                      Icon(
                                        Icons.chevron_right,
                                        color: colors.onSurfaceVariant,
                                      ),
                                  ],
                                ),
                              ),
                            ),
                          );
                        },
                      ),
                    ),
                  SliverPadding(
                    padding: const EdgeInsets.fromLTRB(14, 8, 14, 28),
                    sliver: SliverToBoxAdapter(
                      child: PlatformFooter(
                        onBooks: () => widget.onTabSelected(1),
                        language: widget.language,
                      ),
                    ),
                  ),
                ],
              ),
            ),
          ),
        ],
      ),
      bottomNavigationBar: PlatformBottomNav(
        selectedIndex: 1,
        language: widget.language,
        isDark: widget.isDark,
        isPro: widget.isPro,
        onThemeChanged: widget.onThemeChanged,
        onLanguageChanged: widget.onLanguageChanged,
        onOpenPro: () => unawaited(
          launchUrl(
            widget.api.resolveUri('/pro'),
            mode: LaunchMode.externalApplication,
          ),
        ),
        onSelected: widget.onTabSelected,
      ),
    );
  }

  List<Map<String, dynamic>> _filteredChapters(
    List<Map<String, dynamic>> chapters,
  ) {
    final query = _tocFilter.text.trim().toLowerCase();
    if (query.isEmpty) return chapters;
    return chapters
        .where((chapter) {
          final label =
              '${chapter['id']} ${chapter['title'] ?? ''} ${chapter['label'] ?? ''}';
          return label.toLowerCase().contains(query);
        })
        .toList(growable: false);
  }
}

class _LanguageBadge extends StatelessWidget {
  const _LanguageBadge({required this.language});

  final String language;

  @override
  Widget build(BuildContext context) {
    final colors = Theme.of(context).colorScheme;
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
      decoration: BoxDecoration(
        color: colors.surfaceContainerHighest,
        border: Border.all(color: colors.outline),
        borderRadius: BorderRadius.circular(999),
      ),
      child: Text(
        language.toUpperCase(),
        style: Theme.of(context).textTheme.labelMedium
            ?.copyWith(fontSize: 9, fontWeight: FontWeight.w700),
      ),
    );
  }
}

class _BookStat extends StatelessWidget {
  const _BookStat({required this.label, required this.value});

  final String label;
  final String value;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          label.toUpperCase(),
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
          style: theme.textTheme.labelMedium?.copyWith(
            fontSize: 8.5,
            letterSpacing: 0.35,
          ),
        ),
        const SizedBox(height: 3),
        Text(
          value,
          style: theme.textTheme.bodyLarge?.copyWith(
            fontSize: 13,
            fontWeight: FontWeight.w700,
          ),
        ),
      ],
    );
  }
}
