import 'dart:async';

import 'package:material_ui/material_ui.dart';

import 'app/nebab_app.dart';
import 'core/analytics/mobile_usage_tracker.dart';
import 'core/api/mobile_api_client.dart';
import 'core/auth/session_store.dart';
import 'core/storage/local_database.dart';
import 'core/books/chapter_edit_service.dart';
import 'features/upload/pdf_upload_service.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();

  final database = await LocalDatabase.open();
  final sessionStore = SessionStore();
  final api = MobileApiClient(
    baseUrl: const String.fromEnvironment('API_BASE_URL'),
    sessionStore: sessionStore,
  );
  final usageTracker = MobileUsageTracker(api: api);

  runApp(
    NebabApp(
      api: api,
      database: database,
      sessionStore: sessionStore,
      uploadService: PdfUploadService(api: api, database: database),
      chapterEditService: ChapterEditService(api: api, database: database),
    ),
  );
  unawaited(usageTracker.recordLaunch());
}
