import 'dart:async';
import 'dart:io';
import 'dart:math';

import 'package:file_picker/file_picker.dart';
import 'package:path/path.dart' as p;
import 'package:path_provider/path_provider.dart';

import '../../core/api/api_error_message.dart';
import '../../core/api/mobile_api_client.dart';
import '../../core/storage/local_database.dart';
import '../../core/books/book_repository.dart';

class PdfUploadService {
  PdfUploadService({required this.api, required this.database});

  static const maxFileBytes = 25 * 1024 * 1024;

  final MobileApiClient api;
  final LocalDatabase database;
  bool _syncing = false;

  Future<void> pickAndQueue({
    required String accountId,
    required String sourceLanguage,
    String processingMode = 'standard',
    required Future<bool> Function(String filename, int fileSizeBytes) confirm,
  }) async {
    final selection = await FilePicker.platform.pickFiles(
      type: FileType.custom,
      allowedExtensions: const ['pdf'],
      allowMultiple: false,
      withData: false,
    );
    if (selection == null || selection.files.isEmpty) return;

    final picked = selection.files.single;
    final originalPath = picked.path;
    if (originalPath == null || originalPath.isEmpty) {
      throw const ApiException('Could not access the selected PDF file.');
    }
    final originalFile = File(originalPath);
    final fileSize = await originalFile.length();
    if (!picked.name.toLowerCase().endsWith('.pdf')) {
      throw const ApiException('Please select a PDF file.');
    }
    if (fileSize <= 0) {
      throw const ApiException('The selected PDF file is empty.');
    }
    if (fileSize > maxFileBytes) {
      throw const ApiException('PDF exceeds the 25 MB upload limit.');
    }
    final header = await originalFile
        .openRead(0, 5)
        .fold<List<int>>([], (bytes, chunk) => bytes..addAll(chunk));
    if (String.fromCharCodes(header) != '%PDF-') {
      throw const ApiException('The selected file is not a valid PDF.');
    }
    if (!await confirm(picked.name, fileSize)) return;

    final uploadId = _newUploadId();
    final appDirectory = await getApplicationSupportDirectory();
    final queueDirectory = Directory(p.join(appDirectory.path, 'pending_pdfs'));
    await queueDirectory.create(recursive: true);
    final localPath = p.join(queueDirectory.path, '$uploadId.pdf');
    await originalFile.copy(localPath);

    try {
      await database.enqueuePdfUpload(
        uploadId: uploadId,
        accountId: accountId,
        filename: p.basename(picked.name),
        localPath: localPath,
        fileSizeBytes: fileSize,
        sourceLanguage: sourceLanguage,
        processingMode: processingMode,
      );
    } on Exception {
      await _deleteFileIfExists(localPath);
      rethrow;
    }
    await sync(accountId);
  }

  Future<void> sync(
    String accountId, {
    VoidCallback? onChanged,
    void Function(String uploadId, Map<String, dynamic> status)? onJobStatus,
    int Function(String uploadId)? eventCursorForUpload,
    bool refreshTerminalStatuses = false,
  }) async {
    if (_syncing || !api.isConfigured) return;
    _syncing = true;
    try {
      var uploads = await database.getPdfUploads(accountId);
      for (final upload in uploads.reversed) {
        final state = upload['state'] as String? ?? 'queued';
        final refreshTerminal =
            refreshTerminalStatuses &&
            (state == 'complete' || state == 'download_failed');
        if (!_blocksQueue(state) && !refreshTerminal) continue;
        try {
          final uploadId = upload['upload_id'] as String;
          await _refreshJob(
            upload,
            afterEventId: eventCursorForUpload?.call(uploadId),
            onJobStatus: onJobStatus,
          );
        } on Exception catch (error) {
          if (state != 'complete' && state != 'download_failed') {
            await _recordSyncError(upload, state, error);
          }
        }
        onChanged?.call();
      }

      uploads = await database.getPdfUploads(accountId);
      if (uploads.any(
        (upload) => _blocksQueue(upload['state'] as String? ?? 'queued'),
      )) {
        return;
      }

      Map<String, dynamic>? nextUpload;
      for (final upload in uploads.reversed) {
        final state = upload['state'] as String? ?? 'queued';
        if (state == 'queued' || state == 'uploading') {
          nextUpload = upload;
          break;
        }
      }
      if (nextUpload == null) return;

      final state = nextUpload['state'] as String? ?? 'queued';
      try {
        await _upload(nextUpload, onChanged: onChanged);
      } on Exception catch (error) {
        await _recordSyncError(nextUpload, state, error);
      }
      onChanged?.call();
    } finally {
      _syncing = false;
      onChanged?.call();
    }
  }

  bool _blocksQueue(String state) =>
      state == 'starting' ||
      state == 'processing' ||
      state == 'cancelling' ||
      state == 'downloading_book';

  Future<void> _deleteFileIfExists(String path) async {
    if (path.isEmpty) return;
    final file = File(path);
    if (await file.exists()) await file.delete();
  }

  Future<void> _recordSyncError(
    Map<String, dynamic> upload,
    String state,
    Object error,
  ) async {
    final status = error is ApiException ? error.statusCode : null;
    final retryableStatus =
        status == null ||
        status >= 500 ||
        const {408, 409, 425, 429}.contains(status);
    final retryable = retryableStatus;
    final stageMessage = switch (status) {
      409 => 'Waiting for the active PDF job to finish',
      429 => 'Waiting for the upload quota to reset',
      _ => retryable ? 'Will retry when online' : 'Needs attention',
    };
    await database.updatePdfUpload(
      uploadId: upload['upload_id'] as String,
      state: retryable ? state : 'failed',
      errorMessage: isNetworkUnavailable(error)
          ? ''
          : error is ApiException
          ? error.message
          : error.toString(),
      stageMessage: stageMessage,
    );
  }

  Future<void> discard(String accountId, String uploadId) async {
    final uploads = await database.getPdfUploads(accountId);
    for (final upload in uploads) {
      if (upload['upload_id'] != uploadId) continue;
      final state = upload['state'] as String? ?? '';
      if (state == 'processing' ||
          state == 'starting' ||
          state == 'downloading_book') {
        throw const ApiException(
          'A processing job cannot be removed from here.',
        );
      }
      final localPath = upload['local_path'] as String? ?? '';
      await _deleteFileIfExists(localPath);
      await database.removePdfUpload(uploadId);
      return;
    }
  }

  Future<void> cancel(String accountId, String uploadId) async {
    final uploads = await database.getPdfUploads(accountId);
    Map<String, dynamic>? upload;
    for (final candidate in uploads) {
      if (candidate['upload_id'] == uploadId) {
        upload = candidate;
        break;
      }
    }
    if (upload == null) return;

    final remoteJobId = upload['remote_job_id'] as String? ?? '';
    if (!api.isConfigured || remoteJobId.isEmpty) {
      throw const ApiException(
        'This upload has no active server job to cancel.',
      );
    }
    final response = await api.postJson(
      '/api/jobs/$remoteJobId/cancel',
      const {},
    );
    final remoteStatus = response['status'] as String? ?? 'cancelling';
    final state = switch (remoteStatus) {
      'cancelled' => 'cancelled',
      'failed' => 'failed',
      _ => 'cancelling',
    };
    await database.updatePdfUpload(
      uploadId: uploadId,
      state: state,
      stageMessage:
          response['stage_message'] as String? ??
          'Cancellation requested; waiting for the worker to stop',
      errorMessage: state == 'failed'
          ? response['error_message'] as String? ?? ''
          : '',
    );
  }

  Future<void> retry(String accountId, String uploadId) async {
    final uploads = await database.getPdfUploads(accountId);
    Map<String, dynamic>? upload;
    for (final candidate in uploads) {
      if (candidate['upload_id'] == uploadId) {
        upload = candidate;
        break;
      }
    }
    if (upload == null) return;

    final localPath = upload['local_path'] as String? ?? '';
    final remoteJobId = upload['remote_job_id'] as String? ?? '';
    if (remoteJobId.isNotEmpty && api.isConfigured) {
      final remote = await api.getJson('/api/jobs/$remoteJobId');
      final remoteStatus = remote['status'] as String? ?? '';
      if (remoteStatus == 'uploading') {
        await database.updatePdfUpload(
          uploadId: uploadId,
          state: 'uploading',
          stageMessage: 'Resuming upload',
          errorMessage: '',
        );
        await sync(accountId);
        return;
      }
      if (remoteStatus == 'failed' || remoteStatus == 'cancelled') {
        final retried = await api.postJson(
          '/api/jobs/$remoteJobId/retry',
          const {},
        );
        await _deleteFileIfExists(localPath);
        await database.updatePdfUpload(
          uploadId: uploadId,
          state: 'processing',
          localPath: '',
          progressPercent: retried['progress_percent'] as int? ?? 5,
          stageMessage: retried['stage_message'] as String? ?? 'Retry queued',
          errorMessage: '',
        );
        await sync(accountId);
        return;
      }
      if (remoteStatus == 'completed') {
        await database.updatePdfUpload(
          uploadId: uploadId,
          state: 'downloading_book',
          progressPercent: 95,
          stageMessage: '',
          errorMessage: '',
        );
        await sync(accountId);
        return;
      }
      await database.updatePdfUpload(
        uploadId: uploadId,
        state: 'processing',
        stageMessage: remote['stage_message'] as String? ?? 'Processing PDF',
        errorMessage: '',
      );
      return;
    }

    if (localPath.isEmpty || !await File(localPath).exists()) {
      throw const ApiException(
        'The original PDF is no longer on this device. Select it again to retry.',
      );
    }
    await database.updatePdfUpload(
      uploadId: uploadId,
      state: 'queued',
      remoteJobId: '',
      stageMessage: 'Queued to retry',
      errorMessage: '',
    );
    await sync(accountId);
  }

  Future<void> _upload(
    Map<String, dynamic> upload, {
    VoidCallback? onChanged,
  }) async {
    final uploadId = upload['upload_id'] as String;
    final filePath = upload['local_path'] as String? ?? '';
    if (filePath.isEmpty || !await File(filePath).exists()) {
      throw const ApiException('The queued PDF is missing from this device.');
    }

    final remoteJobId = upload['remote_job_id'] as String? ?? '';
    final Map<String, dynamic> slot;
    if (remoteJobId.isEmpty) {
      slot = await api.postJson('/api/uploads/presign', {
        'filename': upload['filename'],
        'file_size_bytes': upload['file_size_bytes'],
        'content_type': 'application/pdf',
        'source_language': upload['source_language'] ?? 'auto',
        'processing_mode': upload['processing_mode'] ?? 'standard',
      });
    } else {
      try {
        slot = await api.postJson(
          '/api/uploads/$remoteJobId/presign',
          const {},
        );
      } on ApiException catch (error) {
        if (error.statusCode != 409) rethrow;
        await _resolvePresignConflict(upload, remoteJobId);
        return;
      }
    }

    final jobId = slot['job_id'];
    final uploadUrl = slot['upload_url'];
    if (jobId is! String || uploadUrl is! String) {
      throw const ApiException('The server returned an invalid upload slot.');
    }
    await database.updatePdfUpload(
      uploadId: uploadId,
      state: 'uploading',
      remoteJobId: jobId,
      progressPercent: 10,
      stageMessage: 'Uploading PDF',
      errorMessage: '',
    );

    var lastProgressPercent = 10;
    final response = await api.putFile(
      uploadUrl,
      File(filePath),
      contentType: 'application/pdf',
      onProgress: (fraction) {
        final percent = 10 + (fraction * 80).round();
        if (percent - lastProgressPercent < 5 && percent < 90) return;
        lastProgressPercent = percent;
        unawaited(
          database.updatePdfUpload(
            uploadId: uploadId,
            state: 'uploading',
            progressPercent: percent,
            stageMessage: 'Uploading PDF',
          ),
        );
        onChanged?.call();
      },
    );
    if (response.statusCode < 200 || response.statusCode >= 300) {
      throw ApiException(
        'Direct storage upload failed (HTTP ${response.statusCode}).',
        statusCode: response.statusCode,
      );
    }

    await database.updatePdfUpload(
      uploadId: uploadId,
      state: 'starting',
      progressPercent: 95,
      stageMessage: 'Starting PDF processing',
      errorMessage: '',
    );
    await api.postJson('/api/uploads/$jobId/start', {
      'filename': upload['filename'],
    });
    await _deleteFileIfExists(filePath);
    await database.updatePdfUpload(
      uploadId: uploadId,
      state: 'processing',
      localPath: '',
      progressPercent: 5,
      stageMessage: 'Queued for processing',
      errorMessage: '',
    );
  }

  Future<void> _resolvePresignConflict(
    Map<String, dynamic> upload,
    String remoteJobId,
  ) async {
    final status = await api.getJson(
      '/api/jobs/$remoteJobId?include_events=false',
    );
    final remoteStatus = status['status'] as String? ?? '';
    if (remoteStatus == 'failed' || remoteStatus == 'cancelled') {
      await database.updatePdfUpload(
        uploadId: upload['upload_id'] as String,
        state: 'queued',
        remoteJobId: '',
        stageMessage: 'Previous attempt failed; ready to retry',
        errorMessage: status['error_message'] as String? ?? '',
      );
      return;
    }
    await _refreshJob(upload, knownStatus: status);
  }

  Future<void> _refreshJob(
    Map<String, dynamic> upload, {
    Map<String, dynamic>? knownStatus,
    int? afterEventId,
    void Function(String uploadId, Map<String, dynamic> status)? onJobStatus,
  }) async {
    final uploadId = upload['upload_id'] as String;
    final jobId = upload['remote_job_id'] as String? ?? '';
    if (jobId.isEmpty) {
      await database.updatePdfUpload(
        uploadId: uploadId,
        state: 'queued',
        stageMessage: 'Waiting to upload',
      );
      return;
    }
    final status =
        knownStatus ??
        await api.getJson(
          afterEventId == null
              ? '/api/jobs/$jobId?include_events=false'
              : '/api/jobs/$jobId?after_event_id=$afterEventId',
        );
    onJobStatus?.call(uploadId, status);
    final remoteStatus = status['status'] as String? ?? 'queued';
    final localPath = upload['local_path'] as String? ?? '';

    if (remoteStatus == 'uploading') {
      await database.updatePdfUpload(
        uploadId: uploadId,
        state: 'uploading',
        stageMessage: 'Upload can be resumed',
      );
      return;
    }

    if (remoteStatus == 'cancelling') {
      await database.updatePdfUpload(
        uploadId: uploadId,
        state: 'cancelling',
        stageMessage:
            status['stage_message'] as String? ??
            'Cancellation requested; waiting for the worker to stop',
        errorMessage: '',
      );
      return;
    }

    await _deleteFileIfExists(localPath);

    if (remoteStatus == 'completed') {
      if (upload['state'] == 'complete' ||
          upload['state'] == 'download_failed') {
        return;
      }
      final slug = status['book_slug'];
      if (slug is String && slug.isNotEmpty) {
        await database.updatePdfUpload(
          uploadId: uploadId,
          state: 'downloading_book',
          progressPercent: 95,
          stageMessage: 'Saving chapters for offline reading',
          localPath: '',
          errorMessage: '',
        );
        try {
          final repository = BookRepository(api: api, database: database);
          await repository.downloadBook(
            accountId: upload['account_id'] as String,
            slug: slug,
            onProgress: (completed, total) {
              final percent = total == 0 ? 90 : (completed * 90 ~/ total);
              unawaited(
                database.updatePdfUpload(
                  uploadId: uploadId,
                  state: 'downloading_book',
                  progressPercent: percent,
                  stageMessage: 'Saving chapter $completed of $total',
                ),
              );
            },
            onAssetProgress: (completed, total) {
              unawaited(
                database.updatePdfUpload(
                  uploadId: uploadId,
                  state: 'downloading_book',
                  progressPercent: total == 0
                      ? 95
                      : 90 + (completed * 5 ~/ total),
                  stageMessage: 'Saving image $completed of $total',
                ),
              );
            },
          );
          await database.updatePdfUpload(
            uploadId: uploadId,
            state: 'complete',
            progressPercent: 100,
            stageMessage: 'Ready for offline reading',
            localPath: '',
            errorMessage: '',
          );
        } on Exception catch (error) {
          final statusCode = error is ApiException ? error.statusCode : null;
          final retryable =
              statusCode == null ||
              statusCode >= 500 ||
              const {408, 409, 425, 429}.contains(statusCode);
          await database.updatePdfUpload(
            uploadId: uploadId,
            state: retryable ? 'downloading_book' : 'download_failed',
            progressPercent: 95,
            stageMessage: retryable
                ? 'Book is ready; offline download will retry'
                : 'Book is ready; offline download needs attention',
            localPath: '',
            errorMessage: retryable ? '' : error.toString(),
          );
        }
      } else {
        await database.updatePdfUpload(
          uploadId: uploadId,
          state: 'complete',
          progressPercent: 100,
          stageMessage: 'PDF processing complete',
          localPath: '',
          errorMessage: '',
        );
      }
      return;
    }

    if (remoteStatus == 'failed' || remoteStatus == 'cancelled') {
      await database.updatePdfUpload(
        uploadId: uploadId,
        state: remoteStatus,
        progressPercent: status['progress_percent'] as int? ?? 0,
        stageMessage:
            status['stage_message'] as String? ?? 'Processing stopped',
        localPath: '',
        errorMessage: status['error_message'] as String? ?? '',
      );
      return;
    }

    await database.updatePdfUpload(
      uploadId: uploadId,
      state: 'processing',
      progressPercent: status['progress_percent'] as int? ?? 5,
      stageMessage: status['stage_message'] as String? ?? 'Processing PDF',
      localPath: '',
      errorMessage: '',
    );
  }

  String _newUploadId() {
    final random = Random.secure();
    return '${DateTime.now().microsecondsSinceEpoch}-${random.nextInt(0x7fffffff)}';
  }
}

typedef VoidCallback = void Function();
