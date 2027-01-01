import '../api/mobile_api_client.dart';
import '../storage/local_database.dart';

class ReadingProgressSyncService {
  ReadingProgressSyncService({required this.api, required this.database});

  final MobileApiClient api;
  final LocalDatabase database;
  bool _syncing = false;

  Future<void> syncPendingCompletions(String accountId) async {
    if (_syncing || !api.isConfigured) return;
    _syncing = true;
    try {
      final completions = await database.getPendingReadingCompletions(accountId);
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
      }
    } finally {
      _syncing = false;
    }
  }
}
