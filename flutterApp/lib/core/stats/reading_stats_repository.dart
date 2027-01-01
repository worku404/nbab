import '../api/mobile_api_client.dart';
import '../storage/reading_stats_store.dart';

class ReadingStats {
  const ReadingStats({
    required this.completedChapters,
    required this.estimatedReadingSeconds,
    required this.completionDates,
    this.isLocal = false,
    this.chaptersWithoutDuration = 0,
    this.chaptersWithoutCompletionDate = 0,
  });

  final int completedChapters;
  final int estimatedReadingSeconds;
  final List<DateTime> completionDates;
  final bool isLocal;
  final int chaptersWithoutDuration;
  final int chaptersWithoutCompletionDate;

  factory ReadingStats.fromJson(Map<String, dynamic> json) {
    final count = json['completed_chapters'];
    final seconds = json['estimated_reading_seconds'];
    final rawActivity = json['activity'];
    if (count is! int || seconds is! int || rawActivity is! List) {
      throw const ApiException('The server returned invalid reading stats.');
    }

    final dates = <DateTime>[];
    for (final item in rawActivity) {
      if (item is! Map<String, dynamic> || item['completed_at'] is! String) {
        throw const ApiException('The server returned invalid reading activity.');
      }
      try {
        dates.add(DateTime.parse(item['completed_at'] as String).toLocal());
      } on FormatException {
        throw const ApiException('The server returned an invalid activity date.');
      }
    }

    return ReadingStats(
      completedChapters: count,
      estimatedReadingSeconds: seconds,
      completionDates: dates,
      chaptersWithoutCompletionDate: count > dates.length
          ? count - dates.length
          : 0,
    );
  }
}

class ReadingStatsRepository {
  const ReadingStatsRepository({required this.api, required this.localStore});

  final MobileApiClient api;
  final ReadingStatsStore localStore;

  Future<ReadingStats> fetch(String language) async {
    final response = await api.getJson(
      '/api/mobile/v1/stats?lang=$language',
    );
    return ReadingStats.fromJson(response);
  }

  Future<ReadingStats> fetchLocal(String accountId, String language) async {
    final progressRows = await localStore.getReadingProgressForStats(accountId);
    final historyRows = await localStore
        .getReadingCompletionHistoryForStats(accountId);
    final durationRows = await localStore.getCachedChapterDurationsForStats(
      accountId,
    );
    final books = await localStore.getCachedBooksForStats(accountId);

    final completed = <(String, int)>{};
    for (final row in progressRows) {
      final slug = row['book_slug'];
      final chapterIds = row['completed_chapters'];
      if (slug is! String || chapterIds is! Set<int>) continue;
      completed.addAll(chapterIds.map((chapterId) => (slug, chapterId)));
    }

    final completionDates = <(String, int), DateTime>{};
    for (final row in historyRows) {
      final slug = row['book_slug'];
      final chapterId = row['chapter_id'];
      final rawDate = row['completed_at'];
      if (slug is! String || chapterId is! int || rawDate is! String) continue;
      final date = DateTime.parse(rawDate).toLocal();
      final key = (slug, chapterId);
      final previous = completionDates[key];
      if (previous == null || date.isAfter(previous)) {
        completionDates[key] = date;
      }
      completed.add(key);
    }

    final languagesByBook = <String, List<String>>{};
    final durations = <(String, int, String), int>{};
    for (final book in books) {
      final slug = book['slug'];
      if (slug is! String) continue;
      final rawLanguages = book['languages'];
      final languages = rawLanguages is List
          ? rawLanguages.whereType<String>().toList(growable: false)
          : const <String>[];
      languagesByBook[slug] = languages.isEmpty ? const ['am'] : languages;

      final manifest = book['manifest'];
      final chapters = manifest is Map<String, dynamic>
          ? manifest['chapters']
          : null;
      if (chapters is! List) continue;
      for (final chapter in chapters) {
        if (chapter is! Map<String, dynamic>) continue;
        final chapterId = chapter['id'];
        final chapterLanguage = chapter['language'];
        final readingSeconds = chapter['reading_seconds'];
        if (chapterId is int &&
            chapterLanguage is String &&
            readingSeconds is int &&
            readingSeconds >= 0) {
          durations[(slug, chapterId, chapterLanguage)] = readingSeconds;
        }
      }
    }

    for (final row in durationRows) {
      final slug = row['book_slug'];
      final chapterId = row['chapter_id'];
      final chapterLanguage = row['language'];
      final readingSeconds = row['reading_seconds'];
      if (slug is String &&
          chapterId is int &&
          chapterLanguage is String &&
          readingSeconds is int &&
          readingSeconds >= 0) {
        durations[(slug, chapterId, chapterLanguage)] = readingSeconds;
      }
    }

    var estimatedReadingSeconds = 0;
    var chaptersWithoutDuration = 0;
    for (final (slug, chapterId) in completed) {
      final languages = languagesByBook[slug] ?? const ['am'];
      final selectedLanguage = languages.contains(language)
          ? language
          : languages.first;
      final duration = durations[(slug, chapterId, selectedLanguage)];
      if (duration == null) {
        chaptersWithoutDuration++;
      } else {
        estimatedReadingSeconds += duration;
      }
    }

    return ReadingStats(
      completedChapters: completed.length,
      estimatedReadingSeconds: estimatedReadingSeconds,
      completionDates: completionDates.values.toList(growable: false),
      isLocal: true,
      chaptersWithoutDuration: chaptersWithoutDuration,
      chaptersWithoutCompletionDate: completed.length - completionDates.length,
    );
  }
}
