import 'dart:convert';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:nebab_mobile/core/api/mobile_api_client.dart';
import 'package:nebab_mobile/core/auth/session_store.dart';
import 'package:nebab_mobile/core/books/bookmark_repository.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('lists localized account bookmarks and removes a chapter', () async {
    const secureStorageChannel = MethodChannel(
      'plugins.it_nomads.com/flutter_secure_storage',
    );
    final messenger =
        TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(secureStorageChannel, (call) async {
      if (call.method == 'read') return null;
      return null;
    });
    addTearDown(
      () => messenger.setMockMethodCallHandler(secureStorageChannel, null),
    );

    final requests = <http.Request>[];
    final client = MockClient((request) async {
      requests.add(request);
      if (request.method == 'GET') {
        return http.Response(
          jsonEncode({
            'bookmarks': [
              {
                'book_slug': 'sample-book',
                'book_title': 'Sample Book',
                'chapter_id': 7,
                'chapter_label': 'Chapter 7',
                'chapter_title': 'A Saved Chapter',
                'available': true,
              },
            ],
          }),
          200,
        );
      }
      return http.Response(
        jsonEncode({
          'book_slug': 'sample-book',
          'chapter_id': 7,
          'bookmarked': false,
        }),
        200,
      );
    });
    final api = MobileApiClient(
      baseUrl: 'https://api.example.test',
      sessionStore: SessionStore(storage: const FlutterSecureStorage()),
      client: client,
    );
    addTearDown(api.close);
    addTearDown(client.close);
    final repository = BookmarkRepository(api: api);

    final bookmarks = await repository.listAll('en');
    await repository.remove('sample-book', 7);

    expect(bookmarks.single['chapter_title'], 'A Saved Chapter');
    expect(requests.first.url.path, '/api/bookmarks');
    expect(requests.first.url.queryParameters, {'lang': 'en'});
    expect(requests.last.method, 'DELETE');
    expect(requests.last.url.path, '/api/books/sample-book/bookmarks/7');
  });
}
