import 'dart:io';

import 'package:material_ui/material_ui.dart';

import '../../core/api/mobile_api_client.dart';
import '../../core/storage/local_database.dart';

class BookCover extends StatefulWidget {
  const BookCover({
    required this.database,
    this.api,
    required this.accountId,
    required this.bookSlug,
    required this.remoteUrl,
    required this.width,
    required this.height,
    this.fit = BoxFit.cover,
    super.key,
  });

  final LocalDatabase database;
  final MobileApiClient? api;
  final String accountId;
  final String bookSlug;
  final String? remoteUrl;
  final double width;
  final double height;
  final BoxFit fit;

  @override
  State<BookCover> createState() => _BookCoverState();
}

class _BookCoverState extends State<BookCover> {
  late Future<String?> _assetPath;

  @override
  void initState() {
    super.initState();
    _assetPath = _loadAssetPath();
  }

  @override
  void didUpdateWidget(covariant BookCover oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.remoteUrl != widget.remoteUrl ||
        oldWidget.accountId != widget.accountId ||
        oldWidget.bookSlug != widget.bookSlug) {
      _assetPath = _loadAssetPath();
    }
  }

  Future<String?> _loadAssetPath() async {
    final remoteUrl = widget.remoteUrl;
    if (remoteUrl == null || remoteUrl.isEmpty) return null;
    final path = await widget.database.getDownloadedAssetPath(
      accountId: widget.accountId,
      slug: widget.bookSlug,
      remoteUrl: remoteUrl,
    );
    if (path == null || !await File(path).exists()) return null;
    return path;
  }

  Widget _placeholder() => Container(
    width: widget.width,
    height: widget.height,
    decoration: BoxDecoration(
      color: Theme.of(context).colorScheme.surfaceContainerHighest,
      borderRadius: BorderRadius.circular(8),
    ),
    child: Icon(
      Icons.menu_book_rounded,
      color: Theme.of(context).colorScheme.primary,
    ),
  );

  String? _remoteImageUrl() {
    final source = widget.remoteUrl;
    if (source == null || source.isEmpty) return null;
    try {
      return widget.api?.resolveUri(source).toString() ?? source;
    } on Exception {
      return null;
    }
  }

  @override
  Widget build(BuildContext context) {
    return FutureBuilder<String?>(
      future: _assetPath,
      builder: (context, snapshot) {
        final path = snapshot.data;
        final radius = BorderRadius.circular(8);
        if (path != null) {
          return ClipRRect(
            borderRadius: radius,
            child: Image.file(
              File(path),
              width: widget.width,
              height: widget.height,
              fit: widget.fit,
              errorBuilder: (_, _, _) => _networkImage() ?? _placeholder(),
            ),
          );
        }
        return _networkImage() ?? _placeholder();
      },
    );
  }

  Widget? _networkImage() {
    final url = _remoteImageUrl();
    if (url == null) return null;
    return ClipRRect(
      borderRadius: BorderRadius.circular(8),
      child: Image.network(
        url,
        width: widget.width,
        height: widget.height,
        fit: widget.fit,
        filterQuality: FilterQuality.medium,
        loadingBuilder: (context, child, progress) => progress == null
            ? child
            : _placeholder(),
        errorBuilder: (_, _, _) => _placeholder(),
      ),
    );
  }
}
