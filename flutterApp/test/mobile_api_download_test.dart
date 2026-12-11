import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:nebab_mobile/core/api/mobile_api_client.dart';
import 'package:nebab_mobile/core/auth/session_store.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const secureStorageChannel = MethodChannel(
    'plugins.it_nomads.com/flutter_secure_storage',
  );

  test(
    'streams redirected assets to disk without forwarding session cookies',
    () async {
      final messenger =
          TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      messenger.setMockMethodCallHandler(secureStorageChannel, (call) async {
        if (call.method == 'read' &&
            (call.arguments as Map<Object?, Object?>)['key'] ==
                'nebab_session_cookie') {
          return 'session=private';
        }
        return null;
      });
      addTearDown(
        () => messenger.setMockMethodCallHandler(secureStorageChannel, null),
      );

      final requests = <http.BaseRequest>[];
      final followsRedirects = <bool>[];
      final client = MockClient.streaming((request, _) async {
        requests.add(request);
        followsRedirects.add(request.followRedirects);
        if (request.url.host == 'api.example.test') {
          return http.StreamedResponse(
            const Stream<List<int>>.empty(),
            302,
            headers: {
              'location':
                  'https://storage.example.test/book-image.webp?token=x',
            },
          );
        }
        return http.StreamedResponse(
          Stream<List<int>>.fromIterable([
            [1, 2],
            [3, 4],
            [5, 6],
          ]),
          200,
          headers: {'etag': 'asset-v1', 'content-length': '6'},
        );
      });
      final api = MobileApiClient(
        baseUrl: 'https://api.example.test',
        sessionStore: SessionStore(storage: const FlutterSecureStorage()),
        client: client,
      );
      addTearDown(api.close);
      addTearDown(client.close);

      final temporaryDirectory = await Directory.systemTemp.createTemp(
        'nebab asset test ',
      );
      addTearDown(() => temporaryDirectory.delete(recursive: true));
      final destination =
          '${temporaryDirectory.path}${Platform.pathSeparator}image.webp';

      final result = await api.downloadToFile(
        '/api/books/book-one/assets/image.webp',
        destination,
      );

      expect(result.statusCode, 200);
      expect(result.bytesWritten, 6);
      expect(result.etag, 'asset-v1');
      expect(await File(destination).readAsBytes(), [1, 2, 3, 4, 5, 6]);
      expect(requests, hasLength(2));
      expect(requests.first.headers['cookie'], 'session=private');
      expect(requests.last.headers.containsKey('cookie'), isFalse);
      expect(followsRedirects, [false, false]);
    },
  );
}
