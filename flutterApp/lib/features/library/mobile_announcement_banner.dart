import 'dart:async';
import 'dart:developer' as developer;

import 'package:material_ui/material_ui.dart';
import 'package:url_launcher/url_launcher.dart';

import '../../app/app_theme.dart';
import '../../core/api/mobile_api_client.dart';
import '../../core/storage/local_database.dart';

class MobileAnnouncementBanner extends StatefulWidget {
  const MobileAnnouncementBanner({
    required this.api,
    required this.database,
    required this.language,
    super.key,
  });

  final MobileApiClient api;
  final LocalDatabase database;
  final String language;

  @override
  State<MobileAnnouncementBanner> createState() =>
      _MobileAnnouncementBannerState();
}

class _MobileAnnouncementBannerState extends State<MobileAnnouncementBanner> {
  static const _dismissedAnnouncementSetting =
      'dismissed_mobile_announcement_id';

  Map<String, dynamic>? _announcement;

  @override
  void initState() {
    super.initState();
    unawaited(_loadAnnouncement());
  }

  Future<void> _loadAnnouncement() async {
    if (!widget.api.isConfigured) return;

    try {
      final config = await widget.api.getJson(
        '/api/mobile/v1/app-config',
        includeSession: false,
      );
      final rawAnnouncement = config['announcement'];
      if (rawAnnouncement == null) return;
      if (rawAnnouncement is! Map<String, dynamic>) {
        throw const FormatException('announcement must be a JSON object.');
      }

      final id = rawAnnouncement['id'];
      if (id is! String || id.trim().isEmpty) {
        throw const FormatException(
          'announcement.id must be a non-empty string.',
        );
      }
      for (final key in const [
        'title_en',
        'title_am',
        'body_en',
        'body_am',
        'action_url',
      ]) {
        if (rawAnnouncement[key] is! String) {
          throw FormatException('announcement.$key must be a string.');
        }
      }

      final dismissedId = await widget.database.getSetting(
        _dismissedAnnouncementSetting,
      );
      if (!mounted || dismissedId == id) return;
      setState(() => _announcement = rawAnnouncement);
    } on ApiException catch (error) {
      developer.log(
        'Mobile announcement could not be loaded '
        '(status: ${error.statusCode ?? 'network'}).',
        name: 'nebab.mobile_announcement',
        level: 900,
      );
    } on FormatException catch (error) {
      developer.log(
        'Invalid mobile announcement response.',
        name: 'nebab.mobile_announcement',
        error: error,
        level: 1000,
      );
    } on Exception catch (error, stackTrace) {
      developer.log(
        'Mobile announcement could not be loaded due to a local error.',
        name: 'nebab.mobile_announcement',
        error: error,
        stackTrace: stackTrace,
        level: 1000,
      );
    }
  }

  String _localizedText(String englishKey, String amharicKey) {
    final announcement = _announcement!;
    final english = announcement[englishKey] as String;
    final amharic = announcement[amharicKey] as String;
    final preferred = widget.language == 'en' ? english : amharic;
    return preferred.isNotEmpty
        ? preferred
        : (english.isNotEmpty ? english : amharic);
  }

  Uri? get _actionUri {
    final rawUrl = _announcement?['action_url'] as String? ?? '';
    final uri = Uri.tryParse(rawUrl);
    if (uri == null || uri.scheme != 'https' || uri.host.isEmpty) return null;
    return uri;
  }

  Future<void> _dismiss() async {
    final announcement = _announcement;
    if (announcement == null) return;
    final id = announcement['id'] as String;
    try {
      await widget.database.saveSetting(_dismissedAnnouncementSetting, id);
    } on Exception catch (error, stackTrace) {
      developer.log(
        'Dismissed announcement could not be saved locally.',
        name: 'nebab.mobile_announcement',
        error: error,
        stackTrace: stackTrace,
        level: 1000,
      );
    }
    if (mounted) setState(() => _announcement = null);
  }

  Future<void> _openAction() async {
    final uri = _actionUri;
    if (uri == null) return;
    try {
      final launched = await launchUrl(
        uri,
        mode: LaunchMode.externalApplication,
      );
      if (!launched && mounted) _showActionError();
    } on Exception catch (error, stackTrace) {
      developer.log(
        'Mobile announcement link could not be opened.',
        name: 'nebab.mobile_announcement',
        error: error,
        stackTrace: stackTrace,
        level: 1000,
      );
      if (mounted) _showActionError();
    }
  }

  void _showActionError() {
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        content: Text(
          localized(
            widget.language,
            'Could not open that link.',
            'ያንን አገናኝ መክፈት አልተቻለም።',
          ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final announcement = _announcement;
    if (announcement == null) return const SizedBox.shrink();

    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final actionUri = _actionUri;

    return Container(
      margin: const EdgeInsets.only(bottom: 18),
      padding: const EdgeInsets.fromLTRB(14, 12, 8, 12),
      decoration: BoxDecoration(
        color: colors.primaryContainer.withValues(alpha: 0.42),
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: colors.outlineVariant),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Icon(Icons.campaign_outlined, color: colors.primary, size: 21),
          const SizedBox(width: 10),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  _localizedText('title_en', 'title_am'),
                  style: theme.textTheme.titleSmall?.copyWith(
                    fontWeight: FontWeight.w700,
                  ),
                ),
                const SizedBox(height: 4),
                Text(
                  _localizedText('body_en', 'body_am'),
                  maxLines: 4,
                  overflow: TextOverflow.ellipsis,
                  style: theme.textTheme.bodySmall,
                ),
                if (actionUri != null)
                  Align(
                    alignment: AlignmentDirectional.centerStart,
                    child: TextButton(
                      onPressed: () => unawaited(_openAction()),
                      style: TextButton.styleFrom(
                        minimumSize: const Size(0, 36),
                        padding: const EdgeInsets.symmetric(horizontal: 4),
                      ),
                      child: Text(
                        localized(widget.language, 'Learn more', 'ተጨማሪ ይመልከቱ'),
                      ),
                    ),
                  ),
              ],
            ),
          ),
          IconButton(
            onPressed: () => unawaited(_dismiss()),
            tooltip: localized(
              widget.language,
              'Dismiss announcement',
              'ማስታወቂያውን ዝጋ',
            ),
            visualDensity: VisualDensity.compact,
            icon: const Icon(Icons.close, size: 19),
          ),
        ],
      ),
    );
  }
}
