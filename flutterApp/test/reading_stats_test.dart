import 'dart:convert';
import 'dart:io';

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
import 'package:nebab_mobile/core/storage/reading_stats_store.dart';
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
            database: _FakeReadingStatsStore(),
            accountId: 'account-1',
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

  testWidgets('stats screen shows saved local stats when offline', (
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

    final api = MobileApiClient(
      baseUrl: 'https://api.example.test',
      sessionStore: SessionStore(storage: const FlutterSecureStorage()),
      client: MockClient((_) async => throw const SocketException('offline')),
    );
    addTearDown(api.close);
    await tester.binding.setSurfaceSize(const Size(390, 844));
    addTearDown(() => tester.binding.setSurfaceSize(null));

    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.light,
        home: Scaffold(
          body: StatsScreen(
            api: api,
            database: _FakeReadingStatsStore(
              progress: [
                {
                  'book_slug': 'book-a',
                  'language': 'en',
                  'completed_chapters': {1},
                },
              ],
              history: [
                {
                  'book_slug': 'book-a',
                  'chapter_id': 1,
                  'language': 'en',
                  'completed_at': DateTime.now().toUtc().toIso8601String(),
                },
              ],
              durations: [
                {
                  'book_slug': 'book-a',
                  'chapter_id': 1,
                  'language': 'en',
                  'reading_seconds': 120,
                },
              ],
              books: [
                {
                  'slug': 'book-a',
                  'languages': ['en'],
                  'manifest': {'chapters': []},
                },
              ],
            ),
            accountId: 'account-1',
            language: 'en',
            signedIn: true,
            active: true,
            onSignIn: () async {},
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text('1'), findsWidgets);
    expect(find.text('2 min'), findsOneWidget);
    expect(find.textContaining('Offline copy'), findsOneWidget);
    expect(find.textContaining('saved dates'), findsOneWidget);
  });

  test(
    'local stats deduplicate chapters and use cached language durations',
    () async {
      final client = MockClient((_) async => http.Response('', 500));
      final api = MobileApiClient(
        baseUrl: 'https://api.example.test',
        sessionStore: SessionStore(storage: const FlutterSecureStorage()),
        client: client,
      );
      addTearDown(api.close);
      addTearDown(client.close);
      final repository = ReadingStatsRepository(
        api: api,
        localStore: _FakeReadingStatsStore(
          progress: [
            {
              'book_slug': 'book-a',
              'language': 'en',
              'completed_chapters': {1, 2},
            },
            {
              'book_slug': 'book-a',
              'language': 'am',
              'completed_chapters': {1, 3},
            },
            {
              'book_slug': 'book-b',
              'language': 'en',
              'completed_chapters': {1},
            },
          ],
          history: [
            {
              'book_slug': 'book-a',
              'chapter_id': 1,
              'language': 'en',
              'completed_at': '2026-12-31T10:00:00Z',
            },
            {
              'book_slug': 'book-a',
              'chapter_id': 1,
              'language': 'am',
              'completed_at': '2026-12-31T11:00:00Z',
            },
          ],
          durations: [
            {
              'book_slug': 'book-a',
              'chapter_id': 1,
              'language': 'am',
              'reading_seconds': 120,
            },
            {
              'book_slug': 'book-b',
              'chapter_id': 1,
              'language': 'en',
              'reading_seconds': 300,
            },
          ],
          books: [
            {
              'slug': 'book-a',
              'languages': ['en', 'am'],
              'manifest': {
                'chapters': [
                  {'id': 2, 'language': 'am', 'reading_seconds': 240},
                ],
              },
            },
            {
              'slug': 'book-b',
              'languages': ['en'],
              'manifest': {'chapters': []},
            },
          ],
        ),
      );

      final stats = await repository.fetchLocal('account-1', 'am');

      expect(stats.isLocal, isTrue);
      expect(stats.completedChapters, 4);
      expect(stats.estimatedReadingSeconds, 660);
      expect(stats.chaptersWithoutDuration, 1);
      expect(stats.chaptersWithoutCompletionDate, 3);
      expect(stats.completionDates, [
        DateTime.parse('2026-12-31T11:00:00Z').toLocal(),
      ]);
    },
  );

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

class _FakeReadingStatsStore implements ReadingStatsStore {
  _FakeReadingStatsStore({
    this.progress = const [],
    this.history = const [],
    this.durations = const [],
    this.books = const [],
  });

  final List<Map<String, dynamic>> progress;
  final List<Map<String, dynamic>> history;
  final List<Map<String, dynamic>> durations;
  final List<Map<String, dynamic>> books;

  @override
  Future<List<Map<String, dynamic>>> getReadingProgressForStats(
    String accountId,
  ) async => progress;

  @override
  Future<List<Map<String, dynamic>>> getReadingCompletionHistoryForStats(
    String accountId,
  ) async => history;

  @override
  Future<List<Map<String, dynamic>>> getCachedChapterDurationsForStats(
    String accountId,
  ) async => durations;

  @override
  Future<List<Map<String, dynamic>>> getCachedBooksForStats(
    String accountId,
  ) async => books;
}
