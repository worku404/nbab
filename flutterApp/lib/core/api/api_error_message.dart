import 'mobile_api_client.dart';

bool isNetworkUnavailable(Object error) {
  if (error is ApiException && error.isNetworkError) return true;

  final message = error.toString().toLowerCase();
  return const [
    'failed host lookup',
    'no address associated with hostname',
    'socketexception',
    'clientexception',
    'network is unreachable',
    'connection timed out',
    'connection timeout',
    'connection refused',
    'connection reset',
    'could not reach the server',
    'could not download the book asset:',
  ].any(message.contains);
}

String friendlyApiError(
  Object error,
  String language, {
  bool hasCachedData = false,
}) {
  if (isNetworkUnavailable(error)) {
    return language == 'am'
        ? hasCachedData
              ? 'ከመስመር ውጭ ነዎት። የተቀመጠውን ቅጂ እያሳየ ነው።'
              : 'ከመስመር ውጭ ነዎት። እንደገና ለመሞከር ኢንተርኔት ያገናኙ።'
        : hasCachedData
        ? 'You’re offline. Showing the saved copy.'
        : 'You’re offline. Connect to the internet and try again.';
  }

  final statusCode = error is ApiException ? error.statusCode : null;
  if (statusCode == 401) {
    return language == 'am'
        ? 'እባክዎ እንደገና ይግቡ።'
        : 'Please sign in again to continue.';
  }
  if (statusCode == 403) {
    return language == 'am'
        ? 'ይህን ይዘት ለማየት ፈቃድ የለዎትም።'
        : 'You don’t have permission to access this content.';
  }
  if (statusCode == 404) {
    return language == 'am'
        ? 'ይህ ይዘት ከአሁን በኋላ አይገኝም።'
        : 'This content is no longer available.';
  }
  if (statusCode != null && statusCode >= 500) {
    return language == 'am'
        ? 'አገልጋዩ አሁን ምላሽ አይሰጥም። ቆይተው እንደገና ይሞክሩ።'
        : 'The server is temporarily unavailable. Please try again later.';
  }

  return language == 'am'
      ? 'አሁን ይህን ማድረግ አልተቻለም። እባክዎ እንደገና ይሞክሩ።'
      : 'We couldn’t complete that just now. Please try again.';
}
