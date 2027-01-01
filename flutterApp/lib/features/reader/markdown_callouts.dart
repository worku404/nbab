import 'package:material_ui/material_ui.dart';

class MarkdownContentBlock {
  const MarkdownContentBlock.text(this.markdown) : calloutType = null;

  const MarkdownContentBlock.callout(this.calloutType, this.markdown);

  final String? calloutType;
  final String markdown;
}

final _calloutHeadingPattern = RegExp(
  r'^ {0,3}(?:>[ \t]*)?\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]'
  r'(?:[+-])?(?:[ \t]+(.*))?[ \t]*$',
  caseSensitive: false,
);
final _ocrSidecarPattern = RegExp(
  r'^ {0,3}(?:>[ \t]*)+\*{0,2}OCR[ \t]*\([ \t]*conf[ \t]+'
  r'\d+(?:\.\d+)?%?[ \t]*\):\*{0,2}.*$',
  caseSensitive: false,
);
final _fenceOpenPattern = RegExp(r'^ {0,3}(`{3,}|~{3,})');
final _fenceClosePattern = RegExp(r'^ {0,3}(`+|~+)[ \t]*$');
final _quotePattern = RegExp(r'^ {0,3}>[ \t]?(.*)$');

({String character, int length})? _openedFence(String line) {
  final match = _fenceOpenPattern.firstMatch(line);
  if (match == null) return null;
  final marker = match.group(1)!;
  return (character: marker[0], length: marker.length);
}

bool _closesFence(String line, String character, int length) {
  final match = _fenceClosePattern.firstMatch(line);
  if (match == null) return false;
  final marker = match.group(1)!;
  return marker[0] == character && marker.length >= length;
}

String _stripOcrSidecarLines(String markdown) {
  final lines = markdown.split('\n');
  final keptLines = <String>[];
  var fenceCharacter = '';
  var fenceLength = 0;
  var fenceIsQuoted = false;

  for (final line in lines) {
    final quote = _quotePattern.firstMatch(line);
    final fenceLine = quote?.group(1) ?? line;
    if (fenceCharacter.isNotEmpty) {
      final closingLine = fenceIsQuoted ? fenceLine : line;
      if (_closesFence(closingLine, fenceCharacter, fenceLength)) {
        fenceCharacter = '';
        fenceLength = 0;
        fenceIsQuoted = false;
      }
      keptLines.add(line);
      continue;
    }

    final opened = _openedFence(fenceLine);
    if (opened != null) {
      fenceCharacter = opened.character;
      fenceLength = opened.length;
      fenceIsQuoted = quote != null;
      keptLines.add(line);
    } else if (!_ocrSidecarPattern.hasMatch(line)) {
      keptLines.add(line);
    }
  }
  return keptLines.join('\n');
}

List<MarkdownContentBlock> splitMarkdownCallouts(String markdown) {
  final lines = _stripOcrSidecarLines(markdown).split('\n');
  final blocks = <MarkdownContentBlock>[];
  final normalLines = <String>[];
  var fenceCharacter = '';
  var fenceLength = 0;
  var fenceIsQuoted = false;

  void flushNormalLines() {
    if (normalLines.any((line) => line.trim().isNotEmpty)) {
      blocks.add(MarkdownContentBlock.text(normalLines.join('\n')));
    }
    normalLines.clear();
  }

  for (var index = 0; index < lines.length; index++) {
    final line = lines[index];
    final quote = _quotePattern.firstMatch(line);
    final fenceLine = quote?.group(1) ?? line;
    if (fenceCharacter.isNotEmpty) {
      final closingLine = fenceIsQuoted ? fenceLine : line;
      if (_closesFence(closingLine, fenceCharacter, fenceLength)) {
        fenceCharacter = '';
        fenceLength = 0;
        fenceIsQuoted = false;
      }
      normalLines.add(line);
      continue;
    }

    final opened = _openedFence(fenceLine);
    if (opened != null) {
      fenceCharacter = opened.character;
      fenceLength = opened.length;
      fenceIsQuoted = quote != null;
      normalLines.add(line);
      continue;
    }

    final heading = _calloutHeadingPattern.firstMatch(line);
    if (heading == null) {
      normalLines.add(line);
      continue;
    }

    flushNormalLines();
    final bodyLines = <String>[];
    final inlineBody = heading.group(2)?.trimRight() ?? '';
    if (inlineBody.isNotEmpty) bodyLines.add(inlineBody);

    var next = index + 1;
    var bodyFenceCharacter = '';
    var bodyFenceLength = 0;
    while (next < lines.length) {
      final candidate = lines[next];
      final candidateQuote = _quotePattern.firstMatch(candidate);
      if (bodyFenceCharacter.isNotEmpty) {
        if (candidateQuote == null) break;
        final bodyLine = candidateQuote.group(1)!;
        if (_closesFence(bodyLine, bodyFenceCharacter, bodyFenceLength)) {
          bodyFenceCharacter = '';
          bodyFenceLength = 0;
        }
        bodyLines.add(bodyLine);
        next++;
        continue;
      }

      if (_calloutHeadingPattern.hasMatch(candidate)) break;
      if (candidateQuote != null) {
        final bodyLine = candidateQuote.group(1)!;
        final bodyFence = _openedFence(bodyLine);
        if (bodyFence != null) {
          bodyFenceCharacter = bodyFence.character;
          bodyFenceLength = bodyFence.length;
        }
        bodyLines.add(bodyLine);
        next++;
        continue;
      }
      if (candidate.trim().isEmpty &&
          next + 1 < lines.length &&
          _quotePattern.hasMatch(lines[next + 1])) {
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
