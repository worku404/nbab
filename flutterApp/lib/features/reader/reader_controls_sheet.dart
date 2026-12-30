import 'package:flutter/material.dart';

import '../../app/app_theme.dart';

enum _ControlPage { page, fonts, size }

const readerThemeIds = [
  'light',
  'dark',
  'twilight',
  'aurora',
  'ember',
  'camellia',
  'midnight',
];

const readerProThemeIds = ['aurora', 'ember', 'camellia', 'midnight'];
const readerFontSizePercents = ['86%', '93%', '100%', '109%', '119%'];
const readerFontScaleValues = [0.86, 0.93, 1.0, 1.09, 1.19];
const readerFontSizeRemValues = [0.98, 1.06, 1.14, 1.24, 1.36];

class ReaderControlsSheet extends StatefulWidget {
  const ReaderControlsSheet({
    super.key,
    required this.language,
    required this.theme,
    required this.fontSizeIndex,
    required this.useSans,
    required this.focusMode,
    required this.isPro,
    required this.isCheckingPro,
    required this.proCheckError,
    required this.onThemeSelected,
    required this.onFontSizeSelected,
    required this.onFontSelected,
    required this.onFocusModeSelected,
    required this.onExplorePro,
    required this.onReset,
  });

  final String language;
  final String theme;
  final int fontSizeIndex;
  final bool useSans;
  final bool focusMode;
  final bool isPro;
  final bool isCheckingPro;
  final String? proCheckError;
  final ValueChanged<String> onThemeSelected;
  final ValueChanged<int> onFontSizeSelected;
  final ValueChanged<bool> onFontSelected;
  final ValueChanged<bool> onFocusModeSelected;
  final VoidCallback onExplorePro;
  final VoidCallback onReset;

  @override
  State<ReaderControlsSheet> createState() => _ReaderControlsSheetState();
}

class _ReaderControlsSheetState extends State<ReaderControlsSheet> {
  _ControlPage _page = _ControlPage.page;
  bool _proRedirectStarted = false;

  String _text(String en, String am) => localized(widget.language, en, am);

  void _requestPro() {
    if (widget.isCheckingPro) return;
    if (widget.proCheckError != null) {
      widget.onExplorePro();
      return;
    }
    if (_proRedirectStarted) return;
    _proRedirectStarted = true;
    widget.onExplorePro();
  }

  @override
  Widget build(BuildContext context) {
    final palette = ReaderThemes.of(widget.theme);
    final screen = MediaQuery.sizeOf(context);
    return Align(
      alignment: Alignment.bottomCenter,
      child: FractionallySizedBox(
        widthFactor: screen.width < 600 ? 1 : 0.88,
        child: ConstrainedBox(
          constraints: BoxConstraints(
            maxWidth: 760,
            minHeight: screen.height * 0.68,
            maxHeight: screen.height * 0.92,
          ),
          child: DecoratedBox(
            decoration: BoxDecoration(
              color: palette.raised,
              borderRadius: const BorderRadius.vertical(
                top: Radius.circular(20),
              ),
              boxShadow: [
                BoxShadow(
                  color: Colors.black.withValues(alpha: 0.24),
                  blurRadius: 24,
                  offset: const Offset(0, -6),
                ),
              ],
            ),
            child: SafeArea(
              top: false,
              child: Padding(
                padding: const EdgeInsets.fromLTRB(14, 7, 14, 6),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Container(
                      width: 34,
                      height: 3,
                      decoration: BoxDecoration(
                        color: palette.inkFaint,
                        borderRadius: BorderRadius.circular(99),
                      ),
                    ),
                    const SizedBox(height: 6),
                    Row(
                      children: [
                        Expanded(
                          child: Text(
                            _text('Reading controls', 'የንባብ ቅንብሮች'),
                            style: Theme.of(context).textTheme.titleMedium
                                ?.copyWith(
                                  color: palette.heading,
                                  fontWeight: FontWeight.w800,
                                ),
                          ),
                        ),
                        IconButton(
                          visualDensity: VisualDensity.compact,
                          tooltip: _text('Close', 'ዝጋ'),
                          onPressed: () => Navigator.of(context).pop(),
                          icon: const Icon(Icons.close_rounded),
                        ),
                      ],
                    ),
                    if (widget.isCheckingPro)
                      const LinearProgressIndicator(minHeight: 2)
                    else if (widget.proCheckError != null)
                      Align(
                        alignment: Alignment.centerLeft,
                        child: Row(
                          children: [
                            Expanded(
                              child: Text(
                                widget.proCheckError!,
                                style: TextStyle(
                                  color: palette.ink,
                                  fontSize: 12,
                                ),
                              ),
                            ),
                            IconButton(
                              visualDensity: VisualDensity.compact,
                              tooltip: _text('Retry', 'እንደገና'),
                              onPressed: widget.onExplorePro,
                              icon: const Icon(Icons.refresh_rounded, size: 17),
                            ),
                          ],
                        ),
                      ),
                    _buildTabs(palette),
                    const SizedBox(height: 8),
                    Flexible(
                      child: SingleChildScrollView(
                        key: ValueKey(_page),
                        child: switch (_page) {
                          _ControlPage.page => _buildPagePanel(palette),
                          _ControlPage.fonts => _buildFontsPanel(palette),
                          _ControlPage.size => _buildSizePanel(palette),
                        },
                      ),
                    ),
                    Align(
                      alignment: Alignment.centerRight,
                      child: IconButton(
                        visualDensity: VisualDensity.compact,
                        tooltip: _text('Reset reading controls', 'ቅንብሮችን መልስ'),
                        onPressed: widget.onReset,
                        icon: const Icon(Icons.refresh_rounded),
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildTabs(ReaderPalette palette) {
    const choices = <_ControlPage, (String, String, IconData)>{
      _ControlPage.page: ('Page', 'ገጽ', Icons.auto_stories_outlined),
      _ControlPage.fonts: ('Fonts', 'ፊደል', Icons.text_fields_rounded),
      _ControlPage.size: ('Size', 'መጠን', Icons.format_size_rounded),
    };
    return SegmentedButton<_ControlPage>(
      segments: [
        for (final entry in choices.entries)
          ButtonSegment(
            value: entry.key,
            icon: Icon(entry.value.$3, size: 15),
            label: Text(
              _text(entry.value.$1, entry.value.$2),
              style: const TextStyle(fontSize: 12),
            ),
          ),
      ],
      selected: {_page},
      showSelectedIcon: false,
      onSelectionChanged: (selected) => setState(() => _page = selected.first),
      style: ButtonStyle(
        visualDensity: VisualDensity.compact,
        foregroundColor: WidgetStatePropertyAll(palette.heading),
      ),
    );
  }

  Widget _buildPagePanel(ReaderPalette palette) => Column(
    crossAxisAlignment: CrossAxisAlignment.stretch,
    children: [
      _sectionLabel(_text('Page theme', 'የገጽ ገጽታ'), palette),
      const SizedBox(height: 5),
      SizedBox(
        height: 284,
        child: ListView.separated(
          scrollDirection: Axis.horizontal,
          itemCount: readerThemeIds.length,
          separatorBuilder: (_, _) => const SizedBox(width: 8),
          itemBuilder: (context, index) {
            final theme = readerThemeIds[index];
            return _ThemeChoice(
              width: MediaQuery.sizeOf(context).width < 600 ? 260 : 270,
              label: _themeLabel(theme),
              palette: ReaderThemes.of(theme),
              selected: theme == widget.theme,
              isLocked: readerProThemeIds.contains(theme) && !widget.isPro,
              isProTheme: readerProThemeIds.contains(theme),
              onTap: readerProThemeIds.contains(theme) && !widget.isPro
                  ? _requestPro
                  : () => widget.onThemeSelected(theme),
            );
          },
        ),
      ),
      const SizedBox(height: 7),
      Material(
        color: widget.focusMode
            ? palette.accent.withValues(alpha: 0.14)
            : palette.paper,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(10),
          side: BorderSide(
            color: widget.focusMode ? palette.accent : palette.rule,
            width: widget.focusMode ? 1.5 : 1,
          ),
        ),
        child: InkWell(
          borderRadius: BorderRadius.circular(10),
          onTap: widget.isPro
              ? () => widget.onFocusModeSelected(!widget.focusMode)
              : _requestPro,
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 11, vertical: 6),
            child: Row(
              children: [
                Icon(
                  widget.focusMode
                      ? Icons.fullscreen_exit_rounded
                      : Icons.center_focus_strong_rounded,
                  color: widget.focusMode ? palette.accent : palette.heading,
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    _text('Focus mode', 'የትኩረት ሁኔታ'),
                    style: TextStyle(
                      color:
                          widget.focusMode ? palette.accent : palette.heading,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ),
                if (!widget.isPro)
                  const _ProBadge()
                else
                  Container(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 12,
                      vertical: 5,
                    ),
                    decoration: BoxDecoration(
                      color: widget.focusMode
                          ? palette.accent
                          : Colors.transparent,
                      border: Border.all(
                        color: widget.focusMode
                            ? palette.accent
                            : palette.ruleStrong,
                      ),
                      borderRadius: BorderRadius.circular(999),
                    ),
                    child: Text(
                      widget.focusMode
                          ? _text('Turn off', 'አጥፋ')
                          : _text('Turn on', 'አብራ'),
                      style: TextStyle(
                        color: widget.focusMode
                            ? palette.raised
                            : palette.heading,
                        fontSize: 12,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                  ),
              ],
            ),
          ),
        ),
      ),
    ],
  );

  Widget _buildFontsPanel(ReaderPalette palette) => Column(
    crossAxisAlignment: CrossAxisAlignment.stretch,
    children: [
      _sectionLabel(_text('Typeface', 'የፊደል ቅርጽ'), palette),
      SizedBox(
        height: 145,
        child: ListView(
          scrollDirection: Axis.horizontal,
          children: [
            _FontChoice(
              width: 225,
              title: _text('Serif', 'ሰሪፍ'),
              sampleFamily: 'serif',
              selected: !widget.useSans,
              locked: false,
              palette: palette,
              onTap: () => widget.onFontSelected(false),
            ),
            const SizedBox(width: 8),
            _FontChoice(
              width: 225,
              title: _text('Sans-serif', 'ሳንስ-ሰሪፍ'),
              sampleFamily: 'sans-serif',
              selected: widget.useSans,
              locked: !widget.isPro,
              palette: palette,
              onTap: widget.isPro
                  ? () => widget.onFontSelected(true)
                  : _requestPro,
            ),
          ],
        ),
      ),
    ],
  );

  Widget _buildSizePanel(ReaderPalette palette) {
    final index = widget.fontSizeIndex
        .clamp(0, readerFontSizePercents.length - 1)
        .toInt();
    final scale = readerFontScaleValues[index];
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        SizedBox(
          height: 142,
          child: Row(
            mainAxisAlignment: MainAxisAlignment.center,
            crossAxisAlignment: CrossAxisAlignment.center,
            children: [
              Text(
                'Aa',
                style: TextStyle(
                  color: palette.heading,
                  fontFamily: widget.useSans ? 'sans-serif' : 'serif',
                  fontSize: 42 * scale,
                  fontWeight: FontWeight.w700,
                ),
              ),
              const SizedBox(width: 16),
              Text(
                readerFontSizePercents[index],
                style: TextStyle(
                  color: palette.heading,
                  fontSize: 20,
                  fontWeight: FontWeight.w800,
                ),
              ),
            ],
          ),
        ),
        _sectionLabel(_text('Text size', 'የጽሑፍ መጠን'), palette, pro: true),
        Slider(
          value: index.toDouble(),
          min: 0,
          max: (readerFontSizePercents.length - 1).toDouble(),
          divisions: readerFontSizePercents.length - 1,
          label: readerFontSizePercents[index],
          activeColor: palette.accent,
          inactiveColor: palette.ruleStrong,
          onChanged: (value) {
            final nextIndex = value.round();
            if (!widget.isPro && nextIndex != 2) {
              _requestPro();
              return;
            }
            widget.onFontSizeSelected(nextIndex);
          },
        ),
        Row(
          mainAxisAlignment: MainAxisAlignment.spaceBetween,
          children: [
            for (final percent in readerFontSizePercents)
              Text(
                percent,
                style: TextStyle(
                  color: palette.inkSoft,
                  fontSize: 11,
                  fontWeight: FontWeight.w700,
                ),
              ),
          ],
        ),
      ],
    );
  }

  Widget _sectionLabel(
    String label,
    ReaderPalette palette, {
    bool pro = false,
  }) => Row(
    children: [
      Text(
        label,
        style: TextStyle(
          color: palette.heading,
          fontSize: 13,
          fontWeight: pro ? FontWeight.w900 : FontWeight.w800,
        ),
      ),
      if (pro) ...[const SizedBox(width: 6), const _ProBadge()],
    ],
  );

  String _themeLabel(String id) => switch (id) {
    'light' => _text('Linen', 'ሊነን'),
    'dark' => _text('Ink', 'ቀለም'),
    'twilight' => _text('Twilight', 'ትዋላይት'),
    'aurora' => _text('Aurora', 'አውሮራ'),
    'ember' => _text('Ember', 'እምበር'),
    'camellia' => _text('Camellia', 'ካሜሊያ'),
    _ => _text('Midnight', 'ሚድናይት'),
  };
}

class _ProBadge extends StatelessWidget {
  const _ProBadge();

  @override
  Widget build(BuildContext context) => const Text(
    'Pro',
    style: TextStyle(
      color: Color(0xFFE4B85C),
      fontSize: 11,
      fontWeight: FontWeight.w800,
    ),
  );
}

class _ThemeChoice extends StatelessWidget {
  const _ThemeChoice({
    required this.width,
    required this.label,
    required this.palette,
    required this.selected,
    required this.isLocked,
    required this.isProTheme,
    required this.onTap,
  });

  final double width;
  final String label;
  final ReaderPalette palette;
  final bool selected;
  final bool isLocked;
  final bool isProTheme;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) => SizedBox(
    width: width,
    child: Material(
      color: palette.raised,
      borderRadius: BorderRadius.circular(11),
      child: InkWell(
        borderRadius: BorderRadius.circular(11),
        onTap: onTap,
        child: Container(
          padding: const EdgeInsets.all(7),
          decoration: BoxDecoration(
            border: Border.all(
              color: selected ? palette.accent : palette.rule,
              width: selected ? 2 : 1,
            ),
            borderRadius: BorderRadius.circular(11),
          ),
          child: Column(
            children: [
              Expanded(
                child: Container(
                  width: double.infinity,
                  padding: const EdgeInsets.all(12),
                  decoration: BoxDecoration(
                    color: palette.paper,
                    borderRadius: BorderRadius.circular(7),
                  ),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    mainAxisAlignment: MainAxisAlignment.center,
                    children: [
                      Text(
                        'Aa',
                        style: TextStyle(
                          color: palette.heading,
                          fontFamily: 'serif',
                          fontSize: 32,
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                      Text(
                        'Quiet reading',
                        style: TextStyle(
                          color: palette.ink,
                          fontFamily: 'serif',
                          fontSize: 13,
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                    ],
                  ),
                ),
              ),
              const SizedBox(height: 5),
              Row(
                mainAxisAlignment: MainAxisAlignment.center,
                children: [
                  Flexible(
                    child: Text(
                      label,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                        color: palette.heading,
                        fontSize: 12,
                        fontWeight: FontWeight.w800,
                      ),
                    ),
                  ),
                  if (isProTheme) ...[
                    const SizedBox(width: 7),
                    const _ProBadge(),
                  ],
                  if (!isLocked && selected) ...[
                    const SizedBox(width: 5),
                    Icon(Icons.check_circle, size: 15, color: palette.accent),
                  ],
                ],
              ),
            ],
          ),
        ),
      ),
    ),
  );
}

class _FontChoice extends StatelessWidget {
  const _FontChoice({
    required this.width,
    required this.title,
    required this.sampleFamily,
    required this.selected,
    required this.locked,
    required this.palette,
    required this.onTap,
  });

  final double width;
  final String title;
  final String sampleFamily;
  final bool selected;
  final bool locked;
  final ReaderPalette palette;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) => SizedBox(
    width: width,
    child: Material(
      color: palette.paper,
      borderRadius: BorderRadius.circular(11),
      child: InkWell(
        borderRadius: BorderRadius.circular(11),
        onTap: onTap,
        child: Container(
          padding: const EdgeInsets.symmetric(horizontal: 10),
          decoration: BoxDecoration(
            border: Border.all(
              color: selected ? palette.accent : palette.rule,
              width: selected ? 2 : 1,
            ),
            borderRadius: BorderRadius.circular(11),
          ),
          child: Row(
            children: [
              Text(
                'Aa',
                style: TextStyle(
                  color: palette.heading,
                  fontFamily: sampleFamily,
                  fontSize: 30,
                  fontWeight: FontWeight.w700,
                ),
              ),
              const SizedBox(width: 9),
              Expanded(
                child: Text(
                  title,
                  style: TextStyle(
                    color: palette.heading,
                    fontWeight: FontWeight.w800,
                  ),
                ),
              ),
              if (locked) const _ProBadge(),
              if (selected) Icon(Icons.check_circle, color: palette.accent),
            ],
          ),
        ),
      ),
    ),
  );
}
