// ignore_for_file: deprecated_member_use

import 'package:flutter/material.dart' as legacy;
import 'package:flutter_markdown_plus/flutter_markdown_plus.dart';
import 'package:material_ui/material_ui.dart';

import '../../app/app_theme.dart';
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

  @override
  State<EditChapterScreen> createState() => _EditChapterScreenState();
}

class _EditChapterScreenState extends State<EditChapterScreen> {
  late final TextEditingController _titleController;
  late final TextEditingController _bodyController;

  bool _saving = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    _titleController = TextEditingController(text: widget.title);
    _bodyController = TextEditingController(text: widget.bodyMarkdown);
  }

  @override
  void dispose() {
    _titleController.dispose();
    _bodyController.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    final title = _titleController.text.trim();
    final body = _bodyController.text;
    if (title.isEmpty || body.trim().isEmpty) {
      setState(() => _error = 'Chapter title and content cannot be empty.');
      return;
    }
    setState(() {
      _saving = true;
      _error = null;
    });
    try {
      await widget.chapterEditService.saveLocalEdit(
        accountId: widget.accountId,
        slug: widget.bookSlug,
        chapterId: widget.chapterId,
        language: widget.language,
        title: title,
        bodyMarkdown: body,
        baseEtag: widget.baseEtag,
        readingSeconds: widget.readingSeconds,
      );
      if (widget.api.isConfigured) {
        await widget.chapterEditService.syncPendingEdits(widget.accountId);
      }
      final syncState = await widget.database.getChapterEditState(
        accountId: widget.accountId,
        slug: widget.bookSlug,
        chapterId: widget.chapterId,
        language: widget.language,
      );
      if (!mounted) return;
      Navigator.of(context).pop(
        syncState == 'failed'
            ? 'failed'
            : syncState == 'pending'
            ? 'pending'
            : 'synced',
      );
    } on Exception catch (error) {
      if (mounted) setState(() => _error = error.toString());
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  Future<void> _showSavedVersions() async {
    final versions = await widget.database.getChapterVersions(
      accountId: widget.accountId,
      slug: widget.bookSlug,
      chapterId: widget.chapterId,
      language: widget.language,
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

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('Edit chapter'),
        actions: [
          IconButton(
            tooltip: 'Saved server copies',
            onPressed: _saving ? null : _showSavedVersions,
            icon: const Icon(Icons.history),
          ),
          const SizedBox(width: 4),
        ],
      ),
      body: ListView(
        padding: const EdgeInsets.fromLTRB(18, 8, 18, 28),
        children: [
          Card(
            child: Padding(
              padding: const EdgeInsets.all(14),
              child: Text(
                'Changes are saved on this device first. When online, your local '
                'copy is sent to the server; if the server changed meanwhile, '
                'its previous copy is saved here before your local version wins.',
                style: Theme.of(context).textTheme.bodyMedium,
              ),
            ),
          ),
          const SizedBox(height: 14),
          TextField(
            controller: _titleController,
            textCapitalization: TextCapitalization.sentences,
            decoration: const InputDecoration(labelText: 'Chapter title'),
          ),
          const SizedBox(height: 14),
          TextField(
            controller: _bodyController,
            minLines: 16,
            maxLines: null,
            keyboardType: TextInputType.multiline,
            textCapitalization: TextCapitalization.sentences,
            decoration: const InputDecoration(
              labelText: 'Chapter text (Markdown)',
              alignLabelWithHint: true,
            ),
          ),
          if (_error != null) ...[
            const SizedBox(height: 12),
            Text(_error!, style: const TextStyle(color: Color(0xFFB42318))),
          ],
          const SizedBox(height: 18),
          FilledButton.icon(
            onPressed: _saving ? null : _save,
            icon: _saving
                ? const SizedBox.square(
                    dimension: 18,
                    child: CircularProgressIndicator(strokeWidth: 2),
                  )
                : const Icon(Icons.save_outlined),
            label: Text(_saving ? 'Saving locally…' : 'Save chapter'),
          ),
        ],
      ),
    );
  }
}
