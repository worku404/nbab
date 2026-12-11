// ignore_for_file: deprecated_member_use

import 'package:flutter/material.dart' as legacy;
import 'package:flutter_markdown_plus/flutter_markdown_plus.dart';
import 'package:material_ui/material_ui.dart';

import '../../app/app_theme.dart';
import '../../core/api/api_error_message.dart';
import '../../core/api/mobile_api_client.dart';
import '../../core/storage/local_database.dart';
import '../../core/books/chapter_edit_service.dart';

class EditChapterScreen extends StatefulWidget {
  const EditChapterScreen({
    required this.api,
    required this.database,
    required this.chapterEditService,
    required this.accountId,
    required this.bookSlug,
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
    _titleController.addListener(_onTextChanged);
    _bodyController.addListener(_onTextChanged);
  }

  @override
  void dispose() {
    _titleController.dispose();
    _bodyController.dispose();
    _bodyFocusNode.dispose();
    super.dispose();
  }

  String _t(String english, String amharic) =>
      localized(widget.language, english, amharic);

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

  Future<void> _changeChapter(Map<String, dynamic> chapter) async {
    if (_saving || _switchingChapter || chapter['id'] == _chapterId) return;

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

      final language = chapter['language'] as String? ?? _language;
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
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 5),
      decoration: BoxDecoration(
        color: colors.surfaceContainerHighest.withValues(alpha: 0.55),
        border: Border.all(color: colors.outlineVariant),
        borderRadius: BorderRadius.circular(12),
      ),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          Align(
            alignment: AlignmentDirectional.centerStart,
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
              onSelectionChanged: _saving || _switchingChapter
                  ? null
                  : (selection) =>
                        setState(() => _showPreview = selection.single),
            ),
          ),
          if (!_showPreview) ...[
            const SizedBox(height: 4),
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
                  _formatButton(
                    format: 'p',
                    tooltip: 'Normal paragraph',
                    icon: const Text('¶'),
                  ),
                ],
              ),
            ),
          ],
          const Divider(height: 8),
          Row(
            children: [
              Text(
                '$_wordCount ${_t('words', 'ቃላት')}',
                style: Theme.of(context).textTheme.labelSmall?.copyWith(
                  color: colors.onSurfaceVariant,
                  fontFeatures: const [FontFeature.tabularFigures()],
                ),
              ),
              const Spacer(),
              if (_dirty)
                Container(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 9,
                    vertical: 3,
                  ),
                  decoration: BoxDecoration(
                    color: colors.tertiaryContainer,
                    borderRadius: BorderRadius.circular(999),
                  ),
                  child: Text(
                    _t('Unsaved', 'አልተቀመጠም'),
                    style: Theme.of(context).textTheme.labelSmall?.copyWith(
                      color: colors.onTertiaryContainer,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                )
              else if (_saveFeedback != null)
                Flexible(
                  child: Text(
                    _saveFeedback!,
                    textAlign: TextAlign.end,
                    style: Theme.of(context).textTheme.labelSmall
                        ?.copyWith(color: colors.onSurfaceVariant),
                  ),
                ),
            ],
          ),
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
                itemCount: widget.chapters.length,
                itemBuilder: (context, index) {
                  final chapter = widget.chapters[index];
                  final id = chapter['id'];
                  final isCurrent = id == _chapterId;
                  final title = (chapter['title'] as String? ?? '').trim();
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
                    trailing: isCurrent
                        ? Icon(
                            Icons.check_circle,
                            color: colors.secondary,
                            size: 19,
                          )
                        : null,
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
              child: MarkdownBody(data: markdown, selectable: true),
            ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final colors = Theme.of(context).colorScheme;
    return PopScope<String>(
      canPop: (!_dirty && !_switchingChapter) || _drawerOpen,
      onPopInvokedWithResult: (didPop, result) {
        if (didPop || _drawerOpen || _saving || _switchingChapter || !_dirty) {
          return;
        }
        _save();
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
        body: CustomScrollView(
          keyboardDismissBehavior: ScrollViewKeyboardDismissBehavior.onDrag,
          slivers: [
            SliverPadding(
              padding: const EdgeInsets.fromLTRB(18, 8, 18, 0),
              sliver: SliverList(
                delegate: SliverChildListDelegate([
                  Card(
                    child: Padding(
                      padding: const EdgeInsets.all(14),
                      child: Row(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Icon(
                            Icons.phone_android,
                            color: colors.primary,
                            size: 20,
                          ),
                          const SizedBox(width: 10),
                          Expanded(
                            child: Text(
                              _t(
                                'This Android app saves your edits on this device first. '
                                    'When online, it syncs them; if the server changed, the '
                                    'earlier server copy is kept here for recovery.',
                                'ይህ የAndroid መተግበሪያ ለውጦችዎን መጀመሪያ በዚህ መሣሪያ ላይ '
                                    'ያስቀምጣል። ከመስመር ላይ ሲሆኑ ያመሳስላቸዋል፤ አገልጋዩ ከተቀየረ፣ '
                                    'የቀድሞው የአገልጋይ ቅጂ ለመመለስ እዚህ ይቀመጣል።',
                              ),
                              style: Theme.of(context).textTheme.bodyMedium,
                            ),
                          ),
                        ],
                      ),
                    ),
                  ),
                  const SizedBox(height: 14),
                  TextField(
                    controller: _titleController,
                    enabled: !_saving && !_switchingChapter,
                    textCapitalization: TextCapitalization.sentences,
                    decoration: InputDecoration(
                      labelText: _t('Chapter title', 'የምዕራፍ ርዕስ'),
                    ),
                  ),
                  const SizedBox(height: 10),
                ]),
              ),
            ),
            SliverPersistentHeader(
              pinned: true,
              delegate: _PinnedFormattingToolbarDelegate(
                height: _showPreview ? 88 : 136,
                child: Material(
                  color: Theme.of(context).colorScheme.surface,
                  child: Padding(
                    padding: const EdgeInsets.symmetric(horizontal: 18),
                    child: _buildFormattingToolbar(context),
                  ),
                ),
              ),
            ),
            SliverPadding(
              padding: const EdgeInsets.fromLTRB(18, 8, 18, 28),
              sliver: SliverList(
                delegate: SliverChildListDelegate([
                  if (_showPreview)
                    _buildMarkdownPreview(context)
                  else
                    TextField(
                      controller: _bodyController,
                      focusNode: _bodyFocusNode,
                      enabled: !_saving && !_switchingChapter,
                      minLines: 14,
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
                          borderSide: BorderSide(color: colors.outlineVariant),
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
                  if (_switchingChapter) ...[
                    const SizedBox(height: 12),
                    const LinearProgressIndicator(),
                  ],
                  if (_error != null) ...[
                    const SizedBox(height: 12),
                    Text(_error!, style: TextStyle(color: colors.error)),
                  ],
                ]),
              ),
            ),
          ],
        ),
        bottomNavigationBar: _dirty || _saving
            ? SafeArea(
                top: false,
                child: Padding(
                  padding: const EdgeInsets.fromLTRB(18, 8, 18, 12),
                  child: FilledButton.icon(
                    onPressed: _saving || _switchingChapter ? null : _save,
                    icon: _saving
                        ? const SizedBox.square(
                            dimension: 18,
                            child: CircularProgressIndicator(strokeWidth: 2),
                          )
                        : const Icon(Icons.save_outlined),
                    label: Text(
                      _saving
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

class _PinnedFormattingToolbarDelegate extends SliverPersistentHeaderDelegate {
  const _PinnedFormattingToolbarDelegate({
    required this.height,
    required this.child,
  });

  final double height;
  final Widget child;

  @override
  double get minExtent => height;

  @override
  double get maxExtent => height;

  @override
  Widget build(
    BuildContext context,
    double shrinkOffset,
    bool overlapsContent,
  ) => child;

  @override
  bool shouldRebuild(_PinnedFormattingToolbarDelegate oldDelegate) =>
      height != oldDelegate.height || child != oldDelegate.child;
}
