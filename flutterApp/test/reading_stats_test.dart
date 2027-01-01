import 'dart:convert';

import 'package:flutter/services.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:material_ui/material_ui.dart';
import 'package:nebab_mobile/app/app_theme.dart';
import 'package:nebab_mobile/core/api/mobile_api_client.dart';
import 'package:nebab_mobile/core/auth/session_store.dart';
import 'package:nebab_mobile/core/stats/reading_stats_repository.dart';
import 'package:nebab_mobile/features/stats/stats_screen.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const secureStorageChannel = MethodChannel(
    'plugins.it_nomads.com/flutter_secure_storage',
  );

  testWidgets('stats screen loads cross-device activity and changes range', (
    tester,
  ) async {
    final messenger =
        TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(secureStorageChannel, (call) async {
      if (call.method == 'read' &&
          (call.arguments as Map<Object?, Object?>)['key'] ==
              'nebab_session_cookie') {
        return 'session=stats-session';
      }
      return null;
    });
    addTearDown(
      () => messenger.setMockMethodCallHandler(secureStorageChannel, null),
    );

    final client = MockClient((request) async {
      expect(request.method, 'GET');
      expect(request.url.path, '/api/mobile/v1/stats');
      expect(request.url.queryParameters['lang'], 'en');
      expect(request.headers['cookie'], 'session=stats-session');
      return http.Response(
        jsonEncode({
          'api_version': 1,
          'completed_chapters': 2,
          'estimated_reading_seconds': 360,
          'activity': [
            {'completed_at': DateTime.now().toUtc().toIso8601String()},
            {'completed_at': DateTime.now().toUtc().toIso8601String()},
          ],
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
    await tester.binding.setSurfaceSize(const Size(390, 844));
    addTearDown(() => tester.binding.setSurfaceSize(null));

    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.light,
        home: Scaffold(
          body: StatsScreen(
            api: api,
            language: 'en',
            signedIn: true,
            active: true,
            onSignIn: () async {},
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text('Reading stats'), findsOneWidget);
    expect(find.text('Estimated reading time'), findsOneWidget);
    expect(find.text('6 min'), findsOneWidget);
    expect(find.text('This year'), findsOneWidget);

    await tester.tap(find.byTooltip('Time range'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Week').last);
    await tester.pumpAndSettle();
    expect(find.text('This week'), findsOneWidget);
  });

  test('stats response rejects malformed activity', () {
    expect(
      () => ReadingStats.fromJson({
        'completed_chapters': 1,
        'estimated_reading_seconds': 60,
        'activity': [
          {'completed_at': 'not-a-date'},
        ],
      }),
      throwsA(isA<ApiException>()),
    );
  });
}
