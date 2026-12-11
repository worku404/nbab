import 'dart:async';

import 'package:material_ui/material_ui.dart';

import '../core/api/mobile_api_client.dart';
import '../core/auth/session_store.dart';
import '../core/books/chapter_edit_service.dart';
import '../core/storage/local_database.dart';
import '../features/auth/login_screen.dart';
import '../features/library/library_screen.dart';
import '../features/upload/pdf_upload_service.dart';
import 'app_theme.dart';

class NebabApp extends StatefulWidget {
  const NebabApp({
    required this.api,
    required this.database,
    required this.sessionStore,
    required this.uploadService,
    required this.chapterEditService,
    super.key,
  });

  final MobileApiClient api;
  final LocalDatabase database;
  final SessionStore sessionStore;
  final PdfUploadService uploadService;
  final ChapterEditService chapterEditService;

  @override
  State<NebabApp> createState() => _NebabAppState();
}

class _NebabAppState extends State<NebabApp> with WidgetsBindingObserver {
  final _navigatorKey = GlobalKey<NavigatorState>();
  String? _username;
  String _language = 'am';
  ThemeMode _themeMode = ThemeMode.light;
  bool _sessionLoaded = false;
  bool _appResumed = true;
  Timer? _uploadSyncTimer;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _uploadSyncTimer = Timer.periodic(const Duration(seconds: 25), (_) {
      final username = _username;
      if (username != null) unawaited(_syncUploads(username));
    });
    _loadPreferencesAndSession();
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _uploadSyncTimer?.cancel();
    widget.api.close();
    unawaited(widget.database.close());
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    _appResumed = state == AppLifecycleState.resumed;
    final username = _username;
    if (_appResumed && username != null) unawaited(_syncUploads(username));
  }

  Future<void> _loadPreferencesAndSession() async {
    final values = await Future.wait([
      widget.database.getSetting('language'),
      widget.database.getSetting('theme_mode'),
      widget.sessionStore.readUsername(),
    ]);
    final language = values[0] == 'en' ? 'en' : 'am';
    final themeMode = values[1] == 'dark' ? ThemeMode.dark : ThemeMode.light;
    final username = values[2];
    if (!mounted) return;
    setState(() {
      _language = language;
      _themeMode = themeMode;
      _username = username;
      _sessionLoaded = true;
    });
    if (username != null) unawaited(_syncUploads(username));
  }

  Future<void> _setLanguage(String language) async {
    if (language == _language) return;
    setState(() => _language = language);
    await widget.database.saveSetting('language', language);
  }

  Future<void> _toggleTheme() async {
    final next = _themeMode == ThemeMode.dark ? ThemeMode.light : ThemeMode.dark;
    setState(() => _themeMode = next);
    await widget.database.saveSetting(
      'theme_mode',
      next == ThemeMode.dark ? 'dark' : 'light',
    );
  }

  Future<void> _openLogin() async {
    await _navigatorKey.currentState?.push<void>(
      MaterialPageRoute<void>(
        builder: (_) => LoginScreen(
          api: widget.api,
          onAuthenticated: _onAuthenticated,
        ),
      ),
    );
  }

  void _onAuthenticated(String username) {
    setState(() => _username = username);
    unawaited(_syncUploads(username));
  }

  Future<void> _syncUploads(String accountId) async {
    if (!_appResumed || !widget.api.isConfigured || _username != accountId) {
      return;
    }
    await widget.uploadService.sync(accountId);
  }

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      navigatorKey: _navigatorKey,
      title: 'Nebab',
      debugShowCheckedModeBanner: false,
      theme: AppTheme.light,
      darkTheme: AppTheme.dark,
      themeMode: _themeMode,
      builder: (context, child) {
        // flutter_markdown_plus 1.x still reads Material state from the SDK.
        // Keep the legacy theme bridge at this dependency boundary.
        // ignore: deprecated_member_use
        return MaterialUiCompatibilityBridge(child: child!);
      },
      home: !_sessionLoaded
          ? const Scaffold(body: Center(child: CircularProgressIndicator()))
          : LibraryScreen(
              api: widget.api,
              database: widget.database,
              accountId: _username ?? 'guest',
              username: _username,
              uploadService: widget.uploadService,
              chapterEditService: widget.chapterEditService,
              language: _language,
              isDark: _themeMode == ThemeMode.dark,
              onLanguageChanged: _setLanguage,
              onThemeChanged: _toggleTheme,
              onSignIn: _openLogin,
              onLogout: () => setState(() => _username = null),
            ),
    );
  }
}
