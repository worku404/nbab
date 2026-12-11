// ignore_for_file: deprecated_member_use

import 'package:flutter/material.dart' as legacy;
import 'package:flutter_markdown_plus/flutter_markdown_plus.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:nebab_mobile/app/app_theme.dart';
import 'package:nebab_mobile/core/api/mobile_api_client.dart';
import 'package:nebab_mobile/core/auth/session_store.dart';
import 'package:nebab_mobile/features/auth/login_screen.dart';

void main() {
  testWidgets('sign-in validates required credentials locally', (tester) async {
    final api = MobileApiClient(baseUrl: '', sessionStore: SessionStore());
    addTearDown(api.close);
    await tester.binding.setSurfaceSize(const Size(390, 844));
    addTearDown(() => tester.binding.setSurfaceSize(null));

    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.light,
        home: LoginScreen(api: api, onAuthenticated: (_) {}),
      ),
    );

    await tester.tap(find.text('Sign in'));
    await tester.pumpAndSettle();

    expect(find.text('Enter your username.'), findsOneWidget);
    expect(find.text('Enter your password.'), findsOneWidget);
  });

  testWidgets('login screen can switch to account registration', (
    tester,
  ) async {
    final api = MobileApiClient(baseUrl: '', sessionStore: SessionStore());
    addTearDown(api.close);
    await tester.binding.setSurfaceSize(const Size(390, 844));
    addTearDown(() => tester.binding.setSurfaceSize(null));

    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.light,
        home: LoginScreen(api: api, onAuthenticated: (_) {}),
      ),
    );

    await tester.tap(find.text('New here? Create an account'));
    await tester.pumpAndSettle();

    expect(find.text('Create account'), findsOneWidget);
    expect(find.text('Already have an account? Sign in'), findsOneWidget);
  });

  testWidgets('Markdown renders under the Material UI compatibility bridge', (
    tester,
  ) async {
    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.light,
        builder: (context, child) =>
            MaterialUiCompatibilityBridge(child: child!),
        home: Scaffold(
          body: legacy.Material(
            type: legacy.MaterialType.transparency,
            child: MarkdownBody(data: 'Offline **chapter** text.'),
          ),
        ),
      ),
    );

    expect(find.byType(MarkdownBody), findsOneWidget);
    expect(find.textContaining('Offline'), findsOneWidget);
  });
}
