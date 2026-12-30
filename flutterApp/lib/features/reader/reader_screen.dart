// ignore_for_file: deprecated_member_use

import 'dart:async';
import 'dart:io';

import 'package:flutter/foundation.dart' show ValueListenable, ValueNotifier;
import 'package:flutter/material.dart' as legacy;
import 'package:flutter/rendering.dart' show RenderBox;
import 'package:flutter/widgets.dart' show ValueListenableBuilder;
import 'package:flutter_markdown_plus/flutter_markdown_plus.dart';
import 'package:flutter_svg/flutter_svg.dart';
import 'package:just_audio/just_audio.dart';
import 'package:material_ui/material_ui.dart';
import 'package:url_launcher/url_launcher.dart';

import '../../app/app_theme.dart';
import '../../core/api/api_error_message.dart';
import '../../core/api/mobile_api_client.dart';
import '../../core/books/book_asset_reference.dart';
import '../../core/books/book_repository.dart';
import '../../core/books/chapter_edit_service.dart';
import '../../core/storage/local_database.dart';

import 'edit_chapter_screen.dart';
import 'markdown_callouts.dart';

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
    this.bookMetadata,
    this.isDownloaded = false,
    this.supportedLanguages = const [],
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
  final Map<String, dynamic>? bookMetadata;
  final bool isDownloaded;
  final List<String> supportedLanguages;

  @override
  State<ReaderScreen> createState() => _ReaderScreenState();
}

class _ReaderScreenState extends State<ReaderScreen>
    with WidgetsBindingObserver {
  static const _readerThemeKey = 'nebab_reader_theme';
  static const _readerFontSizeKey = 'nebab_reader_font_size';
  static const _readerFontFamilyKey = 'nebab_reader_font_family';
  static const _chapterPrefetchThreshold = 0.75;
  static const _chapterBoundaryRange = 1 - _chapterPrefetchThreshold;
  static const _readerThemeNames = [
    'light',
    'dark',
    'twilight',
    'aurora',
    'ember',
    'camellia',
    'midnight',
  ];
  static const _fontScaleValues = [0.86, 0.93, 1.0, 1.09, 1.19];
  static const _websiteFontSizes = [0.98, 1.06, 1.14, 1.24, 1.36];

  final GlobalKey<ScaffoldState> _scaffoldKey = GlobalKey<ScaffoldState>();
  late final AudioPlayer _backgroundMusicPlayer;
  final TextEditingController _sidebarFilter = TextEditingController();
  final GlobalKey _readerViewportKey = GlobalKey();
  late final BookRepository _repository;
  late final ScrollController _scrollController;
  late Map<String, dynamic> _chapterEntry;
  late String _readingLanguage;
  Map<String, dynamic>? _content;
  final List<_ReaderStreamChapter> _streamChapters = [];
  final Map<int, _ReaderStreamChapter> _streamChaptersById = {};
  final Map<String, _ReaderChapterBoundary> _chapterBoundaries = {};
  final Map<int, Future<Map<String, dynamic>>> _chapterRequests = {};
  String? _error;
  bool _loading = true;
  bool _downloading = false;
  late bool _isDownloaded;
  double _restoreFraction = 0;
  int _fontSizeIndex = 2;
  String _readerTheme = 'system';
  bool _sansFont = false;
  bool _languageUnavailable = false;
  bool _backgroundMusicPlaying = false;
  bool _backgroundMusicLoading = false;
  bool _backgroundMusicAssetReady = false;
  Timer? _saveTimer;
  final Map<String, Future<String?>> _inlineAssetPaths = {};
  final Set<String> _inlineAssetRetries = {};
  Set<int> _completedChapters = {};
  Set<int> _bookmarkedChapterIds = {};
  bool _bookmarkAccessAllowed = false;
  bool _bookmarkBusy = false;
  int _chapterLoadGeneration = 0;
  int _streamGeneration = 0;
  double _lastScrollOffset = 0;

  double get _fontScale => _fontScaleValues[_fontSizeIndex];

  String get _activeReaderTheme {
    if (_readerTheme != 'system') return _readerTheme;
    return WidgetsBinding.instance.platformDispatcher.platformBrightness ==
            Brightness.dark
        ? 'dark'
        : 'light';
  }

  List<Map<String, dynamic>> get _visibleChapters => widget.chapters
      .where((chapter) => chapter['language'] == _readingLanguage)
      .toList(growable: false);

  int get _chapterIndex => _visibleChapters.indexWhere(
    (chapter) => chapter['id'] == _chapterEntry['id'],
  );

  bool get _currentChapterBookmarked =>
      _bookmarkedChapterIds.contains(_chapterEntry['id']);

  String get _bookmarkTooltip => !_bookmarkAccessAllowed
      ? widget.username == null
            ? localized(
                widget.language,
                'Sign in and explore Pro bookmarks',
                '\u12ed\u130d\u1261\u1293 Pro \u12d5\u120d\u1263\u1276\u127d\u1295 \u12ed\u1218\u120d\u12a8\u1271',
              )
            : localized(
                widget.language,
                'Bookmarks are a Pro feature',
                '\u12d5\u120d\u1263\u1276\u127d \u12e8Pro \u1263\u1205\u122a \u12a8\u1293\u1278\u12cd',
              )
      : localized(
          widget.language,
          _currentChapterBookmarked
              ? 'Remove chapter bookmark'
              : 'Bookmark this chapter',
          _currentChapterBookmarked
              ? '\u12e8\u121d\u12d5\u122b\u134d \u12d5\u120d\u1263\u1275\u1295 \u12eb\u1235\u12c8\u130d\u12f1'
              : '\u12ed\u1205\u1295 \u121d\u12d5\u122b\u134d \u12d5\u120d\u1263\u1275 \u12eb\u12f5\u122d\u1309',
        );

  List<String> get _availableLanguages {
    final languages = widget.supportedLanguages.toSet();
    languages.addAll(
      widget.chapters.map((chapter) => chapter['language']).whereType<String>(),
    );
    languages.add(_readingLanguage);
    return languages.toList(growable: false);
  }

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _backgroundMusicPlayer = AudioPlayer();
    _repository = BookRepository(api: widget.api, database: widget.database);
    _scrollController = ScrollController()..addListener(_onScroll);
    _chapterEntry = widget.initialChapter;
    _readingLanguage =
        widget.initialChapter['language'] as String? ?? widget.language;
    _isDownloaded = widget.isDownloaded;
    _sidebarFilter.addListener(_refreshUi);
    unawaited(_loadReaderThemePreference());
    unawaited(_loadReaderFontPreferences());
    if (widget.username != null && widget.api.isConfigured) {
      unawaited(_loadBookmarks());
    }
    _loadChapter();
  }

  Future<void> _loadBookmarks() async {
    try {
      final response = await widget.api.getJson(
        '/api/books/${Uri.encodeComponent(widget.bookSlug)}/bookmarks',
      );
      final ids = response['chapter_ids'];
      if (ids is! List) {
        throw const ApiException('The bookmark response is invalid.');
      }
      if (!mounted) return;
      setState(() {
        _bookmarkedChapterIds = ids
            .whereType<num>()
            .map((id) => id.toInt())
            .toSet();
        _bookmarkAccessAllowed = true;
      });
    } on ApiException catch (error) {
      if (!mounted) return;
      if (error.statusCode == 403) {
        setState(() {
          _bookmarkAccessAllowed = false;
        });
        return;
      }
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(friendlyApiError(error, widget.language))),
      );
    }
  }

  Future<void> _toggleChapterBookmark() async {
    if (_bookmarkBusy || !_bookmarkAccessAllowed) return;
    final chapterId = _chapterEntry['id'];
    if (chapterId is! int) return;
    final wasBookmarked = _bookmarkedChapterIds.contains(chapterId);
    setState(() => _bookmarkBusy = true);
    try {
      final path =
          '/api/books/${Uri.encodeComponent(widget.bookSlug)}/bookmarks/$chapterId';
      final result = wasBookmarked
          ? await widget.api.deleteJson(path)
          : await widget.api.putJson(path, const {});
      if (result['bookmarked'] != !wasBookmarked) {
        throw const ApiException('The bookmark response is invalid.');
      }
      if (!mounted) return;
      setState(() {
        if (wasBookmarked) {
          _bookmarkedChapterIds.remove(chapterId);
        } else {
          _bookmarkedChapterIds.add(chapterId);
        }
      });
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(
            localized(
              widget.language,
              wasBookmarked ? 'Bookmark removed.' : 'Chapter bookmarked.',
              wasBookmarked ? 'ዕልባቱ ተወግዷል።' : 'ምዕራፉ ዕልባት ተደርጓል።',
            ),
          ),
        ),
      );
    } on Exception catch (error) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text(
              error is ApiException
                  ? friendlyApiError(error, widget.language)
                  : error.toString(),
            ),
          ),
        );
      }
    } finally {
      if (mounted) setState(() => _bookmarkBusy = false);
    }
  }

  Future<void> _openProComparison() async {
    final uri = widget.api.resolveUri('/pro');
    await launchUrl(uri, mode: LaunchMode.externalApplication);
  }

  @override
  void didChangePlatformBrightness() {
    if (_readerTheme == 'system' && mounted) setState(() {});
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _saveTimer?.cancel();
    _disposeChapterBoundaries();
    unawaited(_persistProgress());
    unawaited(_backgroundMusicPlayer.dispose());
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

  Future<void> _loadReaderFontPreferences() async {
    final values = await Future.wait([
      widget.database.getSetting(_readerFontSizeKey),
      widget.database.getSetting(_readerFontFamilyKey),
    ]);
    final storedSize = values[0];
    final parsedSize = storedSize == null
        ? null
        : double.tryParse(storedSize.replaceFirst(RegExp(r'rem$'), '').trim());
    var sizeIndex = 2;
    if (parsedSize != null) {
      var closestDifference = double.infinity;
      for (var index = 0; index < _websiteFontSizes.length; index++) {
        final difference = (_websiteFontSizes[index] - parsedSize).abs();
        if (difference < closestDifference) {
          closestDifference = difference;
          sizeIndex = index;
        }
      }
    }
    final family = values[1] == 'sans' ? 'sans' : 'serif';
    if (!mounted) return;
    setState(() {
      _fontSizeIndex = sizeIndex;
      _sansFont = family == 'sans';
    });
    await Future.wait([
      widget.database.saveSetting(
        _readerFontSizeKey,
        '${_websiteFontSizes[sizeIndex].toStringAsFixed(2)}rem',
      ),
      widget.database.saveSetting(_readerFontFamilyKey, family),
    ]);
  }

  Future<void> _loadReaderThemePreference() async {
    final savedTheme = await widget.database.getSetting(_readerThemeKey);
    final theme =
        savedTheme == 'system' || _readerThemeNames.contains(savedTheme)
        ? savedTheme ?? 'system'
        : 'system';
    if (savedTheme != theme) {
      await widget.database.saveSetting(_readerThemeKey, theme);
    }
    if (!mounted) return;
    setState(() => _readerTheme = theme);
  }

  Future<void> _setReaderTheme(String theme) async {
    if (theme != 'system' && !_readerThemeNames.contains(theme)) return;
    setState(() => _readerTheme = theme);
    try {
      await widget.database.saveSetting(_readerThemeKey, theme);
    } on Exception {
      // A reader theme should still apply if local preference storage is unavailable.
    }
  }

  void _changeFontSize(int change, StateSetter setSheetState) {
    final next = (_fontSizeIndex + change)
        .clamp(0, _fontScaleValues.length - 1)
        .toInt();
    setState(() => _fontSizeIndex = next);
    setSheetState(() {});
    unawaited(
      widget.database.saveSetting(
        _readerFontSizeKey,
        '${_websiteFontSizes[next].toStringAsFixed(2)}rem',
      ),
    );
  }

  void _setReaderFontFamily(bool useSans, StateSetter setSheetState) {
    setState(() => _sansFont = useSans);
    setSheetState(() {});
    unawaited(
      widget.database.saveSetting(
        _readerFontFamilyKey,
        useSans ? 'sans' : 'serif',
      ),
    );
  }

  Future<void> _toggleBackgroundMusic() async {
    if (_backgroundMusicLoading) return;
    if (_backgroundMusicPlaying) {
      await _backgroundMusicPlayer.pause();
      await _backgroundMusicPlayer.seek(Duration.zero);
      if (mounted) setState(() => _backgroundMusicPlaying = false);
      return;
    }

    setState(() => _backgroundMusicLoading = true);
    try {
      if (!_backgroundMusicAssetReady) {
        await _backgroundMusicPlayer.setAsset('assets/audio/audio1.opus');
        _backgroundMusicAssetReady = true;
      } else {
        await _backgroundMusicPlayer.seek(Duration.zero);
      }
      await _backgroundMusicPlayer.setLoopMode(LoopMode.one);
      await _backgroundMusicPlayer.setVolume(0.12);
      if (!mounted) return;
      setState(() => _backgroundMusicPlaying = true);
      unawaited(
        _backgroundMusicPlayer.play().catchError((Object _) {
          _showBackgroundMusicError();
        }),
      );
    } on Exception {
      _showBackgroundMusicError();
    } finally {
      if (mounted) setState(() => _backgroundMusicLoading = false);
    }
  }

  void _showBackgroundMusicError() {
    if (!mounted) return;
    setState(() => _backgroundMusicPlaying = false);
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        content: Text(
          localized(
            widget.language,
            'Background music could not be played.',
            'የጀርባ ሙዚቃውን ማጫወት አልተቻለም።',
          ),
        ),
      ),
    );
  }

  void _disposeChapterBoundaries() {
    for (final boundary in _chapterBoundaries.values) {
      boundary.progress.dispose();
    }
    _chapterBoundaries.clear();
  }

  void _resetChapterStream() {
    _streamGeneration++;
    _disposeChapterBoundaries();
    _streamChapters.clear();
    _streamChaptersById.clear();
    _chapterRequests.clear();
    _lastScrollOffset = 0;
  }

  _ReaderStreamChapter _upsertStreamChapter(
    Map<String, dynamic> entry,
    Map<String, dynamic> content,
  ) {
    final chapterId = entry['id'] as int;
    final existing = _streamChaptersById[chapterId];
    if (existing != null) {
      existing.content = content;
      existing.entry = entry;
      return existing;
    }

    final chapter = _ReaderStreamChapter(entry: entry, content: content);
    _streamChaptersById[chapterId] = chapter;
    _streamChapters.add(chapter);
    _streamChapters.sort((left, right) {
      final leftIndex = _visibleChapters.indexWhere(
        (item) => item['id'] == left.entry['id'],
      );
      final rightIndex = _visibleChapters.indexWhere(
        (item) => item['id'] == right.entry['id'],
      );
      return leftIndex.compareTo(rightIndex);
    });
    return chapter;
  }

  Future<void> _loadChapter() async {
    final requestId = ++_chapterLoadGeneration;
    _resetChapterStream();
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
    final completed = progress?['completed_chapters'];
    setState(() {
      _restoreFraction = progress != null && progress['last_chapter_id'] == id
          ? (progress['scroll_fraction'] as num).toDouble()
          : 0;
      _completedChapters = completed is Set<int>
          ? Set<int>.from(completed)
          : <int>{};
    });
    if (cached != null) {
      setState(() {
        _content = cached;
        _loading = false;
        _upsertStreamChapter(entry, cached);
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
        _upsertStreamChapter(_chapterEntry, content);
      });
      _restoreScrollPosition(requestId);
    } on Exception catch (error) {
      if (!mounted || requestId != _chapterLoadGeneration) return;
      if (_content == null) {
        setState(() {
          _error = friendlyApiError(error, widget.language);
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
      final offset =
          _scrollController.position.maxScrollExtent *
          _restoreFraction.clamp(0.0, 1.0).toDouble();
      _scrollController.jumpTo(offset);
      unawaited(_persistProgress());
    });
  }

  void _onScroll() {
    _handleChapterStreamScroll();
    _saveTimer?.cancel();
    _saveTimer = Timer(const Duration(milliseconds: 700), _persistProgress);
  }

  RenderBox? _renderBox(GlobalKey key) {
    final renderObject = key.currentContext?.findRenderObject();
    return renderObject is RenderBox && renderObject.hasSize
        ? renderObject
        : null;
  }

  double _chapterProgress(_ReaderStreamChapter chapter) {
    if (!_scrollController.hasClients) return 0;
    final viewport = _renderBox(_readerViewportKey);
    final chapterBox = _renderBox(chapter.key);
    if (viewport == null || chapterBox == null) return 0;
    final viewportTop = viewport.localToGlobal(Offset.zero).dy;
    final chapterTop =
        _scrollController.offset +
        chapterBox.localToGlobal(Offset.zero).dy -
        viewportTop;
    final viewportHeight = _scrollController.position.viewportDimension;
    final scrollableHeight = chapterBox.size.height - viewportHeight;
    if (scrollableHeight <= 0) {
      final visibleTravel =
          viewportHeight -
          (chapterBox.localToGlobal(Offset.zero).dy - viewportTop);
      return (visibleTravel / (chapterBox.size.height + viewportHeight))
          .clamp(0.0, 1.0)
          .toDouble();
    }
    return ((_scrollController.offset - chapterTop) / scrollableHeight)
        .clamp(0.0, 1.0)
        .toDouble();
  }

  _ReaderStreamChapter? _activeChapterAtScrollPosition() {
    final viewport = _renderBox(_readerViewportKey);
    if (viewport == null) return null;
    final viewportTop = viewport.localToGlobal(Offset.zero).dy;
    final activationLine =
        viewportTop +
        (_scrollController.position.viewportDimension * 0.5).clamp(0, 360);
    _ReaderStreamChapter? nearest;
    var nearestDistance = double.infinity;
    for (final chapter in _streamChapters) {
      final box = _renderBox(chapter.key);
      if (box == null) continue;
      final top = box.localToGlobal(Offset.zero).dy;
      final bottom = top + box.size.height;
      if (top <= activationLine && bottom > activationLine) return chapter;
      final distance = (top - activationLine).abs();
      if (distance < nearestDistance) {
        nearest = chapter;
        nearestDistance = distance;
      }
    }
    return nearest;
  }

  void _handleChapterStreamScroll() {
    if (!_scrollController.hasClients || _streamChapters.isEmpty) return;
    final offset = _scrollController.offset;
    final scrollingUp = offset < _lastScrollOffset;
    _lastScrollOffset = offset;

    final activeChapter = _activeChapterAtScrollPosition();
    if (activeChapter == null) return;
    final activeId = activeChapter.entry['id'] as int;
    if (_chapterEntry['id'] != activeId) {
      _chapterLoadGeneration++;
      setState(() {
        _chapterEntry = activeChapter.entry;
        _content = activeChapter.content;
        _error = null;
        _languageUnavailable = false;
      });
      _finishBoundaryForChapter(activeId);
      _saveTimer?.cancel();
      unawaited(_persistProgress());
    }

    final progress = _chapterProgress(activeChapter);
    if (scrollingUp && progress <= _chapterBoundaryRange) {
      unawaited(_loadAdjacentChapter(activeChapter, previous: true));
    } else if (!scrollingUp && progress >= _chapterPrefetchThreshold) {
      unawaited(_loadAdjacentChapter(activeChapter, previous: false));
    }
    _updateChapterBoundaryProgress();
  }

  String _boundaryKey(int anchorId, {required bool previous}) =>
      '$anchorId:${previous ? 'previous' : 'next'}';

  Map<String, dynamic>? _adjacentChapterEntry(
    _ReaderStreamChapter anchor, {
    required bool previous,
  }) {
    final chapters = _visibleChapters;
    final index = chapters.indexWhere(
      (item) => item['id'] == anchor.entry['id'],
    );
    final targetIndex = index + (previous ? -1 : 1);
    if (index < 0 || targetIndex < 0 || targetIndex >= chapters.length) {
      return null;
    }
    return chapters[targetIndex];
  }

  Future<Map<String, dynamic>> _fetchAdjacentChapter(
    Map<String, dynamic> entry,
  ) async {
    final chapterId = entry['id'] as int;
    final pending = _chapterRequests[chapterId];
    if (pending != null) return pending;

    final request = () async {
      final cached = await widget.database.getChapter(
        widget.accountId,
        widget.bookSlug,
        chapterId,
        entry['language'] as String,
      );
      if (cached != null) return cached;
      if (!widget.api.isConfigured) {
        throw const ApiException(
          'This chapter is not saved for offline reading.',
        );
      }
      return _repository.refreshChapter(
        accountId: widget.accountId,
        slug: widget.bookSlug,
        chapter: entry,
      );
    }();
    _chapterRequests[chapterId] = request;
    try {
      return await request;
    } finally {
      if (identical(_chapterRequests[chapterId], request)) {
        _chapterRequests.remove(chapterId);
      }
    }
  }

  Future<void> _loadAdjacentChapter(
    _ReaderStreamChapter anchor, {
    required bool previous,
    bool retry = false,
  }) async {
    final target = _adjacentChapterEntry(anchor, previous: previous);
    if (target == null) return;
    final anchorId = anchor.entry['id'] as int;
    final targetId = target['id'] as int;
    final key = _boundaryKey(anchorId, previous: previous);
    var boundary = _chapterBoundaries[key];
    if (boundary?.isLoading == true) return;
    if (boundary?.error != null && !retry) return;

    final targetAlreadyLoaded = _streamChaptersById[targetId];
    final anchorTop = previous
        ? _renderBox(anchor.key)?.localToGlobal(Offset.zero).dy
        : null;
    if (targetAlreadyLoaded != null &&
        boundary != null &&
        !boundary.isExiting) {
      boundary.progress.value = _boundaryProgress(anchor, previous: previous);
      return;
    }
    if (boundary == null) {
      boundary = _ReaderChapterBoundary(
        anchorId: anchorId,
        targetId: targetId,
        previous: previous,
      );
      _chapterBoundaries[key] = boundary;
    }
    boundary.completionGeneration++;
    boundary
      ..isLoading = targetAlreadyLoaded == null
      ..error = null
      ..isExiting = false;
    if (targetAlreadyLoaded != null) {
      boundary.progress.value = _boundaryProgress(anchor, previous: previous);
      if (mounted) setState(() {});
      return;
    }
    if (mounted) setState(() {});
    if (previous && anchorTop != null) {
      _preserveStreamAnchor(anchor, anchorTop);
    }

    final generation = _streamGeneration;
    try {
      final content = await _fetchAdjacentChapter(target);
      if (!mounted || generation != _streamGeneration) return;
      final beforeTop = previous
          ? _renderBox(anchor.key)?.localToGlobal(Offset.zero).dy
          : null;
      setState(() {
        _upsertStreamChapter(target, content);
        boundary!
          ..isLoading = false
          ..error = null;
      });
      if (previous && beforeTop != null) {
        _preserveStreamAnchor(anchor, beforeTop);
      }
      boundary.progress.value = _boundaryProgress(anchor, previous: previous);
    } on Exception catch (error) {
      if (!mounted || generation != _streamGeneration) return;
      setState(() {
        boundary!
          ..isLoading = false
          ..error = friendlyApiError(error, widget.language);
      });
    }
  }

  void _preserveStreamAnchor(_ReaderStreamChapter anchor, double previousTop) {
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted || !_scrollController.hasClients) return;
      final nextTop = _renderBox(anchor.key)?.localToGlobal(Offset.zero).dy;
      if (nextTop == null) return;
      final shift = nextTop - previousTop;
      if (shift.abs() > 0.5) {
        _scrollController.jumpTo(
          (_scrollController.offset + shift)
              .clamp(0.0, _scrollController.position.maxScrollExtent)
              .toDouble(),
        );
      }
    });
  }

  double _boundaryProgress(
    _ReaderStreamChapter anchor, {
    required bool previous,
  }) {
    final progress = _chapterProgress(anchor);
    return previous
        ? ((_chapterBoundaryRange - progress) / _chapterBoundaryRange)
              .clamp(0.0, 1.0)
              .toDouble()
        : ((progress - _chapterPrefetchThreshold) / _chapterBoundaryRange)
              .clamp(0.0, 1.0)
              .toDouble();
  }

  void _updateChapterBoundaryProgress() {
    for (final boundary in _chapterBoundaries.values) {
      if (boundary.error != null || boundary.isExiting) {
        continue;
      }
      final anchor = _streamChaptersById[boundary.anchorId];
      if (anchor != null) {
        final progress = _boundaryProgress(anchor, previous: boundary.previous);
        boundary.progress.value = boundary.isLoading
            ? progress.clamp(0.0, 0.94).toDouble()
            : progress;
      }
    }
  }

  void _finishBoundaryForChapter(int chapterId) {
    for (final boundary in _chapterBoundaries.values) {
      if (boundary.targetId != chapterId || boundary.isLoading) continue;
      final generation = ++boundary.completionGeneration;
      boundary..progress.value = 1;
      Future<void>.delayed(const Duration(milliseconds: 180), () {
        if (!mounted ||
            boundary.completionGeneration != generation ||
            _chapterEntry['id'] != chapterId) {
          return;
        }
        setState(() => boundary.isExiting = true);
      });
    }
  }

  List<Widget> _buildChapterStream(
    BuildContext readerContext,
    ReaderPalette palette,
  ) {
    final children = <Widget>[];
    for (final chapter in _streamChapters) {
      final chapterId = chapter.entry['id'] as int;
      final previousBoundary =
          _chapterBoundaries[_boundaryKey(chapterId, previous: true)];
      if (previousBoundary != null) {
        children.add(_buildChapterBoundary(previousBoundary, palette));
      }
      children.add(_buildChapterStreamCard(readerContext, chapter, palette));
      final nextBoundary =
          _chapterBoundaries[_boundaryKey(chapterId, previous: false)];
      if (nextBoundary != null) {
        children.add(_buildChapterBoundary(nextBoundary, palette));
      }
    }
    return children;
  }

  Widget _buildChapterStreamCard(
    BuildContext readerContext,
    _ReaderStreamChapter chapter,
    ReaderPalette palette,
  ) {
    final theme = Theme.of(readerContext);
    final colors = theme.colorScheme;
    final chapterId = chapter.entry['id'] as int;
    final isActive = chapterId == _chapterEntry['id'];
    final isAmharic = _readingLanguage == 'am';
    final title =
        (chapter.content['title'] as String? ??
                chapter.entry['title'] as String? ??
                '')
            .trim();
    final body = chapter.content['body_markdown'] as String? ?? '';
    final styleSheet =
        MarkdownStyleSheet.fromTheme(legacy.Theme.of(readerContext)).copyWith(
          p: TextStyle(
            color: colors.onSurface,
            fontFamily: _sansFont ? 'sans-serif' : 'serif',
            fontSize: 18 * _fontScale,
            height: 1.75,
          ),
          h1: TextStyle(
            color: palette.heading,
            fontFamily: 'serif',
            fontSize: 30 * _fontScale,
            height: 1.25,
          ),
          h2: TextStyle(
            color: palette.heading,
            fontFamily: 'serif',
            fontSize: 25 * _fontScale,
            height: 1.3,
          ),
          h3: TextStyle(
            color: palette.heading,
            fontFamily: 'serif',
            fontSize: 21 * _fontScale,
            height: 1.35,
          ),
          strong: TextStyle(
            color: palette.inkBold,
            fontWeight: FontWeight.w700,
          ),
          blockquote: TextStyle(
            color: palette.quoteText,
            fontFamily: _sansFont ? 'sans-serif' : 'serif',
            fontSize: 18 * _fontScale,
            height: 1.75,
          ),
          blockquotePadding: const EdgeInsets.fromLTRB(18, 9, 18, 9),
          blockquoteDecoration: BoxDecoration(
            color: palette.quoteBackground,
            border: Border(left: BorderSide(color: palette.gilt, width: 3)),
            borderRadius: const BorderRadius.horizontal(
              right: Radius.circular(8),
            ),
          ),
          a: TextStyle(color: palette.link),
          listBullet: TextStyle(
            color: palette.inkSoft,
            fontSize: 18 * _fontScale,
          ),
          code: TextStyle(
            color: palette.codeInk,
            fontFamily: 'monospace',
            fontSize: 15 * _fontScale,
            height: 1.45,
            backgroundColor: palette.codeBackground,
          ),
          codeblockPadding: const EdgeInsets.all(14),
          codeblockDecoration: BoxDecoration(
            color: palette.codeBackground,
            border: Border.all(color: palette.codeBorder),
            borderRadius: BorderRadius.circular(8),
          ),
          tableHead: TextStyle(
            color: palette.inkBold,
            fontFamily: _sansFont ? 'sans-serif' : 'serif',
            fontSize: 15 * _fontScale,
            fontWeight: FontWeight.w700,
            height: 1.45,
          ),
          tableBody: TextStyle(
            color: palette.ink,
            fontFamily: _sansFont ? 'sans-serif' : 'serif',
            fontSize: 15 * _fontScale,
            height: 1.45,
          ),
          tableBorder: TableBorder.all(color: palette.ruleStrong, width: 0.8),
          tableCellsPadding: const EdgeInsets.symmetric(
            horizontal: 12,
            vertical: 9,
          ),
        );

    return Column(
      key: chapter.key,
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Row(
          children: [
            Text(
              '${localized(widget.language, 'CHAPTER', 'ምዕራፍ')} $chapterId',
              style: theme.textTheme.labelLarge?.copyWith(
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
          title.isEmpty ? 'Chapter $chapterId' : title,
          style: theme.textTheme.headlineSmall?.copyWith(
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
        legacy.Material(
          type: legacy.MaterialType.transparency,
          child: _markdownSections(readerContext, body, styleSheet, palette),
        ),
        if (isActive && _error != null && !_loading) ...[
          const SizedBox(height: 16),
          Text(
            localized(
              widget.language,
              'Showing the saved copy. Could not check for updates.',
              'የተቀመጠውን ቅጂ እያሳየ ነው። ዝመና ማረጋገጥ አልተቻለም።',
            ),
            style: theme.textTheme.labelMedium,
          ),
        ],
      ],
    );
  }

  Widget _buildChapterBoundary(
    _ReaderChapterBoundary boundary,
    ReaderPalette palette,
  ) {
    final target = _visibleChapters.firstWhere(
      (item) => item['id'] == boundary.targetId,
    );
    final targetTitle = (target['title'] as String? ?? '').trim().isEmpty
        ? localized(
            widget.language,
            'Chapter ${boundary.targetId}',
            'ምዕራፍ ${boundary.targetId}',
          )
        : (target['title'] as String).trim();
    final colors = Theme.of(context).colorScheme;
    final exiting = boundary.isExiting;

    return AnimatedSize(
      duration: const Duration(milliseconds: 260),
      curve: Curves.easeInOutCubic,
      alignment: Alignment.topCenter,
      child: Padding(
        padding: EdgeInsets.symmetric(vertical: exiting ? 12 : 24),
        child: AnimatedContainer(
          duration: const Duration(milliseconds: 260),
          curve: Curves.easeInOutCubic,
          height: exiting ? 0 : 82,
          padding: exiting ? EdgeInsets.zero : const EdgeInsets.all(14),
          decoration: BoxDecoration(
            color: exiting
                ? Colors.transparent
                : palette.raised.withValues(alpha: 0.92),
            border: Border.all(
              color: exiting
                  ? Colors.transparent
                  : boundary.error != null
                  ? colors.error.withValues(alpha: 0.65)
                  : colors.outline,
            ),
            borderRadius: BorderRadius.circular(18),
          ),
          clipBehavior: Clip.hardEdge,
          child: AnimatedOpacity(
            duration: const Duration(milliseconds: 180),
            opacity: exiting ? 0 : 1,
            child: Row(
              children: [
                Expanded(
                  child: Column(
                    mainAxisAlignment: MainAxisAlignment.center,
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        boundary.error != null
                            ? boundary.error!
                            : localized(
                                widget.language,
                                boundary.previous
                                    ? 'Previous chapter'
                                    : 'Next chapter',
                                boundary.previous ? 'ቀዳሚ ምዕራፍ' : 'ቀጣይ ምዕራፍ',
                              ),
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: Theme.of(context).textTheme.labelSmall?.copyWith(
                          color: boundary.error != null
                              ? colors.error
                              : colors.onSurfaceVariant,
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                      const SizedBox(height: 4),
                      Text(
                        targetTitle,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: Theme.of(context).textTheme.titleMedium
                            ?.copyWith(
                              fontFamily: 'serif',
                              fontWeight: FontWeight.w600,
                            ),
                      ),
                    ],
                  ),
                ),
                const SizedBox(width: 14),
                if (boundary.error != null)
                  TextButton(
                    onPressed: () {
                      final anchor = _streamChaptersById[boundary.anchorId];
                      if (anchor != null) {
                        unawaited(
                          _loadAdjacentChapter(
                            anchor,
                            previous: boundary.previous,
                            retry: true,
                          ),
                        );
                      }
                    },
                    child: Text(localized(widget.language, 'Retry', 'እንደገና')),
                  )
                else
                  _ChapterBoundaryIndicator(
                    progress: boundary.progress,
                    previous: boundary.previous,
                    color: colors.primary,
                    trackColor: colors.outline,
                  ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Future<void> _persistProgress() async {
    if (!_scrollController.hasClients) return;
    final maxExtent = _scrollController.position.maxScrollExtent;
    final id = _chapterEntry['id'] as int;
    final activeChapter = _streamChaptersById[id];
    final fraction = activeChapter != null
        ? _chapterProgress(activeChapter)
        : maxExtent <= 0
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
    if (fraction >= 0.98) completed.add(id);
    await widget.database.saveProgress(
      accountId: widget.accountId,
      slug: widget.bookSlug,
      language: language,
      lastChapterId: id,
      scrollFraction: fraction,
      completedChapters: completed,
    );
    if (fraction >= 0.98 &&
        mounted &&
        language == _readingLanguage &&
        id == _chapterEntry['id'] &&
        !_completedChapters.contains(id)) {
      setState(() => _completedChapters.add(id));
    }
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
          bookMetadata: widget.bookMetadata,
          chapterId: _chapterEntry['id'] as int,
          language: _chapterEntry['language'] as String,
          title: content['title'] as String? ?? _chapterTitle,
          bodyMarkdown: content['body_markdown'] as String? ?? '',
          baseEtag: content['etag'] as String? ?? '',
          readingSeconds: content['reading_seconds'] as int? ?? 0,
          chapters: widget.chapters,
          onSelectChapter: (chapter) async {
            await _selectChapter(chapter);
            return _content;
          },
        ),
      ),
    );
    if (saved != null && mounted) {
      if (saved == 'chapter_deleted') {
        Navigator.of(context).pop();
        return;
      }
      await _loadChapter();
      if (mounted) {
        final message = switch (saved) {
          'metadata_saved' => 'Book details saved to your account.',
          'failed' => 'Saved locally, but the server rejected the edit. Your local copy is retained.',
          'pending' => 'Saved locally. Server sync will retry when online.',
          _ => 'Chapter saved to your account and cached on this device.',
        };
        ScaffoldMessenger.of(context)
            .showSnackBar(SnackBar(content: Text(message)));
      }
    }
  }

  Future<void> _selectChapter(Map<String, dynamic> chapter) async {
    _saveTimer?.cancel();
    await _persistProgress();
    if (!mounted) return;
    final nextLanguage = chapter['language'] as String? ?? _readingLanguage;
    final languageChanged = nextLanguage != _readingLanguage;
    _resetChapterStream();
    setState(() {
      _chapterEntry = chapter;
      _readingLanguage = nextLanguage;
      _restoreFraction = 0;
      _content = null;
      _languageUnavailable = false;
      _inlineAssetPaths.clear();
      if (languageChanged) _completedChapters = {};
    });
    if (_scrollController.hasClients) _scrollController.jumpTo(0);
    await _loadChapter();
  }

  Future<void> _switchLanguage(String language) async {
    if (language == _readingLanguage ||
        !_availableLanguages.contains(language)) {
      return;
    }
    final currentId = _chapterEntry['id'];
    final targetChapters = widget.chapters
        .where((chapter) => chapter['language'] == language)
        .toList(growable: false);
    Map<String, dynamic>? target;
    for (final chapter in targetChapters) {
      if (chapter['id'] == currentId) {
        target = chapter;
        break;
      }
    }

    widget.onLanguageChanged(language);
    if (target == null) {
      _saveTimer?.cancel();
      final requestId = ++_chapterLoadGeneration;
      await _persistProgress();
      if (!mounted || requestId != _chapterLoadGeneration) return;
      final progress = await widget.database.getProgress(
        widget.accountId,
        widget.bookSlug,
        language,
      );
      if (!mounted || requestId != _chapterLoadGeneration) return;
      final completed = progress?['completed_chapters'];
      final missingChapter = Map<String, dynamic>.from(_chapterEntry)
        ..['language'] = language;
      _resetChapterStream();
      setState(() {
        _chapterEntry = missingChapter;
        _readingLanguage = language;
        _completedChapters = completed is Set<int>
            ? Set<int>.from(completed)
            : <int>{};
        _restoreFraction = 0;
        _content = null;
        _error = null;
        _loading = false;
        _languageUnavailable = true;
        _inlineAssetPaths.clear();
      });
      if (_scrollController.hasClients) _scrollController.jumpTo(0);
      return;
    }
    await _selectChapter(target);
  }

  String get _chapterTitle {
    final title =
        (_content?['title'] as String? ??
                _chapterEntry['title'] as String? ??
                '')
            .trim();
    return title.isEmpty ? 'Chapter ${_chapterEntry['id']}' : title;
  }

  String _markdownForReader(String markdown) {
    var source = markdown;
    // The GitHub Flavored extension set handles task lists, tables,
    // strikethrough, and fenced code. Keep table cell breaks readable in the
    // native renderer; callouts are split and rendered as themed cards below.
    final lines = source.split('\n');
    final fencePattern = RegExp(r'^ {0,3}(`{3,}|~{3,})');
    final brPattern = RegExp(r'<br\s*/?>', caseSensitive: false);
    var fenceCharacter = '';
    var fenceLength = 0;

    for (var index = 0; index < lines.length; index++) {
      final fence = fencePattern.firstMatch(lines[index]);
      if (fence != null) {
        final marker = fence.group(1)!;
        if (fenceCharacter.isEmpty) {
          fenceCharacter = marker[0];
          fenceLength = marker.length;
        } else if (marker[0] == fenceCharacter &&
            marker.length >= fenceLength) {
          fenceCharacter = '';
        }
        continue;
      }
      if (fenceCharacter.isEmpty &&
          lines[index].contains('|') &&
          !lines[index].startsWith('    ') &&
          !lines[index].startsWith('\t')) {
        lines[index] = lines[index].replaceAll(brPattern, '\u2028');
      }
    }
    return lines.join('\n');
  }

  Widget _markdownBody(String markdown, MarkdownStyleSheet styleSheet) {
    Widget renderMarkdown(String source) => MarkdownBody(
      data: _markdownForReader(source),
      selectable: true,
      imageBuilder: (uri, title, alt) => _buildInlineImage(uri, alt),
      styleSheet: styleSheet,
    );

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        for (final block in splitMarkdownCallouts(markdown))
          if (block.calloutType == null)
            renderMarkdown(block.markdown)
          else
            MarkdownCalloutCard(
              type: block.calloutType!,
              child: renderMarkdown(block.markdown),
            ),
      ],
    );
  }

  Widget _markdownSections(
    BuildContext readerContext,
    String markdown,
    MarkdownStyleSheet styleSheet,
    ReaderPalette palette,
  ) {
    final detailsPattern = RegExp(
      r'<details\b([^>]*)>\s*<summary[^>]*>(.*?)</summary>(.*?)</details>',
      caseSensitive: false,
      dotAll: true,
    );
    final blocks = <(String?, String, bool)>[];
    var cursor = 0;
    for (final match in detailsPattern.allMatches(markdown)) {
      final before = markdown.substring(cursor, match.start);
      if (before.trim().isNotEmpty) blocks.add((null, before, false));
      final attributes = match.group(1) ?? '';
      final summary = (match.group(2) ?? '')
          .replaceAll(RegExp(r'<[^>]*>'), '')
          .trim();
      final content = match.group(3) ?? '';
      final expanded = RegExp(
        r'\bopen\b',
        caseSensitive: false,
      ).hasMatch(attributes);
      blocks.add((summary, content, expanded));
      cursor = match.end;
    }
    final trailing = markdown.substring(cursor);
    if (trailing.trim().isNotEmpty || blocks.isEmpty) {
      blocks.add((null, trailing, false));
    }

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        for (final block in blocks)
          if (block.$1 == null)
            _markdownBody(block.$2, styleSheet)
          else
            Container(
              margin: const EdgeInsets.symmetric(vertical: 10),
              decoration: BoxDecoration(
                color: palette.raised,
                border: Border.all(color: palette.rule),
                borderRadius: BorderRadius.circular(10),
              ),
              clipBehavior: Clip.antiAlias,
              child: Theme(
                data: Theme.of(readerContext).copyWith(
                  dividerColor: Colors.transparent,
                  splashColor: palette.accent.withValues(alpha: 0.08),
                ),
                child: ExpansionTile(
                  initiallyExpanded: block.$3,
                  tilePadding: const EdgeInsets.symmetric(horizontal: 14),
                  childrenPadding: const EdgeInsets.fromLTRB(14, 0, 14, 12),
                  iconColor: palette.accent,
                  collapsedIconColor: palette.inkFaint,
                  title: Text(
                    block.$1!,
                    style: Theme.of(readerContext).textTheme.titleSmall
                        ?.copyWith(
                          color: palette.heading,
                          fontWeight: FontWeight.w700,
                        ),
                  ),
                  children: [_markdownBody(block.$2, styleSheet)],
                ),
              ),
            ),
      ],
    );
  }

  Future<void> _retryInlineImage(
    String assetPath, {
    String? failedFilePath,
  }) async {
    if (!mounted || !_inlineAssetRetries.add(assetPath)) return;
    try {
      if (failedFilePath != null) {
        try {
          await File(failedFilePath).delete();
        } on FileSystemException {
          // The cache may already have removed the failed file.
        }
      }
      if (!mounted) return;
      final future = _repository.cacheBookAsset(
        accountId: widget.accountId,
        slug: widget.bookSlug,
        remotePath: assetPath,
      );
      setState(() => _inlineAssetPaths[assetPath] = future);
      try {
        await future;
      } on Exception {
        // The FutureBuilder surfaces the retry error in the reader.
      }
    } finally {
      _inlineAssetRetries.remove(assetPath);
    }
  }

  Widget _inlineImageFallback(
    String? alt, {
    bool loading = false,
    VoidCallback? onRetry,
  }) {
    final palette = ReaderThemes.of(_activeReaderTheme);
    final description = alt?.trim();
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 8),
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
        decoration: BoxDecoration(
          color: palette.raised,
          border: Border.all(color: palette.rule),
          borderRadius: BorderRadius.circular(8),
        ),
        child: Wrap(
          crossAxisAlignment: WrapCrossAlignment.center,
          spacing: 10,
          runSpacing: 6,
          children: [
            if (loading)
              const SizedBox(
                width: 18,
                height: 18,
                child: CircularProgressIndicator(strokeWidth: 2),
              )
            else
              Icon(Icons.broken_image_outlined, color: palette.inkFaint),
            ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 440),
              child: Text(
                description != null && description.isNotEmpty
                    ? description
                    : loading
                    ? localized(
                        widget.language,
                        'Loading image…',
                        'ምስሉ በመጫን ላይ…',
                      )
                    : localized(
                        widget.language,
                        'Image unavailable',
                        'ምስሉ አልተገኘም',
                      ),
                style: TextStyle(color: palette.inkSoft, fontSize: 13),
              ),
            ),
            if (onRetry != null)
              TextButton(
                onPressed: onRetry,
                style: TextButton.styleFrom(
                  minimumSize: const Size(0, 36),
                  padding: const EdgeInsets.symmetric(horizontal: 8),
                ),
                child: Text(localized(widget.language, 'Retry', 'እንደገና')),
              ),
          ],
        ),
      ),
    );
  }

  Widget _buildInlineImage(Uri uri, String? alt) {
    final reference = BookAssetReference.parse(
      uri.toString(),
      bookSlug: widget.bookSlug,
    );
    if (reference == null) return _inlineImageFallback(alt);

    final future = _inlineAssetPaths.putIfAbsent(
      reference.path,
      () => _repository.cacheBookAsset(
        accountId: widget.accountId,
        slug: widget.bookSlug,
        remotePath: reference.path,
      ),
    );
    return FutureBuilder<String?>(
      future: future,
      builder: (context, snapshot) {
        final path = snapshot.data;
        if (snapshot.connectionState == ConnectionState.waiting) {
          return _inlineImageFallback(alt, loading: true);
        }
        if (snapshot.hasError || path == null) {
          return _inlineImageFallback(
            alt,
            onRetry: () => _retryInlineImage(reference.path),
          );
        }
        return Padding(
          padding: const EdgeInsets.symmetric(vertical: 8),
          child: LayoutBuilder(
            builder: (context, constraints) {
              return Center(
                child: ConstrainedBox(
                  constraints: const BoxConstraints(maxHeight: 360),
                  child: Image.file(
                    File(path),
                    width: constraints.maxWidth.isFinite
                        ? constraints.maxWidth
                        : null,
                    fit: BoxFit.contain,
                    semanticLabel: alt,
                    errorBuilder: (_, _, _) => _inlineImageFallback(
                      alt,
                      onRetry: () => _retryInlineImage(
                        reference.path,
                        failedFilePath: path,
                      ),
                    ),
                  ),
                ),
              );
            },
          ),
        );
      },
    );
  }

  String _readerThemeLabel(String theme) => switch (theme) {
    'light' => localized(widget.language, 'Linen', '\u120a\u1290\u1295'),
    'dark' => localized(widget.language, 'Ink', '\u1240\u1208\u121d'),
    'twilight' => localized(
      widget.language,
      'Twilight',
      '\u1275\u12cb\u120b\u12ed\u1275',
    ),
    'aurora' => localized(
      widget.language,
      'Aurora',
      '\u12a0\u12cd\u122e\u122b',
    ),
    'ember' => localized(widget.language, 'Ember', '\u12a5\u121d\u1260\u122d'),
    'camellia' => localized(
      widget.language,
      'Camellia',
      '\u12ab\u121c\u120a\u12eb',
    ),
    'midnight' => localized(
      widget.language,
      'Midnight',
      '\u121a\u12f5\u1293\u12ed\u1275',
    ),
    _ => theme,
  };

  Widget _buildReaderBackdrop(BuildContext context, String theme) {
    final size = MediaQuery.sizeOf(context);
    final asset = ReaderThemes.backgroundAsset(
      theme,
      landscape: size.width > size.height,
    );
    final paper = ReaderThemes.of(theme).paper;
    if (asset == null) return ColoredBox(color: paper);
    return ColoredBox(
      color: paper,
      child: SvgPicture.asset(asset, fit: BoxFit.cover),
    );
  }

  Widget _buildLanguageUnavailable(
    ThemeData readerTheme,
    ReaderPalette palette,
  ) {
    final language = _readingLanguage;
    final title = localized(language, 'Unavailable in English', 'በአማርኛ አይገኝም');
    final notice = localized(
      language,
      'This chapter is not available in English. Content in another language is not shown.',
      'ይህ ምዕራፍ በአማርኛ አይገኝም። በሌላ ቋንቋ ያለው ይዘት አይታይም።',
    );
    return Center(
      child: SingleChildScrollView(
        padding: const EdgeInsets.all(24),
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 672),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text(
                '${localized(language, 'Law', 'ሕግ')} ${_chapterEntry['id']}',
                style: readerTheme.textTheme.labelLarge?.copyWith(
                  color: palette.accent,
                  fontWeight: FontWeight.w800,
                ),
              ),
              const SizedBox(height: 18),
              Text(
                title,
                style: readerTheme.textTheme.headlineSmall?.copyWith(
                  fontSize: 30,
                  height: 1.25,
                ),
              ),
              const SizedBox(height: 18),
              Container(
                padding: const EdgeInsets.symmetric(
                  horizontal: 16,
                  vertical: 13,
                ),
                decoration: BoxDecoration(
                  color: palette.gilt.withValues(alpha: 0.12),
                  border: Border(
                    left: BorderSide(color: palette.gilt, width: 3),
                  ),
                  borderRadius: const BorderRadius.horizontal(
                    right: Radius.circular(8),
                  ),
                ),
                child: Text(
                  notice,
                  style: readerTheme.textTheme.bodyMedium?.copyWith(
                    color: palette.inkSoft,
                  ),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Future<void> _showAppearance() async {
    await showModalBottomSheet<void>(
      context: context,
      showDragHandle: false,
      isScrollControlled: true,
      backgroundColor: Colors.transparent,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(28)),
      ),
      clipBehavior: Clip.antiAlias,
      builder: (_) => StatefulBuilder(
        builder: (_, setSheetState) => Theme(
          data: ReaderThemes.themeData(_activeReaderTheme),
          child: Builder(
            builder: (themeContext) => Container(
              color: ReaderThemes.of(_activeReaderTheme).raised,
              child: SafeArea(
                child: ConstrainedBox(
                  constraints: BoxConstraints(
                    maxHeight: MediaQuery.sizeOf(themeContext).height * 0.88,
                  ),
                  child: SingleChildScrollView(
                    padding: const EdgeInsets.fromLTRB(22, 0, 22, 22),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        Padding(
                          padding: const EdgeInsets.only(top: 8, bottom: 12),
                          child: Center(
                            child: Container(
                              width: 40,
                              height: 4,
                              decoration: BoxDecoration(
                                color: ReaderThemes.of(_activeReaderTheme)
                                    .inkFaint,
                                borderRadius: BorderRadius.circular(999),
                              ),
                            ),
                          ),
                        ),
                        Text(
                          localized(
                            widget.language,
                            'Reading settings',
                            'የንባብ ቅንብሮች',
                          ),
                          style: Theme.of(themeContext).textTheme.titleLarge,
                        ),
                        const SizedBox(height: 14),
                        _AppearanceGroupLabel(
                          text: localized(
                            widget.language,
                            'Paper surface',
                            'የወረቀት ገጽታ',
                          ),
                        ),
                        const SizedBox(height: 8),
                        GridView.count(
                          crossAxisCount: 2,
                          shrinkWrap: true,
                          physics: const NeverScrollableScrollPhysics(),
                          mainAxisSpacing: 8,
                          crossAxisSpacing: 8,
                          childAspectRatio: 2.15,
                          children: [
                            for (final theme in _readerThemeNames)
                              _ReaderThemeOption(
                                label: _readerThemeLabel(theme),
                                palette: ReaderThemes.of(theme),
                                selected: theme == _activeReaderTheme,
                                onTap: () {
                                  unawaited(_setReaderTheme(theme));
                                  setSheetState(() {});
                                },
                              ),
                          ],
                        ),
                        const SizedBox(height: 16),
                        _AppearanceGroupLabel(
                          text: localized(
                            widget.language,
                            'Typeface',
                            'የፊደል ቅርጽ',
                          ),
                        ),
                        const SizedBox(height: 8),
                        SegmentedButton<bool>(
                          segments: [
                            ButtonSegment<bool>(
                              value: false,
                              label: Text(
                                localized(widget.language, 'Serif', 'ሰሪፍ'),
                              ),
                            ),
                            ButtonSegment<bool>(
                              value: true,
                              label: Text(
                                localized(
                                  widget.language,
                                  'Sans-serif',
                                  'ሳንስ-ሰሪፍ',
                                ),
                              ),
                            ),
                          ],
                          selected: {_sansFont},
                          showSelectedIcon: false,
                          onSelectionChanged: (values) {
                            _setReaderFontFamily(values.first, setSheetState);
                          },
                          style: ButtonStyle(
                            foregroundColor: WidgetStatePropertyAll(
                              Theme.of(themeContext).colorScheme.onSurface,
                            ),
                          ),
                        ),
                        const SizedBox(height: 16),
                        _AppearanceGroupLabel(
                          text: localized(
                            widget.language,
                            'Text size',
                            'የጽሑፍ መጠን',
                          ),
                        ),
                        Row(
                          mainAxisAlignment: MainAxisAlignment.center,
                          children: [
                            IconButton(
                              tooltip: localized(
                                widget.language,
                                'Decrease text size',
                                'የጽሑፍ መጠን ቀንስ',
                              ),
                              onPressed: _fontSizeIndex > 0
                                  ? () => _changeFontSize(-1, setSheetState)
                                  : null,
                              icon: const Text('A−'),
                            ),
                            SizedBox(
                              width: 58,
                              child: Text(
                                '${(_websiteFontSizes[_fontSizeIndex] / 1.14 * 100).round()}%',
                                textAlign: TextAlign.center,
                                style: Theme.of(themeContext)
                                    .textTheme
                                    .labelLarge,
                              ),
                            ),
                            IconButton(
                              tooltip: localized(
                                widget.language,
                                'Increase text size',
                                'የጽሑፍ መጠን ጨምር',
                              ),
                              onPressed:
                                  _fontSizeIndex < _fontScaleValues.length - 1
                                  ? () => _changeFontSize(1, setSheetState)
                                  : null,
                              icon: const Text('A+'),
                            ),
                          ],
                        ),
                        const SizedBox(height: 8),
                        OutlinedButton(
                          onPressed: () {
                            setState(() {
                              _fontSizeIndex = 2;
                              _sansFont = false;
                            });
                            unawaited(_setReaderTheme('system'));
                            unawaited(
                              widget.database.saveSetting(
                                _readerFontSizeKey,
                                '1.14rem',
                              ),
                            );
                            unawaited(
                              widget.database.saveSetting(
                                _readerFontFamilyKey,
                                'serif',
                              ),
                            );
                            setSheetState(() {});
                          },
                          child: Text(
                            localized(
                              widget.language,
                              'Reset appearance',
                              'የገጽታ ቅንብሮችን ወደ ነባሪ መመለስ',
                            ),
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
              ),
            ),
          ),
        ),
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
        setState(() => _isDownloaded = true);
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text(
              localized(
                widget.language,
                'Book saved for offline reading.',
                'መጽሐፉ ከመስመር ውጭ ለማንበብ ተቀምጧል።',
              ),
            ),
          ),
        );
      }
    } on Exception catch (error) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text(friendlyApiError(error, widget.language))),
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
    return chapters
        .where((chapter) {
          final text =
              '${chapter['id']} ${chapter['title'] ?? ''} ${chapter['label'] ?? ''}';
          return text.toLowerCase().contains(query);
        })
        .toList(growable: false);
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
                          style: theme.textTheme.titleLarge?.copyWith(
                            fontSize: 22,
                          ),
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
                            border: Border.all(
                              color: colors.primary.withValues(alpha: 0.4),
                            ),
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
                                    ? localized(
                                        widget.language,
                                        'Reading offline',
                                        'ከመስመር ውጭ እያነበቡ ነው',
                                      )
                                    : localized(
                                        widget.language,
                                        'Welcome back',
                                        'እንኳን ደህና መጡ',
                                      ),
                                style: theme.textTheme.bodySmall?.copyWith(
                                  color: colors.onSurfaceVariant,
                                ),
                              ),
                              Text(
                                widget.username ??
                                    localized(widget.language, 'Guest', 'እንግዳ'),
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
                            localized(
                              widget.language,
                              'Reading progress',
                              'የንባብ እድገት',
                            ),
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
                  hintText: localized(
                    widget.language,
                    'Filter chapters…',
                    'ምዕራፎችን ያጣሩ…',
                  ),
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
                  final isCompleted =
                      id is int && _completedChapters.contains(id);
                  final isBookmarked =
                      id is int && _bookmarkedChapterIds.contains(id);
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
                          padding: const EdgeInsets.symmetric(
                            horizontal: 12,
                            vertical: 9,
                          ),
                          decoration: BoxDecoration(
                            border: isCurrent
                                ? Border(
                                    left: BorderSide(
                                      color: colors.primary,
                                      width: 3,
                                    ),
                                  )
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
                                    color: isCurrent
                                        ? colors.primary
                                        : colors.onSurfaceVariant,
                                    fontWeight: FontWeight.w700,
                                    fontSize: 12,
                                  ),
                                ),
                              ),
                              Expanded(
                                child: Text(
                                  title.isEmpty
                                      ? localized(
                                          widget.language,
                                          'Coming soon',
                                          'በቅርቡ',
                                        )
                                      : title,
                                  maxLines: 2,
                                  overflow: TextOverflow.ellipsis,
                                  style: theme.textTheme.bodyLarge?.copyWith(
                                    fontWeight: isCurrent
                                        ? FontWeight.w700
                                        : FontWeight.w500,
                                    fontSize: 13,
                                  ),
                                ),
                              ),
                              if (isCurrent)
                                Icon(
                                  Icons.auto_stories_rounded,
                                  color: colors.primary,
                                  size: 17,
                                ),
                              if (isCompleted)
                                Icon(
                                  Icons.check_circle,
                                  color: colors.secondary,
                                  size: 17,
                                ),
                              if (isBookmarked)
                                Icon(
                                  Icons.bookmark_rounded,
                                  color: colors.primary,
                                  size: 17,
                                ),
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
                    child: Text(
                      localized(widget.language, 'All books', 'ሁሉም መጻሕፍት'),
                    ),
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
      backgroundColor: ReaderThemes.of(_activeReaderTheme).raised,
      builder: (context) => Theme(
        data: ReaderThemes.themeData(_activeReaderTheme),
        child: SafeArea(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              ListTile(
                leading: const Icon(Icons.list_alt_outlined),
                title: Text(
                  localized(widget.language, 'Table of contents', 'የመጽሐፉ ይዘት'),
                ),
                onTap: () => Navigator.pop(context, 'contents'),
              ),
              ListTile(
                leading: _backgroundMusicLoading
                    ? const SizedBox.square(
                        dimension: 20,
                        child: CircularProgressIndicator(strokeWidth: 2),
                      )
                    : Icon(
                        Icons.music_note_outlined,
                        color: _backgroundMusicPlaying
                            ? ReaderThemes.of(_activeReaderTheme).accent
                            : null,
                      ),
                title: Text(
                  localized(
                    widget.language,
                    _backgroundMusicPlaying
                        ? 'Stop background music'
                        : 'Background music',
                    _backgroundMusicPlaying ? 'የጀርባ ሙዚቃ አቁም' : 'የጀርባ ሙዚቃ',
                  ),
                ),
                onTap: _backgroundMusicLoading
                    ? null
                    : () => Navigator.pop(context, 'backgroundMusic'),
              ),
              if (!_isDownloaded)
                ListTile(
                  leading: _downloading
                      ? const SizedBox.square(
                          dimension: 20,
                          child: CircularProgressIndicator(strokeWidth: 2),
                        )
                      : const Icon(Icons.download_for_offline_outlined),
                  title: Text(
                    localized(
                      widget.language,
                      'Download book for offline reading',
                      'ከመስመር ውጭ ለማንበብ አውርድ',
                    ),
                  ),
                  onTap: _downloading
                      ? null
                      : () => Navigator.pop(context, 'download'),
                ),
              if (widget.canEdit)
                ListTile(
                  leading: const Icon(Icons.edit_outlined),
                  title: Text(
                    localized(widget.language, 'Edit chapter', 'ምዕራፍ አርትዕ'),
                  ),
                  onTap: () => Navigator.pop(context, 'edit'),
                ),
              ListTile(
                leading: const Icon(Icons.home_outlined),
                title: Text(
                  localized(
                    widget.language,
                    'Back to book details',
                    'ወደ መጽሐፉ ተመለስ',
                  ),
                ),
                onTap: () => Navigator.pop(context, 'details'),
              ),
            ],
          ),
        ),
      ),
    );
    switch (action) {
      case 'contents':
        _scaffoldKey.currentState?.openDrawer();
      case 'backgroundMusic':
        unawaited(_toggleBackgroundMusic());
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
    final readerTheme = ReaderThemes.themeData(_activeReaderTheme);
    final readerPalette = ReaderThemes.of(_activeReaderTheme);

    return Theme(
      data: readerTheme,
      child: Builder(
        builder: (readerContext) {
          final colors = Theme.of(readerContext).colorScheme;
          return Scaffold(
            key: _scaffoldKey,
            drawer: _buildSidebar(readerContext),
            backgroundColor: readerPalette.paper,
            body: Column(
              children: [
                SafeArea(
                  bottom: false,
                  child: Container(
                    height: 58,
                    padding: const EdgeInsets.symmetric(horizontal: 12),
                    decoration: BoxDecoration(
                      color: Theme.of(readerContext).scaffoldBackgroundColor,
                      border: Border(bottom: BorderSide(color: colors.outline)),
                    ),
                    child: Row(
                      children: [
                        IconButton(
                          tooltip: localized(
                            widget.language,
                            'Contents',
                            'ይዘት',
                          ),
                          onPressed: () =>
                              _scaffoldKey.currentState?.openDrawer(),
                          icon: const Icon(Icons.menu_rounded),
                        ),
                        IconButton(
                          tooltip: localized(
                            widget.language,
                            'Back to book',
                            'ወደ መጽሐፉ ተመለስ',
                          ),
                          onPressed: () => Navigator.of(context).maybePop(),
                          icon: const Icon(Icons.home_outlined),
                        ),
                        Expanded(
                          child: Text(
                            widget.bookTitle,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: Theme.of(readerContext).textTheme.titleMedium
                                ?.copyWith(
                                  fontWeight: FontWeight.w500,
                                  fontSize: 17,
                                ),
                          ),
                        ),
                        Tooltip(
                          message: localized(
                            widget.language,
                            'Reading appearance',
                            'የንባብ ገጽታ',
                          ),
                          child: TextButton(
                            onPressed: _showAppearance,
                            style: TextButton.styleFrom(
                              foregroundColor: colors.onSurface,
                              minimumSize: const Size(42, 42),
                              padding: const EdgeInsets.symmetric(
                                horizontal: 6,
                              ),
                            ),
                            child: const Text(
                              'Aa',
                              style: TextStyle(
                                fontSize: 17,
                                fontWeight: FontWeight.w600,
                              ),
                            ),
                          ),
                        ),
                        if (_bookmarkAccessAllowed)
                          IconButton(
                            tooltip: _bookmarkTooltip,
                            onPressed: _bookmarkBusy
                                ? null
                                : _toggleChapterBookmark,
                            icon: Icon(
                              _currentChapterBookmarked
                                  ? Icons.bookmark_added_rounded
                                  : Icons.bookmark_add_outlined,
                              color: _currentChapterBookmarked
                                  ? colors.primary
                                  : null,
                            ),
                          )
                        else
                          FilledButton.tonal(
                            onPressed: _openProComparison,
                            style: FilledButton.styleFrom(
                              minimumSize: const Size(52, 38),
                              padding: const EdgeInsets.symmetric(
                                horizontal: 12,
                              ),
                              textStyle: const TextStyle(
                                fontWeight: FontWeight.w800,
                                letterSpacing: 0.2,
                              ),
                            ),
                            child: const Text('Pro'),
                          ),
                        if (_availableLanguages.isNotEmpty)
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
                  child: Theme(
                    data: readerTheme,
                    child: Stack(
                      children: [
                        Positioned.fill(
                          child: _buildReaderBackdrop(
                            readerContext,
                            _activeReaderTheme,
                          ),
                        ),
                        _loading && _content == null
                            ? const Center(child: CircularProgressIndicator())
                            : _languageUnavailable
                            ? _buildLanguageUnavailable(
                                readerTheme,
                                readerPalette,
                              )
                            : _content == null
                            ? Center(
                                child: Padding(
                                  padding: const EdgeInsets.all(24),
                                  child: Column(
                                    mainAxisSize: MainAxisSize.min,
                                    children: [
                                      Icon(
                                        Icons.cloud_off_outlined,
                                        size: 44,
                                        color: colors.onSurfaceVariant,
                                      ),
                                      const SizedBox(height: 12),
                                      Text(
                                        _error ??
                                            localized(
                                              widget.language,
                                              'Chapter unavailable',
                                              'ምዕራፉ አልተገኘም',
                                            ),
                                      ),
                                      const SizedBox(height: 14),
                                      if (widget.api.isConfigured)
                                        OutlinedButton.icon(
                                          onPressed: _loadChapter,
                                          icon: const Icon(Icons.refresh),
                                          label: Text(
                                            localized(
                                              widget.language,
                                              'Retry',
                                              'እንደገና ሞክር',
                                            ),
                                          ),
                                        ),
                                    ],
                                  ),
                                ),
                              )
                            : Stack(
                                children: [
                                  SizedBox.expand(
                                    key: _readerViewportKey,
                                    child: Scrollbar(
                                      controller: _scrollController,
                                      child: SingleChildScrollView(
                                        controller: _scrollController,
                                        padding: const EdgeInsets.fromLTRB(
                                          22,
                                          42,
                                          22,
                                          112,
                                        ),
                                        child: Center(
                                          child: ConstrainedBox(
                                            constraints: const BoxConstraints(
                                              maxWidth: 672,
                                            ),
                                            child: Column(
                                              crossAxisAlignment:
                                                  CrossAxisAlignment.stretch,
                                              children: _buildChapterStream(
                                                readerContext,
                                                readerPalette,
                                              ),
                                            ),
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
                                            tooltip: localized(
                                              widget.language,
                                              'More reading actions',
                                              'ተጨማሪ የንባብ አማራጮች',
                                            ),
                                            onPressed: _showMoreMenu,
                                            child: const Icon(
                                              Icons.more_horiz,
                                              size: 22,
                                            ),
                                          ),
                                        ],
                                      ),
                                    ),
                                  ),
                                ],
                              ),
                      ],
                    ),
                  ),
                ),
              ],
            ),
          );
        },
      ),
    );
  }
}

class _AppearanceGroupLabel extends StatelessWidget {
  const _AppearanceGroupLabel({required this.text});

  final String text;

  @override
  Widget build(BuildContext context) => Text(
    text,
    style: Theme.of(context).textTheme.labelLarge?.copyWith(
      color: Theme.of(context).colorScheme.onSurfaceVariant,
      fontWeight: FontWeight.w700,
    ),
  );
}

class _ReaderStreamChapter {
  _ReaderStreamChapter({required this.entry, required this.content});

  Map<String, dynamic> entry;
  Map<String, dynamic> content;
  final GlobalKey key = GlobalKey();
}

class _ReaderChapterBoundary {
  _ReaderChapterBoundary({
    required this.anchorId,
    required this.targetId,
    required this.previous,
  });

  final int anchorId;
  final int targetId;
  final bool previous;
  final ValueNotifier<double> progress = ValueNotifier(0);
  bool isLoading = true;
  String? error;
  bool isExiting = false;
  int completionGeneration = 0;
}

class _ChapterBoundaryIndicator extends StatelessWidget {
  const _ChapterBoundaryIndicator({
    required this.progress,
    required this.previous,
    required this.color,
    required this.trackColor,
  });

  final ValueListenable<double> progress;
  final bool previous;
  final Color color;
  final Color trackColor;

  @override
  Widget build(BuildContext context) {
    final arrow = previous
        ? Icons.arrow_upward_rounded
        : Icons.arrow_downward_rounded;
    return ValueListenableBuilder<double>(
      valueListenable: progress,
      builder: (context, value, _) => TweenAnimationBuilder<double>(
        tween: Tween<double>(end: value),
        duration: const Duration(milliseconds: 90),
        curve: Curves.easeOut,
        builder: (context, animatedProgress, _) => SizedBox(
          width: 48,
          height: 48,
          child: Stack(
            alignment: Alignment.center,
            children: [
              CircularProgressIndicator(
                value: animatedProgress,
                strokeWidth: 3,
                color: color,
                backgroundColor: trackColor.withValues(alpha: 0.5),
              ),
              Icon(arrow, size: 18, color: color),
            ],
          ),
        ),
      ),
    );
  }
}

class _ReaderThemeOption extends StatelessWidget {
  const _ReaderThemeOption({
    required this.label,
    required this.palette,
    required this.selected,
    required this.onTap,
  });

  final String label;
  final ReaderPalette palette;
  final bool selected;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) => Material(
    color: Colors.transparent,
    child: InkWell(
      borderRadius: BorderRadius.circular(10),
      onTap: onTap,
      child: Container(
        padding: const EdgeInsets.all(6),
        decoration: BoxDecoration(
          color: palette.raised,
          border: Border.all(
            color: selected ? palette.accent : palette.rule,
            width: selected ? 2 : 1,
          ),
          borderRadius: BorderRadius.circular(10),
        ),
        child: Row(
          children: [
            Container(
              width: 38,
              height: 48,
              decoration: BoxDecoration(
                color: palette.paper,
                border: Border.all(color: palette.rule),
                borderRadius: BorderRadius.circular(6),
              ),
              child: Column(
                mainAxisAlignment: MainAxisAlignment.center,
                children: [
                  Text(
                    'Aa',
                    style: TextStyle(
                      color: palette.heading,
                      fontFamily: 'serif',
                      fontSize: 15,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                  const SizedBox(height: 3),
                  Container(width: 18, height: 2, color: palette.accent),
                ],
              ),
            ),
            const SizedBox(width: 7),
            Expanded(
              child: Text(
                label,
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  color: palette.inkSoft,
                  fontSize: 12,
                  fontWeight: FontWeight.w600,
                ),
              ),
            ),
            if (selected) ...[
              const SizedBox(width: 2),
              Icon(Icons.check_circle, size: 16, color: palette.accent),
            ],
          ],
        ),
      ),
    ),
  );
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
                  color: language == selected
                      ? colors.onSurface
                      : Colors.transparent,
                  borderRadius: BorderRadius.circular(999),
                ),
                child: Text(
                  language == 'am' ? 'አማ' : language.toUpperCase(),
                  style: TextStyle(
                    color: language == selected
                        ? colors.surface
                        : colors.onSurfaceVariant,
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
          shape: const CircleBorder(),
        ),
        icon: child,
      ),
    );
  }
}
