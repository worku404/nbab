import 'dart:async';
import 'dart:io';

import 'package:material_ui/material_ui.dart';

import '../../app/app_theme.dart';
import '../../core/api/api_error_message.dart';
import 'pdf_upload_service.dart';

class DraftChapterReference {
  const DraftChapterReference({
    required this.bookSlug,
    required this.chapterId,
    required this.language,
    required this.title,
  });

  final String bookSlug;
  final int chapterId;
  final String language;
  final String title;
}

class UploadScreen extends StatefulWidget {
  const UploadScreen({
    required this.service,
    required this.accountId,
    this.language = 'en',
    this.embedded = false,
    this.onOpenDraftChapter,
    super.key,
  });

  final PdfUploadService service;
  final String accountId;
  final String language;
  final bool embedded;
  final ValueChanged<DraftChapterReference>? onOpenDraftChapter;

  @override
  State<UploadScreen> createState() => _UploadScreenState();
}

class _UploadScreenState extends State<UploadScreen>
    with WidgetsBindingObserver {
  Timer? _pollTimer;
  List<Map<String, dynamic>> _uploads = const [];
  Map<String, Map<String, dynamic>> _jobDetails = {};
  final Set<String> _cancelingUploadIds = {};
  String _sourceLanguage = 'auto';
  String _processingMode = 'standard';
  String? _error;
  bool _loading = true;
  bool _selecting = false;
  bool _syncing = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _reload();
    _sync(refreshTerminalStatuses: true);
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
    if (state == AppLifecycleState.resumed) {
      _sync(refreshTerminalStatuses: true);
    }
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

  Future<void> _sync({bool refreshTerminalStatuses = false}) async {
    if (_syncing || !widget.service.api.isConfigured) return;
    final includeTerminalStatuses =
        refreshTerminalStatuses ||
        _uploads.any((upload) {
          final state = upload['state'];
          final uploadId = upload['upload_id'];
          return (state == 'complete' || state == 'download_failed') &&
              uploadId is String &&
              !_jobDetails.containsKey(uploadId);
        });
    _syncing = true;
    try {
      final refreshedJobDetails = <String, Map<String, dynamic>>{};
      await widget.service.sync(
        widget.accountId,
        onChanged: () => unawaited(_reload()),
        eventCursorForUpload: (uploadId) {
          final cursor = _jobDetails[uploadId]?['events_last_id'];
          return cursor is num ? cursor.toInt() : 0;
        },
        refreshTerminalStatuses: includeTerminalStatuses,
        onJobStatus: (uploadId, status) {
          final eventsById = <int, Map<String, dynamic>>{};
          for (final source in [
            _jobDetails[uploadId]?['events'],
            status['events'],
          ]) {
            if (source is! List) continue;
            for (final item in source) {
              if (item is! Map) continue;
              final event = Map<String, dynamic>.from(item);
              final id = event['event_id'];
              if (id is num) eventsById[id.toInt()] = event;
            }
          }
          final events = eventsById.values.toList()
            ..sort(
              (left, right) =>
                  (left['event_id'] as num).compareTo(right['event_id'] as num),
            );
          if (events.length > 100) {
            events.removeRange(0, events.length - 100);
          }
          refreshedJobDetails[uploadId] = {
            ...(_jobDetails[uploadId] ?? const <String, dynamic>{}),
            ...status,
            'events': events,
          };
        },
      );
      if (mounted && refreshedJobDetails.isNotEmpty) {
        setState(() {
          _jobDetails = {..._jobDetails, ...refreshedJobDetails};
        });
      }
      await _reload();
    } on Exception catch (error) {
      if (mounted) {
        setState(() => _error = friendlyApiError(error, widget.language));
      }
    } finally {
      _syncing = false;
    }
  }

  Future<bool> _confirmUpload(String filename, int size) async {
    final accepted = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: Text(localized(widget.language, 'Upload PDF?', 'PDF ይስቀሉ?')),
        content: Text(
          localized(
            widget.language,
            '$filename (${_formatBytes(size)}) will be queued on this device and '
                'uploaded when a connection is available. Upload may use mobile data.',
            '$filename (${_formatBytes(size)}) በዚህ መሣሪያ ላይ ይጠበቃል፤ ግንኙነት ሲኖርም '
                'ይላካል። ስቀላው የሞባይል ዳታ ሊጠቀም ይችላል።',
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context, false),
            child: Text(localized(widget.language, 'Cancel', 'ይቅር')),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(context, true),
            child: Text(
              localized(widget.language, 'Upload & Process PDF', 'ጫን እና አዘጋጅ'),
            ),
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
        processingMode: _processingMode,
        confirm: _confirmUpload,
      );
      await _reload();
      await _sync();
    } on Exception catch (error) {
      if (mounted) {
        setState(() => _error = friendlyApiError(error, widget.language));
      }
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
      if (mounted) {
        setState(() => _error = friendlyApiError(error, widget.language));
      }
    }
  }

  Future<void> _cancel(Map<String, dynamic> upload) async {
    final uploadId = upload['upload_id'] as String;
    final accepted = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: Text(
          localized(widget.language, 'Cancel processing?', 'ሂደቱን ያቁሙ?'),
        ),
        content: Text(
          localized(
            widget.language,
            'Cancellation waits for the current OCR or AI operation to stop safely. Chapters already saved remain in your draft.',
            'የአሁኑ OCR ወይም AI ሥራ በደህና እስኪቆም ይጠብቁ። አስቀድመው የተቀመጡ ምዕራፎች በረቂቅዎ ውስጥ ይቆያሉ።',
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context, false),
            child: Text(localized(widget.language, 'Keep processing', 'ይቀጥል')),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(context, true),
            child: Text(
              localized(widget.language, 'Cancel processing', 'ሂደቱን ያቁሙ'),
            ),
          ),
        ],
      ),
    );
    if (accepted != true) return;

    setState(() {
      _cancelingUploadIds.add(uploadId);
      _error = null;
    });
    try {
      await widget.service.cancel(widget.accountId, uploadId);
      await _reload();
      await _sync();
    } on Exception catch (error) {
      if (mounted) {
        setState(() => _error = friendlyApiError(error, widget.language));
      }
    } finally {
      if (mounted) {
        setState(() => _cancelingUploadIds.remove(uploadId));
      }
    }
  }

  Future<void> _discard(Map<String, dynamic> upload) async {
    final accepted = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: Text(
          localized(
            widget.language,
            'Remove queued PDF?',
            'የተጠባባቂውን PDF ያስወግዱ?',
          ),
        ),
        content: Text(
          localized(
            widget.language,
            'The local queued copy and its queue entry will be deleted.',
            'በመሣሪያው ላይ የተቀመጠው PDFና የወረፋ መዝገቡ ይሰረዛሉ።',
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context, false),
            child: Text(localized(widget.language, 'Keep', 'አቆይ')),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(context, true),
            child: Text(localized(widget.language, 'Remove', 'አስወግድ')),
          ),
        ],
      ),
    );
    if (accepted != true) return;
    try {
      final uploadId = upload['upload_id'] as String;
      await widget.service.discard(widget.accountId, uploadId);
      _jobDetails.remove(uploadId);
      await _reload();
    } on Exception catch (error) {
      if (mounted) {
        setState(() => _error = friendlyApiError(error, widget.language));
      }
    }
  }

  String _formatBytes(int bytes) {
    if (bytes <= 0) return '0 B';
    final megabytes = bytes / (1024 * 1024);
    if (megabytes >= 1) return '${megabytes.toStringAsFixed(2)} MB';
    final kilobytes = (bytes / 1024).round();
    return '${kilobytes < 1 ? 1 : kilobytes} KB';
  }

  String _stateLabel(String state) => switch (state) {
    'queued' => localized(widget.language, 'Queued', 'ወረፋ ላይ'),
    'uploading' => localized(widget.language, 'Uploading', 'በመጫን ላይ'),
    'starting' => localized(widget.language, 'Starting', 'በማስጀመር ላይ'),
    'processing' => localized(widget.language, 'Processing', 'በሂደት ላይ'),
    'cancelling' => localized(widget.language, 'Cancelling…', 'በመሰረዝ ላይ…'),
    'cancelled' => localized(widget.language, 'Cancelled', 'ተሰርዟል'),
    'downloading_book' => localized(
      widget.language,
      'Saving offline copy',
      'ከመስመር ውጭ ቅጂን በማስቀመጥ ላይ',
    ),
    'download_failed' => localized(
      widget.language,
      'Offline save failed',
      'ከመስመር ውጭ ቅጂ ማስቀመጥ አልተሳካም',
    ),
    'complete' => localized(widget.language, 'Completed', 'ተጠናቋል'),
    'failed' => localized(widget.language, 'Failed', 'አልተሳካም'),
    _ => state.replaceAll('_', ' '),
  };

  Color _statusColor(BuildContext context, String state) {
    final colors = Theme.of(context).colorScheme;
    return switch (state) {
      'complete' || 'cancelled' => colors.secondary,
      'failed' || 'download_failed' => colors.error,
      'cancelling' =>
        Theme.of(context).brightness == Brightness.dark
            ? AppTheme.darkGilt
            : AppTheme.gilt,
      'queued' =>
        Theme.of(context).brightness == Brightness.dark
            ? AppTheme.darkGilt
            : AppTheme.gilt,
      _ => colors.primary,
    };
  }

  bool _canRetry(Map<String, dynamic> upload) =>
      (upload['state'] == 'failed' ||
          upload['state'] == 'cancelled' ||
          upload['state'] == 'download_failed') &&
      (upload['_local_file_available'] == true ||
          (widget.service.api.isConfigured &&
              (upload['remote_job_id'] as String? ?? '').isNotEmpty));

  bool _canCancel(Map<String, dynamic> upload) {
    final state = upload['state'];
    if (state != 'processing' && state != 'cancelling') return false;
    if (!widget.service.api.isConfigured ||
        (upload['remote_job_id'] as String? ?? '').isEmpty) {
      return false;
    }
    final uploadId = upload['upload_id'] as String;
    final remoteStatus = _jobDetails[uploadId]?['status'];
    return remoteStatus == null ||
        const {
          'queued',
          'extracting',
          'formatting',
          'cancelling',
        }.contains(remoteStatus);
  }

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
        title: Text(localized(widget.language, 'Upload a PDF', 'PDF ይስቀሉ')),
        actions: [
          IconButton(
            tooltip: localized(
              widget.language,
              'Refresh upload status',
              'የጭነት ሁኔታን አድስ',
            ),
            onPressed: _syncing
                ? null
                : () => _sync(refreshTerminalStatuses: true),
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

  Widget _promiseRow(
    BuildContext context, {
    required IconData icon,
    required String title,
    required String description,
  }) {
    final colors = Theme.of(context).colorScheme;
    return Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Container(
          width: 40,
          height: 40,
          decoration: BoxDecoration(
            color: colors.primary.withValues(alpha: 0.09),
            shape: BoxShape.circle,
          ),
          child: Icon(icon, size: 20, color: colors.primary),
        ),
        const SizedBox(width: 12),
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(title, style: Theme.of(context).textTheme.titleSmall),
              const SizedBox(height: 3),
              Text(description, style: Theme.of(context).textTheme.bodySmall),
            ],
          ),
        ),
      ],
    );
  }

  Widget _buildHero(BuildContext context) {
    final textTheme = Theme.of(context).textTheme;
    final isSummarize = _processingMode == 'summarize';
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(20),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              isSummarize
                  ? localized(widget.language, 'Summarize a PDF', 'መጽሐፍ ያጠቃልሉ')
                  : localized(widget.language, 'Upload a PDF', 'PDF ይስቀሉ'),
              style: textTheme.headlineSmall?.copyWith(
                fontSize: 29,
                height: widget.language == 'am' ? 1.35 : 1.14,
              ),
            ),
            const SizedBox(height: 7),
            Text(
              isSummarize
                  ? localized(
                      widget.language,
                      'Nebab condenses each chapter into focused takeaways while keeping every chapter separate.',
                      'ንባብ እያንዳንዱን ምዕራፍ ወደ ዋና ዋና ነጥቦች በተናጥል ያጠቃልላል።',
                    )
                  : localized(
                      widget.language,
                      'Nebab cleans the text and organizes chapters into a reading draft.',
                      'ንባብ ጽሑፉን ያጸዳና ምዕራፎቹን ለግምገማ ያደራጃል።',
                    ),
              style: textTheme.bodyMedium,
            ),
            const SizedBox(height: 14),
            OutlinedButton.icon(
              onPressed: _selecting
                  ? null
                  : () => setState(
                      () => _processingMode = isSummarize
                          ? 'standard'
                          : 'summarize',
                    ),
              icon: Icon(
                isSummarize ? Icons.menu_book_outlined : Icons.auto_awesome_outlined,
                size: 18,
              ),
              label: Text(
                isSummarize
                    ? localized(
                        widget.language,
                        'Switch to full upload',
                        'ወደ መደበኛ መስቀያ ተመለስ',
                      )
                    : localized(
                        widget.language,
                        'Summarize book instead',
                        'በምትኩ መጽሐፍ ያጠቃልሉ',
                      ),
              ),
            ),
            const SizedBox(height: 18),
            const Divider(height: 1),
            const SizedBox(height: 16),
            _promiseRow(
              context,
              icon: Icons.translate,
              title: localized(
                widget.language,
                'Language-aware processing',
                'ለቋንቋው የሚስማማ ሂደት',
              ),
              description: localized(
                widget.language,
                'English PDFs keep the English text and get an Amharic translation; Amharic PDFs are cleaned in Amharic.',
                'የእንግሊዝኛ PDF በእንግሊዝኛና በአማርኛ ይዘጋጃል፤ የአማርኛ PDF ደግሞ በአማርኛው ይጸዳል።',
              ),
            ),
            const SizedBox(height: 16),
            const Divider(height: 1),
            const SizedBox(height: 16),
            _promiseRow(
              context,
              icon: Icons.lock_outline,
              title: localized(
                widget.language,
                'Private by default',
                'በነባሪ የግል',
              ),
              description: localized(
                widget.language,
                'Only your account can access the PDF and draft. Neither is public by default.',
                'PDFውንና ረቂቁን ማየት የሚችሉት የእርስዎ መለያ ብቻ ነው። በነባሪ ለሕዝብ አይታዩም።',
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildBody(BuildContext context) {
    final colors = Theme.of(context).colorScheme;
    final textTheme = Theme.of(context).textTheme;
    const activeStates = {'starting', 'processing', 'downloading_book'};
    final hasActiveJob = _uploads.any(
      (upload) => activeStates.contains(upload['state']),
    );
    final maxSizeMb = PdfUploadService.maxFileBytes ~/ (1024 * 1024);
    return RefreshIndicator(
      onRefresh: _sync,
      child: ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.fromLTRB(16, 18, 16, 32),
        children: [
          _buildHero(context),
          const SizedBox(height: 16),
          Card(
            child: Padding(
              padding: const EdgeInsets.all(18),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Text(
                    localized(widget.language, 'Book language', 'የመጽሐፉ ቋንቋ'),
                    style: textTheme.titleMedium,
                  ),
                  const SizedBox(height: 8),
                  DropdownButtonFormField<String>(
                    initialValue: _sourceLanguage,
                    isExpanded: true,
                    decoration: const InputDecoration(),
                    items: [
                      DropdownMenuItem(
                        value: 'auto',
                        child: Text(
                          localized(
                            widget.language,
                            'Detect automatically',
                            'በራስ-ሰር ይለይ',
                          ),
                        ),
                      ),
                      DropdownMenuItem(
                        value: 'en',
                        child: Text(
                          localized(
                            widget.language,
                            'English — also translate to Amharic',
                            'እንግሊዝኛ — ወደ አማርኛም ተርጉም',
                          ),
                        ),
                      ),
                      DropdownMenuItem(
                        value: 'am',
                        child: Text(
                          localized(
                            widget.language,
                            'Amharic — clean the original',
                            'አማርኛ — በአማርኛው አጽዳ',
                          ),
                        ),
                      ),
                    ],
                    onChanged: _selecting
                        ? null
                        : (language) => setState(
                            () => _sourceLanguage = language ?? 'auto',
                          ),
                  ),
                  const SizedBox(height: 16),
                  Container(
                    padding: const EdgeInsets.all(18),
                    decoration: BoxDecoration(
                      color: colors.surfaceContainerLowest,
                      border: Border.all(color: colors.outline),
                      borderRadius: BorderRadius.circular(16),
                    ),
                    child: Column(
                      children: [
                        Icon(
                          Icons.picture_as_pdf_outlined,
                          size: 38,
                          color: colors.primary,
                        ),
                        const SizedBox(height: 8),
                        Text(
                          localized(
                            widget.language,
                            'Choose a PDF file',
                            'PDF ፋይል ይምረጡ',
                          ),
                          textAlign: TextAlign.center,
                          style: textTheme.titleMedium,
                        ),
                        const SizedBox(height: 3),
                        Text(
                          localized(
                            widget.language,
                            'PDF only · Up to $maxSizeMb MB',
                            'PDF ብቻ · እስከ $maxSizeMb MB',
                          ),
                          textAlign: TextAlign.center,
                          style: textTheme.labelMedium,
                        ),
                        const SizedBox(height: 16),
                        FilledButton.icon(
                          onPressed: _selecting ? null : _selectPdf,
                          icon: _selecting
                              ? const SizedBox.square(
                                  dimension: 18,
                                  child: CircularProgressIndicator(
                                    strokeWidth: 2,
                                  ),
                                )
                              : const Icon(Icons.upload_file),
                          label: Text(
                            _selecting
                                ? localized(
                                    widget.language,
                                    'Uploading…',
                                    'በመጫን ላይ…',
                                  )
                                : localized(
                                    widget.language,
                                    'Upload & Process PDF',
                                    'ጫን እና አዘጋጅ',
                                  ),
                          ),
                        ),
                      ],
                    ),
                  ),
                  const SizedBox(height: 12),
                  Text(
                    localized(
                      widget.language,
                      'Selected PDFs are queued on this device and uploaded when a connection is available.',
                      'የተመረጡ PDFዎች በዚህ መሣሪያ ላይ ይጠበቃሉ፤ ግንኙነት ሲኖር ይላካሉ።',
                    ),
                    style: textTheme.bodySmall,
                  ),
                ],
              ),
            ),
          ),
          if (!widget.service.api.isConfigured) ...[
            const SizedBox(height: 12),
            _infoMessage(
              context,
              localized(
                widget.language,
                'Uploads are queued on this device. Set API_BASE_URL to upload when the backend is available.',
                'ስቀላዎች በዚህ መሣሪያ ላይ ይጠበቃሉ። አገልጋዩ ሲገኝ ለመላክ API_BASE_URL ያዋቅሩ።',
              ),
            ),
          ],
          if (_error != null) ...[
            const SizedBox(height: 12),
            _errorMessage(context, _error!),
          ],
          if (hasActiveJob) ...[
            const SizedBox(height: 24),
            Text(
              localized(
                widget.language,
                'Your book is taking shape',
                'መጽሐፍዎ እየተዘጋጀ ነው',
              ),
              style: textTheme.headlineSmall,
            ),
            const SizedBox(height: 6),
            Text(
              localized(
                widget.language,
                'Track your PDF as it becomes a draft. Review chapters as soon as they’re ready.',
                'PDFዎ ወደ ረቂቅ ሲቀየር ይከታተሉ፤ ዝግጁ ምዕራፎችንም ወዲያውኑ ይክፈቱ።',
              ),
              style: textTheme.bodyMedium,
            ),
          ],
          const SizedBox(height: 24),
          Text(
            localized(widget.language, 'Recent uploads', 'የቅርብ ጊዜ ስቀላዎች'),
            style: textTheme.titleLarge,
          ),
          const SizedBox(height: 10),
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
                  localized(
                    widget.language,
                    'No uploads yet. Choose a PDF to get started.',
                    'ገና ስቀላ የለም። ለመጀመር PDF ይምረጡ።',
                  ),
                  style: textTheme.bodyMedium,
                ),
              ),
            )
          else
            ..._uploads.map(_uploadCard),
        ],
      ),
    );
  }

  Widget _infoMessage(BuildContext context, String message) {
    final colors = Theme.of(context).colorScheme;
    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: colors.surfaceContainerHigh,
        border: Border.all(color: colors.outline),
        borderRadius: BorderRadius.circular(12),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Icon(Icons.cloud_off_outlined, color: colors.primary),
          const SizedBox(width: 10),
          Expanded(child: Text(message)),
        ],
      ),
    );
  }

  Widget _errorMessage(
    BuildContext context,
    String message, {
    bool offlineSave = false,
  }) {
    final colors = Theme.of(context).colorScheme;
    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: colors.errorContainer,
        border: Border.all(color: colors.error.withValues(alpha: 0.35)),
        borderRadius: BorderRadius.circular(12),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Icon(Icons.error_outline, color: colors.error),
          const SizedBox(width: 10),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  offlineSave
                      ? localized(
                          widget.language,
                          'Offline copy not saved',
                          'ከመስመር ውጭ ቅጂው አልተቀመጠም',
                        )
                      : localized(
                          widget.language,
                          'This run stopped',
                          'ይህ ሂደት ቆሟል',
                        ),
                  style: TextStyle(
                    color: colors.error,
                    fontWeight: FontWeight.w700,
                  ),
                ),
                const SizedBox(height: 3),
                Text(message, style: TextStyle(color: colors.onErrorContainer)),
              ],
            ),
          ),
        ],
      ),
    );
  }

  Widget _statusPill(BuildContext context, String state) {
    final statusColor = _statusColor(context, state);
    return Container(
      constraints: const BoxConstraints(maxWidth: 132),
      padding: const EdgeInsets.symmetric(horizontal: 11, vertical: 6),
      decoration: BoxDecoration(
        color: statusColor.withValues(alpha: 0.1),
        border: Border.all(color: statusColor.withValues(alpha: 0.42)),
        borderRadius: BorderRadius.circular(999),
      ),
      child: Text(
        _stateLabel(state),
        maxLines: 1,
        overflow: TextOverflow.ellipsis,
        style: Theme.of(context).textTheme.labelMedium
            ?.copyWith(color: statusColor, fontWeight: FontWeight.w700),
      ),
    );
  }

  Widget _jobMetric(
    BuildContext context, {
    required String value,
    required String label,
  }) {
    final textTheme = Theme.of(context).textTheme;
    return Expanded(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(value, style: textTheme.titleLarge),
          const SizedBox(height: 2),
          Text(label, style: textTheme.bodySmall),
        ],
      ),
    );
  }

  String _activityStageLabel(String stage) => switch (stage) {
    'upload' => localized(widget.language, 'PDF uploaded', 'PDF ተሰቅሏል'),
    'startup' => localized(widget.language, 'Starting', 'በመጀመር ላይ'),
    'toc' => localized(widget.language, 'Contents list', 'የይዘት ማውጫ'),
    'extract' => localized(widget.language, 'Full extraction', 'ሙሉ ሰነድ ማውጣት'),
    'prepare' => localized(widget.language, 'Text preparation', 'የጽሑፍ ዝግጅት'),
    'structure' => localized(
      widget.language,
      'Chapter structuring',
      'ምዕራፍ ማደራጀት',
    ),
    'finalize' => localized(widget.language, 'Final review', 'የመጨረሻ ግምገማ'),
    _ => localized(widget.language, 'Processing', 'በሂደት ላይ'),
  };

  String _activityTitle(Map<String, dynamic> event) {
    final type = event['event_type'] as String? ?? '';
    final stage = event['stage'] as String? ?? '';
    final details = event['details'] is Map
        ? Map<String, dynamic>.from(event['details'] as Map)
        : const <String, dynamic>{};
    return switch (type) {
      'job_queued' || 'upload_complete' => localized(
        widget.language,
        'PDF uploaded and queued',
        'PDF ተሰቅሎ ወደ ሂደት ገብቷል',
      ),
      'worker_started' => localized(
        widget.language,
        'Background worker started',
        'የጀርባ ስራ ማስኬጃው ተጀምሯል',
      ),
      'stage_started' => _activityStageLabel(stage),
      'stage_completed' => switch (stage) {
        'toc' => localized(
          widget.language,
          'Contents list detected',
          'የይዘት ማውጫ ተገኝቷል',
        ),
        'extract' => localized(
          widget.language,
          'Full-document extraction finished',
          'ሙሉ ሰነዱ ተወስዷል',
        ),
        'prepare' => localized(
          widget.language,
          'Text preparation finished',
          'የጽሑፍ ዝግጅት ተጠናቋል',
        ),
        _ => localized(widget.language, 'Stage completed', 'ደረጃው ተጠናቋል'),
      },
      'toc_fallback_deferred' => localized(
        widget.language,
        'No contents list found; chapters will be detected from headings',
        'የይዘት ማውጫ አልተገኘም፤ ምዕራፎች ከርዕሶች ይለያሉ',
      ),
      'chunk_bisected' => localized(
        widget.language,
        'Splitting a dense section into smaller parts',
        'ሰፊው ክፍል ወደ ትናንሽ ክፍሎች ተከፍሏል',
      ),
      'chunk_started' => localized(
        widget.language,
        'AI is processing section ${details['chunk_index'] ?? ''} of ${details['chunk_count'] ?? ''}',
        'AI ክፍል ${details['chunk_index'] ?? ''} / ${details['chunk_count'] ?? ''} እያዘጋጀ ነው',
      ),
      'chunk_completed' =>
        (details['new_chapters'] as num? ?? 0) > 0
            ? localized(
                widget.language,
                'New chapter saved and ready to review',
                'አዲስ ምዕራፍ ተቀምጧል፤ ለግምገማ ዝግጁ ነው',
              )
            : localized(
                widget.language,
                'Section saved; checkpoint updated',
                'ክፍሉ ተቀምጧል፤ የመቀጠያ ምልክት ተዘምኗል',
              ),
      'chunk_retry_started' => localized(
        widget.language,
        'Retrying this section',
        'ይህ ክፍል እንደገና በመሞከር ላይ',
      ),
      'chunk_retry_passed' => localized(
        widget.language,
        'Recovery passed validation; continuing',
        'የማስተካከያ ሙከራው ተሳክቷል፤ ሂደቱ ይቀጥላል',
      ),
      'chunk_attempt_failed' => localized(
        widget.language,
        'A response did not pass validation',
        'ውጤቱ የማረጋገጫ ሂደቱን አላለፈም',
      ),
      'job_requeued' => localized(
        widget.language,
        'Retry queued',
        'ስራው እንደገና ተጀምሯል',
      ),
      'job_cancel_requested' => localized(
        widget.language,
        'Cancellation requested',
        'መሰረዝ ተጠይቋል',
      ),
      'job_completed' => localized(
        widget.language,
        'Your book draft is ready',
        'የመጽሐፍ ረቂቅዎ ዝግጁ ነው',
      ),
      'job_failed' => localized(
        widget.language,
        'Processing stopped',
        'ሂደቱ ቆሟል',
      ),
      'job_cancelled' => localized(
        widget.language,
        'Processing cancelled',
        'ሂደቱ ተሰርዟል',
      ),
      'page_progress' => localized(
        widget.language,
        'Pages extracted: ${details['pages_completed'] ?? 0} of ${details['total_pages'] ?? 0}',
        'የወጡ ገጾች፦ ${details['pages_completed'] ?? 0} / ${details['total_pages'] ?? 0}',
      ),
      _ =>
        (event['message'] as String? ?? '').trim().isNotEmpty
            ? (event['message'] as String).trim()
            : _activityStageLabel(stage),
    };
  }

  String _activitySubtitle(Map<String, dynamic> event) {
    final details = event['details'] is Map
        ? Map<String, dynamic>.from(event['details'] as Map)
        : const <String, dynamic>{};
    final type = event['event_type'] as String? ?? '';
    if (type == 'chunk_started' || type == 'chunk_completed') {
      final index = details['chunk_index'];
      final count = details['chunk_count'];
      if (index != null && count != null) {
        return localized(
          widget.language,
          'Section $index of $count',
          'ክፍል $index / $count',
        );
      }
    }
    final stage = event['stage'] as String? ?? '';
    return stage.isEmpty ? '' : _activityStageLabel(stage);
  }

  String _activityTime(Map<String, dynamic> event) {
    final raw = (event['created_at'] as String? ?? '').trim();
    if (raw.isEmpty) return '';
    var normalized = raw.contains('T') ? raw : raw.replaceFirst(' ', 'T');
    final hasTimezone = RegExp(
      r'(?:[Zz]|[+-]\d{2}:?\d{2})$',
    ).hasMatch(normalized);
    if (!hasTimezone) normalized = '${normalized}Z';
    final timestamp = DateTime.tryParse(normalized);
    if (timestamp == null) return '';
    final local = timestamp.toLocal();
    return '${local.hour.toString().padLeft(2, '0')}:${local.minute.toString().padLeft(2, '0')}';
  }

  Widget _processTimeline(
    BuildContext context,
    String state,
    Map<String, dynamic>? jobDetails,
    List<Map<String, dynamic>> events,
  ) {
    const stages = <String>[
      'upload',
      'startup',
      'toc',
      'extract',
      'prepare',
      'structure',
      'finalize',
    ];
    final completed = <String>{};
    String? current;
    for (final event in events) {
      final type = event['event_type'] as String? ?? '';
      final stage = event['stage'] as String? ?? '';
      if (type == 'job_queued' || type == 'upload_complete') {
        completed.add('upload');
      } else if (type == 'worker_started') {
        completed.add('startup');
      } else if (type == 'stage_completed' && stages.contains(stage)) {
        completed.add(stage);
        final nextIndex = stages.indexOf(stage) + 1;
        current = nextIndex < stages.length ? stages[nextIndex] : null;
      } else if ((type == 'stage_started' ||
              type == 'job_failed' ||
              type == 'chunk_started') &&
          stages.contains(stage)) {
        current = stage;
      } else if (type == 'chunk_started') {
        current = 'structure';
      }
    }
    if (state == 'complete') {
      completed.addAll(stages);
      current = null;
    } else if (current == null) {
      current = switch (state) {
        'queued' || 'uploading' => 'upload',
        'starting' => 'startup',
        'processing' => 'toc',
        _ => null,
      };
    }
    final remoteStage = jobDetails?['status'] as String?;
    if (current == null && remoteStage != null) {
      current = switch (remoteStage) {
        'extracting' => 'extract',
        'formatting' => 'structure',
        'completed' => 'finalize',
        _ => null,
      };
    }
    final colors = Theme.of(context).colorScheme;
    final textTheme = Theme.of(context).textTheme;
    const labels = <String, (String, String, String, String)>{
      'upload': (
        'PDF uploaded',
        'PDF ተሰቅሏል',
        'The file is ready for processing.',
        'ፋይሉ ለሂደቱ ተዘጋጅቷል።',
      ),
      'startup': (
        'Worker setup',
        'የስራ ማስኬጃ ማዘጋጀት',
        'A background worker starts the document job.',
        'የሰነዱ ስራ በጀርባ ይጀምራል።',
      ),
      'toc': (
        'Find the contents list',
        'የይዘት ማውጫ ማግኘት',
        'The opening 15 pages are checked for chapter structure.',
        'የመጀመሪያዎቹ 15 ገጾች ይመረመራሉ።',
      ),
      'extract': (
        'Read the full document',
        'ሙሉ ሰነዱን ማንበብ',
        'Text and scanned pages are extracted in order.',
        'ጽሑፍና OCR በገጽ ይወጣሉ።',
      ),
      'prepare': (
        'Prepare the text',
        'ጽሑፉን ማዘጋጀት',
        'Extracted text is cleaned and divided into sections.',
        'ገጾች ይጸዳሉና ወደ ትናንሽ ክፍሎች ይከፈላሉ።',
      ),
      'structure': (
        'Organize the chapters',
        'ምዕራፎችን ማደራጀት',
        'The AI cleans each section; the system validates and saves it.',
        'AI ክፍሎችን ያጸዳል፤ ስርዓቱም ውጤቱን ያረጋግጣል።',
      ),
      'finalize': (
        'Finish the draft',
        'ረቂቁን ማጠናቀቅ',
        'Chapters are checked and readied for review.',
        'ምዕራፎቹ ለግምገማ ይዘጋጃሉ።',
      ),
    };

    return Container(
      margin: const EdgeInsets.only(top: 18),
      padding: const EdgeInsets.fromLTRB(14, 13, 14, 6),
      decoration: BoxDecoration(
        color: colors.surfaceContainerLow,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: colors.outlineVariant),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            localized(
              widget.language,
              'From PDF to reading draft',
              'ከPDF ወደ የንባብ ረቂቅ',
            ),
            style: textTheme.titleSmall?.copyWith(fontWeight: FontWeight.w700),
          ),
          const SizedBox(height: 10),
          for (var index = 0; index < stages.length; index++)
            Builder(
              builder: (context) {
                final stage = stages[index];
                final done = completed.contains(stage);
                final active = stage == current && !done;
                final copy = labels[stage]!;
                final color = done
                    ? colors.secondary
                    : active
                    ? colors.primary
                    : colors.outline;
                return Padding(
                  padding: const EdgeInsets.only(bottom: 10),
                  child: Row(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      SizedBox(
                        width: 26,
                        child: Icon(
                          done
                              ? Icons.check_circle
                              : active
                              ? Icons.radio_button_checked
                              : Icons.radio_button_unchecked,
                          size: 19,
                          color: color,
                        ),
                      ),
                      const SizedBox(width: 8),
                      Expanded(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(
                              localized(widget.language, copy.$1, copy.$2),
                              style: textTheme.bodyMedium?.copyWith(
                                fontWeight: active || done
                                    ? FontWeight.w700
                                    : FontWeight.w500,
                                color: active ? colors.primary : null,
                              ),
                            ),
                            const SizedBox(height: 2),
                            Text(
                              localized(widget.language, copy.$3, copy.$4),
                              style: textTheme.bodySmall,
                            ),
                          ],
                        ),
                      ),
                      if (active)
                        Padding(
                          padding: const EdgeInsets.only(top: 3),
                          child: Text(
                            localized(widget.language, 'Now', 'አሁን'),
                            style: textTheme.labelSmall?.copyWith(
                              color: colors.primary,
                              fontWeight: FontWeight.w700,
                            ),
                          ),
                        ),
                    ],
                  ),
                );
              },
            ),
        ],
      ),
    );
  }

  Future<void> _openJobStatus(Map<String, dynamic> upload) async {
    final uploadId = upload['upload_id'] as String;
    await Navigator.of(context).push<void>(
      MaterialPageRoute<void>(
        builder: (_) => _JobStatusPage(
          language: widget.language,
          initialUpload: upload,
          initialDetails: _jobDetails[uploadId] ?? const {},
          canRetry: _canRetry(upload),
          canCancel: _canCancel(upload),
          refreshStatus: () => _refreshJobStatus(uploadId),
          onRetry: () => _retry(uploadId),
          onCancel: () => _cancel(upload),
          contentBuilder: (
            context,
            currentUpload,
            details,
            refreshing,
            error,
            canRetry,
            canCancel,
            onRetry,
            onCancel,
            refresh,
          ) {
            final state = currentUpload['state'] as String? ?? 'queued';
            final progress =
                (currentUpload['progress_percent'] as int? ?? 0).clamp(0, 100);
            final eventsRaw = details['events'];
            final events = eventsRaw is List
                ? eventsRaw
                      .whereType<Map>()
                      .map((event) => Map<String, dynamic>.from(event))
                      .toList(growable: false)
                : const <Map<String, dynamic>>[];
            final pageCount = details['page_count'];
            final readyChapters = details['ready_chapters'];
            final readyChapterList = details['ready_chapter_list'];
            final draftBookSlug = details['book_slug'] as String?;
            var sectionCount = 0;
            var sectionsDone = 0;
            List<Map<String, dynamic>> tocEntries = const [];
            for (final event in events) {
              final eventDetails = event['details'];
              if (eventDetails is! Map) continue;
              if (event['event_type'] == 'stage_completed' &&
                  event['stage'] == 'toc' &&
                  eventDetails['entries'] is List) {
                tocEntries = (eventDetails['entries'] as List)
                    .whereType<Map>()
                    .map((entry) => Map<String, dynamic>.from(entry))
                    .toList(growable: false);
              }
              final count = eventDetails['chunk_count'];
              final index = eventDetails['chunk_index'];
              if (count is num) sectionCount = count.toInt();
              if (event['event_type'] == 'chunk_completed' && index is num) {
                sectionsDone = sectionsDone > index.toInt()
                    ? sectionsDone
                    : index.toInt();
              }
            }
            final stageMessage =
                (currentUpload['stage_message'] as String? ?? '').trim();
            final jobError =
                (details['error_message'] as String? ??
                        currentUpload['error_message'] as String? ??
                        '')
                    .trim();
            final colors = Theme.of(context).colorScheme;
            final textTheme = Theme.of(context).textTheme;

            return Scaffold(
              appBar: AppBar(
                title: Text(
                  localized(widget.language, 'Book preparation', 'የመጽሐፍ ዝግጅት'),
                ),
                actions: [
                  IconButton(
                    tooltip: localized(widget.language, 'Refresh status', 'ሁኔታውን አድስ'),
                    onPressed: refreshing ? null : refresh,
                    icon: refreshing
                        ? const SizedBox.square(
                            dimension: 18,
                            child: CircularProgressIndicator(strokeWidth: 2),
                          )
                        : const Icon(Icons.refresh),
                  ),
                ],
              ),
              body: ListView(
                padding: const EdgeInsets.fromLTRB(18, 12, 18, 28),
                children: [
                  Padding(
                    padding: const EdgeInsets.fromLTRB(4, 4, 4, 14),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          localized(
                            widget.language,
                            'BOOK PREPARATION',
                            'የመጽሐፍ ዝግጅት',
                          ),
                          style: textTheme.labelMedium?.copyWith(
                            color: colors.primary,
                            fontWeight: FontWeight.w800,
                            letterSpacing: widget.language == 'en' ? 1.2 : 0,
                          ),
                        ),
                        const SizedBox(height: 8),
                        Text(
                          localized(
                            widget.language,
                            'Your book is taking shape',
                            'መጽሐፍዎ እየተዘጋጀ ነው',
                          ),
                          style: textTheme.headlineSmall?.copyWith(
                            fontSize: 29,
                            height: widget.language == 'am' ? 1.35 : 1.14,
                          ),
                        ),
                        const SizedBox(height: 6),
                        Text(
                          localized(
                            widget.language,
                            'Track your PDF as it becomes a draft. Review chapters as soon as they’re ready.',
                            'PDFዎ ወደ ረቂቅ ሲቀየር ይከታተሉ፤ ዝግጁ ምዕራፎችንም ወዲያውኑ ይክፈቱ።',
                          ),
                          style: textTheme.bodyMedium,
                        ),
                      ],
                    ),
                  ),
                  Card(
                    child: Padding(
                      padding: const EdgeInsets.all(18),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Row(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Expanded(
                                child: Text(
                                  currentUpload['filename'] as String? ?? 'PDF',
                                  style: textTheme.titleLarge,
                                ),
                              ),
                              const SizedBox(width: 10),
                              _statusPill(context, state),
                            ],
                          ),
                          const SizedBox(height: 6),
                          Text(
                            _formatBytes(
                              currentUpload['file_size_bytes'] as int? ?? 0,
                            ),
                            style: textTheme.labelMedium,
                          ),
                          const SizedBox(height: 22),
                          Row(
                            children: [
                              Text(
                                localized(widget.language, 'OVERALL', 'አጠቃላይ'),
                                style: textTheme.labelMedium?.copyWith(
                                  fontWeight: FontWeight.w700,
                                  letterSpacing: widget.language == 'en' ? 1 : 0,
                                ),
                              ),
                              const Spacer(),
                              Text(
                                '$progress%',
                                style: textTheme.titleMedium?.copyWith(
                                  fontWeight: FontWeight.w700,
                                ),
                              ),
                            ],
                          ),
                          const SizedBox(height: 8),
                          ClipRRect(
                            borderRadius: BorderRadius.circular(999),
                            child: LinearProgressIndicator(
                              value: state == 'uploading' && progress <= 10
                                  ? null
                                  : progress / 100,
                              minHeight: 9,
                              color: _statusColor(context, state),
                            ),
                          ),
                          const SizedBox(height: 12),
                          Text(
                            stageMessage.isEmpty ? _stateLabel(state) : stageMessage,
                            style: textTheme.bodyMedium,
                          ),
                          if (jobError.isNotEmpty) ...[
                            const SizedBox(height: 12),
                            _errorMessage(
                              context,
                              friendlyApiError(jobError, widget.language),
                            ),
                          ],
                          if (pageCount is num ||
                              readyChapters is num ||
                              sectionCount > 0) ...[
                            const Divider(height: 28),
                            Row(
                              children: [
                                if (pageCount is num)
                                  _jobMetric(
                                    context,
                                    value: pageCount.toString(),
                                    label: localized(
                                      widget.language,
                                      'pages processed',
                                      'ገጾች ተነብበዋል',
                                    ),
                                  ),
                                if (pageCount is num && readyChapters is num)
                                  const SizedBox(width: 16),
                                if (readyChapters is num)
                                  _jobMetric(
                                    context,
                                    value: readyChapters.toString(),
                                    label: localized(
                                      widget.language,
                                      'chapters ready to review',
                                      'ለግምገማ ዝግጁ ምዕራፎች',
                                    ),
                                  ),
                                if ((pageCount is num ||
                                        readyChapters is num) &&
                                    sectionCount > 0)
                                  const SizedBox(width: 16),
                                if (sectionCount > 0)
                                  _jobMetric(
                                    context,
                                    value: '$sectionsDone / $sectionCount',
                                    label: localized(
                                      widget.language,
                                      'text sections',
                                      'የጽሑፍ ክፍሎች',
                                    ),
                                  ),
                              ],
                            ),
                          ],
                          if (canRetry || canCancel) ...[
                            const Divider(height: 28),
                            Wrap(
                              spacing: 8,
                              runSpacing: 8,
                              children: [
                                if (canRetry)
                                  OutlinedButton.icon(
                                    onPressed: refreshing ? null : onRetry,
                                    icon: const Icon(Icons.replay),
                                    label: Text(localized(
                                      widget.language,
                                      'Try again',
                                      'እንደገና ይሞክሩ',
                                    )),
                                  ),
                                if (canCancel)
                                  OutlinedButton.icon(
                                    onPressed: refreshing ? null : onCancel,
                                    icon: const Icon(Icons.cancel_outlined),
                                    label: Text(
                                      state == 'cancelling'
                                          ? localized(
                                              widget.language,
                                              'Try cancel again',
                                              'መሰረዙን እንደገና ይሞክሩ',
                                            )
                                          : localized(
                                              widget.language,
                                              'Cancel processing',
                                              'ሂደቱን ያቁሙ',
                                            ),
                                    ),
                                  ),
                              ],
                            ),
                          ],
                        ],
                      ),
                    ),
                  ),
                  if (error != null) ...[
                    const SizedBox(height: 12),
                    _errorMessage(context, error),
                  ],
                  const SizedBox(height: 12),
                  _processTimeline(context, state, details, events),
                  if (tocEntries.isNotEmpty) ...[
                    const SizedBox(height: 12),
                    Card(
                      child: Padding(
                        padding: const EdgeInsets.all(16),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(
                              localized(
                                widget.language,
                                'Detected chapters',
                                'የተገኙ ምዕራፎች',
                              ),
                              style: textTheme.titleMedium,
                            ),
                            const SizedBox(height: 8),
                            for (final entry in tocEntries.take(15))
                              Padding(
                                padding: const EdgeInsets.symmetric(vertical: 4),
                                child: Row(
                                  crossAxisAlignment: CrossAxisAlignment.start,
                                  children: [
                                    Text(
                                      '${entry['id'] ?? ''}',
                                      style: textTheme.labelMedium?.copyWith(
                                        fontWeight: FontWeight.w700,
                                      ),
                                    ),
                                    const SizedBox(width: 10),
                                    Expanded(
                                      child: Text(
                                        entry['title'] as String? ?? '',
                                        style: textTheme.bodyMedium,
                                      ),
                                    ),
                                  ],
                                ),
                              ),
                          ],
                        ),
                      ),
                    ),
                  ],
                  if (readyChapterList is List && readyChapterList.isNotEmpty) ...[
                    const SizedBox(height: 12),
                    Card(
                      child: Padding(
                        padding: const EdgeInsets.all(16),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(
                              localized(
                                widget.language,
                                'Chapters ready to review',
                                'ለግምገማ ዝግጁ ምዕራፎች',
                              ),
                              style: textTheme.titleMedium,
                            ),
                            const SizedBox(height: 5),
                            Text(
                              localized(
                                widget.language,
                                'Open a chapter to check its title and content.',
                                'ርዕሱንና ይዘቱን ለማረጋገጥ ምዕራፉን ይክፈቱ።',
                              ),
                              style: textTheme.bodySmall,
                            ),
                            const SizedBox(height: 10),
                            for (final item in readyChapterList.whereType<Map>())
                              Builder(
                                builder: (context) {
                                  final chapter =
                                      Map<String, dynamic>.from(item);
                                  final chapterId = chapter['id'];
                                  final chapterTitle =
                                      chapter['title'] as String? ??
                                      localized(
                                        widget.language,
                                        'Chapter $chapterId',
                                        'ምዕራፍ $chapterId',
                                      );
                                  final rawLanguages = chapter['languages'];
                                  final languages = rawLanguages is List
                                      ? rawLanguages
                                            .whereType<String>()
                                            .toList(growable: false)
                                      : const <String>[];
                                  final chapterLanguage =
                                      languages.contains(widget.language)
                                      ? widget.language
                                      : languages.firstOrNull;
                                  final reference =
                                      draftBookSlug != null &&
                                          draftBookSlug.isNotEmpty &&
                                          chapterId is int &&
                                          chapterLanguage != null
                                      ? DraftChapterReference(
                                          bookSlug: draftBookSlug,
                                          chapterId: chapterId,
                                          language: chapterLanguage,
                                          title: chapterTitle,
                                        )
                                      : null;
                                  final row = Row(
                                    children: [
                                      Icon(
                                        Icons.check_circle_outline,
                                        size: 18,
                                        color: colors.secondary,
                                      ),
                                      const SizedBox(width: 9),
                                      Expanded(
                                        child: Text(
                                          chapterTitle,
                                          maxLines: 2,
                                          overflow: TextOverflow.ellipsis,
                                          style: textTheme.bodyMedium,
                                        ),
                                      ),
                                      if (reference != null &&
                                          widget.onOpenDraftChapter != null)
                                        const Icon(
                                          Icons.edit_outlined,
                                          size: 18,
                                        ),
                                    ],
                                  );
                                  if (reference == null ||
                                      widget.onOpenDraftChapter == null) {
                                    return Padding(
                                      padding: const EdgeInsets.symmetric(
                                        vertical: 5,
                                      ),
                                      child: row,
                                    );
                                  }
                                  return TextButton(
                                    onPressed: () =>
                                        widget.onOpenDraftChapter!(reference),
                                    style: TextButton.styleFrom(
                                      alignment: Alignment.centerLeft,
                                      padding: const EdgeInsets.symmetric(
                                        vertical: 5,
                                      ),
                                      minimumSize: const Size(0, 0),
                                      tapTargetSize:
                                          MaterialTapTargetSize.shrinkWrap,
                                    ),
                                    child: row,
                                  );
                                },
                              ),
                          ],
                        ),
                      ),
                    ),
                  ],
                  if (events.isNotEmpty) ...[
                    const SizedBox(height: 12),
                    Card(
                      child: Padding(
                        padding: const EdgeInsets.all(16),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(
                              localized(widget.language, 'Recent activity', 'የቅርብ እንቅስቃሴ'),
                              style: textTheme.titleMedium,
                            ),
                            const SizedBox(height: 10),
                            for (final event in events.reversed.take(20))
                              Padding(
                                padding: const EdgeInsets.symmetric(vertical: 6),
                                child: Row(
                                  crossAxisAlignment: CrossAxisAlignment.start,
                                  children: [
                                    Icon(
                                      (event['event_type'] as String? ?? '')
                                              .contains('failed')
                                          ? Icons.error_outline
                                          : Icons.check_circle_outline,
                                      size: 18,
                                      color: (event['event_type'] as String? ?? '')
                                              .contains('failed')
                                          ? colors.error
                                          : colors.secondary,
                                    ),
                                    const SizedBox(width: 9),
                                    Expanded(
                                      child: Column(
                                        crossAxisAlignment:
                                            CrossAxisAlignment.start,
                                        children: [
                                          Text(
                                            _activityTitle(event),
                                            style: textTheme.bodyMedium?.copyWith(
                                              fontWeight: FontWeight.w600,
                                            ),
                                          ),
                                          if (_activitySubtitle(event).isNotEmpty)
                                            Text(
                                              _activitySubtitle(event),
                                              style: textTheme.bodySmall,
                                            ),
                                        ],
                                      ),
                                    ),
                                    if (_activityTime(event).isNotEmpty)
                                      Text(
                                        _activityTime(event),
                                        style: textTheme.labelSmall,
                                      ),
                                  ],
                                ),
                              ),
                          ],
                        ),
                      ),
                    ),
                  ],
                ],
              ),
            );
          },
        ),
      ),
    );
  }

  Future<Map<String, dynamic>> _refreshJobStatus(String uploadId) async {
    if (mounted) setState(() => _error = null);
    await _sync(refreshTerminalStatuses: true);
    Map<String, dynamic>? upload;
    for (final candidate in _uploads) {
      if (candidate['upload_id'] == uploadId) {
        upload = candidate;
        break;
      }
    }
    final currentUpload = upload;
    return {
      if (currentUpload != null) 'upload': currentUpload,
      'details': _jobDetails[uploadId] ?? const <String, dynamic>{},
      if (currentUpload != null) ...{
        'can_retry': _canRetry(currentUpload),
        'can_cancel': _canCancel(currentUpload),
      },
      'error': _error,
    };
  }

  Widget _uploadCard(Map<String, dynamic> upload) {
    final colors = Theme.of(context).colorScheme;
    final textTheme = Theme.of(context).textTheme;
    final state = upload['state'] as String? ?? 'queued';
    final progress = (upload['progress_percent'] as int? ?? 0).clamp(0, 100);
    final error = (upload['error_message'] as String? ?? '').trim();
    final stage = (upload['stage_message'] as String? ?? '').trim();
    final statusColor = _statusColor(context, state);
    final uploadId = upload['upload_id'] as String;
    final jobDetails = _jobDetails[uploadId];
    final pageCount = jobDetails?['page_count'];
    final readyChapters = jobDetails?['ready_chapters'];
    final readyChapterList = jobDetails?['ready_chapter_list'];
    final draftBookSlug = jobDetails?['book_slug'] as String?;
    final rawEvents = jobDetails?['events'];
    final events = rawEvents is List
        ? rawEvents
              .whereType<Map>()
              .map((event) => Map<String, dynamic>.from(event))
              .toList(growable: false)
        : const <Map<String, dynamic>>[];

    return Card(
      margin: const EdgeInsets.only(bottom: 10),
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Container(
                  width: 38,
                  height: 42,
                  alignment: Alignment.center,
                  decoration: BoxDecoration(
                    color: colors.surfaceContainerHigh,
                    borderRadius: BorderRadius.circular(8),
                  ),
                  child: Icon(
                    Icons.picture_as_pdf_outlined,
                    color: colors.primary,
                    size: 22,
                  ),
                ),
                const SizedBox(width: 11),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        upload['filename'] as String? ?? 'PDF',
                        maxLines: 2,
                        overflow: TextOverflow.ellipsis,
                        style: textTheme.titleMedium,
                      ),
                      const SizedBox(height: 3),
                      Text(
                        _formatBytes(upload['file_size_bytes'] as int? ?? 0),
                        style: textTheme.labelMedium,
                      ),
                    ],
                  ),
                ),
                const SizedBox(width: 8),
                _statusPill(context, state),
              ],
            ),
            const SizedBox(height: 16),
            Row(
              children: [
                Text(
                  localized(widget.language, 'OVERALL', 'አጠቃላይ'),
                  style: textTheme.labelMedium?.copyWith(
                    fontWeight: FontWeight.w700,
                    letterSpacing: widget.language == 'en' ? 1 : 0,
                  ),
                ),
                const Spacer(),
                Text(
                  '$progress%',
                  style: textTheme.titleMedium?.copyWith(
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ],
            ),
            const SizedBox(height: 7),
            ClipRRect(
              borderRadius: BorderRadius.circular(999),
              child: LinearProgressIndicator(
                value: state == 'uploading' && progress <= 10
                    ? null
                    : progress / 100,
                minHeight: 8,
                color: statusColor,
                backgroundColor: colors.surfaceContainerHigh,
              ),
            ),
            const SizedBox(height: 10),
            Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Padding(
                  padding: const EdgeInsets.only(top: 6),
                  child: Icon(Icons.circle, size: 7, color: statusColor),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    state == 'download_failed'
                        ? localized(
                            widget.language,
                            'The book is ready, but its offline copy is incomplete.',
                            'መጽሐፉ ዝግጁ ነው፤ ከመስመር ውጭ ቅጂው ግን አልተጠናቀቀም።',
                          )
                        : stage == 'Will retry when online'
                        ? localized(
                            widget.language,
                            'You’re offline. We’ll retry when you’re back online.',
                            'ከመስመር ውጭ ነዎት። መስመር ላይ ሲመለሱ እንደገና እንሞክራለን።',
                          )
                        : stage == 'Book is ready; offline download will retry'
                        ? localized(
                            widget.language,
                            'Connection issue. The offline save will retry.',
                            'የግንኙነት ችግር አለ። ከመስመር ውጭ ማስቀመጡ እንደገና ይሞከራል።',
                          )
                        : stage.isNotEmpty
                        ? stage
                        : _stateLabel(state),
                    style: textTheme.bodySmall,
                  ),
                ),
              ],
            ),
            if ((upload['remote_job_id'] as String? ?? '').isNotEmpty) ...[
              const SizedBox(height: 6),
              Align(
                alignment: Alignment.centerRight,
                child: TextButton.icon(
                  onPressed: () => _openJobStatus(upload),
                  icon: const Icon(Icons.open_in_new, size: 18),
                  label: Text(
                    localized(
                      widget.language,
                      'View processing details',
                      'የሂደቱን ዝርዝር ይመልከቱ',
                    ),
                  ),
                ),
              ),
            ],
            if (pageCount is num || readyChapters is num) ...[
              const Divider(height: 24),
              Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  if (pageCount is num)
                    _jobMetric(
                      context,
                      value: pageCount.toString(),
                      label: localized(
                        widget.language,
                        'pages processed',
                        'ገጾች ተነብበዋል',
                      ),
                    ),
                  if (pageCount is num && readyChapters is num)
                    const SizedBox(width: 16),
                  if (readyChapters is num)
                    _jobMetric(
                      context,
                      value: readyChapters.toString(),
                      label: localized(
                        widget.language,
                        'chapters ready to review',
                        'ለግምገማ ዝግጁ ምዕራፎች',
                      ),
                    ),
                ],
              ),
            ],
            if ((upload['remote_job_id'] as String? ?? '').isNotEmpty ||
                events.isNotEmpty) ...[
              const Divider(height: 20),
              ExpansionTile(
                tilePadding: EdgeInsets.zero,
                childrenPadding: const EdgeInsets.only(bottom: 6),
                initiallyExpanded: state == 'processing' || state == 'starting',
                title: Text(
                  localized(
                    widget.language,
                    'Book preparation',
                    'የመጽሐፍ ዝግጅት',
                  ),
                  style: textTheme.titleSmall,
                ),
                subtitle: Text(
                  localized(
                    widget.language,
                    'From PDF to reading draft',
                    'ከPDF ወደ የንባብ ረቂቅ',
                  ),
                ),
                children: [
                  _processTimeline(context, state, jobDetails, events),
                ],
              ),
            ],
            if (readyChapters is num &&
                readyChapters > 0 &&
                readyChapterList is List) ...[
              const SizedBox(height: 14),
              Text(
                localized(widget.language, 'READY TO REVIEW', 'ለግምገማ ዝግጁ'),
                style: textTheme.labelMedium?.copyWith(
                  fontWeight: FontWeight.w700,
                  letterSpacing: widget.language == 'en' ? 1 : 0,
                ),
              ),
              const SizedBox(height: 6),
              ...readyChapterList.map((chapter) {
                if (chapter is! Map || chapter['title'] is! String) {
                  return const SizedBox.shrink();
                }
                final chapterId = chapter['id'];
                final rawLanguages = chapter['languages'];
                final languages = rawLanguages is List
                    ? rawLanguages.whereType<String>().toList(growable: false)
                    : const <String>[];
                final selectedLanguage = languages.contains(widget.language)
                    ? widget.language
                    : languages.isNotEmpty
                    ? languages.first
                    : null;
                final reference =
                    draftBookSlug != null &&
                        draftBookSlug.isNotEmpty &&
                        chapterId is int &&
                        selectedLanguage != null
                    ? DraftChapterReference(
                        bookSlug: draftBookSlug,
                        chapterId: chapterId,
                        language: selectedLanguage,
                        title: chapter['title'] as String,
                      )
                    : null;
                final row = Row(
                  children: [
                    Icon(
                      Icons.check_circle_outline,
                      size: 17,
                      color: colors.secondary,
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: Text(
                        chapter['title'] as String,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: textTheme.bodySmall,
                      ),
                    ),
                    if (widget.onOpenDraftChapter != null && reference != null)
                      Icon(
                        Icons.edit_outlined,
                        size: 17,
                        color: colors.primary,
                      ),
                  ],
                );
                final onOpen = widget.onOpenDraftChapter;
                if (onOpen == null || reference == null) {
                  return Padding(
                    padding: const EdgeInsets.symmetric(vertical: 3),
                    child: row,
                  );
                }
                return TextButton(
                  onPressed: () => onOpen(reference),
                  style: TextButton.styleFrom(
                    alignment: Alignment.centerLeft,
                    padding: const EdgeInsets.symmetric(vertical: 3),
                    minimumSize: const Size(0, 0),
                    tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                  ),
                  child: row,
                );
              }),
            ],
            if (events.isNotEmpty) ...[
              const Divider(height: 24),
              ExpansionTile(
                tilePadding: EdgeInsets.zero,
                childrenPadding: const EdgeInsets.only(bottom: 8),
                title: Text(
                  localized(
                    widget.language,
                    'From PDF to reading draft',
                    'ከPDF ወደ የንባብ ረቂቅ',
                  ),
                ),
                subtitle: Text(
                  localized(
                    widget.language,
                    'Process activity · ${events.length} updates',
                    'የሂደት እንቅስቃሴ · ${events.length} ዝማኔዎች',
                  ),
                ),
                children: [
                  for (final event in events.reversed.take(8))
                    Padding(
                      padding: const EdgeInsets.symmetric(vertical: 5),
                      child: Row(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Icon(
                            (event['event_type'] as String? ?? '').contains(
                                      'failed',
                                    ) ||
                                    event['event_type'] == 'job_cancelled'
                                ? Icons.info_outline
                                : Icons.check_circle_outline,
                            size: 18,
                            color:
                                (event['event_type'] as String? ?? '').contains(
                                  'failed',
                                )
                                ? colors.error
                                : colors.secondary,
                          ),
                          const SizedBox(width: 9),
                          Expanded(
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Text(
                                  _activityTitle(event),
                                  style: textTheme.bodyMedium?.copyWith(
                                    fontWeight: FontWeight.w600,
                                  ),
                                ),
                                if (_activitySubtitle(event).isNotEmpty)
                                  Text(
                                    _activitySubtitle(event),
                                    style: textTheme.bodySmall,
                                  ),
                              ],
                            ),
                          ),
                          if (_activityTime(event).isNotEmpty)
                            Text(
                              _activityTime(event),
                              style: textTheme.labelSmall,
                            ),
                        ],
                      ),
                    ),
                ],
              ),
            ],
            if (error.isNotEmpty && !isNetworkUnavailable(error)) ...[
              const SizedBox(height: 12),
              _errorMessage(
                context,
                friendlyApiError(error, widget.language),
                offlineSave: state == 'download_failed',
              ),
            ],
            if (_canRetry(upload) ||
                _canCancel(upload) ||
                _canDiscard(upload)) ...[
              const Divider(height: 24),
              Wrap(
                alignment: WrapAlignment.end,
                spacing: 8,
                runSpacing: 4,
                children: [
                  if (_canRetry(upload))
                    TextButton.icon(
                      onPressed: () => _retry(uploadId),
                      icon: const Icon(Icons.replay),
                      label: Text(
                        localized(widget.language, 'Try again', 'እንደገና ይሞክሩ'),
                      ),
                    ),
                  if (_canCancel(upload))
                    TextButton.icon(
                      onPressed: _cancelingUploadIds.contains(uploadId)
                          ? null
                          : () => _cancel(upload),
                      icon: const Icon(Icons.cancel_outlined),
                      label: Text(
                        _cancelingUploadIds.contains(uploadId)
                            ? localized(
                                widget.language,
                                'Cancelling…',
                                'በመሰረዝ ላይ…',
                              )
                            : state == 'cancelling'
                            ? localized(
                                widget.language,
                                'Try cancel again',
                                'መሰረዙን እንደገና ይሞክሩ',
                              )
                            : localized(
                                widget.language,
                                'Cancel processing',
                                'ሂደቱን ያቁሙ',
                              ),
                      ),
                    ),
                  if (_canDiscard(upload))
                    TextButton.icon(
                      onPressed: () => _discard(upload),
                      icon: const Icon(Icons.delete_outline),
                      label: Text(
                        localized(widget.language, 'Remove', 'አስወግድ'),
                      ),
                    ),
                ],
              ),
            ],
          ],
        ),
      ),
    );
  }
}

typedef _JobStatusContentBuilder = Widget Function(
  BuildContext context,
  Map<String, dynamic> upload,
  Map<String, dynamic> details,
  bool refreshing,
  String? error,
  bool canRetry,
  bool canCancel,
  VoidCallback onRetry,
  VoidCallback onCancel,
  Future<void> Function() refresh,
);

class _JobStatusPage extends StatefulWidget {
  const _JobStatusPage({
    required this.language,
    required this.initialUpload,
    required this.initialDetails,
    required this.canRetry,
    required this.canCancel,
    required this.refreshStatus,
    required this.onRetry,
    required this.onCancel,
    required this.contentBuilder,
  });

  final String language;
  final Map<String, dynamic> initialUpload;
  final Map<String, dynamic> initialDetails;
  final bool canRetry;
  final bool canCancel;
  final Future<Map<String, dynamic>> Function() refreshStatus;
  final Future<void> Function() onRetry;
  final Future<void> Function() onCancel;
  final _JobStatusContentBuilder contentBuilder;

  @override
  State<_JobStatusPage> createState() => _JobStatusPageState();
}

class _JobStatusPageState extends State<_JobStatusPage> {
  late Map<String, dynamic> _upload;
  late Map<String, dynamic> _details;
  Timer? _pollTimer;
  bool _refreshing = false;
  String? _error;
  late bool _canRetry;
  late bool _canCancel;

  @override
  void initState() {
    super.initState();
    _upload = Map<String, dynamic>.from(widget.initialUpload);
    _details = Map<String, dynamic>.from(widget.initialDetails);
    _canRetry = widget.canRetry;
    _canCancel = widget.canCancel;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) unawaited(_refresh());
    });
    _pollTimer = Timer.periodic(const Duration(seconds: 25), (_) {
      unawaited(_refresh());
    });
  }

  @override
  void dispose() {
    _pollTimer?.cancel();
    super.dispose();
  }

  Future<void> _refresh() async {
    if (_refreshing) return;
    setState(() {
      _refreshing = true;
      _error = null;
    });
    try {
      final latest = await widget.refreshStatus();
      final upload = latest['upload'];
      if (upload is Map<String, dynamic>) _upload = upload;
      final details = latest['details'];
      if (details is Map<String, dynamic>) _details = details;
      if (latest['can_retry'] is bool) _canRetry = latest['can_retry'] as bool;
      if (latest['can_cancel'] is bool) {
        _canCancel = latest['can_cancel'] as bool;
      }
      _error = latest['error'] as String?;
    } on Exception catch (error) {
      _error = friendlyApiError(error, widget.language);
    } finally {
      if (mounted) setState(() => _refreshing = false);
    }
  }

  Future<void> _retry() async {
    await widget.onRetry();
    await _refresh();
  }

  Future<void> _cancel() async {
    await widget.onCancel();
    await _refresh();
  }

  @override
  Widget build(BuildContext context) => widget.contentBuilder(
    context,
    _upload,
    _details,
    _refreshing,
    _error,
    _canRetry,
    _canCancel,
    _retry,
    _cancel,
    _refresh,
  );
}
