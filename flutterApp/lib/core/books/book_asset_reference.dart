class BookAssetReference {
  const BookAssetReference(this.path);

  final String path;

  static final RegExp _imageLink = RegExp(
    r'!\[[^\]]*\]\(([^)\s]+)(?:\s+[^)]*)?\)',
  );
  static final RegExp _safeFilename = RegExp(
    r'^[A-Za-z0-9][A-Za-z0-9._-]{0,120}\.(?:webp|png|jpe?g)$',
    caseSensitive: false,
  );

  static BookAssetReference? parse(String rawUrl, {required String bookSlug}) {
    final uri = Uri.tryParse(rawUrl);
    if (uri == null ||
        uri.hasScheme ||
        uri.hasAuthority ||
        uri.hasQuery ||
        uri.hasFragment) {
      return null;
    }

    final segments = uri.pathSegments;
    if (segments.length != 5 ||
        segments[0] != 'api' ||
        segments[1] != 'books' ||
        segments[2] != bookSlug ||
        segments[3] != 'assets' ||
        !_safeFilename.hasMatch(segments[4])) {
      return null;
    }
    return BookAssetReference(uri.path);
  }

  static List<BookAssetReference> extractFromMarkdown(
    String markdown, {
    required String bookSlug,
  }) {
    final references = <BookAssetReference>[];
    final seen = <String>{};
    for (final match in _imageLink.allMatches(markdown)) {
      final reference = parse(match.group(1)!, bookSlug: bookSlug);
      if (reference != null && seen.add(reference.path)) {
        references.add(reference);
      }
    }
    return references;
  }
}
