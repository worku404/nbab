abstract interface class ReadingStatsStore {
  Future<List<Map<String, dynamic>>> getReadingProgressForStats(
    String accountId,
  );

  Future<List<Map<String, dynamic>>> getReadingCompletionHistoryForStats(
    String accountId,
  );

  Future<List<Map<String, dynamic>>> getCachedChapterDurationsForStats(
    String accountId,
  );

  Future<List<Map<String, dynamic>>> getCachedBooksForStats(String accountId);
}
