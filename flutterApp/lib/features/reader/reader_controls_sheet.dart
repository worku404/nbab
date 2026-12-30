import 'dart:async';

import 'package:material_ui/material_ui.dart';
import 'package:flutter_svg/flutter_svg.dart';

import '../../app/app_theme.dart';
import '../library/platform_widgets.dart';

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
const readerFontFamilyIds = ['serif', 'sans', 'editorial', 'humanist'];
const readerProFontFamilyIds = ['sans', 'editorial', 'humanist'];
const readerFontSizePercents = ['86%', '93%', '100%', '109%', '119%'];
const readerFontScaleValues = [0.86, 0.93, 1.0, 1.09, 1.19];
const readerFontSizeRemValues = [0.98, 1.06, 1.14, 1.24, 1.36];

String readerFontFamilyFace(String id) => switch (id) {
  'sans' => 'sans-serif',
  'editorial' => 'serif',
  'humanist' => 'sans-serif-light',
  _ => 'serif',
};

class ReaderControlsSheet extends StatefulWidget {
  const ReaderControlsSheet({
    super.key,
    required this.language,
    required this.theme,
    required this.fontSizeIndex,
    required this.fontFamily,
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
  final String fontFamily;
  final bool focusMode;
  final bool isPro;
  final bool isCheckingPro;
  final String? proCheckError;
  final ValueChanged<String> onThemeSelected;
  final ValueChanged<int> onFontSizeSelected;
  final ValueChanged<String> onFontSelected;
  final ValueChanged<bool> onFocusModeSelected;
  final VoidCallback onExplorePro;
  final VoidCallback onReset;

  @override
  State<ReaderControlsSheet> createState() => _ReaderControlsSheetState();
}

class _ReaderControlsSheetState extends State<ReaderControlsSheet> {
  _ControlPage _page = _ControlPage.page;

  String _text(String en, String am) => localized(widget.language, en, am);

  void _requestPro() {
    if (widget.isCheckingPro) return;
    if (widget.proCheckError != null) {
      widget.onExplorePro();
      return;
    }
    unawaited(
      showNebabProDialog(
        context,
        language: widget.language,
        onOpenPro: widget.onExplorePro,
      ),
    );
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
        height: 240,
        child: ListView.separated(
          scrollDirection: Axis.horizontal,
          itemCount: readerThemeIds.length,
          separatorBuilder: (_, _) => const SizedBox(width: 8),
          itemBuilder: (context, index) {
            final theme = readerThemeIds[index];
            return _ThemeChoice(
              width: MediaQuery.sizeOf(context).width < 600 ? 196 : 216,
              label: _themeLabel(theme),
              kicker: _text('Chapter 1', 'ምዕራፍ 1'),
              headingSample: _text('The Quiet Hour', 'ጸጥታ የሰፈነበት ንባብ'),
              bodySample: _text(
                'Words settle on the page, clear and unhurried.',
                'ቃላት በገጹ ላይ በግልጽ እና በእርጋታ ይቀመጣሉ።',
              ),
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

  Widget _buildFontsPanel(ReaderPalette palette) {
    final fonts = [
      (id: 'serif', title: _text('Serif', 'ሰሪፍ'), pro: false),
      (id: 'sans', title: _text('Sans-serif', 'ሳንስ-ሰሪፍ'), pro: true),
      (id: 'editorial', title: _text('Editorial', 'መጽሐፋዊ'), pro: true),
      (id: 'humanist', title: _text('Humanist', 'ሂውማኒስት'), pro: true),
    ];
    final cardWidth = MediaQuery.sizeOf(context).width < 600 ? 196.0 : 216.0;
    final backgroundAsset = ReaderThemes.backgroundAsset(
      widget.theme,
      landscape: false,
    );
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _sectionLabel(_text('Typeface', 'የፊደል ቅርጽ'), palette),
        const SizedBox(height: 8),
        SizedBox(
          height: 220,
          child: ListView.separated(
            scrollDirection: Axis.horizontal,
            itemCount: fonts.length,
            separatorBuilder: (_, _) => const SizedBox(width: 12),
            itemBuilder: (context, index) {
              final item = fonts[index];
              return _FontChoice(
                width: cardWidth,
                title: item.title,
                headingSample: _text('The Quiet Hour', 'ጸጥታ የሰፈነበት ንባብ'),
                bodySample: _text(
                  'Words settle on the page, clear and unhurried.',
                  'ቃላት በገጹ ላይ በግልጽ እና በእርጋታ ይቀመጣሉ።',
                ),
                sampleFamily: readerFontFamilyFace(item.id),
                backgroundAsset: backgroundAsset,
                selected: widget.fontFamily == item.id,
                locked: item.pro && !widget.isPro,
                palette: palette,
                onTap: item.pro && !widget.isPro
                    ? _requestPro
                    : () => widget.onFontSelected(item.id),
              );
            },
          ),
        ),
      ],
    );
  }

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
                  fontFamily: readerFontFamilyFace(widget.fontFamily),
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
    required this.kicker,
    required this.headingSample,
    required this.bodySample,
    required this.palette,
    required this.selected,
    required this.isLocked,
    required this.isProTheme,
    required this.onTap,
  });

  final double width;
  final String label;
  final String kicker;
  final String headingSample;
  final String bodySample;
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
      borderRadius: BorderRadius.circular(14),
      child: InkWell(
        borderRadius: BorderRadius.circular(14),
        onTap: onTap,
        child: Container(
          padding: const EdgeInsets.all(6),
          decoration: BoxDecoration(
            border: Border.all(
              color: selected ? palette.accent : palette.rule,
              width: selected ? 2 : 1,
            ),
            borderRadius: BorderRadius.circular(14),
          ),
          child: Column(
            children: [
              Expanded(
                child: Container(
                  width: double.infinity,
                  padding: const EdgeInsets.all(14),
                  decoration: BoxDecoration(
                    color: palette.paper,
                    border: Border.all(color: palette.rule),
                    borderRadius: BorderRadius.circular(8),
                  ),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        kicker,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(
                          color: palette.accent,
                          fontSize: 11,
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                      const SizedBox(height: 6),
                      Text(
                        headingSample,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(
                          color: palette.heading,
                          fontFamily: 'serif',
                          fontSize: 16,
                          fontWeight: FontWeight.w600,
                          height: 1.25,
                        ),
                      ),
                      const SizedBox(height: 8),
                      Container(
                        width: 28,
                        height: 1,
                        color: palette.rule,
                      ),
                      const SizedBox(height: 8),
                      Expanded(
                        child: Text(
                          bodySample,
                          maxLines: 3,
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(
                            color: palette.ink,
                            fontFamily: 'serif',
                            fontSize: 12,
                            height: 1.45,
                          ),
                        ),
                      ),
                      const SizedBox(height: 8),
                      Row(
                        children: [
                          _PaletteDot(color: palette.paper, border: palette.rule),
                          const SizedBox(width: 6),
                          _PaletteDot(color: palette.heading, border: palette.rule),
                          const SizedBox(width: 6),
                          _PaletteDot(color: palette.ink, border: palette.rule),
                          const SizedBox(width: 6),
                          _PaletteDot(color: palette.accent, border: palette.rule),
                        ],
                      ),
                    ],
                  ),
                ),
              ),
              const SizedBox(height: 8),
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
                        fontSize: 13,
                        fontWeight: FontWeight.w500,
                      ),
                    ),
                  ),
                  if (isProTheme) ...[
                    const SizedBox(width: 6),
                    const _ProBadge(),
                  ],
                  if (!isLocked && selected) ...[
                    const SizedBox(width: 6),
                    Icon(Icons.check_circle, size: 15, color: palette.accent),
                  ],
                ],
              ),
              const SizedBox(height: 2),
            ],
          ),
        ),
      ),
    ),
  );
}

class _PaletteDot extends StatelessWidget {
  const _PaletteDot({required this.color, required this.border});

  final Color color;
  final Color border;

  @override
  Widget build(BuildContext context) => Container(
    width: 12,
    height: 12,
    decoration: BoxDecoration(
      color: color,
      shape: BoxShape.circle,
      border: Border.all(color: border),
    ),
  );
}

class _FontChoice extends StatelessWidget {
  const _FontChoice({
    required this.width,
    required this.title,
    required this.headingSample,
    required this.bodySample,
    required this.sampleFamily,
    required this.backgroundAsset,
    required this.selected,
    required this.locked,
    required this.palette,
    required this.onTap,
  });

  final double width;
  final String title;
  final String headingSample;
  final String bodySample;
  final String sampleFamily;
  final String? backgroundAsset;
  final bool selected;
  final bool locked;
  final ReaderPalette palette;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) => SizedBox(
    width: width,
    child: Material(
      color: palette.paper,
      borderRadius: BorderRadius.circular(14),
      clipBehavior: Clip.antiAlias,
      child: InkWell(
        borderRadius: BorderRadius.circular(14),
        onTap: onTap,
        child: Stack(
          fit: StackFit.expand,
          children: [
            if (backgroundAsset != null)
              Positioned.fill(
                child: SvgPicture.asset(backgroundAsset!, fit: BoxFit.cover),
              ),
            Container(
              padding: const EdgeInsets.fromLTRB(16, 18, 16, 14),
              decoration: BoxDecoration(
                border: Border.all(
                  color: selected ? palette.accent : palette.rule,
                  width: selected ? 2 : 1,
                ),
                borderRadius: BorderRadius.circular(14),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      mainAxisAlignment: MainAxisAlignment.center,
                      children: [
                        Text(
                          headingSample,
                          maxLines: 2,
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(
                            color: palette.heading,
                            fontFamily: sampleFamily,
                            fontSize: 17,
                            fontWeight: FontWeight.w600,
                            height: 1.3,
                          ),
                        ),
                        const SizedBox(height: 10),
                        Text(
                          bodySample,
                          maxLines: 3,
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(
                            color: palette.ink,
                            fontFamily: sampleFamily,
                            fontSize: 13.5,
                            height: 1.55,
                          ),
                        ),
                      ],
                    ),
                  ),
                  const SizedBox(height: 14),
                  Row(
                    mainAxisAlignment: MainAxisAlignment.center,
                    children: [
                      Flexible(
                        child: Text(
                          title,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(
                            color: palette.heading,
                            fontSize: 13,
                            fontWeight: FontWeight.w500,
                          ),
                        ),
                      ),
                      if (locked) ...[
                        const SizedBox(width: 6),
                        const _ProBadge(),
                      ],
                      if (!locked && selected) ...[
                        const SizedBox(width: 6),
                        Icon(
                          Icons.check_circle,
                          size: 15,
                          color: palette.accent,
                        ),
                      ],
                    ],
                  ),
                ],
              ),
            ),
          ],
        ),
      ),
    ),
  );
}
