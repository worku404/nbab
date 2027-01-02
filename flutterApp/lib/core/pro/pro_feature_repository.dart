import '../api/mobile_api_client.dart';

class PdfUploadLimits {
  const PdfUploadLimits({
    required this.dailyLimit,
    required this.maxFileSizeBytes,
    required this.maxPages,
  });

  static const standardFallback = PdfUploadLimits(
    dailyLimit: 2,
    maxFileSizeBytes: 25 * 1024 * 1024,
    maxPages: 250,
  );

  final int? dailyLimit;
  final int? maxFileSizeBytes;
  final int? maxPages;
}

class ProFeatureRepository {
  const ProFeatureRepository({required this.api});

  final MobileApiClient api;

  Future<bool> hasReaderFocusTools() async {
    final response = await api.getJson('/api/pro/capabilities');
    final features = response['features'];
    if (features is! Map<String, dynamic> ||
        features['reader_focus_tools'] is! bool) {
      throw const ApiException('The Pro capability response is invalid.');
    }
    return features['reader_focus_tools'] as bool;
  }

  Future<PdfUploadLimits> getUploadLimits() async {
    final response = await api.getJson('/api/pro/capabilities');
    final limits = response['upload_limits'];
    if (limits is! Map<String, dynamic>) {
      throw const ApiException('The PDF upload limits response is invalid.');
    }

    int? readLimit(String name) {
      final value = limits[name];
      if (value == null) return null;
      if (value is int && value > 0) return value;
      throw const ApiException('The PDF upload limits response is invalid.');
    }

    return PdfUploadLimits(
      dailyLimit: readLimit('daily_limit'),
      maxFileSizeBytes: readLimit('max_size_bytes'),
      maxPages: readLimit('max_pages'),
    );
  }
}
