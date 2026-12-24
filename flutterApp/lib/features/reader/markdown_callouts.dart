import 'package:material_ui/material_ui.dart';

class MarkdownContentBlock {
  const MarkdownContentBlock.text(this.markdown) : calloutType = null;

  const MarkdownContentBlock.callout(this.calloutType, this.markdown);

  final String? calloutType;
  final String markdown;
}

List<MarkdownContentBlock> splitMarkdownCallouts(String markdown) {
  final lines = markdown.split('\n');
  final blocks = <MarkdownContentBlock>[];
  final normalLines = <String>[];
  final fencePattern = RegExp(r'^ {0,3}(`{3,}|~{3,})');
  final calloutPattern = RegExp(
    r'^ {0,3}(?:>[ \t]*)?\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\](?:[+-])?(?:[ \t]+(.*))?[ \t]*$',
    caseSensitive: false,
  );
  final quotePattern = RegExp(r'^ {0,3}>[ \t]?(.*)$');
  var fenceCharacter = '';
  var fenceLength = 0;

  void flushNormalLines() {
    if (normalLines.any((line) => line.trim().isNotEmpty)) {
      blocks.add(MarkdownContentBlock.text(normalLines.join('\n')));
    }
    normalLines.clear();
  }

  for (var index = 0; index < lines.length; index++) {
    final line = lines[index];
    final fence = fencePattern.firstMatch(line);
    if (fence != null) {
      final marker = fence.group(1)!;
      if (fenceCharacter.isEmpty) {
        fenceCharacter = marker[0];
        fenceLength = marker.length;
      } else if (marker[0] == fenceCharacter && marker.length >= fenceLength) {
        fenceCharacter = '';
        fenceLength = 0;
      }
      normalLines.add(line);
      continue;
    }
    if (fenceCharacter.isNotEmpty) {
      normalLines.add(line);
      continue;
    }

    final heading = calloutPattern.firstMatch(line);
    if (heading == null) {
      normalLines.add(line);
      continue;
    }

    flushNormalLines();
    final bodyLines = <String>[];
    final inlineBody = heading.group(2)?.trimRight() ?? '';
    if (inlineBody.isNotEmpty) bodyLines.add(inlineBody);

    var next = index + 1;
    while (next < lines.length) {
      if (calloutPattern.hasMatch(lines[next])) break;
      final quote = quotePattern.firstMatch(lines[next]);
      if (quote != null) {
        bodyLines.add(quote.group(1)!);
        next++;
        continue;
      }
      if (lines[next].trim().isEmpty &&
          next + 1 < lines.length &&
          quotePattern.hasMatch(lines[next + 1])) {
        bodyLines.add('');
        next++;
        continue;
      }
      break;
    }

    blocks.add(
      MarkdownContentBlock.callout(
        heading.group(1)!.toUpperCase(),
        bodyLines.join('\n').trim(),
      ),
    );
    index = next - 1;
  }

  flushNormalLines();
  return blocks;
}

class MarkdownCalloutCard extends StatelessWidget {
  const MarkdownCalloutCard({required this.type, this.child, super.key});

  final String type;
  final Widget? child;

  @override
  Widget build(BuildContext context) {
    final colors = Theme.of(context).colorScheme;
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final (icon, accent) = switch (type.toUpperCase()) {
      'TIP' => (Icons.lightbulb_outline, colors.tertiary),
      'IMPORTANT' => (Icons.priority_high_rounded, colors.secondary),
      'WARNING' => (Icons.warning_amber_rounded, Colors.orange.shade700),
      'CAUTION' => (Icons.dangerous_outlined, colors.error),
      _ => (Icons.info_outline_rounded, colors.primary),
    };
    final background = Color.alphaBlend(
      accent.withValues(alpha: isDark ? 0.15 : 0.07),
      colors.surface,
    );

    return Container(
      margin: const EdgeInsets.symmetric(vertical: 10),
      decoration: BoxDecoration(
        color: background,
        border: Border.all(color: accent.withValues(alpha: 0.22)),
        borderRadius: BorderRadius.circular(10),
      ),
      child: ClipRRect(
        borderRadius: BorderRadius.circular(9),
        child: IntrinsicHeight(
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Container(width: 4, color: accent),
              Expanded(
                child: Padding(
                  padding: const EdgeInsets.fromLTRB(12, 12, 14, 12),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      Row(
                        children: [
                          Icon(icon, size: 19, color: accent),
                          const SizedBox(width: 8),
                          Text(
                            type.toUpperCase(),
                            style: Theme.of(context).textTheme.labelLarge
                                ?.copyWith(
                                  color: accent,
                                  fontWeight: FontWeight.w800,
                                  letterSpacing: 0.6,
                                ),
                          ),
                        ],
                      ),
                      if (child != null) ...[const SizedBox(height: 6), child!],
                    ],
                  ),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
