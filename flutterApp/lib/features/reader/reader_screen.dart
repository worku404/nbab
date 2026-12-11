// ignore_for_file: deprecated_member_use

import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart' as legacy;
import 'package:flutter_markdown_plus/flutter_markdown_plus.dart';
import 'package:material_ui/material_ui.dart';
import 'package:url_launcher/url_launcher.dart';

import '../../app/app_theme.dart';
import '../../core/api/mobile_api_client.dart';
import '../../core/books/book_asset_reference.dart';
import '../../core/books/book_repository.dart';
import '../../core/books/chapter_edit_service.dart';
import '../../core/storage/local_database.dart';

import 'edit_chapter_screen.dart';

class ReaderScreen extends StatefulWidget {
  const ReaderScreen({
    required this.api,
    required this.database,
    required this.accountId,
    required this.bookSlug,
    required this.bookTitle,
    required this.canEdit,
    required this.chapters,
    required this.initialChapter,
    required this.chapterEditService,
    required this.language,
    required this.onLanguageChanged,
    required this.isDark,
    required this.onThemeChanged,
    required this.onAllBooks,
    this.username,
    super.key,
  });

  final MobileApiClient api;
  final LocalDatabase database;
  final String accountId;
  final String bookSlug;
  final String bookTitle;
  final bool canEdit;
  final List<Map<String, dynamic>> chapters;
  final Map<String, dynamic> initialChapter;
  final ChapterEditService chapterEditService;
  final String language;
  final ValueChanged<String> onLanguageChanged;
  final bool isDark;
  final VoidCallback onThemeChanged;
  final VoidCallback onAllBooks;
  final String? username;

  @override
  State<ReaderScreen> createState() => _ReaderScreenState();
}

class _ReaderScreenState extends State<ReaderScreen> {
  final GlobalKey<ScaffoldState> _scaffoldKey = GlobalKey<ScaffoldState>();
  final TextEditingController _sidebarFilter = TextEditingController();
  late final BookRepository _repository;
  late final ScrollController _scrollController;
  late Map<String, dynamic> _chapterEntry;
  late String _readingLanguage;
  Map<String, dynamic>? _content;
  String? _error;
  bool _loading = true;
  bool _downloading = false;
  double _restoreFraction = 0;
  double _fontScale = 1;
  bool _sansFont = false;
  Timer? _saveTimer;
  final Map<String, Future<String?>> _inlineAssetPaths = {};
  int _chapterLoadGeneration = 0;

  List<Map<String, dynamic>> get _visibleChapters => widget.chapters
      .where((chapter) => chapter['language'] == _readingLanguage)
      .toList(growable: false);

  int get _chapterIndex => _visibleChapters.indexWhere(
    (chapter) => chapter['id'] == _chapterEntry['id'],
  );

  List<String> get _availableLanguages => widget.chapters
      .map((chapter) => chapter['language'])
      .whereType<String>()
      .toSet()
      .toList(growable: false);

  @override
  void initState() {
    super.initState();
    _repository = BookRepository(api: widget.api, database: widget.database);
    _scrollController = ScrollController()..addListener(_onScroll);
    _chapterEntry = widget.initialChapter;
    _readingLanguage =
        widget.initialChapter['language'] as String? ?? widget.language;
    _sidebarFilter.addListener(_refreshUi);
    _loadChapter();
  }

  @override
  void dispose() {
    _saveTimer?.cancel();
    unawaited(_persistProgress());
    _sidebarFilter
      ..removeListener(_refreshUi)
      ..dispose();
    _scrollController
      ..removeListener(_onScroll)
      ..dispose();
    super.dispose();
  }

  void _refreshUi() {
    if (mounted) setState(() {});
  }

  Future<void> _loadChapter() async {
    final requestId = ++_chapterLoadGeneration;
    final entry = _chapterEntry;
    setState(() {
      _loading = true;
      _content = null;
      _error = null;
    });
    final id = entry['id'] as int;
    final language = entry['language'] as String;
    final cached = await widget.database.getChapter(
      widget.accountId,
      widget.bookSlug,
      id,
      language,
    );
    final progress = await widget.database.getProgress(
      widget.accountId,
      widget.bookSlug,
      language,
    );
    if (!mounted || requestId != _chapterLoadGeneration) return;
    _restoreFraction = progress != null && progress['last_chapter_id'] == id
        ? (progress['scroll_fraction'] as num).toDouble()
        : 0;
    if (cached != null) {
      setState(() {
        _content = cached;
        _loading = false;
      });
      _restoreScrollPosition(requestId);
      if (widget.api.isConfigured) unawaited(_refreshChapter(requestId));
      return;
    }
    if (!widget.api.isConfigured) {
      setState(() {
        _loading = false;
        _error = localized(
          widget.language,
          'This chapter is not saved for offline reading.',
          'ይህ ምዕራፍ ከመስመር ውጭ አልተቀመጠም።',
        );
      });
      return;
    }
    await _refreshChapter(requestId);
    if (mounted && requestId == _chapterLoadGeneration && _content == null) {
      setState(() => _loading = false);
    }
  }

  Future<void> _refreshChapter(int requestId) async {
    try {
      final content = await _repository.refreshChapter(
        accountId: widget.accountId,
        slug: widget.bookSlug,
        chapter: _chapterEntry,
      );
      if (!mounted || requestId != _chapterLoadGeneration) return;
      setState(() {
        _content = content;
        _loading = false;
        _error = null;
      });
      _restoreScrollPosition(requestId);
    } on Exception catch (error) {
      if (!mounted || requestId != _chapterLoadGeneration) return;
      if (_content == null) {
        setState(() {
          _error = error.toString();
          _loading = false;
        });
      }
    }
  }

  void _restoreScrollPosition(int requestId) {
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted ||
          requestId != _chapterLoadGeneration ||
          !_scrollController.hasClients) {
        return;
      }
      final offset = _scrollController.position.maxScrollExtent *
          _restoreFraction.clamp(0.0, 1.0).toDouble();
      _scrollController.jumpTo(offset);
      unawaited(_persistProgress());
    });
  }

  void _onScroll() {
    _saveTimer?.cancel();
    _saveTimer = Timer(const Duration(milliseconds: 700), _persistProgress);
  }

  Future<void> _persistProgress() async {
    if (!_scrollController.hasClients) return;
    final maxExtent = _scrollController.position.maxScrollExtent;
    final fraction = maxExtent <= 0
        ? 0.0
        : (_scrollController.offset / maxExtent).clamp(0.0, 1.0).toDouble();
    final language = _chapterEntry['language'] as String;
    final previous = await widget.database.getProgress(
      widget.accountId,
      widget.bookSlug,
      language,
    );
    final completed = previous?['completed_chapters'] is Set<int>
        ? Set<int>.from(previous!['completed_chapters'] as Set<int>)
        : <int>{};
    final id = _chapterEntry['id'] as int;
    if (fraction >= 0.98) completed.add(id);
    await widget.database.saveProgress(
      accountId: widget.accountId,
      slug: widget.bookSlug,
      language: language,
      lastChapterId: id,
      scrollFraction: fraction,
      completedChapters: completed,
    );
  }

  Future<void> _editChapter() async {
    final content = _content;
    if (content == null) return;
    final saved = await Navigator.of(context).push<String>(
      MaterialPageRoute<String>(
        builder: (_) => EditChapterScreen(
          api: widget.api,
          database: widget.database,
          chapterEditService: widget.chapterEditService,
          accountId: widget.accountId,
          bookSlug: widget.bookSlug,
          chapterId: _chapterEntry['id'] as int,
          language: _chapterEntry['language'] as String,
          title: content['title'] as String? ?? _chapterTitle,
          bodyMarkdown: content['body_markdown'] as String? ?? '',
          baseEtag: content['etag'] as String? ?? '',
          readingSeconds: content['reading_seconds'] as int? ?? 0,
        ),
      ),
    );
    if (saved != null && mounted) {
      await _loadChapter();
      if (mounted) {
        final message = switch (saved) {
          'failed' => 'Saved locally, but the server rejected the edit. Your local copy is retained.',
          'pending' => 'Saved locally. Server sync will retry when online.',
          _ => 'Chapter saved to your account and cached on this device.',
        };
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(message)));
      }
    }
  }

  Future<void> _selectChapter(Map<String, dynamic> chapter) async {
    _saveTimer?.cancel();
    await _persistProgress();
    if (!mounted) return;
    setState(() {
      _chapterEntry = chapter;
      _readingLanguage = chapter['language'] as String? ?? _readingLanguage;
      _restoreFraction = 0;
      _content = null;
      _inlineAssetPaths.clear();
    });
    if (_scrollController.hasClients) _scrollController.jumpTo(0);
    await _loadChapter();
  }

  Future<void> _changeChapter(int index) async {
    final chapters = _visibleChapters;
    if (index < 0 || index >= chapters.length) return;
    await _selectChapter(chapters[index]);
  }

  Future<void> _switchLanguage(String language) async {
    if (language == _readingLanguage || !_availableLanguages.contains(language)) {
      return;
    }
    final currentId = _chapterEntry['id'];
    final targetChapters = widget.chapters
        .where((chapter) => chapter['language'] == language)
        .toList(growable: false);
    if (targetChapters.isEmpty) return;
    final target = targetChapters.firstWhere(
      (chapter) => chapter['id'] == currentId,
      orElse: () => targetChapters.first,
    );
    widget.onLanguageChanged(language);
    await _selectChapter(target);
  }

  String get _chapterTitle {
    final title = (_content?['title'] as String? ??
            _chapterEntry['title'] as String? ??
            '')
        .trim();
    return title.isEmpty ? 'Chapter ${_chapterEntry['id']}' : title;
  }

  Widget _buildInlineImage(Uri uri, String? alt) {
    final reference = BookAssetReference.parse(
      uri.toString(),
      bookSlug: widget.bookSlug,
    );
    if (reference == null) return const SizedBox.shrink();

    final future = _inlineAssetPaths.putIfAbsent(
      reference.path,
      () => _repository.cacheBookAsset(
        accountId: widget.accountId,
        slug: widget.bookSlug,
        remotePath: reference.path,
      ),
    );
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 12),
      child: FutureBuilder<String?>(
        future: future,
        builder: (context, snapshot) {
          final path = snapshot.data;
          if (path == null) {
            return SizedBox(
              height: 72,
              child: Center(
                child: snapshot.connectionState == ConnectionState.waiting
                    ? const CircularProgressIndicator(strokeWidth: 2)
                    : Icon(
                        Icons.broken_image_outlined,
                        color: Theme.of(context).colorScheme.onSurfaceVariant,
                      ),
              ),
            );
          }
          return Center(
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxHeight: 360),
              child: Image.file(
                File(path),
                width: double.infinity,
                fit: BoxFit.contain,
                semanticLabel: alt,
                errorBuilder: (_, _, _) => Icon(
                  Icons.broken_image_outlined,
                  color: Theme.of(context).colorScheme.onSurfaceVariant,
                ),
              ),
            ),
          );
        },
      ),
    );
  }

  Future<void> _showAppearance() async {
    await showModalBottomSheet<void>(
      context: context,
      showDragHandle: true,
      builder: (sheetContext) => StatefulBuilder(
        builder: (context, setSheetState) {
          final colors = Theme.of(context).colorScheme;
          return SafeArea(
            child: Padding(
              padding: const EdgeInsets.fromLTRB(22, 0, 22, 22),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Text(
                    localized(widget.language, 'Reading appearance', 'የንባብ መልክ'),
                    style: Theme.of(context).textTheme.titleLarge,
                  ),
                  const SizedBox(height: 14),
                  Row(
                    children: [
                      Expanded(child: Text(localized(widget.language, 'Text size', 'የፊደል መጠን'))),
                      Text('${(_fontScale * 100).round()}%'),
                    ],
                  ),
                  Slider(
                    value: _fontScale,
                    min: 0.85,
                    max: 1.5,
                    divisions: 13,
                    onChanged: (value) {
                      setState(() => _fontScale = value);
                      setSheetState(() {});
                    },
                  ),
                  const SizedBox(height: 6),
                  SwitchListTile.adaptive(
                    contentPadding: EdgeInsets.zero,
                    value: widget.isDark,
                    title: Text(localized(widget.language, 'Dark reading theme', 'ጨለማ የንባብ ገጽታ')),
                    onChanged: (_) => widget.onThemeChanged(),
                  ),
                  SegmentedButton<bool>(
                    segments: [
                      ButtonSegment<bool>(
                        value: false,
                        label: Text(localized(widget.language, 'Serif', 'ሰሪፍ')),
                      ),
                      ButtonSegment<bool>(
                        value: true,
                        label: Text(localized(widget.language, 'Sans serif', 'ሳንስ ሰሪፍ')),
                      ),
                    ],
                    selected: {_sansFont},
                    showSelectedIcon: false,
                    onSelectionChanged: (values) {
                      setState(() => _sansFont = values.first);
                      setSheetState(() {});
                    },
                    style: ButtonStyle(
                      foregroundColor: WidgetStatePropertyAll(colors.onSurface),
                    ),
                  ),
                ],
              ),
            ),
          );
        },
      ),
    );
  }

  Future<void> _downloadBook() async {
    if (!widget.api.isConfigured || _downloading) return;
    setState(() => _downloading = true);
    try {
      await _repository.downloadBook(
        accountId: widget.accountId,
        slug: widget.bookSlug,
        onProgress: (_, _) {},
      );
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text(localized(widget.language, 'Book saved for offline reading.', 'መጽሐፉ ከመስመር ውጭ ለማንበብ ተቀምጧል።')),
          ),
        );
      }
    } on Exception catch (error) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text(error.toString())),
        );
      }
    } finally {
      if (mounted) setState(() => _downloading = false);
    }
  }

  List<Map<String, dynamic>> get _filteredSidebarChapters {
    final query = _sidebarFilter.text.trim().toLowerCase();
    final chapters = _visibleChapters;
    if (query.isEmpty) return chapters;
    return chapters.where((chapter) {
      final text = '${chapter['id']} ${chapter['title'] ?? ''} ${chapter['label'] ?? ''}';
      return text.toLowerCase().contains(query);
    }).toList(growable: false);
  }

  Widget _buildSidebar(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final chapters = _filteredSidebarChapters;
    final currentIndex = _chapterIndex;
    final progress = _visibleChapters.isEmpty
        ? 0.0
        : ((currentIndex + 1) / _visibleChapters.length)
            .clamp(0.0, 1.0)
            .toDouble();

    return Drawer(
      width: (MediaQuery.sizeOf(context).width * 0.86)
          .clamp(300.0, 440.0)
          .toDouble(),
      backgroundColor: colors.surface,
      child: SafeArea(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Padding(
              padding: const EdgeInsets.fromLTRB(20, 14, 12, 12),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          widget.bookTitle,
                          maxLines: 2,
                          overflow: TextOverflow.ellipsis,
                          style: theme.textTheme.titleLarge?.copyWith(fontSize: 22),
                        ),
                        const SizedBox(height: 4),
                        Text(
                          widget.bookTitle,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: theme.textTheme.bodyMedium?.copyWith(
                            color: colors.onSurfaceVariant,
                          ),
                        ),
                      ],
                    ),
                  ),
                  IconButton(
                    tooltip: localized(widget.language, 'Close contents', 'ዝጋ'),
                    onPressed: () => Navigator.of(context).pop(),
                    icon: const Icon(Icons.close),
                  ),
                ],
              ),
            ),
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 0, 16, 14),
              child: Container(
                padding: const EdgeInsets.all(14),
                decoration: BoxDecoration(
                  color: colors.surfaceContainerHighest,
                  border: Border.all(color: colors.outline),
                  borderRadius: BorderRadius.circular(18),
                ),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      children: [
                        Container(
                          width: 48,
                          height: 48,
                          alignment: Alignment.center,
                          decoration: BoxDecoration(
                            color: colors.primary.withValues(alpha: 0.12),
                            border: Border.all(color: colors.primary.withValues(alpha: 0.4)),
                            borderRadius: BorderRadius.circular(13),
                          ),
                          child: Text(
                            (widget.username?.isNotEmpty == true
                                    ? widget.username![0]
                                    : 'N')
                                .toUpperCase(),
                            style: TextStyle(
                              color: colors.primary,
                              fontFamily: 'serif',
                              fontSize: 22,
                              fontWeight: FontWeight.w700,
                            ),
                          ),
                        ),
                        const SizedBox(width: 12),
                        Expanded(
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text(
                                widget.username == null
                                    ? localized(widget.language, 'Reading offline', 'ከመስመር ውጭ እያነበቡ ነው')
                                    : localized(widget.language, 'Welcome back', 'እንኳን ደህና መጡ'),
                                style: theme.textTheme.bodySmall?.copyWith(
                                  color: colors.onSurfaceVariant,
                                ),
                              ),
                              Text(
                                widget.username ?? localized(widget.language, 'Guest', 'እንግዳ'),
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: theme.textTheme.titleMedium,
                              ),
                            ],
                          ),
                        ),
                      ],
                    ),
                    const SizedBox(height: 14),
                    Row(
                      children: [
                        Expanded(
                          child: Text(
                            localized(widget.language, 'Reading progress', 'የንባብ እድገት'),
                            style: theme.textTheme.bodySmall?.copyWith(
                              color: colors.onSurfaceVariant,
                            ),
                          ),
                        ),
                        Text('${(progress * 100).round()}%  '),
                        Text(
                          '${currentIndex < 0 ? 0 : currentIndex + 1} / ${_visibleChapters.length}',
                          style: theme.textTheme.labelMedium,
                        ),
                      ],
                    ),
                    const SizedBox(height: 8),
                    ClipRRect(
                      borderRadius: BorderRadius.circular(999),
                      child: LinearProgressIndicator(
                        value: progress,
                        minHeight: 7,
                        backgroundColor: colors.surface,
                      ),
                    ),
                  ],
                ),
              ),
            ),
            const Divider(height: 1),
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 12, 16, 10),
              child: TextField(
                controller: _sidebarFilter,
                decoration: InputDecoration(
                  hintText: localized(widget.language, 'Filter chapters…', 'ምዕራፎችን ያጣሩ…'),
                  prefixIcon: const Icon(Icons.search, size: 19),
                  isDense: true,
                  contentPadding: const EdgeInsets.symmetric(vertical: 10),
                ),
              ),
            ),
            Expanded(
              child: ListView.builder(
                padding: const EdgeInsets.fromLTRB(9, 0, 9, 8),
                itemCount: chapters.length,
                itemBuilder: (context, index) {
                  final chapter = chapters[index];
                  final isCurrent = chapter['id'] == _chapterEntry['id'];
                  final id = chapter['id'];
                  final title = (chapter['title'] as String? ?? '').trim();
                  return Padding(
                    padding: const EdgeInsets.only(bottom: 3),
                    child: Material(
                      color: isCurrent
                          ? colors.primary.withValues(alpha: 0.12)
                          : Colors.transparent,
                      borderRadius: BorderRadius.circular(12),
                      child: InkWell(
                        borderRadius: BorderRadius.circular(12),
                        onTap: () async {
                          Navigator.of(context).pop();
                          await _selectChapter(chapter);
                        },
                        child: Container(
                          constraints: const BoxConstraints(minHeight: 52),
                          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 9),
                          decoration: BoxDecoration(
                            border: isCurrent
                                ? Border(left: BorderSide(color: colors.primary, width: 3))
                                : null,
                            borderRadius: BorderRadius.circular(12),
                          ),
                          child: Row(
                            children: [
                              SizedBox(
                                width: 28,
                                child: Text(
                                  '$id',
                                  style: TextStyle(
                                    color: isCurrent ? colors.primary : colors.onSurfaceVariant,
                                    fontWeight: FontWeight.w700,
                                    fontSize: 12,
                                  ),
                                ),
                              ),
                              Expanded(
                                child: Text(
                                  title.isEmpty
                                      ? localized(widget.language, 'Coming soon', 'በቅርቡ')
                                      : title,
                                  maxLines: 2,
                                  overflow: TextOverflow.ellipsis,
                                  style: theme.textTheme.bodyLarge?.copyWith(
                                    fontWeight: isCurrent ? FontWeight.w700 : FontWeight.w500,
                                    fontSize: 13,
                                  ),
                                ),
                              ),
                              if (isCurrent)
                                Icon(Icons.check_circle, color: colors.secondary, size: 17),
                            ],
                          ),
                        ),
                      ),
                    ),
                  );
                },
              ),
            ),
            const Divider(height: 1),
            Padding(
              padding: const EdgeInsets.fromLTRB(14, 5, 14, 8),
              child: Row(
                children: [
                  TextButton(
                    onPressed: widget.onAllBooks,
                    child: Text(localized(widget.language, 'All books', 'ሁሉም መጻሕፍት')),
                  ),
                  const Spacer(),
                  IconButton(
                    tooltip: 'GitHub',
                    onPressed: () async {
                      await launchUrl(Uri.parse('https://github.com/worku404'));
                    },
                    icon: const Icon(Icons.code_rounded),
                  ),
                  IconButton(
                    tooltip: 'Telegram',
                    onPressed: () async {
                      await launchUrl(Uri.parse('https://t.me/worku404'));
                    },
                    icon: const Icon(Icons.send_outlined),
                  ),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }

  Future<void> _showMoreMenu() async {
    final action = await showModalBottomSheet<String>(
      context: context,
      showDragHandle: true,
      builder: (context) => SafeArea(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            ListTile(
              leading: const Icon(Icons.list_alt_outlined),
              title: Text(localized(widget.language, 'Table of contents', 'የመጽሐፉ ይዘት')),
              onTap: () => Navigator.pop(context, 'contents'),
            ),
            ListTile(
              leading: _downloading
                  ? const SizedBox.square(
                      dimension: 20,
                      child: CircularProgressIndicator(strokeWidth: 2),
                    )
                  : const Icon(Icons.download_for_offline_outlined),
              title: Text(localized(widget.language, 'Download book for offline reading', 'ከመስመር ውጭ ለማንበብ አውርድ')),
              onTap: _downloading ? null : () => Navigator.pop(context, 'download'),
            ),
            if (widget.canEdit)
              ListTile(
                leading: const Icon(Icons.edit_outlined),
                title: Text(localized(widget.language, 'Edit chapter', 'ምዕራፍ አርትዕ')),
                onTap: () => Navigator.pop(context, 'edit'),
              ),
            ListTile(
              leading: const Icon(Icons.home_outlined),
              title: Text(localized(widget.language, 'Back to book details', 'ወደ መጽሐፉ ተመለስ')),
              onTap: () => Navigator.pop(context, 'details'),
            ),
          ],
        ),
      ),
    );
    switch (action) {
      case 'contents':
        _scaffoldKey.currentState?.openDrawer();
      case 'download':
        unawaited(_downloadBook());
      case 'edit':
        unawaited(_editChapter());
      case 'details':
        if (mounted) Navigator.of(context).maybePop();
      case null:
        return;
    }
  }

  @override
  Widget build(BuildContext context) {
    final index = _chapterIndex;
    final chapters = _visibleChapters;
    final body = _content?['body_markdown'] as String? ?? '';
    final colors = Theme.of(context).colorScheme;
    final isAmharic = _readingLanguage == 'am';

    return Scaffold(
      key: _scaffoldKey,
      drawer: _buildSidebar(context),
      backgroundColor: Theme.of(context).scaffoldBackgroundColor,
      body: Column(
        children: [
          SafeArea(
            bottom: false,
            child: Container(
              height: 58,
              padding: const EdgeInsets.symmetric(horizontal: 12),
              decoration: BoxDecoration(
                color: Theme.of(context).scaffoldBackgroundColor,
                border: Border(bottom: BorderSide(color: colors.outline)),
              ),
              child: Row(
                children: [
                  IconButton(
                    tooltip: localized(widget.language, 'Contents', 'ይዘት'),
                    onPressed: () => _scaffoldKey.currentState?.openDrawer(),
                    icon: const Icon(Icons.menu_rounded),
                  ),
                  IconButton(
                    tooltip: localized(widget.language, 'Back to book', 'ወደ መጽሐፉ ተመለስ'),
                    onPressed: () => Navigator.of(context).maybePop(),
                    icon: const Icon(Icons.home_outlined),
                  ),
                  Expanded(
                    child: Text(
                      widget.bookTitle,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: Theme.of(context).textTheme.titleMedium?.copyWith(
                        fontWeight: FontWeight.w500,
                        fontSize: 17,
                      ),
                    ),
                  ),
                  TextButton(
                    onPressed: _showAppearance,
                    style: TextButton.styleFrom(
                      foregroundColor: colors.onSurface,
                      minimumSize: const Size(42, 42),
                      padding: const EdgeInsets.symmetric(horizontal: 6),
                    ),
                    child: const Text(
                      'Aa',
                      style: TextStyle(fontSize: 17, fontWeight: FontWeight.w600),
                    ),
                  ),
                  if (_availableLanguages.length > 1)
                    _ReaderLanguageToggle(
                      selected: _readingLanguage,
                      languages: _availableLanguages,
                      onSelected: _switchLanguage,
                    ),
                ],
              ),
            ),
          ),
          Expanded(
            child: _loading && _content == null
                ? const Center(child: CircularProgressIndicator())
                : _content == null
                ? Center(
                    child: Padding(
                      padding: const EdgeInsets.all(24),
                      child: Column(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          Icon(Icons.cloud_off_outlined, size: 44, color: colors.onSurfaceVariant),
                          const SizedBox(height: 12),
                          Text(_error ?? localized(widget.language, 'Chapter unavailable', 'ምዕራፉ አልተገኘም')),
                          const SizedBox(height: 14),
                          if (widget.api.isConfigured)
                            OutlinedButton.icon(
                              onPressed: _loadChapter,
                              icon: const Icon(Icons.refresh),
                              label: Text(localized(widget.language, 'Retry', 'እንደገና ሞክር')),
                            ),
                        ],
                      ),
                    ),
                  )
                : Stack(
                    children: [
                      Scrollbar(
                        controller: _scrollController,
                        child: SingleChildScrollView(
                          controller: _scrollController,
                          padding: const EdgeInsets.fromLTRB(22, 42, 22, 112),
                          child: Center(
                            child: ConstrainedBox(
                              constraints: const BoxConstraints(maxWidth: 760),
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.stretch,
                                children: [
                                  Row(
                                    children: [
                                      Text(
                                        '${localized(widget.language, 'CHAPTER', 'ምዕራፍ')} ${_chapterEntry['id']}',
                                        style: Theme.of(context).textTheme.labelLarge?.copyWith(
                                          color: colors.primary,
                                          fontWeight: FontWeight.w800,
                                          letterSpacing: isAmharic ? 0 : 1.2,
                                        ),
                                      ),
                                      const SizedBox(width: 12),
                                      Container(width: 42, height: 1.5, color: colors.secondary),
                                    ],
                                  ),
                                  const SizedBox(height: 18),
                                  Text(
                                    _chapterTitle,
                                    style: Theme.of(context).textTheme.headlineSmall?.copyWith(
                                      fontFamily: 'serif',
                                      fontSize: 36,
                                      height: isAmharic ? 1.32 : 1.12,
                                      letterSpacing: isAmharic ? 0 : -0.8,
                                      fontWeight: FontWeight.w500,
                                    ),
                                  ),
                                  Padding(
                                    padding: const EdgeInsets.symmetric(vertical: 22),
                                    child: Divider(height: 1, color: colors.outline),
                                  ),
                                  if (_loading)
                                    const LinearProgressIndicator(minHeight: 2),
                                  legacy.Material(
                                    type: legacy.MaterialType.transparency,
                                    child: MarkdownBody(
                                      data: body,
                                      selectable: true,
                                      imageBuilder: (uri, title, alt) =>
                                          _buildInlineImage(uri, alt),
                                      styleSheet: MarkdownStyleSheet.fromTheme(
                                        legacy.Theme.of(context),
                                      ).copyWith(
                                        p: TextStyle(
                                          color: colors.onSurface,
                                          fontFamily: _sansFont ? 'sans-serif' : 'serif',
                                          fontSize: 18 * _fontScale,
                                          height: 1.85,
                                        ),
                                        h1: TextStyle(
                                          color: colors.onSurface,
                                          fontFamily: 'serif',
                                          fontSize: 30 * _fontScale,
                                          height: 1.25,
                                        ),
                                        h2: TextStyle(
                                          color: colors.onSurface,
                                          fontFamily: 'serif',
                                          fontSize: 25 * _fontScale,
                                          height: 1.3,
                                        ),
                                        h3: TextStyle(
                                          color: colors.onSurface,
                                          fontFamily: 'serif',
                                          fontSize: 21 * _fontScale,
                                          height: 1.35,
                                        ),
                                        blockquote: TextStyle(
                                          color: colors.onSurfaceVariant,
                                          fontFamily: _sansFont ? 'sans-serif' : 'serif',
                                          fontSize: 18 * _fontScale,
                                          height: 1.85,
                                        ),
                                        a: TextStyle(color: colors.primary),
                                        code: TextStyle(
                                          color: colors.onSurface,
                                          backgroundColor: colors.surfaceContainerHighest,
                                        ),
                                      ),
                                    ),
                                  ),
                                  if (_error != null && !_loading) ...[
                                    const SizedBox(height: 16),
                                    Text(
                                      localized(widget.language, 'Showing the saved copy. Could not check for updates.', 'የተቀመጠውን ቅጂ እያሳየ ነው። ዝመና ማረጋገጥ አልተቻለም።'),
                                      style: Theme.of(context).textTheme.labelMedium,
                                    ),
                                  ],
                                  const SizedBox(height: 28),
                                  Row(
                                    mainAxisAlignment: MainAxisAlignment.spaceBetween,
                                    children: [
                                      TextButton.icon(
                                        onPressed: index > 0 ? () => _changeChapter(index - 1) : null,
                                        icon: const Icon(Icons.arrow_back),
                                        label: Text(localized(widget.language, 'Previous', 'ቀዳሚ')),
                                      ),
                                      Text(
                                        '${index < 0 ? 0 : index + 1} / ${chapters.length}',
                                        style: Theme.of(context).textTheme.labelMedium,
                                      ),
                                      TextButton.icon(
                                        onPressed: index >= 0 && index < chapters.length - 1
                                            ? () => _changeChapter(index + 1)
                                            : null,
                                        icon: const Icon(Icons.arrow_forward),
                                        label: Text(localized(widget.language, 'Next', 'ቀጣይ')),
                                      ),
                                    ],
                                  ),
                                ],
                              ),
                            ),
                          ),
                        ),
                      ),
                      Positioned(
                        right: 20,
                        bottom: 14,
                        child: SafeArea(
                          top: false,
                          child: Row(
                            children: [
                              _ReaderFloatingButton(
                                tooltip: localized(widget.language, 'Reading appearance', 'የንባብ መልክ'),
                                onPressed: _showAppearance,
                                child: const Text('Aa', style: TextStyle(fontWeight: FontWeight.w700, fontSize: 16)),
                              ),
                              const SizedBox(width: 10),
                              _ReaderFloatingButton(
                                tooltip: localized(widget.language, 'More options', 'ተጨማሪ አማራጮች'),
                                onPressed: _showMoreMenu,
                                child: const Icon(Icons.more_horiz, size: 22),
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

class _ReaderLanguageToggle extends StatelessWidget {
  const _ReaderLanguageToggle({
    required this.selected,
    required this.languages,
    required this.onSelected,
  });

  final String selected;
  final List<String> languages;
  final ValueChanged<String> onSelected;

  @override
  Widget build(BuildContext context) {
    final colors = Theme.of(context).colorScheme;
    return Container(
      height: 42,
      padding: const EdgeInsets.all(3),
      decoration: BoxDecoration(
        color: colors.surface,
        border: Border.all(color: colors.outline),
        borderRadius: BorderRadius.circular(999),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          for (final language in languages)
            InkWell(
              borderRadius: BorderRadius.circular(999),
              onTap: () => onSelected(language),
              child: Container(
                constraints: const BoxConstraints(minWidth: 34),
                padding: const EdgeInsets.symmetric(horizontal: 9),
                alignment: Alignment.center,
                decoration: BoxDecoration(
                  color: language == selected ? colors.onSurface : Colors.transparent,
                  borderRadius: BorderRadius.circular(999),
                ),
                child: Text(
                  language == 'am' ? 'አማ' : language.toUpperCase(),
                  style: TextStyle(
                    color: language == selected ? colors.surface : colors.onSurfaceVariant,
                    fontWeight: FontWeight.w700,
                    fontSize: 12,
                  ),
                ),
              ),
            ),
        ],
      ),
    );
  }
}

class _ReaderFloatingButton extends StatelessWidget {
  const _ReaderFloatingButton({
    required this.tooltip,
    required this.onPressed,
    required this.child,
  });

  final String tooltip;
  final VoidCallback onPressed;
  final Widget child;

  @override
  Widget build(BuildContext context) {
    final colors = Theme.of(context).colorScheme;
    return Material(
      color: colors.surface,
      shape: const CircleBorder(),
      elevation: 4,
      child: IconButton(
        tooltip: tooltip,
        onPressed: onPressed,
        style: IconButton.styleFrom(
          foregroundColor: colors.onSurface,
          fixedSize: const Size(52, 52),
          side: BorderSide(color: colors.outline),
        ),
        icon: child,
      ),
    );
  }
}
