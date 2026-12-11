import 'dart:convert';
import 'dart:math';

import 'package:http/http.dart' as http;

import '../api/mobile_api_client.dart';
import '../storage/local_database.dart';

class ChapterEditService {
  ChapterEditService({required this.api, required this.database});

  final MobileApiClient api;
  final LocalDatabase database;
  bool _syncing = false;

  Future<void> saveLocalEdit({
    required String accountId,
    required String slug,
    required int chapterId,
    required String language,
    required String title,
    required String bodyMarkdown,
    required String baseEtag,
    required int readingSeconds,
  }) async {
    final payload = <String, Object?>{
      'title': title.trim(),
      'body_markdown': bodyMarkdown,
      'language': language,
    };
    await database.saveLocalChapterEdit(
      mutationId: _newMutationId(),
      accountId: accountId,
      slug: slug,
      chapterId: chapterId,
      language: language,
      title: title.trim(),
      bodyMarkdown: bodyMarkdown,
      etag: baseEtag,
      readingSeconds: readingSeconds,
      payload: payload,
    );
  }

  Future<void> syncPendingEdits(String accountId) async {
    if (_syncing || !api.isConfigured) return;
    _syncing = true;
    try {
      final mutations = await database.getPendingChapterEdits(accountId);
      for (final mutation in mutations) {
        try {
          await _syncMutation(mutation);
        } on ApiException catch (error) {
          final status = error.statusCode;
          final retryable =
              status == null ||
              status >= 500 ||
              const {408, 409, 425, 429}.contains(status);
          if (retryable) rethrow;
          await database.setChapterEditState(
            mutation['mutation_id'] as String,
            'failed',
          );
        }
      }
    } finally {
      _syncing = false;
    }
  }

  Future<void> _syncMutation(Map<String, dynamic> mutation) async {
    final accountId = mutation['account_id'] as String;
    final slug = mutation['book_slug'] as String;
    final chapterId = mutation['chapter_id'] as int;
    final language = mutation['language'] as String;
    final mutationId = mutation['mutation_id'] as String;
    final baseEtag = mutation['base_revision'] as String? ?? '';
    final payload = mutation['payload'] as Map<String, dynamic>;
    final path = '/api/books/$slug/chapters/$chapterId?lang=$language';
    final remote = await api.get(
      path,
      headers: {if (baseEtag.isNotEmpty) 'If-None-Match': baseEtag},
    );

    if (remote.statusCode == 304) {
      // The server still has the exact revision the local edit started from.
    } else {
      final remotePayload = _decodeResponse(remote);
      final remoteEtag = remote.headers['etag'] ?? '';
      final remoteTitle = remotePayload['title'];
      final remoteBody = remotePayload['body'];
      if (remoteTitle is String && remoteBody is String) {
        if (baseEtag.isEmpty || remoteEtag != baseEtag) {
          await database.saveChapterVersion(
            accountId: accountId,
            slug: slug,
            chapterId: chapterId,
            language: language,
            title: remoteTitle,
            bodyMarkdown: remoteBody,
            etag: remoteEtag,
            reason: 'Server copy saved before applying the local edit',
          );
        }
      }
    }

    await api.putJson('/api/books/$slug/chapters/$chapterId', payload);

    final updated = await api.get(path);
    final updatedPayload = _decodeResponse(updated);
    final body = updatedPayload['body'];
    if (body is! String) {
      throw const ApiException(
        'The server returned an invalid updated chapter.',
      );
    }
    await database.saveChapter(
      accountId: accountId,
      slug: slug,
      chapterId: chapterId,
      language: language,
      title:
          updatedPayload['title'] as String? ??
          payload['title'] as String? ??
          '',
      bodyMarkdown: body,
      etag: updated.headers['etag'] ?? '',
      readingSeconds: updatedPayload['reading_seconds'] as int? ?? 0,
    );
    await database.removeChapterEdit(mutationId);
  }

  Map<String, dynamic> _decodeResponse(http.Response response) {
    Map<String, dynamic> payload = const {};
    if (response.bodyBytes.isNotEmpty) {
      try {
        final decoded = jsonDecode(utf8.decode(response.bodyBytes));
        if (decoded is Map<String, dynamic>) payload = decoded;
      } on FormatException {
        throw ApiException(
          'The server returned invalid JSON (HTTP ${response.statusCode}).',
          statusCode: response.statusCode,
        );
      }
    }
    if (response.statusCode < 200 || response.statusCode >= 300) {
      throw ApiException(
        payload['error'] as String? ??
            'Request failed (HTTP ${response.statusCode}).',
        statusCode: response.statusCode,
      );
    }
    return payload;
  }

  String _newMutationId() {
    final random = Random.secure();
    return '${DateTime.now().microsecondsSinceEpoch}-${random.nextInt(0x7fffffff)}';
  }
}
