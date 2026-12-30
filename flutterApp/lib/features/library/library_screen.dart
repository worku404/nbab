import 'dart:async';

import 'package:material_ui/material_ui.dart';
import 'package:url_launcher/url_launcher.dart';

import '../../app/app_theme.dart';
import '../../core/api/api_error_message.dart';
import '../../core/api/mobile_api_client.dart';
import '../../core/books/bookmark_repository.dart';
import '../../core/books/book_repository.dart';
import '../../core/books/chapter_edit_service.dart';
import '../../core/pro/pro_feature_repository.dart';
import '../../core/storage/local_database.dart';
import '../reader/edit_chapter_screen.dart';
import '../reader/reader_screen.dart';
import '../upload/pdf_upload_service.dart';
import '../upload/upload_screen.dart';
import 'book_card.dart';
import 'bookmarks_screen.dart';
import 'book_detail_screen.dart';
import 'home_screen.dart';
import 'platform_widgets.dart';

class LibraryScreen extends StatefulWidget {
  const LibraryScreen({
    required this.api,
    required this.database,
    required this.accountId,
    required this.username,
    required this.uploadService,
    required this.chapterEditService,
    required this.language,
    required this.isDark,
    required this.onLanguageChanged,
    required this.onThemeChanged,
    required this.onSignIn,
    required this.onLogout,
    super.key,
  });

  final MobileApiClient api;
  final LocalDatabase database;
  final String accountId;
  final String? username;
  final PdfUploadService uploadService;
  final ChapterEditService chapterEditService;
  final String language;
  final bool isDark;
  final ValueChanged<String> onLanguageChanged;
  final VoidCallback onThemeChanged;
  final Future<void> Function() onSignIn;
  final VoidCallback onLogout;

  @override
  State<LibraryScreen> createState() => _LibraryScreenState();
}

class _LibraryScreenState extends State<LibraryScreen>
    with WidgetsBindingObserver {
  late final BookRepository _repository;
  final TextEditingController _searchController = TextEditingController();
  Timer? _editSyncTimer;
  Timer? _catalogRefreshTimer;
  List<Map<String, dynamic>> _books = const [];
  List<Map<String, dynamic>> _recentBooks = const [];
  bool _loading = true;
  bool _refreshing = false;
  bool _inProgressOnly = false;
  bool _isPro = false;
  int _selectedTab = 0;
  String? _error;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _repository = BookRepository(api: widget.api, database: widget.database);
    _searchController.addListener(_onSearchChanged);
    _initialize();
    _editSyncTimer = Timer.periodic(
      const Duration(seconds: 30),
      (_) => _syncPendingEdits(),
    );
    _catalogRefreshTimer = Timer.periodic(
      const Duration(minutes: 5),
      (_) => _refresh(showErrors: false),
    );
  }

  @override
  void didUpdateWidget(covariant LibraryScreen oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.accountId != widget.accountId) {
      _books = const [];
      _recentBooks = const [];
      _isPro = false;
      _loading = true;
      _initialize();
    } else if (oldWidget.language != widget.language) {
      _refresh(showErrors: false);
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _editSyncTimer?.cancel();
    _catalogRefreshTimer?.cancel();
    _searchController
      ..removeListener(_onSearchChanged)
      ..dispose();
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) {
      _refresh(showErrors: false);
      _syncPendingEdits();
      unawaited(_loadProStatus());
    }
  }

  void _onSearchChanged() {
    if (mounted) setState(() {});
  }

  Future<void> _initialize() async {
    await _loadCachedBooks();
    await _syncPendingEdits();
    if (widget.api.isConfigured) {
      unawaited(_loadProStatus());
      await _refresh(showErrors: false);
    }
  }

  Future<void> _loadProStatus() async {
    if (!widget.api.isConfigured || widget.username == null) {
      if (mounted && _isPro) setState(() => _isPro = false);
      return;
    }
    try {
      final isPro = await ProFeatureRepository(api: widget.api)
          .hasReaderFocusTools();
      if (mounted && _isPro != isPro) setState(() => _isPro = isPro);
    } on Exception {
      // Leave current state unchanged if the status check fails offline.
    }
  }

  Future<void> _syncPendingEdits() async {
    if (!widget.api.isConfigured || widget.username == null) return;
    try {
      await widget.chapterEditService.syncPendingEdits(widget.accountId);
    } on Exception catch (error) {
      if (!mounted) return;
      setState(() {
        _error = _books.isEmpty
            ? friendlyApiError(error, widget.language)
            : null;
      });
    }
  }

  Future<void> _loadCachedBooks() async {
    final accountId = widget.accountId;
    final books = await widget.database.getCachedBooks(accountId);
    final recentRows = await widget.database.getRecentProgress(
      accountId,
      limit: 20,
    );
    final recent = <Map<String, dynamic>>[];
    final recentSlugs = <String>{};
    for (final row in recentRows) {
      final slug = row['book_slug'] as String?;
      if (slug == null || !recentSlugs.add(slug)) continue;
      Map<String, dynamic>? book;
      for (final candidate in books) {
        if (candidate['slug'] == slug) {
          book = candidate;
          break;
        }
      }
      if (book == null) continue;
      final language = row['language'] as String? ?? 'am';
      final manifest = await _repository.cachedManifest(accountId, slug);
      final rawChapters = manifest?['chapters'];
      final total = rawChapters is List
          ? rawChapters
                .whereType<Map<String, dynamic>>()
                .where((chapter) => chapter['language'] == language)
                .length
          : (book['total_chapters_$language'] as int? ??
                book['total_chapters'] as int? ??
                0);
      final completedRaw = row['completed_chapters'];
      final completed = completedRaw is Set<int> ? completedRaw.length : 0;
      final percent = total > 0 ? ((completed / total) * 100).round() : 0;
      recent.add({
        ...book,
        '_last_chapter_id': row['last_chapter_id'],
        '_language': language,
        '_completed_count': completed,
        '_total_chapters': total,
        '_progress_percent': percent,
      });
    }
    final serverRecent =
        books
            .where(
              (book) =>
                  book['recent_rank'] is num &&
                  !recentSlugs.contains(book['slug']),
            )
            .toList()
          ..sort(
            (left, right) => (left['recent_rank'] as num).compareTo(
              right['recent_rank'] as num,
            ),
          );
    for (final book in serverRecent) {
      recent.add({
        ...book,
        '_last_chapter_id': book['last_chapter_id'],
        '_completed_count': book['completed_count'] ?? 0,
        '_total_chapters': book['total_chapters'] ?? 0,
        '_progress_percent': book['progress_percent'] ?? 0,
      });
    }
    if (!mounted || accountId != widget.accountId) return;
    setState(() {
      _books = books;
      _recentBooks = recent;
      _loading = false;
    });
  }

  Future<void> _refresh({bool showErrors = true}) async {
    if (!widget.api.isConfigured) {
      if (showErrors) _showMessage('Set API_BASE_URL to browse hosted books.');
      return;
    }
    if (_refreshing) return;
    setState(() {
      _refreshing = true;
      _error = null;
    });
    try {
      await _repository.refreshCatalog(
        widget.accountId,
        language: widget.language,
      );
      await _loadCachedBooks();
    } on Exception catch (error) {
      if (!mounted) return;
      final hasCachedBooks = _books.isNotEmpty;
      final message = friendlyApiError(
        error,
        widget.language,
        hasCachedData: hasCachedBooks,
      );
      setState(() => _error = hasCachedBooks ? null : message);
      if (showErrors && !hasCachedBooks) _showMessage(message);
    } finally {
      if (mounted) setState(() => _refreshing = false);
    }
  }

  void _showMessage(String message) {
    ScaffoldMessenger.of(context)
        .showSnackBar(SnackBar(content: Text(message)));
  }

  Future<void> _selectTab(int index) async {
    if (index == 2 && widget.username == null) {
      await widget.onSignIn();
      if (!mounted) return;
      if (widget.username == null) return;
    }
    if (mounted) setState(() => _selectedTab = index);
  }

  Future<void> _logout() async {
    if (widget.username == null) {
      await widget.onSignIn();
      return;
    }
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: Text(localized(widget.language, 'Sign out?', 'ይውጡ?')),
        content: Text(
          localized(
            widget.language,
            'Downloaded books and reading progress stay on this device and remain linked to your account.',
            'የወረዱ መጻሕፍትና የንባብ እድገት በዚህ መሣሪያ ላይ ይቆያሉ።',
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context, false),
            child: Text(localized(widget.language, 'Cancel', 'ሰርዝ')),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(context, true),
            child: Text(localized(widget.language, 'Sign out', 'ውጣ')),
          ),
        ],
      ),
    );
    if (confirmed != true || !mounted) return;
    await widget.api.logout();
    widget.onLogout();
  }

  Future<void> _openBook(Map<String, dynamic> book) async {
    await Navigator.of(context).push<void>(
      MaterialPageRoute<void>(
        builder: (_) => BookDetailScreen(
          api: widget.api,
          database: widget.database,
          accountId: widget.accountId,
          username: widget.username,
          book: book,
          isPro: _isPro,
          chapterEditService: widget.chapterEditService,
          language: widget.language,
          isDark: widget.isDark,
          onLanguageChanged: widget.onLanguageChanged,
          onThemeChanged: widget.onThemeChanged,
          onSignIn: _signInFromDetail,
          onSignOut: _signOutFromDetail,
          onTabSelected: _returnToTab,
        ),
      ),
    );
    if (mounted) await _loadCachedBooks();
  }

  Future<void> _continueReading(Map<String, dynamic> book) async {
    await _openChapterInBook(book);
  }

  Future<void> _openBookmarkedChapter(Map<String, dynamic> bookmark) async {
    final slug = bookmark['book_slug'] as String;
    final chapterId = bookmark['chapter_id'] as int;
    Map<String, dynamic>? book;
    for (final candidate in _books) {
      if (candidate['slug'] == slug) {
        book = candidate;
        break;
      }
    }
    if (book == null) {
      await _refresh(showErrors: false);
      for (final candidate in _books) {
        if (candidate['slug'] == slug) {
          book = candidate;
          break;
        }
      }
    }
    if (book == null) {
      if (mounted) {
        _showMessage(
          localized(
            widget.language,
            'This book is no longer available in your library.',
            'ይህ መጽሐፍ ከእንግዲህ በቤተ-መጻሕፍትዎ ውስጥ አይገኝም።',
          ),
        );
      }
      return;
    }
    await _openChapterInBook(
      book,
      requestedChapterId: chapterId,
      preferredLanguage: widget.language,
    );
  }

  Future<void> _openChapterInBook(
    Map<String, dynamic> book, {
    int? requestedChapterId,
    String? preferredLanguage,
  }) async {
    final slug = book['slug'] as String?;
    if (slug == null) return;
    Map<String, dynamic>? manifest = await _repository.cachedManifest(
      widget.accountId,
      slug,
    );
    if (manifest == null && widget.api.isConfigured) {
      try {
        manifest = await _repository.refreshManifest(widget.accountId, slug);
      } on Exception catch (error) {
        if (mounted) {
          _showMessage(friendlyApiError(error, widget.language));
        }
        if (requestedChapterId != null) return;
      }
    }
    final rawChapters = manifest?['chapters'];
    if (rawChapters is! List) {
      if (requestedChapterId != null) {
        _showMessage(
          localized(
            widget.language,
            'The saved chapter is unavailable.',
            'የተቀመጠው ምዕራፍ አይገኝም።',
          ),
        );
        return;
      }
      await _openBook(book);
      return;
    }
    final allChapters = rawChapters.whereType<Map<String, dynamic>>().toList();
    final supportedLanguages = (manifest?['book'] is Map<String, dynamic>)
        ? ((manifest!['book'] as Map<String, dynamic>)['languages'] is List
              ? ((manifest['book'] as Map<String, dynamic>)['languages']
                        as List)
                    .whereType<String>()
                    .toList()
              : <String>[])
        : <String>[];
    final requestedLanguage =
        preferredLanguage ?? book['_language'] as String? ?? widget.language;
    var language = supportedLanguages.contains(requestedLanguage)
        ? requestedLanguage
        : supportedLanguages.contains('am')
        ? 'am'
        : supportedLanguages.isNotEmpty
        ? supportedLanguages.first
        : 'en';
    var chapters = allChapters
        .where((chapter) => chapter['language'] == language)
        .toList(growable: false);
    if (requestedChapterId != null &&
        !chapters.any((chapter) => chapter['id'] == requestedChapterId)) {
      final fallback = allChapters
          .where((chapter) => chapter['id'] == requestedChapterId)
          .firstOrNull;
      final fallbackLang = fallback?['language'] as String?;
      if (fallbackLang != null) {
        language = fallbackLang;
        chapters = allChapters
            .where((chapter) => chapter['language'] == language)
            .toList(growable: false);
      }
    }
    if (chapters.isEmpty) {
      if (requestedChapterId != null) {
        _showMessage(
          localized(
            widget.language,
            'This chapter is not available in the selected language.',
            'ይህ ምዕራፍ በተመረጠው ቋንቋ አይገኝም።',
          ),
        );
        return;
      }
      await _openBook(book);
      return;
    }
    final progress = requestedChapterId == null
        ? await widget.database.getProgress(widget.accountId, slug, language)
        : null;
    if (!mounted) return;
    final chapterId =
        requestedChapterId ??
        book['_last_chapter_id'] ??
        progress?['last_chapter_id'] ??
        book['last_chapter_id'];
    Map<String, dynamic>? initial;
    for (final chapter in chapters) {
      if (chapter['id'] == chapterId) {
        initial = chapter;
        break;
      }
    }
    if (initial == null && requestedChapterId != null) {
      _showMessage(
        localized(
          widget.language,
          'The saved chapter is no longer in this book.',
          'የተቀመጠው ምዕራፍ በዚህ መጽሐፍ ውስጥ የለም።',
        ),
      );
      return;
    }
    initial ??= chapters.first;
    await Navigator.of(context).push<void>(
      MaterialPageRoute<void>(
        builder: (_) => ReaderScreen(
          api: widget.api,
          database: widget.database,
          accountId: widget.accountId,
          bookSlug: slug,
          bookMetadata: manifest?['book'] is Map<String, dynamic>
              ? manifest!['book'] as Map<String, dynamic>
              : book,
          bookTitle: localizedBookText(book, 'title', widget.language),
          canEdit: book['can_edit'] == true,
          isDownloaded: book['is_downloaded'] == true,
          supportedLanguages: supportedLanguages,
          chapters: allChapters,
          initialChapter: initial!,
          chapterEditService: widget.chapterEditService,
          language: widget.language,
          onLanguageChanged: widget.onLanguageChanged,
          isDark: widget.isDark,
          onThemeChanged: widget.onThemeChanged,
          onAllBooks: () => _returnToTab(1),
          username: widget.username,
        ),
      ),
    );
    if (mounted) await _loadCachedBooks();
  }

  Future<void> _openBookmarks() async {
    await Navigator.of(context).push<void>(
      MaterialPageRoute<void>(
        builder: (_) => BookmarksScreen(
          repository: BookmarkRepository(api: widget.api),
          api: widget.api,
          language: widget.language,
          isDark: widget.isDark,
          onThemeChanged: widget.onThemeChanged,
          onLanguageChanged: widget.onLanguageChanged,
          onOpenPro: () => unawaited(_openProComparison()),
          onTabSelected: (index) => unawaited(_selectTab(index)),
          username: widget.username!,
          onSignIn: () => unawaited(widget.onSignIn()),
          onOpenBookmark: _openBookmarkedChapter,
        ),
      ),
    );
    if (mounted) await _loadCachedBooks();
  }

  Future<void> _openDraftChapter(DraftChapterReference reference) async {
    try {
      var manifest = await _repository.cachedManifest(
        widget.accountId,
        reference.bookSlug,
      );
      if (widget.api.isConfigured) {
        try {
          manifest = await _repository.refreshManifest(
            widget.accountId,
            reference.bookSlug,
          );
        } on Exception {
          if (manifest == null) rethrow;
        }
      }

      final rawChapters = manifest?['chapters'];
      if (rawChapters is! List) {
        throw const ApiException('The draft chapter list is unavailable.');
      }
      final allChapters = rawChapters.whereType<Map<String, dynamic>>().toList(
        growable: false,
      );
      final chapterList = allChapters
          .where((chapter) => chapter['language'] == reference.language)
          .toList(growable: false);
      Map<String, dynamic>? selectedChapter;
      for (final chapter in chapterList) {
        if (chapter['id'] == reference.chapterId) {
          selectedChapter = chapter;
          break;
        }
      }
      if (selectedChapter == null) {
        throw const ApiException('This draft chapter is no longer available.');
      }

      Future<Map<String, dynamic>?> loadChapter(
        Map<String, dynamic> chapter,
      ) async {
        final chapterId = chapter['id'] as int;
        final language = chapter['language'] as String;
        final cached = await widget.database.getChapter(
          widget.accountId,
          reference.bookSlug,
          chapterId,
          language,
        );
        if (!widget.api.isConfigured) return cached;
        try {
          return await _repository.refreshChapter(
            accountId: widget.accountId,
            slug: reference.bookSlug,
            chapter: chapter,
          );
        } on Exception {
          if (cached != null) return cached;
          rethrow;
        }
      }

      final content = await loadChapter(selectedChapter);
      if (content == null) {
        throw const ApiException('This chapter is not saved on this device.');
      }

      if (!mounted) return;
      final manifestBook = manifest?['book'];
      final bookMetadata = manifestBook is Map<String, dynamic>
          ? manifestBook
          : await widget.database.getBook(widget.accountId, reference.bookSlug);
      if (!mounted) return;
      await Navigator.of(context).push<String>(
        MaterialPageRoute<String>(
          builder: (_) => EditChapterScreen(
            api: widget.api,
            database: widget.database,
            chapterEditService: widget.chapterEditService,
            accountId: widget.accountId,
            bookSlug: reference.bookSlug,
            bookMetadata: bookMetadata,
            chapterId: reference.chapterId,
            language: reference.language,
            title: content['title'] as String? ?? reference.title,
            bodyMarkdown: content['body_markdown'] as String? ?? '',
            baseEtag: content['etag'] as String? ?? '',
            readingSeconds: content['reading_seconds'] as int? ?? 0,
            chapters: chapterList,
            onSelectChapter: loadChapter,
          ),
        ),
      );
      if (mounted) await _loadCachedBooks();
    } on Exception catch (error) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text(friendlyApiError(error, widget.language))),
        );
      }
    }
  }

  void _signInFromDetail() {
    Navigator.of(context).popUntil((route) => route.isFirst);
    unawaited(widget.onSignIn());
  }

  Future<void> _signOutFromDetail() async {
    Navigator.of(context).popUntil((route) => route.isFirst);
    await _logout();
  }

  void _returnToTab(int index) {
    Navigator.of(context).popUntil((route) => route.isFirst);
    unawaited(_selectTab(index));
  }

  List<Map<String, dynamic>> get _visibleBooks {
    final query = _searchController.text.trim().toLowerCase();
    final inProgress = _recentBooks.map((book) => book['slug']).toSet();
    return _books
        .where((book) {
          if (_inProgressOnly &&
              book['enrolled'] != true &&
              !inProgress.contains(book['slug'])) {
            return false;
          }
          if (query.isEmpty) return true;
          final text = [
            book['title_am'],
            book['title_en'],
            book['author_am'],
            book['author_en'],
          ].whereType<String>().join(' ').toLowerCase();
          return text.contains(query);
        })
        .toList(growable: false);
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: Column(
        children: [
          PlatformHeader(
            language: widget.language,
            onLanguageChanged: widget.onLanguageChanged,
            isDark: widget.isDark,
            onThemeChanged: widget.onThemeChanged,
            accountName: widget.username,
            isPro: _isPro,
            onOpenPro: _openProComparison,
            onSignIn: () => unawaited(widget.onSignIn()),
            onSignOut: _logout,
          ),
          Expanded(
            child: IndexedStack(
              index: _selectedTab,
              children: [
                HomeScreen(
                  api: widget.api,
                  database: widget.database,
                  accountId: widget.accountId,
                  language: widget.language,
                  signedIn: widget.username != null,
                  onSignIn: () => unawaited(widget.onSignIn()),
                  books: _books,
                  recentBooks: _recentBooks,
                  loading: _loading,
                  onOpenBook: _openBook,
                  onContinueBook: _continueReading,
                  onBrowse: () => _selectTab(1),
                  onOpenBookmarks: () => unawaited(_openBookmarks()),
                  onUpload: () => _selectTab(2),
                  onRefresh: () => _refresh(showErrors: false),
                ),
                _buildBooksScreen(),
                widget.username == null
                    ? _signInPrompt()
                    : UploadScreen(
                        service: widget.uploadService,
                        accountId: widget.accountId,
                        language: widget.language,
                        embedded: true,
                        onOpenDraftChapter: _openDraftChapter,
                      ),
                _buildStatsScreen(),
              ],
            ),
          ),
        ],
      ),
      bottomNavigationBar: PlatformBottomNav(
        selectedIndex: _selectedTab,
        language: widget.language,
        isDark: widget.isDark,
        isPro: _isPro,
        onThemeChanged: widget.onThemeChanged,
        onLanguageChanged: widget.onLanguageChanged,
        onOpenBookmarks: () => unawaited(_openBookmarks()),
        onOpenPro: () => unawaited(_openProComparison()),
        onOpenAdmin: () => unawaited(_openAdmin()),
        onSelected: _selectTab,
      ),
    );
  }

  Future<void> _openProComparison() async {
    await launchUrl(
      widget.api.resolveUri('/pro'),
      mode: LaunchMode.externalApplication,
    );
  }

  Future<void> _openAdmin() async {
    await launchUrl(
      widget.api.resolveUri('/admin'),
      mode: LaunchMode.externalApplication,
    );
  }

  Widget _buildStatsScreen() {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(28),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            CircleAvatar(
              radius: 28,
              backgroundColor: colors.surfaceContainerHighest,
              child: Icon(
                Icons.bar_chart_rounded,
                size: 28,
                color: colors.primary,
              ),
            ),
            const SizedBox(height: 16),
            Text(
              localized(
                widget.language,
                'Stats coming soon',
                'ስታቲስቲክስ በቅርቡ ይመጣል',
              ),
              style: theme.textTheme.titleLarge,
              textAlign: TextAlign.center,
            ),
            const SizedBox(height: 8),
            Text(
              localized(
                widget.language,
                'Your reading progress and insights will appear here.',
                'የንባብ ሂደትዎ እና ስታቲስቲክስ እዚህ ይታያል።',
              ),
              style: theme.textTheme.bodyMedium?.copyWith(
                color: colors.onSurfaceVariant,
              ),
              textAlign: TextAlign.center,
            ),
            const SizedBox(height: 18),
            FilledButton.tonal(
              onPressed: () => _selectTab(1),
              child: Text(
                localized(widget.language, 'Browse Library', 'ወደ መጻሕፍት ሂድ'),
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _signInPrompt() => Center(
    child: Padding(
      padding: const EdgeInsets.all(28),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          Icon(
            Icons.lock_outline_rounded,
            size: 44,
            color: Theme.of(context).colorScheme.primary,
          ),
          const SizedBox(height: 14),
          Text(
            localized(
              widget.language,
              'Sign in to upload a PDF',
              'PDF ለመጫን ይግቡ',
            ),
            textAlign: TextAlign.center,
            style: Theme.of(context).textTheme.titleLarge,
          ),
          const SizedBox(height: 8),
          Text(
            localized(
              widget.language,
              'Your library is public. Uploads are saved to your account.',
              'ቤተ-መጻሕፍቱ ለሁሉም ክፍት ነው። PDF ለመጫን መለያ ያስፈልጋል።',
            ),
            textAlign: TextAlign.center,
          ),
          const SizedBox(height: 18),
          FilledButton(
            onPressed: () => unawaited(widget.onSignIn()),
            child: Text(localized(widget.language, 'Sign in', 'ግባ')),
          ),
        ],
      ),
    ),
  );

  Widget _buildBooksScreen() {
    final colors = Theme.of(context).colorScheme;
    final visibleBooks = _visibleBooks;
    final count = _books.length;

    return RefreshIndicator(
      onRefresh: () => _refresh(showErrors: false),
      child: CustomScrollView(
        physics: const AlwaysScrollableScrollPhysics(),
        slivers: [
          SliverPadding(
            padding: const EdgeInsets.fromLTRB(14, 20, 14, 18),
            sliver: SliverToBoxAdapter(
              child: Column(
                children: [
                  Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        localized(
                          widget.language,
                          'The library',
                          'መጻሕፍት',
                        ),
                        style: Theme.of(context).textTheme.headlineSmall
                            ?.copyWith(fontSize: 24, height: 1.15),
                      ),
                      const SizedBox(height: 4),
                      Text(
                        '$count ${localized(widget.language, 'books', 'መጻሕፍት')}',
                        style: Theme.of(context).textTheme.bodyMedium
                            ?.copyWith(color: colors.onSurfaceVariant),
                      ),
                    ],
                  ),
                  const SizedBox(height: 18),
                  TextField(
                    controller: _searchController,
                    textInputAction: TextInputAction.search,
                    decoration: InputDecoration(
                      hintText: localized(
                        widget.language,
                        'Filter books by title or author…',
                        'በርዕስ ወይም በደራሲ ያጣሩ…',
                      ),
                      prefixIcon: const Icon(Icons.search_rounded, size: 20),
                      suffixIcon: _searchController.text.isEmpty
                          ? null
                          : IconButton(
                              onPressed: _searchController.clear,
                              icon: const Icon(Icons.close_rounded, size: 18),
                            ),
                    ),
                  ),
                  const SizedBox(height: 11),
                  Row(
                    children: [
                      _FilterChip(
                        label: localized(widget.language, 'All', 'ሁሉም'),
                        active: !_inProgressOnly,
                        onTap: () => setState(() => _inProgressOnly = false),
                      ),
                      const SizedBox(width: 7),
                      _FilterChip(
                        label: localized(
                          widget.language,
                          'In Progress',
                          'በንባብ ላይ',
                        ),
                        active: _inProgressOnly,
                        onTap: () => setState(() => _inProgressOnly = true),
                      ),
                      const Spacer(),
                      IconButton(
                        tooltip: localized(
                          widget.language,
                          'Refresh books',
                          'መጻሕፍትን አድስ',
                        ),
                        onPressed: _refreshing ? null : () => _refresh(),
                        icon: _refreshing
                            ? const SizedBox.square(
                                dimension: 18,
                                child: CircularProgressIndicator(
                                  strokeWidth: 2,
                                ),
                              )
                            : const Icon(Icons.sync_rounded, size: 20),
                      ),
                    ],
                  ),
                  Divider(height: 24, color: colors.outline),
                  if (_error != null)
                    Container(
                      width: double.infinity,
                      margin: const EdgeInsets.only(bottom: 14),
                      padding: const EdgeInsets.all(11),
                      decoration: BoxDecoration(
                        color: colors.errorContainer,
                        borderRadius: BorderRadius.circular(10),
                      ),
                      child: Text(
                        _error!,
                        style: TextStyle(
                          color: colors.onErrorContainer,
                          fontSize: 12,
                        ),
                      ),
                    ),
                ],
              ),
            ),
          ),
          if (_loading && _books.isEmpty)
            const SliverFillRemaining(
              hasScrollBody: false,
              child: Center(child: CircularProgressIndicator()),
            )
          else if (visibleBooks.isEmpty)
            SliverFillRemaining(
              hasScrollBody: false,
              child: Center(
                child: Padding(
                  padding: const EdgeInsets.all(24),
                  child: Text(
                    _books.isEmpty
                        ? localized(
                            widget.language,
                            'No books are available yet.',
                            'በአሁኑ ጊዜ መጽሐፍት የሉም።',
                          )
                        : localized(
                            widget.language,
                            'No books match your filter.',
                            'ማጣሪያውን የሚያሟላ መጽሐፍ አልተገኘም።',
                          ),
                    textAlign: TextAlign.center,
                    style: Theme.of(context).textTheme.bodyMedium,
                  ),
                ),
              ),
            )
          else
            SliverPadding(
              padding: const EdgeInsets.fromLTRB(14, 0, 14, 16),
              sliver: SliverLayoutBuilder(
                builder: (context, constraints) {
                  final cardWidth = (constraints.crossAxisExtent - 12) / 2;
                  return SliverGrid.builder(
                    itemCount: visibleBooks.length,
                    gridDelegate: SliverGridDelegateWithFixedCrossAxisCount(
                      crossAxisCount: 2,
                      crossAxisSpacing: 12,
                      mainAxisSpacing: 14,
                      mainAxisExtent: cardWidth / (4 / 3.4) + 132,
                    ),
                    itemBuilder: (context, index) {
                      final book = visibleBooks[index];
                      return BookCard(
                        api: widget.api,
                        database: widget.database,
                        accountId: widget.accountId,
                        book: book,
                        language: widget.language,
                        onTap: () => _openBook(book),
                      );
                    },
                  );
                },
              ),
            ),
          SliverPadding(
            padding: const EdgeInsets.fromLTRB(14, 0, 14, 16),
            sliver: SliverToBoxAdapter(
              child: PlatformFooter(
                onBooks: () => setState(() => _selectedTab = 1),
                language: widget.language,
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class _FilterChip extends StatelessWidget {
  const _FilterChip({
    required this.label,
    required this.active,
    required this.onTap,
  });

  final String label;
  final bool active;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final colors = Theme.of(context).colorScheme;
    return Material(
      color: active ? colors.onSurface : colors.surface,
      borderRadius: BorderRadius.circular(999),
      child: InkWell(
        onTap: onTap,
        borderRadius: BorderRadius.circular(999),
        child: Container(
          constraints: const BoxConstraints(minHeight: 36),
          padding: const EdgeInsets.symmetric(horizontal: 14),
          alignment: Alignment.center,
          decoration: BoxDecoration(
            border: Border.all(
              color: active ? colors.onSurface : colors.outline,
            ),
            borderRadius: BorderRadius.circular(999),
          ),
          child: Text(
            label,
            style: TextStyle(
              color: active ? colors.surface : colors.onSurfaceVariant,
              fontSize: 12,
              fontWeight: FontWeight.w600,
            ),
          ),
        ),
      ),
    );
  }
}
