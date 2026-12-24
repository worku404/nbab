// ignore_for_file: deprecated_member_use

import 'dart:io';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart' as legacy;
import 'package:flutter_markdown_plus/flutter_markdown_plus.dart';
import 'package:material_ui/material_ui.dart';

import '../../app/app_theme.dart';
import '../../core/api/api_error_message.dart';
import '../../core/api/mobile_api_client.dart';
import '../../core/storage/local_database.dart';
import '../../core/books/chapter_edit_service.dart';
import '../../core/books/book_draft_editor_service.dart';
import 'markdown_callouts.dart';

class EditChapterScreen extends StatefulWidget {
  const EditChapterScreen({
    required this.api,
    required this.database,
    required this.chapterEditService,
    required this.accountId,
    required this.bookSlug,
    this.bookMetadata,
    required this.chapterId,
    required this.language,
    required this.title,
    required this.bodyMarkdown,
    required this.baseEtag,
    required this.readingSeconds,
    required this.chapters,
    required this.onSelectChapter,
    super.key,
  });

  final MobileApiClient api;
  final LocalDatabase database;
  final ChapterEditService chapterEditService;
  final String accountId;
  final String bookSlug;
  final Map<String, dynamic>? bookMetadata;
  final int chapterId;
  final String language;
  final String title;
  final String bodyMarkdown;
  final String baseEtag;
  final int readingSeconds;
  final List<Map<String, dynamic>> chapters;
  final Future<Map<String, dynamic>?> Function(Map<String, dynamic> chapter)
  onSelectChapter;

  @override
  State<EditChapterScreen> createState() => _EditChapterScreenState();
}

class _EditChapterScreenState extends State<EditChapterScreen> {
  late final TextEditingController _titleController;
  late final TextEditingController _bodyController;
  late final FocusNode _bodyFocusNode;
  late final BookDraftEditorService _bookEditorService;
  late final Map<String, TextEditingController> _metadataControllers;

  late int _chapterId;
  late String _language;
  late String _baseEtag;
  late int _readingSeconds;
  late String _savedTitle;
  late String _savedBody;

  bool _saving = false;
  bool _switchingChapter = false;
  bool _drawerOpen = false;
  bool _dirty = false;
  bool _showPreview = false;
  String? _error;
  String? _saveFeedback;
  Map<String, dynamic> _bookMetadata = {};
  Set<int> _deletedChapterIds = {};
  bool _bookMetadataDirty = false;
  bool _metadataSaving = false;
  bool _coverUploading = false;
  bool _submittingReview = false;
  bool _deletingBook = false;

  @override
  void initState() {
    super.initState();
    _chapterId = widget.chapterId;
    _language = widget.language;
    _baseEtag = widget.baseEtag;
    _readingSeconds = widget.readingSeconds;
    _savedTitle = widget.title;
    _savedBody = widget.bodyMarkdown;
    _titleController = TextEditingController(text: _savedTitle);
    _bodyController = TextEditingController(text: _savedBody);
    _bodyFocusNode = FocusNode();
    _bookEditorService = BookDraftEditorService(
      api: widget.api,
      database: widget.database,
    );
    _bookMetadata = Map<String, dynamic>.from(widget.bookMetadata ?? const {});
    _metadataControllers = {
      for (final field in const [
        'title_en',
        'title_am',
        'author_en',
        'author_am',
        'description_en',
        'description_am',
      ])
        field: TextEditingController(
          text: _bookMetadata[field] as String? ?? '',
        ),
    };
    for (final controller in _metadataControllers.values) {
      controller.addListener(_onBookMetadataChanged);
    }
    _titleController.addListener(_onTextChanged);
    _bodyController.addListener(_onTextChanged);
    if (_bookMetadata.isEmpty) _loadCachedBookMetadata();
  }

  @override
  void dispose() {
    _titleController.dispose();
    _bodyController.dispose();
    _bodyFocusNode.dispose();
    for (final controller in _metadataControllers.values) {
      controller
        ..removeListener(_onBookMetadataChanged)
        ..dispose();
    }
    super.dispose();
  }

  Future<void> _loadCachedBookMetadata() async {
    final book = await widget.database.getBook(
      widget.accountId,
      widget.bookSlug,
    );
    if (!mounted || book == null) return;
    _bookMetadata = Map<String, dynamic>.from(book);
    for (final entry in _metadataControllers.entries) {
      entry.value.text = book[entry.key] as String? ?? '';
    }
    setState(() => _bookMetadataDirty = false);
  }

  Map<String, String> _metadataValues() => {
    for (final entry in _metadataControllers.entries)
      entry.key: entry.value.text.trim(),
  };

  void _onBookMetadataChanged() {
    if (!mounted) return;
    final values = _metadataValues();
    final dirty = values.entries.any(
      (entry) =>
          entry.value != (_bookMetadata[entry.key] as String? ?? '').trim(),
    );
    if (dirty != _bookMetadataDirty) {
      setState(() => _bookMetadataDirty = dirty);
    }
  }

  String _t(String english, String amharic) =>
      localized(widget.language, english, amharic);

  List<Map<String, dynamic>> get _visibleChapters => widget.chapters
      .where(
        (chapter) =>
            chapter['language'] == _language &&
            !_deletedChapterIds.contains(chapter['id']),
      )
      .toList(growable: false);

  void _onTextChanged() {
    if (!mounted) return;
    final dirty =
        _titleController.text != _savedTitle ||
        _bodyController.text != _savedBody;
    setState(() {
      _dirty = dirty;
      if (dirty) _saveFeedback = null;
    });
  }

  String _saveFeedbackFor(String status) => switch (status) {
    'failed' => _t(
      'Saved on this device. Server sync needs attention.',
      'በዚህ መሣሪያ ላይ ተቀምጧል። የአገልጋይ ማመሳሰል ትኩረት ይፈልጋል።',
    ),
    'pending' => _t(
      'Saved on this device. Server sync will retry when online.',
      'በዚህ መሣሪያ ላይ ተቀምጧል። ከመስመር ላይ ሲሆኑ የአገልጋይ ማመሳሰል እንደገና ይሞከራል።',
    ),
    _ => _t(
      'Saved to your account and on this device.',
      'በመለያዎ እና በዚህ መሣሪያ ላይ ተቀምጧል።',
    ),
  };

  Future<String?> _save({bool closeWhenSaved = true}) async {
    final title = _titleController.text.trim();
    final body = _bodyController.text;
    if (title.isEmpty || body.trim().isEmpty) {
      setState(() {
        _error = _t(
          'Chapter title and content cannot be empty.',
          'የምዕራፍ ርዕስና ይዘት ባዶ መሆን አይችልም።',
        );
      });
      return null;
    }

    setState(() {
      _saving = true;
      _error = null;
    });
    try {
      await widget.chapterEditService.saveLocalEdit(
        accountId: widget.accountId,
        slug: widget.bookSlug,
        chapterId: _chapterId,
        language: _language,
        title: title,
        bodyMarkdown: body,
        baseEtag: _baseEtag,
        readingSeconds: _readingSeconds,
      );

      var syncFailedTemporarily = false;
      if (widget.api.isConfigured) {
        try {
          await widget.chapterEditService.syncPendingEdits(widget.accountId);
        } on Exception {
          // The local edit is durable; leave it pending for the next sync.
          syncFailedTemporarily = true;
        }
      }

      final storedState = await widget.database.getChapterEditState(
        accountId: widget.accountId,
        slug: widget.bookSlug,
        chapterId: _chapterId,
        language: _language,
      );
      final status =
          storedState ?? (syncFailedTemporarily ? 'pending' : 'synced');
      if (!mounted) return status;

      setState(() {
        _savedTitle = title;
        _savedBody = body;
        _dirty = false;
        _saveFeedback = _saveFeedbackFor(status);
      });
      if (closeWhenSaved) {
        await WidgetsBinding.instance.endOfFrame;
        if (mounted) Navigator.of(context).pop(status);
      }
      return status;
    } on Exception catch (error) {
      if (mounted) {
        setState(() => _error = friendlyApiError(error, widget.language));
      }
      return null;
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  Future<bool> _saveBookMetadata() async {
    final values = _metadataValues();
    if (values['title_en']!.isEmpty || values['title_am']!.isEmpty) {
      setState(() {
        _error = _t(
          'Both English and Amharic book titles are required.',
          'የእንግሊዝኛና የአማርኛ የመጽሐፍ ርዕሶች ያስፈልጋሉ።',
        );
      });
      return false;
    }
    setState(() {
      _metadataSaving = true;
      _error = null;
    });
    try {
      final book = await _bookEditorService.saveMetadata(
        accountId: widget.accountId,
        slug: widget.bookSlug,
        fields: values,
      );
      if (!mounted) return true;
      setState(() {
        _bookMetadata = Map<String, dynamic>.from(book);
        _bookMetadataDirty = false;
        _saveFeedback = _t('Book details saved.', 'የመጽሐፉ ዝርዝሮች ተቀምጠዋል።');
      });
      return true;
    } on Exception catch (error) {
      if (mounted)
        setState(() => _error = friendlyApiError(error, widget.language));
      return false;
    } finally {
      if (mounted) setState(() => _metadataSaving = false);
    }
  }

  Future<void> _saveAll() async {
    if (_saving || _switchingChapter || _metadataSaving) return;
    if (_bookMetadataDirty && !await _saveBookMetadata()) return;
    String? chapterStatus;
    if (_dirty) {
      chapterStatus = await _save(closeWhenSaved: false);
      if (chapterStatus == null || !mounted) return;
    }
    if (mounted) Navigator.of(context).pop(chapterStatus ?? 'metadata_saved');
  }

  Future<void> _selectCover() async {
    if (_coverUploading) return;
    final selection = await FilePicker.platform.pickFiles(
      type: FileType.custom,
      allowedExtensions: const ['png', 'jpg', 'jpeg', 'webp'],
      withData: false,
    );
    if (!mounted) return;
    final path = selection?.files.single.path;
    if (path == null || path.isEmpty) return;
    setState(() {
      _coverUploading = true;
      _error = null;
    });
    try {
      final response = await _bookEditorService.uploadCover(
        accountId: widget.accountId,
        slug: widget.bookSlug,
        file: File(path),
      );
      final book = response['book'];
      if (book is! Map<String, dynamic>) {
        throw const ApiException('The server returned invalid book details.');
      }
      setState(() {
        _bookMetadata = {
          ..._bookMetadata,
          ...book,
          'cover_url': response['cover_url'],
        };
        _saveFeedback = _t('Book cover updated.', 'የመጽሐፉ ሽፋን ተቀይሯል።');
      });
    } on Exception catch (error) {
      if (mounted)
        setState(() => _error = friendlyApiError(error, widget.language));
    } finally {
      if (mounted) setState(() => _coverUploading = false);
    }
  }

  Future<void> _submitForReview() async {
    if (_submittingReview || _bookMetadata['status'] == 'pending_approval') {
      return;
    }
    if (_bookMetadataDirty && !await _saveBookMetadata()) return;
    if (_dirty) {
      final saved = await _save(closeWhenSaved: false);
      if (saved == null || !mounted) return;
    }
    final accepted = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: Text(_t('Submit for public review?', 'ለሕዝብ ግምገማ ይላክ?')),
        content: Text(
          _t(
            'The book and its chapters will be sent to an administrator for review.',
            'መጽሐፉና ምዕራፎቹ እንዲገመገሙ ለአስተዳዳሪ ይላካሉ።',
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context, false),
            child: Text(_t('Cancel', 'ይቅር')),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(context, true),
            child: Text(_t('Submit', 'ላክ')),
          ),
        ],
      ),
    );
    if (!mounted || accepted != true) return;
    setState(() {
      _submittingReview = true;
      _error = null;
    });
    try {
      final book = await _bookEditorService.submitForReview(
        accountId: widget.accountId,
        slug: widget.bookSlug,
      );
      if (!mounted) return;
      setState(() {
        _bookMetadata = Map<String, dynamic>.from(book);
        _saveFeedback = _t('Submitted for public review.', 'ለሕዝብ ግምገማ ተልኳል።');
      });
    } on Exception catch (error) {
      if (mounted)
        setState(() => _error = friendlyApiError(error, widget.language));
    } finally {
      if (mounted) setState(() => _submittingReview = false);
    }
  }

  Future<void> _deleteChapter() async {
    final accepted = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: Text(_t('Delete this chapter?', 'ይህ ምዕራፍ ይሰረዝ?')),
        content: Text(
          _t(
            'This permanently deletes the chapter in every language. Any unsaved edits to it will be discarded.',
            'ይህ ምዕራፍ በሁሉም ቋንቋዎች በቋሚነት ይሰረዛል። ያልተቀመጡ ለውጦችም ይጠፋሉ።',
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context, false),
            child: Text(_t('Keep chapter', 'ምዕራፉን አቆይ')),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(context, true),
            style: FilledButton.styleFrom(
              backgroundColor: Theme.of(context).colorScheme.error,
            ),
            child: Text(_t('Delete chapter', 'ምዕራፉን ሰርዝ')),
          ),
        ],
      ),
    );
    if (!mounted || accepted != true) return;
    setState(() {
      _switchingChapter = true;
      _error = null;
    });
    try {
      await _bookEditorService.deleteChapter(
        accountId: widget.accountId,
        slug: widget.bookSlug,
        chapterId: _chapterId,
      );
      _deletedChapterIds = {..._deletedChapterIds, _chapterId};
      if (!mounted) return;
      final remaining = widget.chapters
          .where((chapter) => !_deletedChapterIds.contains(chapter['id']))
          .toList(growable: false);
      setState(() {
        _dirty = false;
        _savedTitle = '';
        _savedBody = '';
        _switchingChapter = false;
      });
      if (remaining.isEmpty) {
        Navigator.of(context).pop('chapter_deleted');
        return;
      }
      final target = remaining.firstWhere(
        (chapter) => chapter['language'] == _language,
        orElse: () => remaining.first,
      );
      await _changeChapter(target);
    } on Exception catch (error) {
      if (mounted) {
        setState(() {
          _switchingChapter = false;
          _error = friendlyApiError(error, widget.language);
        });
      }
    }
  }

  Future<void> _deleteBook() async {
    final accepted = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: Text(_t('Delete this draft book?', 'ይህ ረቂቅ መጽሐፍ ይሰረዝ?')),
        content: Text(
          _t(
            'This permanently deletes the book, all chapters, and its stored files. This cannot be undone.',
            'ይህ መጽሐፉን፣ ሁሉንም ምዕራፎችና የተቀመጡ ፋይሎችን በቋሚነት ይሰርዛል። መመለስ አይቻልም።',
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context, false),
            child: Text(_t('Cancel', 'ይቅር')),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(context, true),
            style: FilledButton.styleFrom(
              backgroundColor: Theme.of(context).colorScheme.error,
            ),
            child: Text(_t('Delete book', 'መጽሐፉን ሰርዝ')),
          ),
        ],
      ),
    );
    if (!mounted || accepted != true) return;
    setState(() {
      _deletingBook = true;
      _error = null;
    });
    try {
      await _bookEditorService.deleteBook(
        accountId: widget.accountId,
        slug: widget.bookSlug,
      );
      if (mounted) {
        Navigator.of(context).popUntil((route) => route.isFirst);
      }
    } on Exception catch (error) {
      if (mounted) {
        setState(() {
          _deletingBook = false;
          _error = friendlyApiError(error, widget.language);
        });
      }
    }
  }

  Future<void> _changeChapter(Map<String, dynamic> chapter) async {
    if (_saving || _switchingChapter) return;
    final targetLanguage = chapter['language'] as String? ?? _language;
    if (chapter['id'] == _chapterId && targetLanguage == _language) return;

    if (_dirty) {
      final savedStatus = await _save(closeWhenSaved: false);
      if (savedStatus == null || !mounted) return;
      ScaffoldMessenger.of(context)
          .showSnackBar(SnackBar(content: Text(_saveFeedbackFor(savedStatus))));
    }

    setState(() {
      _switchingChapter = true;
      _error = null;
    });
    try {
      final content = await widget.onSelectChapter(chapter);
      if (!mounted) return;
      if (content == null) {
        setState(() {
          _switchingChapter = false;
          _error = _t(
            'This chapter could not be loaded.',
            'ይህን ምዕራፍ መጫን አልተቻለም።',
          );
        });
        return;
      }

      final language = targetLanguage;
      final title =
          content['title'] as String? ?? chapter['title'] as String? ?? '';
      final body = content['body_markdown'] as String? ?? '';
      setState(() {
        _chapterId = chapter['id'] as int;
        _language = language;
        _baseEtag = content['etag'] as String? ?? '';
        _readingSeconds = content['reading_seconds'] as int? ?? 0;
        _savedTitle = title;
        _savedBody = body;
        _error = null;
        _saveFeedback = null;
        _dirty = false;
        _switchingChapter = false;
      });
      _titleController.value = TextEditingValue(
        text: title,
        selection: TextSelection.collapsed(offset: title.length),
      );
      _bodyController.value = TextEditingValue(
        text: body,
        selection: TextSelection.collapsed(offset: body.length),
      );
    } on Exception catch (error) {
      if (mounted) {
        setState(() {
          _switchingChapter = false;
          _error = friendlyApiError(error, widget.language);
        });
      }
    }
  }

  String _plainText(String markdown) => markdown
      .replaceAll(RegExp(r'^```[^\n]*\n|^```[ \t]*$', multiLine: true), ' ')
      .replaceAll(RegExp(r'!\[([^\]]*)\]\([^)]+\)'), r'$1')
      .replaceAll(RegExp(r'\[([^\]]+)\]\([^)]+\)'), r'$1')
      .replaceAll(
        RegExp(
          r'^[ \t]{0,3}(?:>[ \t]*)?\[!(?:NOTE|TIP|IMPORTANT|WARNING|CAUTION)\](?:[+-])?[ \t]*',
          multiLine: true,
          caseSensitive: false,
        ),
        '',
      )
      .replaceAll(
        RegExp(
          r'^\s{0,3}(?:#{1,6}\s+|>\s?|[-*+]\s+|\d+\.\s+)',
          multiLine: true,
        ),
        '',
      )
      .replaceAll(RegExp(r'[*_~`]+'), ' ');

  int get _wordCount {
    final text = _plainText(_bodyController.text).trim();
    return text.isEmpty ? 0 : text.split(RegExp(r'\s+')).length;
  }

  void _applyFormatting(String format) {
    if (_saving || _switchingChapter) return;
    final value = _bodyController.value;
    final text = value.text;
    final selection = value.selection;
    final start = selection.isValid
        ? selection.start.clamp(0, text.length).toInt()
        : text.length;
    final end = selection.isValid
        ? selection.end.clamp(start, text.length).toInt()
        : text.length;
    final callout = RegExp(
      r'^callout:(NOTE|TIP|IMPORTANT|WARNING|CAUTION)$',
      caseSensitive: false,
    ).firstMatch(format);
    if (callout != null) {
      final lineStart =
          (start == 0 ? -1 : text.lastIndexOf('\n', start - 1)) + 1;
      final foundLineEnd = text.indexOf('\n', end);
      final lineEnd = foundLineEnd == -1 ? text.length : foundLineEnd;
      final bodyLines = text
          .substring(lineStart, lineEnd)
          .split('\n')
          .map((line) => line.replaceFirst(RegExp(r'^ {0,3}>[ \t]?'), ''))
          .toList();
      final existingHeader = RegExp(
        r'^\[!(?:NOTE|TIP|IMPORTANT|WARNING|CAUTION)\](?:[+-])?(?:[ \t]+(.*))?[ \t]*$',
        caseSensitive: false,
      ).firstMatch(bodyLines.first);
      if (existingHeader != null) {
        final inlineBody = existingHeader.group(1)?.trimRight() ?? '';
        if (inlineBody.isEmpty) {
          bodyLines.removeAt(0);
        } else {
          bodyLines[0] = inlineBody;
        }
      }
      final type = callout.group(1)!.toUpperCase();
      final hasBody = bodyLines.any((line) => line.trim().isNotEmpty);
      final replacement = hasBody
          ? '> [!$type]\n${bodyLines.map((line) => line.isEmpty ? '>' : '> $line').join('\n')}'
          : '> [!$type]\n> ';
      final cursor = lineStart + replacement.length;
      final updatedText = text.replaceRange(lineStart, lineEnd, replacement);
      _bodyController.value = TextEditingValue(
        text: updatedText,
        selection: TextSelection.collapsed(offset: cursor),
      );
      _bodyFocusNode.requestFocus();
      return;
    }

    String replacement;
    int cursor;
    if (format == 'bold' || format == 'italic') {
      final marker = format == 'bold' ? '**' : '*';
      final selected = text.substring(start, end);
      replacement = selected.isEmpty
          ? '$marker$marker'
          : '$marker$selected$marker';
      cursor = selected.isEmpty
          ? start + marker.length
          : start + replacement.length;
    } else {
      final lineStart =
          (start == 0 ? -1 : text.lastIndexOf('\n', start - 1)) + 1;
      final foundLineEnd = text.indexOf('\n', end);
      final lineEnd = foundLineEnd == -1 ? text.length : foundLineEnd;
      final selectedLines = text.substring(lineStart, lineEnd);
      final lines = selectedLines.split('\n');
      final markerPattern = RegExp(r'^(?:#{1,6}\s+|>\s?|[-*+]\s+|\d+\.\s+)');
      final listPattern = format == 'ul'
          ? RegExp(r'^[-*+]\s+')
          : RegExp(r'^\d+\.\s+');
      final toggleOff =
          (format == 'ul' || format == 'ol') &&
          lines.every(
            (line) => line.trim().isEmpty || listPattern.hasMatch(line),
          );

      final formattedLines = <String>[];
      for (var index = 0; index < lines.length; index++) {
        final line = lines[index];
        if (line.trim().isEmpty) {
          formattedLines.add(
            lines.length == 1
                ? switch (format) {
                    'h3' => '### ',
                    'ul' => '- ',
                    'ol' => '1. ',
                    'quote' => '> ',
                    _ => line,
                  }
                : line,
          );
          continue;
        }
        final cleanLine = line.replaceFirst(markerPattern, '');
        switch (format) {
          case 'h3':
            formattedLines.add('### $cleanLine');
          case 'ul':
            formattedLines.add(toggleOff ? cleanLine : '- $cleanLine');
          case 'ol':
            formattedLines.add(
              toggleOff ? cleanLine : '${index + 1}. $cleanLine',
            );
          case 'quote':
            formattedLines.add('> $cleanLine');
          case 'p':
            formattedLines.add(cleanLine);
        }
      }
      replacement = formattedLines.join('\n');
      cursor = lineStart + replacement.length;
      final updatedText = text.replaceRange(lineStart, lineEnd, replacement);
      _bodyController.value = TextEditingValue(
        text: updatedText,
        selection: TextSelection.collapsed(offset: cursor),
      );
      _bodyFocusNode.requestFocus();
      return;
    }

    final updatedText = text.replaceRange(start, end, replacement);
    _bodyController.value = TextEditingValue(
      text: updatedText,
      selection: TextSelection.collapsed(offset: cursor),
    );
    _bodyFocusNode.requestFocus();
  }

  Widget _formatButton({
    required String format,
    required String tooltip,
    required Widget icon,
  }) => IconButton(
    tooltip: tooltip,
    visualDensity: VisualDensity.compact,
    constraints: const BoxConstraints.tightFor(width: 40, height: 40),
    onPressed: _saving || _switchingChapter
        ? null
        : () => _applyFormatting(format),
    icon: icon,
  );

  Widget _buildFormattingToolbar(BuildContext context) {
    final colors = Theme.of(context).colorScheme;
    final statusStyle = Theme.of(context).textTheme.labelSmall?.copyWith(
      color: colors.onSurfaceVariant,
      fontFeatures: const [FontFeature.tabularFigures()],
    );
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
      decoration: BoxDecoration(
        color: colors.surfaceContainerHighest.withValues(alpha: 0.55),
        border: Border.all(color: colors.outlineVariant),
        borderRadius: BorderRadius.circular(12),
      ),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          Row(
            children: [
              Expanded(
                child: SegmentedButton<bool>(
                  segments: [
                    ButtonSegment<bool>(
                      value: false,
                      label: Text(_t('Edit', 'አርትዕ')),
                      icon: const Icon(Icons.edit_outlined),
                    ),
                    ButtonSegment<bool>(
                      value: true,
                      label: Text(_t('Preview', 'ቅድመ እይታ')),
                      icon: const Icon(Icons.visibility_outlined),
                    ),
                  ],
                  selected: {_showPreview},
                  showSelectedIcon: false,
                  style: ButtonStyle(
                    visualDensity: VisualDensity.compact,
                    padding: const WidgetStatePropertyAll(
                      EdgeInsets.symmetric(horizontal: 8, vertical: 4),
                    ),
                  ),
                  onSelectionChanged: _saving || _switchingChapter
                      ? null
                      : (selection) =>
                            setState(() => _showPreview = selection.single),
                ),
              ),
              const SizedBox(width: 8),
              Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.end,
                children: [
                  Text(
                    '$_wordCount ${_t('words', 'ቃላት')}',
                    style: statusStyle,
                    maxLines: 1,
                  ),
                  if (_dirty)
                    Text(
                      _t('Unsaved', 'አልተቀመጠም'),
                      style: statusStyle?.copyWith(
                        color: colors.tertiary,
                        fontWeight: FontWeight.w700,
                      ),
                      maxLines: 1,
                    )
                  else if (_saveFeedback != null)
                    SizedBox(
                      width: 92,
                      child: Text(
                        _saveFeedback!,
                        textAlign: TextAlign.end,
                        style: statusStyle,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                      ),
                    ),
                ],
              ),
            ],
          ),
          if (!_showPreview) ...[
            const SizedBox(height: 2),
            SingleChildScrollView(
              scrollDirection: Axis.horizontal,
              child: Row(
                children: [
                  _formatButton(
                    format: 'bold',
                    tooltip: 'Bold',
                    icon: const Icon(Icons.format_bold),
                  ),
                  _formatButton(
                    format: 'italic',
                    tooltip: 'Italic',
                    icon: const Icon(Icons.format_italic),
                  ),
                  _formatButton(
                    format: 'h3',
                    tooltip: 'Subheading',
                    icon: const Text('H3'),
                  ),
                  _formatButton(
                    format: 'ul',
                    tooltip: 'Bullet list',
                    icon: const Icon(Icons.format_list_bulleted),
                  ),
                  _formatButton(
                    format: 'ol',
                    tooltip: 'Numbered list',
                    icon: const Icon(Icons.format_list_numbered),
                  ),
                  _formatButton(
                    format: 'quote',
                    tooltip: 'Blockquote',
                    icon: const Icon(Icons.format_quote),
                  ),
                  SizedBox.square(
                    dimension: 40,
                    child: PopupMenuButton<String>(
                      tooltip: _t('Insert callout', 'የጎን ማስታወሻ አስገባ'),
                      padding: EdgeInsets.zero,
                      icon: const Icon(Icons.note_add_outlined),
                      onSelected: (type) => _applyFormatting('callout:$type'),
                      itemBuilder: (context) => [
                        for (final type in [
                          'NOTE',
                          'TIP',
                          'IMPORTANT',
                          'WARNING',
                          'CAUTION',
                        ])
                          PopupMenuItem<String>(
                            value: type,
                            child: Text(
                              type[0] + type.substring(1).toLowerCase(),
                            ),
                          ),
                      ],
                    ),
                  ),
                  _formatButton(
                    format: 'p',
                    tooltip: 'Normal paragraph',
                    icon: const Text('¶'),
                  ),
                ],
              ),
            ),
          ],
        ],
      ),
    );
  }

  Widget _buildChapterDrawer(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    return Drawer(
      width: (MediaQuery.sizeOf(context).width * 0.86)
          .clamp(280.0, 380.0)
          .toDouble(),
      child: SafeArea(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Padding(
              padding: const EdgeInsets.fromLTRB(20, 15, 12, 12),
              child: Row(
                children: [
                  Expanded(
                    child: Text(
                      _t('Chapters', 'ምዕራፎች'),
                      style: theme.textTheme.titleLarge,
                    ),
                  ),
                  IconButton(
                    tooltip: _t('Close contents', 'ዝጋ'),
                    onPressed: () => Navigator.of(context).pop(),
                    icon: const Icon(Icons.close),
                  ),
                ],
              ),
            ),
            const Divider(height: 1),
            Expanded(
              child: ListView.builder(
                padding: const EdgeInsets.symmetric(vertical: 8),
                itemCount: _visibleChapters.length,
                itemBuilder: (context, index) {
                  final chapter = _visibleChapters[index];
                  final id = chapter['id'];
                  final isCurrent = id == _chapterId;
                  final title = (chapter['title'] as String? ?? '').trim();
                  final reviewNote = (chapter['review_note'] as String? ?? '')
                      .trim();
                  final needsReview =
                      chapter['needs_review'] == true || reviewNote.isNotEmpty;
                  return ListTile(
                    selected: isCurrent,
                    selectedTileColor: colors.primary.withValues(alpha: 0.1),
                    leading: SizedBox(
                      width: 34,
                      child: Text(
                        '$id',
                        style: theme.textTheme.labelLarge?.copyWith(
                          color: isCurrent
                              ? colors.primary
                              : colors.onSurfaceVariant,
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                    ),
                    title: Text(
                      title.isEmpty ? _t('Unavailable', 'አይገኝም') : title,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: theme.textTheme.bodyLarge?.copyWith(
                        fontWeight: isCurrent
                            ? FontWeight.w700
                            : FontWeight.w500,
                      ),
                    ),
                    trailing: Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        if (needsReview)
                          Tooltip(
                            message: _t(
                              'Chapter boundary needs review',
                              'የምዕራፍ ድንበሩ መገምገም ያስፈልገዋል',
                            ),
                            child: Icon(
                              Icons.error_outline,
                              color: colors.tertiary,
                              size: 19,
                            ),
                          ),
                        if (needsReview && isCurrent) const SizedBox(width: 7),
                        if (isCurrent)
                          Icon(
                            Icons.check_circle,
                            color: colors.secondary,
                            size: 19,
                          ),
                      ],
                    ),
                    onTap: _saving || _switchingChapter
                        ? null
                        : () {
                            Navigator.of(context).pop();
                            _changeChapter(chapter);
                          },
                  );
                },
              ),
            ),
          ],
        ),
      ),
    );
  }

  Future<void> _showSavedVersions() async {
    final versions = await widget.database.getChapterVersions(
      accountId: widget.accountId,
      slug: widget.bookSlug,
      chapterId: _chapterId,
      language: _language,
    );
    if (!mounted) return;
    if (versions.isEmpty) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(
          content: Text('No previous server copies have been saved.'),
        ),
      );
      return;
    }
    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      builder: (context) => SafeArea(
        child: SizedBox(
          height: MediaQuery.sizeOf(context).height * 0.72,
          child: Column(
            children: [
              Padding(
                padding: const EdgeInsets.fromLTRB(20, 18, 12, 12),
                child: Row(
                  children: [
                    Expanded(
                      child: Text(
                        'Saved server copies',
                        style: Theme.of(context).textTheme.titleLarge,
                      ),
                    ),
                    IconButton(
                      onPressed: () => Navigator.pop(context),
                      icon: const Icon(Icons.close),
                    ),
                  ],
                ),
              ),
              const Divider(height: 1),
              Expanded(
                child: ListView.separated(
                  itemCount: versions.length,
                  separatorBuilder: (_, _) => const Divider(height: 1),
                  itemBuilder: (context, index) {
                    final version = versions[index];
                    final date = DateTime.tryParse(
                      version['captured_at'] as String? ?? '',
                    )?.toLocal();
                    return ListTile(
                      leading: const Icon(Icons.history, color: AppTheme.sage),
                      title: Text(version['title'] as String? ?? 'Saved copy'),
                      subtitle: Text(
                        date == null
                            ? version['reason'] as String? ?? ''
                            : '${date.toString().substring(0, 16)}\n'
                                  '${version['reason'] as String? ?? ''}',
                      ),
                      isThreeLine: true,
                      trailing: const Icon(Icons.visibility_outlined),
                      onTap: () => _previewVersion(version),
                    );
                  },
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Future<void> _previewVersion(Map<String, dynamic> version) async {
    final restore = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: Text(version['title'] as String? ?? 'Saved server copy'),
        content: SizedBox(
          width: 560,
          height: 420,
          child: SingleChildScrollView(
            child: legacy.Material(
              type: legacy.MaterialType.transparency,
              child: MarkdownBody(
                data: version['body_markdown'] as String? ?? '',
                selectable: true,
              ),
            ),
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context, false),
            child: const Text('Close'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(context, true),
            child: const Text('Use this copy'),
          ),
        ],
      ),
    );
    if (restore == true && mounted) {
      _titleController.text = version['title'] as String? ?? '';
      _bodyController.text = version['body_markdown'] as String? ?? '';
      setState(() => _error = null);
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(
          content: Text('Copy loaded. Save to apply it as a new edit.'),
        ),
      );
    }
  }

  Widget _buildMarkdownPreview(BuildContext context) {
    final colors = Theme.of(context).colorScheme;
    final markdown = _bodyController.text;
    final blocks = splitMarkdownCallouts(markdown);
    return Container(
      constraints: const BoxConstraints(minHeight: 320),
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: colors.surface,
        border: Border.all(color: colors.outlineVariant),
        borderRadius: BorderRadius.circular(12),
      ),
      child: markdown.trim().isEmpty
          ? Text(
              _t(
                'Your formatted chapter preview will appear here.',
                'የተቀረጸው የምዕራፍ ቅድመ እይታ እዚህ ይታያል።',
              ),
              style: Theme.of(context).textTheme.bodyMedium
                  ?.copyWith(color: colors.onSurfaceVariant),
            )
          : legacy.Material(
              type: legacy.MaterialType.transparency,
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  for (final block in blocks)
                    if (block.calloutType == null)
                      MarkdownBody(data: block.markdown, selectable: true)
                    else
                      MarkdownCalloutCard(
                        type: block.calloutType!,
                        child: MarkdownBody(
                          data: block.markdown,
                          selectable: true,
                        ),
                      ),
                ],
              ),
            ),
    );
  }

  Widget _buildChapterContext(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    Map<String, dynamic>? chapter;
    var chapterIndex = -1;
    final visibleChapters = _visibleChapters;
    for (var index = 0; index < visibleChapters.length; index++) {
      if (visibleChapters[index]['id'] == _chapterId) {
        chapter = visibleChapters[index];
        chapterIndex = index;
        break;
      }
    }
    final reviewNote = (chapter?['review_note'] as String? ?? '').trim();
    final needsReview =
        chapter?['needs_review'] == true || reviewNote.isNotEmpty;
    final languageLabel = _language == 'am' ? 'Amharic / አማርኛ' : 'English';

    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: colors.surfaceContainerLow,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: colors.outlineVariant),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 8,
            runSpacing: 8,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              Container(
                padding: const EdgeInsets.symmetric(
                  horizontal: 10,
                  vertical: 5,
                ),
                decoration: BoxDecoration(
                  color: colors.primaryContainer,
                  borderRadius: BorderRadius.circular(999),
                ),
                child: Text(
                  languageLabel,
                  style: theme.textTheme.labelMedium?.copyWith(
                    color: colors.onPrimaryContainer,
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ),
              if (chapterIndex >= 0)
                Text(
                  _t(
                    'Chapter ${chapterIndex + 1} of ${visibleChapters.length}',
                    'ምዕራፍ ${chapterIndex + 1} ከ ${visibleChapters.length}',
                  ),
                  style: theme.textTheme.labelMedium?.copyWith(
                    color: colors.onSurfaceVariant,
                  ),
                ),
            ],
          ),
          const SizedBox(height: 10),
          Text(
            _titleController.text.trim().isEmpty
                ? _t('Untitled chapter', 'ርዕስ የሌለው ምዕራፍ')
                : _titleController.text.trim(),
            style: theme.textTheme.titleLarge,
          ),
          if (needsReview) ...[
            const SizedBox(height: 12),
            Container(
              width: double.infinity,
              padding: const EdgeInsets.all(12),
              decoration: BoxDecoration(
                color: colors.tertiaryContainer,
                borderRadius: BorderRadius.circular(12),
              ),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Icon(
                    Icons.error_outline,
                    color: colors.onTertiaryContainer,
                    size: 19,
                  ),
                  const SizedBox(width: 9),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          _t(
                            'Chapter boundary needs review',
                            'የምዕራፍ ድንበሩ መገምገም ያስፈልገዋል',
                          ),
                          style: theme.textTheme.labelLarge?.copyWith(
                            color: colors.onTertiaryContainer,
                            fontWeight: FontWeight.w700,
                          ),
                        ),
                        if (reviewNote.isNotEmpty) ...[
                          const SizedBox(height: 3),
                          Text(
                            reviewNote,
                            style: theme.textTheme.bodySmall?.copyWith(
                              color: colors.onTertiaryContainer,
                            ),
                          ),
                        ],
                      ],
                    ),
                  ),
                ],
              ),
            ),
          ],
          const SizedBox(height: 12),
          Align(
            alignment: Alignment.centerRight,
            child: TextButton.icon(
              onPressed: _saving || _switchingChapter || _deletingBook
                  ? null
                  : _deleteChapter,
              style: TextButton.styleFrom(foregroundColor: colors.error),
              icon: const Icon(Icons.delete_outline, size: 19),
              label: Text(_t('Delete chapter', 'ምዕራፉን ሰርዝ')),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildLanguageSwitch(BuildContext context) {
    final colors = Theme.of(context).colorScheme;
    final available = widget.chapters
        .where(
          (chapter) =>
              chapter['id'] == _chapterId &&
              !_deletedChapterIds.contains(chapter['id']),
        )
        .map((chapter) => chapter['language'] as String?)
        .whereType<String>()
        .toSet();
    final options = <(String, String)>[
      ('am', 'Amharic / አማርኛ'),
      ('en', 'English'),
    ];

    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
      decoration: BoxDecoration(
        color: colors.surface,
        border: Border.all(color: colors.outlineVariant),
        borderRadius: BorderRadius.circular(14),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            _t('Chapter language', 'የምዕራፍ ቋንቋ'),
            style: Theme.of(context).textTheme.labelLarge,
          ),
          const SizedBox(height: 7),
          Wrap(
            spacing: 8,
            runSpacing: 6,
            children: [
              for (final option in options)
                if (available.contains(option.$1))
                  ChoiceChip(
                    label: Text(option.$2),
                    selected: _language == option.$1,
                    onSelected: _saving || _switchingChapter
                        ? null
                        : (selected) {
                            if (!selected) return;
                            final chapter = widget.chapters.firstWhere(
                              (item) =>
                                  item['id'] == _chapterId &&
                                  item['language'] == option.$1 &&
                                  !_deletedChapterIds.contains(item['id']),
                            );
                            _changeChapter(chapter);
                          },
                  )
                else
                  Chip(
                    avatar: const Icon(Icons.lock_outline, size: 15),
                    label: Text(
                      localized(
                        widget.language,
                        '${option.$2} · Unavailable',
                        '${option.$2} · አይገኝም',
                      ),
                    ),
                  ),
            ],
          ),
        ],
      ),
    );
  }

  Widget _buildBookDetails(BuildContext context) {
    final status = _bookMetadata['status'] as String? ?? 'draft';
    final coverUrl = _bookMetadata['cover_url'] as String?;
    final parsedCoverUrl = coverUrl == null ? null : Uri.tryParse(coverUrl);
    final resolvedCoverUrl = parsedCoverUrl == null
        ? null
        : parsedCoverUrl.hasScheme
        ? parsedCoverUrl.toString()
        : widget.api.isConfigured
        ? widget.api.resolveUri(coverUrl!).toString()
        : null;
    final busy =
        _metadataSaving ||
        _coverUploading ||
        _submittingReview ||
        _deletingBook;
    final fields = <(String, String, bool)>[
      ('title_en', 'English title', false),
      ('title_am', 'Amharic title', false),
      ('author_en', 'English author', false),
      ('author_am', 'Amharic author', false),
      ('description_en', 'English description', true),
      ('description_am', 'Amharic description', true),
    ];
    return Card(
      margin: EdgeInsets.zero,
      clipBehavior: Clip.antiAlias,
      child: ExpansionTile(
        leading: const Icon(Icons.menu_book_outlined),
        title: Text(_t('Book details', 'የመጽሐፍ ዝርዝሮች')),
        subtitle: Text('${_t('Status', 'ሁኔታ')}: $status'),
        childrenPadding: const EdgeInsets.fromLTRB(16, 0, 16, 16),
        children: [
          if (resolvedCoverUrl != null && resolvedCoverUrl.isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(bottom: 12),
              child: ClipRRect(
                borderRadius: BorderRadius.circular(10),
                child: Image.network(
                  resolvedCoverUrl,
                  height: 150,
                  width: 108,
                  fit: BoxFit.cover,
                  errorBuilder: (_, _, _) => Container(
                    height: 150,
                    width: 108,
                    color: Theme.of(context)
                        .colorScheme
                        .surfaceContainerHighest,
                    child: const Icon(Icons.broken_image_outlined),
                  ),
                ),
              ),
            ),
          for (final field in fields) ...[
            TextField(
              controller: _metadataControllers[field.$1],
              enabled: !busy,
              minLines: field.$3 ? 2 : 1,
              maxLines: field.$3 ? 5 : 1,
              decoration: InputDecoration(
                labelText: _t(field.$2, switch (field.$1) {
                  'title_am' => 'የአማርኛ ርዕስ',
                  'author_am' => 'የአማርኛ ደራሲ',
                  'description_am' => 'የአማርኛ መግለጫ',
                  'title_en' => 'የእንግሊዝኛ ርዕስ',
                  'author_en' => 'የእንግሊዝኛ ደራሲ',
                  _ => 'የእንግሊዝኛ መግለጫ',
                }),
                alignLabelWithHint: field.$3,
                border: OutlineInputBorder(
                  borderRadius: BorderRadius.circular(12),
                ),
                enabledBorder: OutlineInputBorder(
                  borderRadius: BorderRadius.circular(12),
                  borderSide: BorderSide(
                    color: Theme.of(context).colorScheme.outlineVariant,
                  ),
                ),
                focusedBorder: OutlineInputBorder(
                  borderRadius: BorderRadius.circular(12),
                  borderSide: BorderSide(
                    color: Theme.of(context).colorScheme.primary,
                    width: 1.5,
                  ),
                ),
                disabledBorder: OutlineInputBorder(
                  borderRadius: BorderRadius.circular(12),
                  borderSide: BorderSide(
                    color: Theme.of(context).colorScheme.outline,
                  ),
                ),
              ),
            ),
            const SizedBox(height: 10),
          ],
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              OutlinedButton.icon(
                onPressed: busy ? null : _selectCover,
                icon: _coverUploading
                    ? const SizedBox.square(
                        dimension: 16,
                        child: CircularProgressIndicator(strokeWidth: 2),
                      )
                    : const Icon(Icons.image_outlined),
                label: Text(_t('Upload cover', 'ሽፋን ጫን')),
              ),
              FilledButton.tonalIcon(
                onPressed: busy || !_bookMetadataDirty
                    ? null
                    : _saveBookMetadata,
                icon: const Icon(Icons.save_outlined),
                label: Text(_t('Save book details', 'ዝርዝሮችን አስቀምጥ')),
              ),
              if (status != 'public')
                FilledButton.icon(
                  onPressed: busy || status == 'pending_approval'
                      ? null
                      : _submitForReview,
                  icon: _submittingReview
                      ? const SizedBox.square(
                          dimension: 16,
                          child: CircularProgressIndicator(strokeWidth: 2),
                        )
                      : const Icon(Icons.rate_review_outlined),
                  label: Text(
                    status == 'pending_approval'
                        ? _t('Review pending', 'ግምገማ በመጠባበቅ ላይ')
                        : _t('Submit for review', 'ለግምገማ ላክ'),
                  ),
                ),
              OutlinedButton.icon(
                onPressed: busy || _saving || _switchingChapter
                    ? null
                    : _deleteBook,
                style: OutlinedButton.styleFrom(
                  foregroundColor: Theme.of(context).colorScheme.error,
                ),
                icon: _deletingBook
                    ? const SizedBox.square(
                        dimension: 16,
                        child: CircularProgressIndicator(strokeWidth: 2),
                      )
                    : const Icon(Icons.delete_outline),
                label: Text(_t('Delete book', 'መጽሐፉን ሰርዝ')),
              ),
            ],
          ),
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final colors = Theme.of(context).colorScheme;
    return PopScope<String>(
      canPop:
          (!_dirty && !_bookMetadataDirty && !_switchingChapter) || _drawerOpen,
      onPopInvokedWithResult: (didPop, result) {
        if (didPop ||
            _drawerOpen ||
            _saving ||
            _switchingChapter ||
            (!_dirty && !_bookMetadataDirty)) {
          return;
        }
        _saveAll();
      },
      child: Scaffold(
        onDrawerChanged: (isOpened) {
          if (_drawerOpen != isOpened) {
            setState(() => _drawerOpen = isOpened);
          }
        },
        drawer: widget.chapters.length > 1
            ? _buildChapterDrawer(context)
            : null,
        appBar: AppBar(
          title: Text(_t('Edit chapter', 'ምዕራፍ አርትዕ')),
          actions: [
            IconButton(
              tooltip: 'Saved server copies',
              onPressed: _saving || _switchingChapter
                  ? null
                  : _showSavedVersions,
              icon: const Icon(Icons.history),
            ),
            const SizedBox(width: 4),
          ],
        ),
        body: Column(
          children: [
            Material(
              color: colors.surface,
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: 18),
                child: _buildFormattingToolbar(context),
              ),
            ),
            Expanded(
              child: SingleChildScrollView(
                keyboardDismissBehavior:
                    ScrollViewKeyboardDismissBehavior.onDrag,
                padding: const EdgeInsets.fromLTRB(18, 12, 18, 28),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    _buildBookDetails(context),
                    const SizedBox(height: 12),
                    _buildLanguageSwitch(context),
                    const SizedBox(height: 12),
                    _buildChapterContext(context),
                    const SizedBox(height: 14),
                    TextField(
                      controller: _titleController,
                      enabled: !_saving && !_switchingChapter,
                      textCapitalization: TextCapitalization.sentences,
                      decoration: InputDecoration(
                        labelText: _t('Chapter title', 'የምዕራፍ ርዕስ'),
                      ),
                    ),
                    if (_switchingChapter) ...[
                      const SizedBox(height: 12),
                      const LinearProgressIndicator(),
                    ],
                    if (_error != null) ...[
                      const SizedBox(height: 12),
                      Text(_error!, style: TextStyle(color: colors.error)),
                    ],
                    const SizedBox(height: 12),
                    if (_showPreview)
                      _buildMarkdownPreview(context)
                    else
                      TextField(
                        controller: _bodyController,
                        focusNode: _bodyFocusNode,
                        enabled: !_saving && !_switchingChapter,
                        minLines: 20,
                        maxLines: null,
                        keyboardType: TextInputType.multiline,
                        textCapitalization: TextCapitalization.sentences,
                        scrollPadding: const EdgeInsets.only(bottom: 120),
                        decoration: InputDecoration(
                          labelText: _t('Chapter content', 'የምዕራፍ ይዘት'),
                          alignLabelWithHint: true,
                          border: OutlineInputBorder(
                            borderRadius: BorderRadius.circular(12),
                          ),
                          enabledBorder: OutlineInputBorder(
                            borderRadius: BorderRadius.circular(12),
                            borderSide: BorderSide(
                              color: colors.outlineVariant,
                            ),
                          ),
                          focusedBorder: OutlineInputBorder(
                            borderRadius: BorderRadius.circular(12),
                            borderSide: BorderSide(
                              color: colors.primary,
                              width: 1.5,
                            ),
                          ),
                          errorBorder: OutlineInputBorder(
                            borderRadius: BorderRadius.circular(12),
                            borderSide: BorderSide(color: colors.error),
                          ),
                          focusedErrorBorder: OutlineInputBorder(
                            borderRadius: BorderRadius.circular(12),
                            borderSide: BorderSide(
                              color: colors.error,
                              width: 1.5,
                            ),
                          ),
                        ),
                      ),
                  ],
                ),
              ),
            ),
          ],
        ),
        bottomNavigationBar:
            _dirty || _bookMetadataDirty || _saving || _metadataSaving
            ? SafeArea(
                top: false,
                child: Padding(
                  padding: const EdgeInsets.fromLTRB(18, 8, 18, 12),
                  child: FilledButton.icon(
                    onPressed: _saving || _switchingChapter || _metadataSaving
                        ? null
                        : _saveAll,
                    icon: _saving || _metadataSaving
                        ? const SizedBox.square(
                            dimension: 18,
                            child: CircularProgressIndicator(strokeWidth: 2),
                          )
                        : const Icon(Icons.save_outlined),
                    label: Text(
                      _saving || _metadataSaving
                          ? _t('Saving...', 'በማስቀመጥ ላይ...')
                          : _t('Save Changes', 'ለውጦችን አስቀምጥ'),
                    ),
                  ),
                ),
              )
            : null,
      ),
    );
  }
}
