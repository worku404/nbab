import '../api/mobile_api_client.dart';

class BookmarkRepository {
  BookmarkRepository({required this.api});

  final MobileApiClient api;

  Future<List<Map<String, dynamic>>> listAll(String language) async {
    final response = await api.getJson(
      '/api/bookmarks?lang=${Uri.encodeQueryComponent(language)}',
    );
    final rawBookmarks = response['bookmarks'];
    if (rawBookmarks is! List ||
        rawBookmarks.any((item) => item is! Map<String, dynamic>)) {
      throw const ApiException('The server returned an invalid bookmark list.');
    }
    return rawBookmarks.cast<Map<String, dynamic>>();
  }

  Future<void> remove(String bookSlug, int chapterId) async {
    final response = await api.deleteJson(
      '/api/books/${Uri.encodeComponent(bookSlug)}/bookmarks/$chapterId',
    );
    if (response['bookmarked'] != false) {
      throw const ApiException('The server did not remove the bookmark.');
    }
  }
}
