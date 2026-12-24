import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:nebab_mobile/app/app_theme.dart';
import 'package:nebab_mobile/features/library/platform_widgets.dart';

void main() {
  testWidgets('account name is truncated consistently in header and menu', (
    tester,
  ) async {
    const username = 'veryveryverylongusername';
    const shortenedUsername = 'veryv...';
    await tester.binding.setSurfaceSize(const Size(800, 600));
    addTearDown(() => tester.binding.setSurfaceSize(null));

    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.light,
        home: Scaffold(
          body: PlatformHeader(
            language: 'en',
            onLanguageChanged: (_) {},
            isDark: false,
            onThemeChanged: () {},
            accountName: username,
            onSignIn: () {},
            onSignOut: () {},
          ),
        ),
      ),
    );

    expect(find.text(shortenedUsername), findsOneWidget);
    expect(find.text(username), findsNothing);

    await tester.tap(find.text(shortenedUsername));
    await tester.pumpAndSettle();

    expect(find.text(shortenedUsername), findsNWidgets(2));
    expect(find.text(username), findsNothing);
  });
}
