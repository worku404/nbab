import 'dart:io';

import '../api/mobile_api_client.dart';
import '../storage/local_database.dart';

class BookDraftEditorService {
  BookDraftEditorService({required this.api, required this.database});

  final MobileApiClient api;
  final LocalDatabase database;

  Future<Map<String, dynamic>> saveMetadata({
    required String accountId,
    required String slug,
    required Map<String, Object?> fields,
  }) async {
    final response = await api.patchJson('/api/books/$slug/metadata', fields);
    final book = _bookFrom(response);
    await _cacheBook(accountId, book);
    return book;
  }

  Future<Map<String, dynamic>> uploadCover({
    required String accountId,
    required String slug,
    required File file,
  }) async {
    if (await file.length() > 5 * 1024 * 1024) {
      throw const ApiException('Cover images must be 5 MB or smaller.');
    }
    final response = await api.postMultipartFile(
      '/api/books/$slug/cover',
      fieldName: 'cover',
      file: file,
    );
    final book = _bookFrom(response);
    final coverUrl = response['cover_url'] as String?;
    final updatedBook = coverUrl == null
        ? book
        : <String, dynamic>{...book, 'cover_url': coverUrl};
    await _cacheBook(accountId, updatedBook);
    return response;
  }

  Future<Map<String, dynamic>> submitForReview({
    required String accountId,
    required String slug,
  }) async {
    final response = await api.postJson('/api/books/$slug/submit-review', const {});
    final book = _bookFrom(response);
    await _cacheBook(accountId, book);
    return book;
  }

  Future<void> deleteChapter({
    required String accountId,
    required String slug,
    required int chapterId,
  }) async {
    await api.deleteJson('/api/books/$slug/chapters/$chapterId');
    await database.deleteCachedChapter(accountId, slug, chapterId);
  }

  Future<void> deleteBook({
    required String accountId,
    required String slug,
  }) async {
    await api.deleteJson('/api/books/$slug');
    final paths = await database.deleteCachedBook(accountId, slug);
    for (final path in paths) {
      try {
        final file = File(path);
        if (await file.exists()) await file.delete();
      } on FileSystemException {
        // The book is already deleted remotely; stale local asset files can be
        // removed on a later app cleanup without changing its saved state.
      }
    }
  }

  Map<String, dynamic> _bookFrom(Map<String, dynamic> response) {
    final book = response['book'];
    if (book is! Map<String, dynamic>) {
      throw const ApiException('The server returned invalid book details.');
    }
    return book;
  }

  Future<void> _cacheBook(String accountId, Map<String, dynamic> book) async {
    await database.saveBook(accountId: accountId, book: book);
    final manifest = await database.getManifest(accountId, book['slug'] as String);
    if (manifest != null) {
      final etag = manifest['_etag'] as String? ?? '';
      final updatedManifest = Map<String, dynamic>.from(manifest)
        ..remove('_etag')
        ..['book'] = book;
      await database.saveManifest(
        accountId: accountId,
        manifest: updatedManifest,
        etag: etag,
      );
    }
  }
}
