import 'package:flutter_test/flutter_test.dart';
import 'package:nebab_mobile/core/books/book_asset_reference.dart';

void main() {
  group('BookAssetReference', () {
    test(
      'extracts unique same-book image asset paths from chapter Markdown',
      () {
        final references = BookAssetReference.extractFromMarkdown(
          'Text ![Diagram](/api/books/book-one/assets/figure-1.webp) and '
          '![Repeat](/api/books/book-one/assets/figure-1.webp). '
          '![Other](/api/books/book-one/assets/page_2.PNG "Page two")',
          bookSlug: 'book-one',
        );

        expect(references.map((reference) => reference.path), [
          '/api/books/book-one/assets/figure-1.webp',
          '/api/books/book-one/assets/page_2.PNG',
        ]);
      },
    );

    test('rejects URLs outside the protected asset contract', () {
      final invalidUrls = [
        'https://cdn.example/image.webp',
        '//cdn.example/image.webp',
        '/api/books/another-book/assets/image.webp',
        '/api/books/book-one/assets/../secret.webp',
        '/api/books/book-one/assets/image.svg',
        '/api/books/book-one/assets/image.webp?download=true',
      ];

      for (final url in invalidUrls) {
        expect(
          BookAssetReference.parse(url, bookSlug: 'book-one'),
          isNull,
          reason: 'Unexpectedly accepted $url',
        );
      }
    });

    test(
      'ignores external and malformed Markdown images but keeps local assets',
      () {
        final references = BookAssetReference.extractFromMarkdown(
          '![Remote](https://cdn.example/image.webp) '
          '![Wrong book](/api/books/other/assets/image.webp) '
          '![Local](/api/books/book-one/assets/image.webp)',
          bookSlug: 'book-one',
        );

        expect(references.map((reference) => reference.path), [
          '/api/books/book-one/assets/image.webp',
        ]);
      },
    );
  });
}
