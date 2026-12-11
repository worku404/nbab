import 'dart:async';
import 'dart:io';

import 'package:material_ui/material_ui.dart';

import '../../app/app_theme.dart';
import 'pdf_upload_service.dart';

class UploadScreen extends StatefulWidget {
  const UploadScreen({
    required this.service,
    required this.accountId,
    this.language = 'en',
    this.embedded = false,
    super.key,
  });

  final PdfUploadService service;
  final String accountId;
  final String language;
  final bool embedded;

  @override
  State<UploadScreen> createState() => _UploadScreenState();
}

class _UploadScreenState extends State<UploadScreen>
    with WidgetsBindingObserver {
  Timer? _pollTimer;
  List<Map<String, dynamic>> _uploads = const [];
  String _sourceLanguage = 'auto';
  String? _error;
  bool _loading = true;
  bool _selecting = false;
  bool _syncing = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _reload();
    _sync();
    _pollTimer = Timer.periodic(const Duration(seconds: 25), (_) => _sync());
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _pollTimer?.cancel();
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) _sync();
  }

  Future<void> _reload() async {
    final savedUploads = await widget.service.database.getPdfUploads(
      widget.accountId,
    );
    final uploads = await Future.wait(
      savedUploads.map((upload) async {
        final path = upload['local_path'] as String? ?? '';
        final canRetry =
            upload['state'] == 'failed' &&
            path.isNotEmpty &&
            await File(path).exists();
        return {...upload, '_local_file_available': canRetry};
      }),
    );
    if (!mounted) return;
    setState(() {
      _uploads = uploads;
      _loading = false;
    });
  }

  Future<void> _sync() async {
    if (_syncing || !widget.service.api.isConfigured) return;
    _syncing = true;
    try {
      await widget.service.sync(
        widget.accountId,
        onChanged: () => unawaited(_reload()),
      );
      await _reload();
    } on Exception catch (error) {
      if (mounted) setState(() => _error = error.toString());
    } finally {
      _syncing = false;
    }
  }

  Future<bool> _confirmUpload(String filename, int size) async {
    final accepted = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Upload PDF?'),
        content: Text(
          '$filename (${_formatBytes(size)}) will be queued and uploaded when '
          'a connection is available. Upload may use mobile data. The server '
          'will process it using the website’s existing PDF workflow.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context, false),
            child: const Text('Cancel'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(context, true),
            child: const Text('Queue and upload'),
          ),
        ],
      ),
    );
    return accepted == true;
  }

  Future<void> _selectPdf() async {
    setState(() {
      _selecting = true;
      _error = null;
    });
    try {
      await widget.service.pickAndQueue(
        accountId: widget.accountId,
        sourceLanguage: _sourceLanguage,
        confirm: _confirmUpload,
      );
      await _reload();
      await _sync();
    } on Exception catch (error) {
      if (mounted) setState(() => _error = error.toString());
    } finally {
      if (mounted) setState(() => _selecting = false);
    }
  }

  Future<void> _retry(String uploadId) async {
    setState(() => _error = null);
    try {
      await widget.service.retry(widget.accountId, uploadId);
      await _reload();
    } on Exception catch (error) {
      if (mounted) setState(() => _error = error.toString());
    }
  }

  Future<void> _discard(Map<String, dynamic> upload) async {
    final accepted = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Remove queued PDF?'),
        content: const Text(
          'The local queued copy and its queue entry will be deleted.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context, false),
            child: const Text('Keep'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(context, true),
            child: const Text('Remove'),
          ),
        ],
      ),
    );
    if (accepted != true) return;
    try {
      await widget.service.discard(
        widget.accountId,
        upload['upload_id'] as String,
      );
      await _reload();
    } on Exception catch (error) {
      if (mounted) setState(() => _error = error.toString());
    }
  }

  String _formatBytes(int bytes) {
    if (bytes >= 1024 * 1024) {
      return '${(bytes / (1024 * 1024)).toStringAsFixed(1)} MB';
    }
    return '${(bytes / 1024).ceil()} KB';
  }

  String _stateLabel(String state) => switch (state) {
    'queued' => 'Waiting for connection',
    'uploading' => 'Uploading PDF',
    'starting' => 'Starting processor',
    'processing' => 'Processing',
    'downloading_book' => 'Saving offline copy',
    'complete' => 'Ready offline',
    'failed' => 'Needs attention',
    _ => state,
  };

  bool _canRetry(Map<String, dynamic> upload) =>
      upload['state'] == 'failed' &&
      (upload['_local_file_available'] == true ||
          (widget.service.api.isConfigured &&
              (upload['remote_job_id'] as String? ?? '').isNotEmpty));

  bool _canDiscard(Map<String, dynamic> upload) =>
      upload['state'] != 'uploading' &&
      upload['state'] != 'processing' &&
      upload['state'] != 'starting' &&
      upload['state'] != 'downloading_book';

  @override
  Widget build(BuildContext context) {
    final body = _buildBody(context);
    if (widget.embedded) return body;
    return Scaffold(
      appBar: AppBar(
        title: Text(localized(widget.language, 'Upload a PDF', 'PDF ይጫኑ')),
        actions: [
          IconButton(
            tooltip: localized(widget.language, 'Refresh upload status', 'የጭነት ሁኔታን አድስ'),
            onPressed: _syncing ? null : _sync,
            icon: _syncing
                ? const SizedBox.square(
                    dimension: 20,
                    child: CircularProgressIndicator(strokeWidth: 2),
                  )
                : const Icon(Icons.sync),
          ),
        ],
      ),
      body: body,
    );
  }

  Widget _buildBody(BuildContext context) {
    final colors = Theme.of(context).colorScheme;
    return RefreshIndicator(
        onRefresh: _sync,
        child: ListView(
          physics: const AlwaysScrollableScrollPhysics(),
          padding: const EdgeInsets.fromLTRB(16, 18, 16, 32),
          children: [
            Padding(
              padding: const EdgeInsets.fromLTRB(4, 2, 4, 18),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    localized(widget.language, 'YOUR READING ROOM', 'የንባብ ቤተ-መጻሕፍት'),
                    style: Theme.of(context).textTheme.labelMedium?.copyWith(
                      color: colors.primary,
                      fontWeight: FontWeight.w800,
                      letterSpacing: widget.language == 'en' ? 1 : 0,
                    ),
                  ),
                  const SizedBox(height: 8),
                  Text(
                    localized(widget.language, 'Share a PDF, read it in Nebab', 'PDF ያጋሩ፣ በንባብ ያንብቡ'),
                    style: Theme.of(context).textTheme.headlineSmall?.copyWith(
                      fontSize: 27,
                      height: widget.language == 'am' ? 1.35 : 1.12,
                    ),
                  ),
                  const SizedBox(height: 6),
                  Text(
                    localized(widget.language, 'Your upload stays private while it is processed.', 'PDFዎ በሚሰራበት ጊዜ በግል ይጠበቃል።'),
                    style: Theme.of(context).textTheme.bodyMedium,
                  ),
                ],
              ),
            ),
            Card(
              child: Padding(
                padding: const EdgeInsets.all(18),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Text(
                      localized(widget.language, 'Language-aware processing', 'በቋንቋ መሠረት ማዘጋጀት'),
                      style: Theme.of(context).textTheme.titleMedium,
                    ),
                    const SizedBox(height: 6),
                    Text(
                      localized(
                        widget.language,
                        'Automatic detection follows the website pipeline. English PDFs can receive Amharic translation; Amharic PDFs are cleaned in Amharic.',
                        'ቋንቋው በራስ-ሰር ይታወቃል። የእንግሊዝኛ PDFዎች ወደ አማርኛ ሊተረጎሙ ይችላሉ፤ የአማርኛ PDFዎች በአማርኛ ይዘጋጃሉ።',
                      ),
                    ),
                    const SizedBox(height: 16),
                    DropdownButtonFormField<String>(
                      initialValue: _sourceLanguage,
                      decoration: InputDecoration(
                        labelText: localized(widget.language, 'PDF language', 'የPDF ቋንቋ'),
                      ),
                      items: [
                        DropdownMenuItem(
                          value: 'auto',
                          child: Text(localized(widget.language, 'Detect automatically', 'በራስ-ሰር ለይ')),
                        ),
                        DropdownMenuItem(value: 'en', child: Text(localized(widget.language, 'English', 'እንግሊዝኛ'))),
                        DropdownMenuItem(value: 'am', child: Text(localized(widget.language, 'Amharic', 'አማርኛ'))),
                      ],
                      onChanged: _selecting
                          ? null
                          : (language) => setState(
                              () => _sourceLanguage = language ?? 'auto',
                            ),
                    ),
                    const SizedBox(height: 14),
                    FilledButton.icon(
                      onPressed: _selecting ? null : _selectPdf,
                      icon: _selecting
                          ? const SizedBox.square(
                              dimension: 18,
                              child: CircularProgressIndicator(strokeWidth: 2),
                            )
                          : const Icon(Icons.upload_file),
                      label: Text(
                        _selecting
                            ? localized(widget.language, 'Preparing PDF…', 'PDFን በማዘጋጀት ላይ…')
                            : localized(widget.language, 'Select and queue PDF', 'PDF ይምረጡና ያስገቡ'),
                      ),
                    ),
                    const SizedBox(height: 8),
                    Text(
                      localized(
                        widget.language,
                        'Maximum file size: 25 MB. Queued PDFs stay on this device until the backend accepts the upload. The backend removes its source PDF after processing, following the website behavior.',
                        'ከፍተኛው የፋይል መጠን 25 MB ነው። የተጠባባቂ PDFዎች አገልጋዩ እስኪቀበላቸው ድረስ በዚህ መሣሪያ ላይ ይቆያሉ።',
                      ),
                      style: Theme.of(context).textTheme.labelMedium,
                    ),
                  ],
                ),
              ),
            ),
            if (!widget.service.api.isConfigured) ...[
              const SizedBox(height: 12),
              Text(
                localized(
                  widget.language,
                  'API_BASE_URL is not configured. You can queue a PDF, but it cannot upload until the backend URL is configured.',
                  'API_BASE_URL አልተዋቀረም። PDF ማስጠበቅ ይችላሉ፣ ነገር ግን አገልጋዩ እስኪዋቀር ድረስ መላክ አይቻልም።',
                ),
                style: TextStyle(color: colors.primary),
              ),
            ],
            if (_error != null) ...[
              const SizedBox(height: 12),
              Text(_error!, style: TextStyle(color: colors.error)),
            ],
            const SizedBox(height: 22),
            Text(localized(widget.language, 'Your uploads', 'የእርስዎ ጭነቶች'), style: Theme.of(context).textTheme.titleLarge),
            const SizedBox(height: 8),
            if (_loading)
              const Padding(
                padding: EdgeInsets.all(32),
                child: Center(child: CircularProgressIndicator()),
              )
            else if (_uploads.isEmpty)
              Card(
                child: Padding(
                  padding: const EdgeInsets.all(18),
                  child: Text(
                    localized(widget.language, 'No uploads yet. PDFs are private to your account.', 'ገና PDF አልጫኑም። PDFዎች ለመለያዎ ብቻ የግል ናቸው።'),
                  ),
                ),
              )
            else
              ..._uploads.map(_uploadCard),
          ],
        ),
    );
  }

  Widget _uploadCard(Map<String, dynamic> upload) {
    final state = upload['state'] as String? ?? 'queued';
    final progress = (upload['progress_percent'] as int? ?? 0).clamp(0, 100);
    final error = (upload['error_message'] as String? ?? '').trim();
    final stage = (upload['stage_message'] as String? ?? '').trim();
    final isActive =
        state == 'uploading' ||
        state == 'starting' ||
        state == 'processing' ||
        state == 'downloading_book';

    return Card(
      margin: const EdgeInsets.only(bottom: 10),
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(
              children: [
                Icon(
                  Icons.picture_as_pdf_outlined,
                  color: Theme.of(context).colorScheme.primary,
                ),
                const SizedBox(width: 10),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        upload['filename'] as String? ?? 'PDF',
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: Theme.of(context).textTheme.titleMedium,
                      ),
                      Text(
                        '${_formatBytes(upload['file_size_bytes'] as int? ?? 0)} · '
                        '${_stateLabel(state)}',
                        style: Theme.of(context).textTheme.labelMedium,
                      ),
                    ],
                  ),
                ),
                if (_canRetry(upload))
                  IconButton(
                    tooltip: 'Retry upload',
                    onPressed: () => _retry(upload['upload_id'] as String),
                    icon: const Icon(Icons.replay),
                  ),
                if (_canDiscard(upload))
                  IconButton(
                    tooltip: 'Remove upload',
                    onPressed: () => _discard(upload),
                    icon: const Icon(Icons.close),
                  ),
              ],
            ),
            if (isActive) ...[
              const SizedBox(height: 10),
              LinearProgressIndicator(
                value: state == 'uploading' && progress <= 10
                    ? null
                    : progress > 0
                    ? progress / 100
                    : null,
              ),
            ],
            if (stage.isNotEmpty) ...[
              const SizedBox(height: 7),
              Text(stage, style: Theme.of(context).textTheme.bodySmall),
            ],
            if (error.isNotEmpty) ...[
              const SizedBox(height: 7),
              Text(error, style: TextStyle(color: Theme.of(context).colorScheme.error)),
            ],
          ],
        ),
      ),
    );
  }
}
