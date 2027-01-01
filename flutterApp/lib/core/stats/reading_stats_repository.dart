import '../api/mobile_api_client.dart';

class ReadingStats {
  const ReadingStats({
    required this.completedChapters,
    required this.estimatedReadingSeconds,
    required this.completionDates,
  });

  final int completedChapters;
  final int estimatedReadingSeconds;
  final List<DateTime> completionDates;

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
    );
  }
}

class ReadingStatsRepository {
  const ReadingStatsRepository({required this.api});

  final MobileApiClient api;

  Future<ReadingStats> fetch(String language) async {
    final response = await api.getJson(
      '/api/mobile/v1/stats?lang=$language',
    );
    return ReadingStats.fromJson(response);
  }
}
