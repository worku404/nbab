import 'package:material_ui/material_ui.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:nebab_mobile/features/reader/markdown_callouts.dart';

void main() {
  test(
    'splits supported blockquote callouts and preserves their Markdown body',
    () {
      final blocks = splitMarkdownCallouts('''
Before the callouts.

> [!NOTE]
> Note text with **emphasis**.
> A second line.

> [!TIP] An inline tip.
> More tip text.

> [!IMPORTANT]
> Important text.

> [!WARNING]
> Warning text.

> [!CAUTION]
> Caution text.

After the callouts.
''');

      final callouts = blocks
          .where((block) => block.calloutType != null)
          .toList();
      expect(callouts.map((block) => block.calloutType).toList(), [
        'NOTE',
        'TIP',
        'IMPORTANT',
        'WARNING',
        'CAUTION',
      ]);
      expect(
        callouts.first.markdown,
        'Note text with **emphasis**.\nA second line.',
      );
      expect(callouts[1].markdown, 'An inline tip.\nMore tip text.');
      expect(blocks.first.markdown, contains('Before the callouts.'));
      expect(blocks.last.markdown, contains('After the callouts.'));
    },
  );

  test('does not parse callout syntax inside fenced code blocks', () {
    final blocks = splitMarkdownCallouts('''
```markdown
> [!NOTE]
> This is an example.
```
''');

    expect(blocks, hasLength(1));
    expect(blocks.single.calloutType, isNull);
    expect(blocks.single.markdown, contains('[!NOTE]'));
  });

  test('splits adjacent callouts and removes OCR sidecars outside code', () {
    final blocks = splitMarkdownCallouts('''
> [!TIP] Practical advice.
> Keep this short.
> [!note]+ More context.
> This is the note body.
> *OCR (conf 61.6):* ee / eee / ee / ce

```markdown
> *OCR (conf 61.6):* keep this code example
> [!WARNING]
```

> ```markdown
> *OCR (conf 61.6):* keep quoted code example
> [!CAUTION]
> ```
''');
    final callouts = blocks
        .where((block) => block.calloutType != null)
        .toList();
    final normalMarkdown = blocks
        .where((block) => block.calloutType == null)
        .map((block) => block.markdown)
        .join(' ');

    expect(callouts.map((block) => block.calloutType).toList(), ['TIP', 'NOTE']);
    expect(callouts[0].markdown, contains('Practical advice.'));
    expect(callouts[0].markdown, contains('Keep this short.'));
    expect(callouts[1].markdown, 'This is the note body.');
    expect(normalMarkdown, isNot(contains('ee / eee / ee / ce')));
    expect(normalMarkdown, contains('OCR (conf 61.6):* keep this code example'));
    expect(normalMarkdown, contains('[!WARNING]'));
    expect(
      normalMarkdown,
      contains('OCR (conf 61.6):* keep quoted code example'),
    );
    expect(normalMarkdown, contains('[!CAUTION]'));
  });

  testWidgets('callout card styles warning and caution labels', (tester) async {
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: Column(
            children: const [
              MarkdownCalloutCard(type: 'WARNING'),
              MarkdownCalloutCard(type: 'CAUTION'),
            ],
          ),
        ),
      ),
    );

    expect(find.text('WARNING'), findsOneWidget);
    expect(find.text('CAUTION'), findsOneWidget);
    expect(find.byIcon(Icons.warning_amber_rounded), findsOneWidget);
    expect(find.byIcon(Icons.dangerous_outlined), findsOneWidget);
  });
}
