import 'dart:convert';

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

  for (final path in ['/api/auth/login', '/api/auth/register']) {
    test(
      '$path stores the session cookie when the server also sets a visitor cookie',
      () async {
        final storedValues = <String, String>{};
        final messenger =
            TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
        messenger.setMockMethodCallHandler(secureStorageChannel, (call) async {
          final arguments = call.arguments as Map<Object?, Object?>;
          final key = arguments['key'] as String;
          switch (call.method) {
            case 'read':
              return storedValues[key];
            case 'write':
              storedValues[key] = arguments['value'] as String;
            case 'delete':
              storedValues.remove(key);
          }
          return null;
        });
        addTearDown(
          () => messenger.setMockMethodCallHandler(secureStorageChannel, null),
        );

        final client = MockClient((request) async {
          expect(request.method, 'POST');
          expect(request.url.path, path);
          expect(jsonDecode(request.body), {
            'username': 'reader',
            'password': 'test-password',
          });
          return http.Response(
            jsonEncode({'message': 'Success', 'username': 'reader'}),
            200,
            headers: {
              'set-cookie': 'visitor_id=visitor-token; Expires=Wed, 21 Oct 2037 07:28:00 GMT; Path=/, session=auth-session; HttpOnly; Path=/',
            },
          );
        });
        final sessionStore = SessionStore(
          storage: const FlutterSecureStorage(),
        );
        final api = MobileApiClient(
          baseUrl: 'https://api.example.test',
          sessionStore: sessionStore,
          client: client,
        );
        addTearDown(api.close);
        addTearDown(client.close);

        final result = path.endsWith('login')
            ? await api.login(username: 'reader', password: 'test-password')
            : await api.register(username: 'reader', password: 'test-password');

        expect(result['username'], 'reader');
        expect(await sessionStore.readCookie(), 'session=auth-session');
        expect(await sessionStore.readUsername(), 'reader');
      },
    );
  }
}
