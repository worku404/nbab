import '../api/mobile_api_client.dart';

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
}
