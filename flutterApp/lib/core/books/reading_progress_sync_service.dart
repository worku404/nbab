import '../api/mobile_api_client.dart';
import '../storage/local_database.dart';

class ReadingProgressSyncService {
  ReadingProgressSyncService({required this.api, required this.database});

  final MobileApiClient api;
  final LocalDatabase database;
  bool _syncing = false;

  Future<int> syncPendingCompletions(String accountId) async {
    if (_syncing || !api.isConfigured) return 0;
    _syncing = true;
    try {
      final completions = await database.getPendingReadingCompletions(accountId);
      var syncedCount = 0;
      for (final completion in completions) {
        final slug = completion['book_slug'] as String;
        final chapterId = completion['chapter_id'] as int;
        final language = completion['language'] as String;
        await api.postJson('/api/mobile/v1/stats/completions', {
          'book_slug': slug,
          'chapter_id': chapterId,
          'language': language,
          'completed_at': completion['completed_at'] as String,
        });
        await database.removePendingReadingCompletion(
          accountId: accountId,
          slug: slug,
          chapterId: chapterId,
          language: language,
        );
        syncedCount++;
      }
      return syncedCount;
    } finally {
      _syncing = false;
    }
  }
}
