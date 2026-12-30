import 'dart:async';

import 'package:flutter/foundation.dart' show kDebugMode;
import 'package:material_ui/material_ui.dart';
import 'package:url_launcher/url_launcher.dart';

import '../../app/app_theme.dart';
import '../../core/api/api_error_message.dart';
import '../../core/api/mobile_api_client.dart';
import '../../core/books/bookmark_repository.dart';
import 'platform_widgets.dart';

class BookmarksScreen extends StatefulWidget {
  const BookmarksScreen({
    required this.repository,
    required this.api,
    required this.language,
    required this.isDark,
    required this.onThemeChanged,
    required this.onLanguageChanged,
    required this.onOpenPro,
    required this.onTabSelected,
    required this.username,
    required this.onSignIn,
    required this.onOpenBookmark,
    super.key,
  });

  final BookmarkRepository repository;
  final MobileApiClient api;
  final String language;
  final bool isDark;
  final VoidCallback onThemeChanged;
  final ValueChanged<String> onLanguageChanged;
  final VoidCallback onOpenPro;
  final ValueChanged<int> onTabSelected;
  final String username;
  final VoidCallback onSignIn;
  final Future<void> Function(Map<String, dynamic>) onOpenBookmark;

  @override
  State<BookmarksScreen> createState() => _BookmarksScreenState();
}

class _BookmarksScreenState extends State<BookmarksScreen> {
  List<Map<String, dynamic>> _bookmarks = const [];
  bool _loading = true;
  Object? _error;
  String? _removingBookmarkKey;

  bool get _proRequired =>
      _error is ApiException && (_error as ApiException).statusCode == 403;

  bool get _signInRequired =>
      _error is ApiException && (_error as ApiException).statusCode == 401;

  @override
  void initState() {
    super.initState();
    unawaited(_load());
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final bookmarks = await widget.repository.listAll(widget.language);
      if (!mounted) return;
      setState(() => _bookmarks = bookmarks);
    } on Exception catch (error) {
      if (!mounted) return;
      setState(() => _error = error);
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _remove(Map<String, dynamic> bookmark) async {
    final slug = bookmark['book_slug'] as String;
    final chapterId = bookmark['chapter_id'] as int;
    final key = '$slug:$chapterId';
    setState(() => _removingBookmarkKey = key);
    try {
      await widget.repository.remove(slug, chapterId);
      if (!mounted) return;
      setState(() {
        _bookmarks = _bookmarks
            .where(
              (item) =>
                  item['book_slug'] != slug || item['chapter_id'] != chapterId,
            )
            .toList(growable: false);
      });
    } on Exception catch (error) {
      if (mounted) _showMessage(friendlyApiError(error, widget.language));
    } finally {
      if (mounted) setState(() => _removingBookmarkKey = null);
    }
  }

  Future<void> _openProComparison() async {
    await launchUrl(
      widget.api.resolveUri('/pro'),
      mode: LaunchMode.externalApplication,
    );
  }

  void _showMessage(String message) {
    ScaffoldMessenger.of(context)
        .showSnackBar(SnackBar(content: Text(message)));
  }

  Map<String, List<Map<String, dynamic>>> get _groupedBookmarks {
    final groups = <String, List<Map<String, dynamic>>>{};
    for (final bookmark in _bookmarks) {
      final slug = bookmark['book_slug'] as String;
      groups.putIfAbsent(slug, () => []).add(bookmark);
    }
    return groups;
  }

  @override
  Widget build(BuildContext context) {
    final colors = Theme.of(context).colorScheme;
    final groups = _groupedBookmarks;
    return Scaffold(
      appBar: AppBar(
        title: Text(localized(widget.language, 'My bookmarks', 'ዕልባቶቼ')),
        actions: [
          IconButton(
            tooltip: localized(widget.language, 'Refresh', 'አድስ'),
            onPressed: _loading ? null : _load,
            icon: const Icon(Icons.refresh_rounded),
          ),
        ],
      ),
      body: RefreshIndicator(
        onRefresh: _load,
        child: _loading
            ? const Center(child: CircularProgressIndicator())
            : _error != null
            ? _buildError(colors)
            : _bookmarks.isEmpty
            ? _buildEmpty(colors)
            : ListView(
                physics: const AlwaysScrollableScrollPhysics(),
                padding: const EdgeInsets.fromLTRB(16, 12, 16, 32),
                children: [
                  Text(
                    '${_bookmarks.length} ${localized(widget.language, 'saved chapters', 'የተቀመጡ ምዕራፎች')}',
                    style: Theme.of(context).textTheme.bodyMedium
                        ?.copyWith(color: colors.onSurfaceVariant),
                  ),
                  const SizedBox(height: 14),
                  for (final entry in groups.entries)
                    _buildBookGroup(entry.value),
                ],
              ),
      ),
      bottomNavigationBar: PlatformBottomNav(
        selectedIndex: -1,
        language: widget.language,
        isDark: widget.isDark,
        isPro: true,
        onThemeChanged: widget.onThemeChanged,
        onLanguageChanged: widget.onLanguageChanged,
        onOpenPro: widget.onOpenPro,
        onSelected: (index) {
          Navigator.of(context).pop();
          widget.onTabSelected(index);
        },
      ),
    );
  }

  Widget _buildError(ColorScheme colors) {
    final message = _proRequired
        ? localized(
            widget.language,
            'Chapter bookmarks are a Pro feature.',
            'የምዕራፍ ዕልባቶች የPro ባህሪ ናቸው።',
          )
        : _signInRequired
        ? localized(
            widget.language,
            'Sign in to view your bookmarks.',
            'ዕልባቶችዎን ለማየት ይግቡ።',
          )
        : friendlyApiError(_error!, widget.language);
    return ListView(
      physics: const AlwaysScrollableScrollPhysics(),
      padding: const EdgeInsets.all(28),
      children: [
        const SizedBox(height: 72),
        Icon(
          _proRequired
              ? Icons.workspace_premium_outlined
              : Icons.bookmark_outline,
          size: 46,
          color: colors.primary,
        ),
        const SizedBox(height: 16),
        Text(message, textAlign: TextAlign.center),
        if (_proRequired || _signInRequired) ...[
          const SizedBox(height: 18),
          Center(
            child: FilledButton(
              onPressed: _signInRequired ? widget.onSignIn : _openProComparison,
              child: Text(
                localized(
                  widget.language,
                  _signInRequired ? 'Sign in' : 'Explore Pro',
                  _signInRequired ? 'ይግቡ' : 'Proን ይመልከቱ',
                ),
              ),
            ),
          ),
        ] else ...[
          const SizedBox(height: 18),
          Center(
            child: OutlinedButton(
              onPressed: _load,
              child: Text(
                localized(widget.language, 'Try again', 'እንደገና ይሞክሩ'),
              ),
            ),
          ),
        ],
      ],
    );
  }

  Widget _buildEmpty(ColorScheme colors) => ListView(
    physics: const AlwaysScrollableScrollPhysics(),
    padding: const EdgeInsets.all(28),
    children: [
      const SizedBox(height: 76),
      Icon(Icons.bookmark_border_rounded, size: 48, color: colors.primary),
      const SizedBox(height: 16),
      Text(
        localized(
          widget.language,
          'No saved chapters yet',
          'ገና የተቀመጡ ምዕራፎች የሉም',
        ),
        textAlign: TextAlign.center,
        style: Theme.of(context).textTheme.titleLarge,
      ),
      const SizedBox(height: 8),
      Text(
        localized(
          widget.language,
          'Bookmarks are saved to your account on the connected server.',
          'በንባብ ጊዜ ምዕራፍ ዕልባት ያድርጉ፤ እዚህ ይታያል።',
        ),
        textAlign: TextAlign.center,
        style: Theme.of(context).textTheme.bodyMedium
            ?.copyWith(color: colors.onSurfaceVariant),
      ),
      if (kDebugMode) ...[
        const SizedBox(height: 14),
        Text(
          'Debug: ${widget.api.resolveUri('/api/bookmarks').origin} / ${widget.username}',
          textAlign: TextAlign.center,
          style: Theme.of(context).textTheme.labelSmall?.copyWith(
            color: colors.onSurfaceVariant,
          ),
        ),
      ],
    ],
  );

  Widget _buildBookGroup(List<Map<String, dynamic>> items) {
    final colors = Theme.of(context).colorScheme;
    final bookTitle = items.first['book_title'] as String;
    return Card(
      margin: const EdgeInsets.only(bottom: 14),
      clipBehavior: Clip.antiAlias,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 15, 16, 12),
            child: Text(
              bookTitle,
              style: Theme.of(context).textTheme.titleMedium
                  ?.copyWith(fontWeight: FontWeight.w700),
            ),
          ),
          for (var index = 0; index < items.length; index++) ...[
            if (index > 0) Divider(height: 1, color: colors.outlineVariant),
            _buildBookmarkTile(items[index]),
          ],
        ],
      ),
    );
  }

  Widget _buildBookmarkTile(Map<String, dynamic> bookmark) {
    final colors = Theme.of(context).colorScheme;
    final title = bookmark['chapter_title'] as String;
    final label = bookmark['chapter_label'] as String;
    final chapterId = bookmark['chapter_id'] as int;
    final removing =
        _removingBookmarkKey == '${bookmark['book_slug']}:$chapterId';
    return ListTile(
      leading: Icon(Icons.bookmark_rounded, color: colors.primary),
      title: Text(title, maxLines: 2, overflow: TextOverflow.ellipsis),
      subtitle: Text(label),
      onTap: () async {
        await widget.onOpenBookmark(bookmark);
        if (mounted) await _load();
      },
      trailing: IconButton(
        tooltip: localized(widget.language, 'Remove bookmark', 'ዕልባት አስወግድ'),
        onPressed: removing ? null : () => _remove(bookmark),
        icon: removing
            ? const SizedBox.square(
                dimension: 18,
                child: CircularProgressIndicator(strokeWidth: 2),
              )
            : const Icon(Icons.bookmark_remove_outlined),
      ),
    );
  }
}
