import 'dart:convert';
import 'dart:io';

import 'package:http/http.dart' as http;
import 'package:path/path.dart' as p;
import 'package:path_provider/path_provider.dart';

import '../api/mobile_api_client.dart';
import '../storage/local_database.dart';
import 'book_asset_reference.dart';

class BookRepository {
  BookRepository({required this.api, required this.database});

  final MobileApiClient api;
  final LocalDatabase database;

  Future<List<Map<String, dynamic>>> refreshCatalog(
    String accountId, {
    String language = 'am',
  }) async {
    var page = 1;
    var hasMore = true;
    while (hasMore) {
      final response = await api.getJson(
        '/api/mobile/v1/catalog?page=$page&per_page=50&lang=$language',
      );
      final books = response['books'];
      if (books is! List) {
        throw const ApiException(
          'The server returned an invalid book catalog.',
        );
      }
      for (final item in books) {
        if (item is Map<String, dynamic> && item['slug'] is String) {
          await database.saveBook(accountId: accountId, book: item);
        }
      }
      hasMore = response['has_more'] == true;
      page++;
    }
    return database.getCachedBooks(accountId);
  }

  Future<Map<String, dynamic>?> cachedManifest(String accountId, String slug) =>
      database.getManifest(accountId, slug);

  Future<Map<String, dynamic>> refreshManifest(
    String accountId,
    String slug,
  ) async {
    final cached = await database.getManifest(accountId, slug);
    final etag = cached?['_etag'] as String?;
    final response = await api.get(
      '/api/mobile/v1/books/$slug/manifest',
      headers: {if (etag != null && etag.isNotEmpty) 'If-None-Match': etag},
    );
    if (response.statusCode == 304) {
      if (cached == null) {
        throw const ApiException(
          'The server returned an empty manifest update.',
        );
      }
      return cached;
    }
    final payload = _decodeResponse(response);
    final responseEtag = response.headers['etag'] ?? '';
    await database.saveManifest(
      accountId: accountId,
      manifest: payload,
      etag: responseEtag,
    );
    return {...payload, '_etag': responseEtag};
  }

  Future<Map<String, dynamic>> refreshChapter({
    required String accountId,
    required String slug,
    required Map<String, dynamic> chapter,
  }) async {
    final chapterId = chapter['id'];
    final language = chapter['language'];
    final downloadUrl = chapter['download_url'];
    if (chapterId is! int || language is! String || downloadUrl is! String) {
      throw const ApiException('The chapter manifest entry is invalid.');
    }

    final cached = await database.getChapter(
      accountId,
      slug,
      chapterId,
      language,
    );
    final hasLocalEdit = await database.hasPendingChapterEdit(
      accountId: accountId,
      slug: slug,
      chapterId: chapterId,
      language: language,
    );
    if (hasLocalEdit && cached != null) return cached;
    final etag = cached?['etag'] as String?;
    final response = await api.get(
      downloadUrl,
      headers: {if (etag != null && etag.isNotEmpty) 'If-None-Match': etag},
    );
    if (response.statusCode == 304) {
      if (cached == null) {
        throw const ApiException(
          'The server returned a missing cached chapter.',
        );
      }
      return cached;
    }
    final payload = _decodeResponse(response);
    final body = payload['body'];
    if (body is! String) {
      throw const ApiException('The server returned a chapter without text.');
    }
    final result = {
      'id': chapterId,
      'book_slug': slug,
      'language': language,
      'title': payload['title'] as String? ?? chapter['title'] as String? ?? '',
      'body_markdown': body,
      'etag': response.headers['etag'] ?? '',
      'reading_seconds': payload['reading_seconds'] as int? ?? 0,
    };
    await database.saveChapter(
      accountId: accountId,
      slug: slug,
      chapterId: chapterId,
      language: language,
      title: result['title']! as String,
      bodyMarkdown: body,
      etag: result['etag']! as String,
      readingSeconds: result['reading_seconds']! as int,
    );
    return result;
  }

  Future<void> downloadBook({
    required String accountId,
    required String slug,
    required void Function(int completed, int total) onProgress,
    void Function(int completed, int total)? onAssetProgress,
  }) async {
    final manifest = await refreshManifest(accountId, slug);
    final bookMetadata = manifest['book'];
    if (bookMetadata is Map<String, dynamic>) {
      await _downloadCovers(accountId, slug, bookMetadata);
    }
    final rawChapters = manifest['chapters'];
    if (rawChapters is! List) {
      throw const ApiException('The server returned an invalid chapter list.');
    }
    final chapters = rawChapters.whereType<Map<String, dynamic>>().toList(
      growable: false,
    );
    if (chapters.isEmpty) {
      throw const ApiException(
        'This book has no chapters available to download.',
      );
    }

    final inlineAssets = <String>{};
    var completed = 0;
    onProgress(completed, chapters.length);
    for (final chapter in chapters) {
      final content = await refreshChapter(
        accountId: accountId,
        slug: slug,
        chapter: chapter,
      );
      final markdown = content['body_markdown'];
      if (markdown is String) {
        inlineAssets.addAll(
          BookAssetReference.extractFromMarkdown(
            markdown,
            bookSlug: slug,
          ).map((reference) => reference.path),
        );
      }
      completed++;
      onProgress(completed, chapters.length);
    }

    if (inlineAssets.isNotEmpty) {
      onAssetProgress?.call(0, inlineAssets.length);
      var downloadedAssets = 0;
      for (final remotePath in inlineAssets) {
        await cacheBookAsset(
          accountId: accountId,
          slug: slug,
          remotePath: remotePath,
        );
        downloadedAssets++;
        onAssetProgress?.call(downloadedAssets, inlineAssets.length);
      }
    }

    final book = manifest['book'];
    if (book is Map<String, dynamic>) {
      await database.saveBook(
        accountId: accountId,
        book: book,
        revision: manifest['revision'] as String? ?? '',
        downloaded: true,
      );
    }
  }

  Future<String?> cacheBookAsset({
    required String accountId,
    required String slug,
    required String remotePath,
  }) async {
    final reference = BookAssetReference.parse(remotePath, bookSlug: slug);
    if (reference == null) return null;
    final filename = reference.path.split('/').last;
    final appDirectory = await getApplicationSupportDirectory();
    final assetDirectory = _assetDirectory(appDirectory.path, accountId, slug);
    return _cacheRemoteAsset(
      accountId: accountId,
      slug: slug,
      remoteUrl: reference.path,
      localPath: p.join(assetDirectory, 'images', filename),
    );
  }

  Future<void> _downloadCovers(
    String accountId,
    String slug,
    Map<String, dynamic> book,
  ) async {
    final appDirectory = await getApplicationSupportDirectory();
    final assetDirectory = _assetDirectory(appDirectory.path, accountId, slug);
    for (final variant in const ['cover_thumb_url', 'cover_url']) {
      final remoteUrl = book[variant];
      if (remoteUrl is! String || remoteUrl.isEmpty) continue;
      final suffix = variant == 'cover_thumb_url' ? 'thumb' : 'display';
      await _cacheRemoteAsset(
        accountId: accountId,
        slug: slug,
        remoteUrl: remoteUrl,
        localPath: p.join(assetDirectory, 'cover-$suffix.webp'),
      );
    }
  }

  Future<String> _cacheRemoteAsset({
    required String accountId,
    required String slug,
    required String remoteUrl,
    required String localPath,
  }) async {
    final cached = await database.getDownloadedAsset(
      accountId: accountId,
      slug: slug,
      remoteUrl: remoteUrl,
    );
    final cachedPath = cached?['local_path'] as String?;
    final hasFile = cachedPath != null && await File(cachedPath).exists();
    final path = hasFile ? cachedPath : localPath;
    if (!api.isConfigured && hasFile) return path;

    try {
      final etag = hasFile ? (cached?['etag'] as String?) : null;
      final result = await api.downloadToFile(
        remoteUrl,
        path,
        headers: {if (etag != null && etag.isNotEmpty) 'If-None-Match': etag},
      );
      if (result.statusCode == 304) {
        if (hasFile) return path;
        throw const ApiException(
          'The server returned an unchanged asset that is not on this device.',
        );
      }
      final file = File(path);
      final byteLength = await file.length();
      await database.saveDownloadedAsset(
        accountId: accountId,
        slug: slug,
        remoteUrl: remoteUrl,
        localPath: path,
        etag: result.etag ?? '',
        byteLength: byteLength,
      );
      return path;
    } on ApiException catch (error) {
      if (hasFile) return path;
      throw ApiException(
        '${error.message} Asset path: $remoteUrl',
        statusCode: error.statusCode,
        isNetworkError: error.isNetworkError,
      );
    } on Exception {
      if (hasFile) return path;
      rethrow;
    }
  }

  String _assetDirectory(String appDirectory, String accountId, String slug) {
    final accountSegment = base64Url
        .encode(utf8.encode(accountId))
        .replaceAll('=', '');
    final safeSlug = slug.replaceAll(RegExp(r'[^a-zA-Z0-9_-]'), '_');
    return p.join(appDirectory, 'book_assets', accountSegment, safeSlug);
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
}
