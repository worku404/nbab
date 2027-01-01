import 'dart:async';

import 'package:material_ui/material_ui.dart';

import '../../app/app_theme.dart';
import '../../core/api/api_error_message.dart';
import '../../core/api/mobile_api_client.dart';
import '../../core/stats/reading_stats_repository.dart';
import '../../core/storage/reading_stats_store.dart';

enum _StatsRange { day, week, month }

class StatsScreen extends StatefulWidget {
  const StatsScreen({
    required this.api,
    required this.database,
    required this.accountId,
    required this.language,
    required this.signedIn,
    required this.active,
    required this.onSignIn,
    this.refreshToken = 0,
    super.key,
  });

  final MobileApiClient api;
  final ReadingStatsStore database;
  final String accountId;
  final String language;
  final bool signedIn;
  final bool active;
  final Future<void> Function() onSignIn;
  final int refreshToken;

  @override
  State<StatsScreen> createState() => _StatsScreenState();
}

class _StatsScreenState extends State<StatsScreen> {
  ReadingStats? _stats;
  Object? _error;
  Object? _localError;
  bool _loading = false;
  int _loadGeneration = 0;
  _StatsRange _range = _StatsRange.month;

  @override
  void initState() {
    super.initState();
    if (widget.signedIn && widget.active) unawaited(_load());
  }

  @override
  void didUpdateWidget(covariant StatsScreen oldWidget) {
    super.didUpdateWidget(oldWidget);
    final accountChanged = oldWidget.accountId != widget.accountId;
    final languageChanged = oldWidget.language != widget.language;
    final signedOut = oldWidget.signedIn && !widget.signedIn;
    if (accountChanged || languageChanged || signedOut) {
      _loadGeneration++;
      _stats = null;
      _error = null;
      _localError = null;
      _loading = false;
    }
    final shouldLoad =
        widget.active &&
        widget.signedIn &&
        (!oldWidget.active ||
            accountChanged ||
            languageChanged ||
            oldWidget.signedIn != widget.signedIn ||
            oldWidget.refreshToken != widget.refreshToken);
    if (shouldLoad) unawaited(_load());
  }

  Future<void> _load() async {
    final generation = ++_loadGeneration;
    setState(() {
      _loading = true;
      _error = null;
      _localError = null;
    });
    final repository = ReadingStatsRepository(
      api: widget.api,
      localStore: widget.database,
    );
    ReadingStats? localStats;
    try {
      localStats = await repository.fetchLocal(
        widget.accountId,
        widget.language,
      );
      if (mounted && generation == _loadGeneration) {
        setState(() => _stats = localStats);
      }
    } on Exception catch (error) {
      if (mounted && generation == _loadGeneration) {
        setState(() => _localError = error);
      }
    }
    try {
      final stats = await repository.fetch(widget.language);
      if (mounted && generation == _loadGeneration) {
        setState(() {
          _stats = stats;
          _localError = null;
        });
      }
    } on Exception catch (error) {
      if (mounted && generation == _loadGeneration) {
        setState(() => _error = error);
      }
    } finally {
      if (mounted && generation == _loadGeneration) {
        setState(() => _loading = false);
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    if (!widget.signedIn) return _buildSignInPrompt(context);

    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    return RefreshIndicator(
      onRefresh: _load,
      child: ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.fromLTRB(16, 22, 16, 32),
        children: [
          Text(
            localized(widget.language, 'Reading stats', 'የንባብ ስታቲስቲክስ'),
            style: theme.textTheme.headlineSmall?.copyWith(
              fontWeight: FontWeight.w700,
            ),
          ),
          const SizedBox(height: 6),
          Text(
            localized(
              widget.language,
              'Your completed chapters and estimated reading time.',
              'የተጠናቀቁ ምዕራፎችዎን እና ግምታዊ የንባብ ጊዜዎን ይመልከቱ።',
            ),
            style: theme.textTheme.bodyMedium?.copyWith(
              color: colors.onSurfaceVariant,
            ),
          ),
          const SizedBox(height: 18),
          if (_loading && _stats == null)
            const SizedBox(
              height: 220,
              child: Center(child: CircularProgressIndicator()),
            )
          else if ((_error != null || _localError != null) && _stats == null)
            _buildError(context, _error ?? _localError!)
          else if (_stats != null) ...[
            if (_error != null) ...[
              _buildError(context, _error!),
              const SizedBox(height: 12),
            ],
            if (_stats!.isLocal) ...[
              _buildOfflineNotice(context, _stats!),
              const SizedBox(height: 12),
            ],
            _buildSummary(context, _stats!),
            const SizedBox(height: 14),
            _buildChart(context, _stats!),
          ],
        ],
      ),
    );
  }

  Widget _buildSignInPrompt(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(28),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(Icons.bar_chart_rounded, size: 42, color: colors.primary),
            const SizedBox(height: 14),
            Text(
              localized(
                widget.language,
                'Sign in to see your reading stats',
                'የንባብ ስታቲስቲክስዎን ለማየት ይግቡ',
              ),
              style: theme.textTheme.titleMedium,
              textAlign: TextAlign.center,
            ),
            const SizedBox(height: 16),
            FilledButton(
              onPressed: _signIn,
              child: Text(localized(widget.language, 'Sign in', 'ይግቡ')),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildError(BuildContext context, Object error) {
    final message = error is ApiException && error.statusCode == 401
        ? localized(
            widget.language,
            'Sign in again to load your stats.',
            'ስታቲስቲክስዎን ለማሳየት እንደገና ይግቡ።',
          )
        : friendlyApiError(
            error,
            widget.language,
            hasCachedData: _stats != null,
          );
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(20),
        child: Column(
          children: [
            Text(message, textAlign: TextAlign.center),
            const SizedBox(height: 12),
            if (error is ApiException && error.statusCode == 401)
              FilledButton(
                onPressed: _signIn,
                child: Text(localized(widget.language, 'Sign in', 'ይግቡ')),
              )
            else
              OutlinedButton.icon(
                onPressed: _loading ? null : _load,
                icon: const Icon(Icons.refresh_rounded),
                label: Text(localized(widget.language, 'Try again', 'እንደገና')),
              ),
          ],
        ),
      ),
    );
  }

  Future<void> _signIn() async {
    await widget.onSignIn();
    if (mounted && widget.signedIn && !_loading) await _load();
  }

  Widget _buildOfflineNotice(BuildContext context, ReadingStats stats) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final estimatedChapterCount =
        stats.completedChapters - stats.chaptersWithoutDuration;
    final message = localized(
      widget.language,
      'Offline copy: showing this device’s saved progress. The chart only includes completions with saved dates. Reading-time estimates are available for $estimatedChapterCount of ${stats.completedChapters} completed chapters with cached data.',
      'ከመስመር ውጭ ቅጂ፦ በዚህ መሣሪያ የተቀመጠውን እድገት እያሳየ ነው። ገበታው የተቀመጠ ቀን ያላቸውን ማጠናቀቂያዎች ብቻ ያሳያል። የንባብ ጊዜ ግምት ከ${stats.completedChapters} ምዕራፎች ውስጥ ለ$estimatedChapterCount በተቀመጠ ውሂብ ይገኛል።',
    );
    return Card(
      color: colors.surfaceContainerHighest,
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Icon(Icons.cloud_off_rounded, color: colors.onSurfaceVariant),
            const SizedBox(width: 10),
            Expanded(
              child: Text(
                message,
                style: theme.textTheme.bodySmall?.copyWith(
                  color: colors.onSurfaceVariant,
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildSummary(BuildContext context, ReadingStats stats) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    return Row(
      children: [
        Expanded(
          child: _SummaryCard(
            label: localized(
              widget.language,
              'Chapters completed',
              'የተጠናቀቁ ምዕራፎች',
            ),
            value: '${stats.completedChapters}',
            note: '',
            colors: colors,
            textTheme: theme.textTheme,
          ),
        ),
        const SizedBox(width: 10),
        Expanded(
          child: _SummaryCard(
            label: localized(
              widget.language,
              'Estimated reading time',
              'የተገመተ የንባብ ጊዜ',
            ),
            value: _formatDuration(stats.estimatedReadingSeconds),
            note: localized(
              widget.language,
              'At 200 words/min',
              'በደቂቃ 200 ቃላት',
            ),
            colors: colors,
            textTheme: theme.textTheme,
          ),
        ),
      ],
    );
  }

  Widget _buildChart(BuildContext context, ReadingStats stats) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final buckets = _makeBuckets(stats.completionDates);
    final maxCount = buckets.fold<int>(
      0,
      (maximum, bucket) => bucket.count > maximum ? bucket.count : maximum,
    );

    return Card(
      child: Padding(
        padding: const EdgeInsets.fromLTRB(14, 16, 14, 18),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(
              children: [
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        localized(
                          widget.language,
                          'Chapters completed',
                          'የተጠናቀቁ ምዕራፎች',
                        ),
                        style: theme.textTheme.titleMedium?.copyWith(
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                      const SizedBox(height: 3),
                      Text(
                        _periodLabel(),
                        style: theme.textTheme.bodySmall?.copyWith(
                          color: colors.onSurfaceVariant,
                        ),
                      ),
                    ],
                  ),
                ),
                PopupMenuButton<_StatsRange>(
                  initialValue: _range,
                  tooltip: localized(widget.language, 'Time range', 'የጊዜ ክልል'),
                  onSelected: (range) => setState(() => _range = range),
                  itemBuilder: (context) => [
                    for (final range in _StatsRange.values)
                      PopupMenuItem(
                        value: range,
                        child: Text(_rangeLabel(range)),
                      ),
                  ],
                  child: Container(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 11,
                      vertical: 8,
                    ),
                    decoration: BoxDecoration(
                      color: colors.surfaceContainerHighest,
                      borderRadius: BorderRadius.circular(20),
                    ),
                    child: Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Text(
                          _rangeLabel(_range),
                          style: theme.textTheme.labelMedium,
                        ),
                        const SizedBox(width: 3),
                        const Icon(Icons.keyboard_arrow_down, size: 18),
                      ],
                    ),
                  ),
                ),
              ],
            ),
            const SizedBox(height: 20),
            SizedBox(
              height: 210,
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  for (final bucket in buckets)
                    Expanded(
                      child: Tooltip(
                        message: '${bucket.longLabel}: ${bucket.count}',
                        child: Column(
                          mainAxisAlignment: MainAxisAlignment.end,
                          children: [
                            SizedBox(
                              height: 18,
                              child: FittedBox(
                                child: Text(
                                  bucket.count == 0 ? '' : '${bucket.count}',
                                  style: theme.textTheme.labelSmall?.copyWith(
                                    color: colors.onSurfaceVariant,
                                  ),
                                ),
                              ),
                            ),
                            const SizedBox(height: 4),
                            Expanded(
                              child: Align(
                                alignment: Alignment.bottomCenter,
                                child: AnimatedContainer(
                                  duration: const Duration(milliseconds: 180),
                                  width: _range == _StatsRange.day ? 7 : 22,
                                  height: bucket.count == 0
                                      ? 3
                                      : ((bucket.count / maxCount) * 142)
                                            .clamp(8, 142)
                                            .toDouble(),
                                  decoration: BoxDecoration(
                                    color: bucket.isCurrent
                                        ? colors.tertiary
                                        : colors.primary.withValues(
                                            alpha: 0.68,
                                          ),
                                    borderRadius: const BorderRadius.vertical(
                                      top: Radius.circular(6),
                                    ),
                                  ),
                                ),
                              ),
                            ),
                            const SizedBox(height: 7),
                            SizedBox(
                              height: 20,
                              child: FittedBox(
                                child: Text(
                                  bucket.label,
                                  style: theme.textTheme.labelSmall?.copyWith(
                                    color: colors.onSurfaceVariant,
                                  ),
                                ),
                              ),
                            ),
                          ],
                        ),
                      ),
                    ),
                ],
              ),
            ),
            const SizedBox(height: 14),
            Text(
              localized(
                widget.language,
                'Activity is based on each chapter’s latest completion. Reading time is estimated at 200 words per minute.',
                'እንቅስቃሴው በእያንዳንዱ ምዕራፍ የቅርብ ጊዜ ማጠናቀቂያ ላይ የተመሠረተ ነው። የንባብ ጊዜ በደቂቃ 200 ቃላት ይገመታል።',
              ),
              style: theme.textTheme.bodySmall?.copyWith(
                color: colors.onSurfaceVariant,
              ),
            ),
            if (stats.completedChapters == 0) ...[
              const SizedBox(height: 12),
              Text(
                localized(
                  widget.language,
                  'No completed chapters yet. Your activity will appear here as you read.',
                  'ገና የተጠናቀቀ ምዕራፍ የለም። ማንበብ ሲጀምሩ እዚህ ይታያል።',
                ),
                textAlign: TextAlign.center,
                style: theme.textTheme.bodySmall?.copyWith(
                  color: colors.onSurfaceVariant,
                ),
              ),
            ],
          ],
        ),
      ),
    );
  }

  List<_StatsBucket> _makeBuckets(List<DateTime> completionDates) {
    final now = DateTime.now();
    if (_range == _StatsRange.day) {
      final start = DateTime(now.year, now.month, now.day);
      return List.generate(24, (hour) {
        final date = start.add(Duration(hours: hour));
        final count = completionDates
            .where(
              (completed) =>
                  completed.year == date.year &&
                  completed.month == date.month &&
                  completed.day == date.day &&
                  completed.hour == hour,
            )
            .length;
        return _StatsBucket(
          label: hour % 3 == 0 ? _hourLabel(hour) : '',
          longLabel: _hourLabel(hour),
          count: count,
          isCurrent: hour == now.hour,
        );
      });
    }
    if (_range == _StatsRange.week) {
      final today = DateTime(now.year, now.month, now.day);
      final start = today.subtract(Duration(days: today.weekday - 1));
      return List.generate(7, (offset) {
        final date = start.add(Duration(days: offset));
        final count = completionDates
            .where(
              (completed) =>
                  completed.year == date.year &&
                  completed.month == date.month &&
                  completed.day == date.day,
            )
            .length;
        return _StatsBucket(
          label: _weekdayLabel(date.weekday),
          longLabel: '${_weekdayLabel(date.weekday)} ${date.day}',
          count: count,
          isCurrent:
              date.year == now.year &&
              date.month == now.month &&
              date.day == now.day,
        );
      });
    }

    return List.generate(12, (monthIndex) {
      final month = monthIndex + 1;
      final count = completionDates
          .where(
            (completed) =>
                completed.year == now.year && completed.month == month,
          )
          .length;
      return _StatsBucket(
        label: _monthLabel(month),
        longLabel: '${_monthLabel(month)} ${now.year}',
        count: count,
        isCurrent: month == now.month,
      );
    });
  }

  String _periodLabel() => switch (_range) {
    _StatsRange.day => localized(widget.language, 'Today', 'ዛሬ'),
    _StatsRange.week => localized(widget.language, 'This week', 'በዚህ ሳምንት'),
    _StatsRange.month => localized(widget.language, 'This year', 'በዚህ ዓመት'),
  };

  String _rangeLabel(_StatsRange range) => switch (range) {
    _StatsRange.day => localized(widget.language, 'Day', 'ቀን'),
    _StatsRange.week => localized(widget.language, 'Week', 'ሳምንት'),
    _StatsRange.month => localized(widget.language, 'Month', 'ወር'),
  };

  String _monthLabel(int month) {
    const en = [
      'Jan',
      'Feb',
      'Mar',
      'Apr',
      'May',
      'Jun',
      'Jul',
      'Aug',
      'Sep',
      'Oct',
      'Nov',
      'Dec',
    ];
    const am = [
      'ጃን',
      'ፌብ',
      'ማር',
      'ኤፕ',
      'ሜይ',
      'ጁን',
      'ጁላ',
      'ኦገ',
      'ሴፕ',
      'ኦክት',
      'ኖቬ',
      'ዲሴ',
    ];
    return (widget.language == 'en' ? en : am)[month - 1];
  }

  String _weekdayLabel(int weekday) {
    const en = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
    const am = ['ሰኞ', 'ማክ', 'ረቡ', 'ሐሙ', 'ዓር', 'ቅዳ', 'እሑድ'];
    return (widget.language == 'en' ? en : am)[weekday - 1];
  }

  String _hourLabel(int hour) {
    final displayHour = hour % 12 == 0 ? 12 : hour % 12;
    final suffix = hour < 12
        ? localized(widget.language, 'AM', 'ጠዋት')
        : localized(widget.language, 'PM', 'ከሰዓት');
    return '$displayHour $suffix';
  }

  String _formatDuration(int seconds) {
    if (seconds <= 0) {
      return localized(widget.language, '0 min', '0 ደቂቃ');
    }
    final totalMinutes = (seconds / 60).round().clamp(1, 1 << 31);
    final hours = totalMinutes ~/ 60;
    final minutes = totalMinutes % 60;
    if (widget.language == 'en') {
      if (hours > 0 && minutes > 0) return '${hours}h ${minutes}m';
      if (hours > 0) return '${hours}h';
      return '$minutes min';
    }
    if (hours > 0 && minutes > 0) {
      return '$hours ሰዓት $minutes ደቂቃ';
    }
    if (hours > 0) return '$hours ሰዓት';
    return '$minutes ደቂቃ';
  }
}

class _StatsBucket {
  const _StatsBucket({
    required this.label,
    required this.longLabel,
    required this.count,
    required this.isCurrent,
  });

  final String label;
  final String longLabel;
  final int count;
  final bool isCurrent;
}

class _SummaryCard extends StatelessWidget {
  const _SummaryCard({
    required this.label,
    required this.value,
    required this.note,
    required this.colors,
    required this.textTheme,
  });

  final String label;
  final String value;
  final String note;
  final ColorScheme colors;
  final TextTheme textTheme;

  @override
  Widget build(BuildContext context) => Card(
    child: Padding(
      padding: const EdgeInsets.all(13),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        mainAxisAlignment: MainAxisAlignment.center,
        children: [
          Text(
            label,
            maxLines: 2,
            overflow: TextOverflow.ellipsis,
            style: textTheme.bodySmall?.copyWith(
              color: colors.onSurfaceVariant,
            ),
          ),
          const SizedBox(height: 7),
          FittedBox(
            alignment: AlignmentDirectional.centerStart,
            fit: BoxFit.scaleDown,
            child: Text(
              value,
              style: textTheme.titleLarge?.copyWith(
                fontWeight: FontWeight.w700,
                color: colors.onSurface,
              ),
            ),
          ),
          if (note.isNotEmpty) ...[
            const SizedBox(height: 4),
            Text(
              note,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: textTheme.labelSmall?.copyWith(
                color: colors.onSurfaceVariant,
              ),
            ),
          ],
        ],
      ),
    ),
  );
}
