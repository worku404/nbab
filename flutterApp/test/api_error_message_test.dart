import 'package:flutter_test/flutter_test.dart';
import 'package:nebab_mobile/core/api/api_error_message.dart';
import 'package:nebab_mobile/core/api/mobile_api_client.dart';

void main() {
  test('maps DNS failures to friendly offline copy text', () {
    final error = ApiException(
      "Could not reach the server: Failed host lookup: 'nbab.vercel.app'",
      isNetworkError: true,
    );

    expect(isNetworkUnavailable(error), isTrue);
    final message = friendlyApiError(error, 'en', hasCachedData: true);
    expect(message, 'You’re offline. Showing the saved copy.');
    expect(message, isNot(contains('nbab.vercel.app')));
  });

  test('recognizes previously stored raw socket errors', () {
    const storedError =
        "ClientException with SocketException: Failed host lookup: 'nbab.vercel.app'";

    expect(isNetworkUnavailable(storedError), isTrue);
    expect(
      friendlyApiError(storedError, 'en'),
      'You’re offline. Connect to the internet and try again.',
    );
  });

  test('maps HTTP errors without exposing server messages', () {
    final error = ApiException(
      'Raw server response containing internal details',
      statusCode: 404,
    );

    expect(
      friendlyApiError(error, 'en'),
      'This content is no longer available.',
    );
  });
}
