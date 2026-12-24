import 'dart:convert';
import 'dart:io';

import 'package:http/http.dart' as http;

import '../auth/session_store.dart';

class FileDownloadResult {
  const FileDownloadResult({
    required this.statusCode,
    required this.etag,
    required this.bytesWritten,
  });

  final int statusCode;
  final String? etag;
  final int bytesWritten;
}

class ApiException implements Exception {
  const ApiException(
    this.message, {
    this.statusCode,
    this.isNetworkError = false,
  });

  final String message;
  final int? statusCode;
  final bool isNetworkError;

  @override
  String toString() => message;
}

class MobileApiClient {
  MobileApiClient({
    required String baseUrl,
    required SessionStore sessionStore,
    http.Client? client,
  }) : _baseUri = _parseBaseUrl(baseUrl),
       // Keep the public named argument stable while the field stays private.
       // ignore: prefer_initializing_formals
       _sessionStore = sessionStore,
       _client = client ?? http.Client(),
       _ownsClient = client == null;

  static const requestTimeout = Duration(seconds: 30);
  static const uploadTimeout = Duration(minutes: 10);
  static final _sessionCookiePattern = RegExp(r'(?:^|,\s*)(session=[^;,\s]+)');

  final Uri? _baseUri;
  final SessionStore _sessionStore;
  final http.Client _client;
  final bool _ownsClient;

  bool get isConfigured => _baseUri != null;

  void close() {
    if (_ownsClient) _client.close();
  }

  Uri resolveUri(String path) {
    final parsed = Uri.tryParse(path);
    if (parsed != null && parsed.hasScheme) return parsed;
    final base = _baseUri;
    if (base == null) {
      throw const ApiException(
        'Set API_BASE_URL to connect to the Nebab server.',
      );
    }
    return base.resolve(path);
  }

  Future<http.Response> get(
    String path, {
    Map<String, String>? headers,
    bool includeSession = true,
  }) async {
    final uri = resolveUri(path);
    final requestHeaders = await _headers(
      headers,
      target: uri,
      includeSession: includeSession,
    );
    try {
      return await _client
          .get(uri, headers: requestHeaders)
          .timeout(requestTimeout);
    } on Exception catch (error) {
      throw ApiException(
        'Could not reach the server: $error',
        isNetworkError: true,
      );
    }
  }

  Future<Map<String, dynamic>> getJson(
    String path, {
    bool includeSession = true,
  }) async {
    final response = await get(path, includeSession: includeSession);
    return _decodeObject(response);
  }

  Future<FileDownloadResult> downloadToFile(
    String path,
    String destinationPath, {
    Map<String, String>? headers,
  }) async {
    var uri = resolveUri(path);
    http.StreamedResponse? response;
    for (var redirects = 0; redirects <= 5; redirects++) {
      final request = http.Request('GET', uri)
        ..followRedirects = false
        ..headers.addAll(await _headers(headers, target: uri));
      try {
        response = await _client.send(request).timeout(requestTimeout);
      } on Exception catch (error) {
        throw ApiException(
          'Could not download the book asset: $error',
          isNetworkError: true,
        );
      }

      if (!{301, 302, 303, 307, 308}.contains(response.statusCode)) break;
      final location = response.headers['location'];
      await response.stream.drain<void>();
      if (location == null || redirects == 5) {
        throw ApiException(
          'The book asset redirect is invalid (HTTP ${response.statusCode}).',
          statusCode: response.statusCode,
        );
      }
      final redirectedUri = uri.resolve(location);
      if (!{'http', 'https'}.contains(redirectedUri.scheme) ||
          redirectedUri.host.isEmpty ||
          redirectedUri.userInfo.isNotEmpty) {
        throw const ApiException('The book asset redirect URL is invalid.');
      }
      uri = redirectedUri;
    }

    final finalResponse = response;
    if (finalResponse == null) {
      throw const ApiException('The server returned no book asset response.');
    }
    if (finalResponse.statusCode == 304) {
      await finalResponse.stream.drain<void>();
      return FileDownloadResult(
        statusCode: 304,
        etag: finalResponse.headers['etag'],
        bytesWritten: 0,
      );
    }
    if (finalResponse.statusCode < 200 || finalResponse.statusCode >= 300) {
      await finalResponse.stream.drain<void>();
      throw ApiException(
        'Could not download the book asset (HTTP ${finalResponse.statusCode}).',
        statusCode: finalResponse.statusCode,
      );
    }

    final destination = File(destinationPath);
    await destination.parent.create(recursive: true);
    final temporary = File('$destinationPath.part');
    if (await temporary.exists()) await temporary.delete();
    var bytesWritten = 0;
    RandomAccessFile? output;
    try {
      output = await temporary.open(mode: FileMode.write);
      await for (final chunk in finalResponse.stream.timeout(uploadTimeout)) {
        bytesWritten += chunk.length;
        await output.writeFrom(chunk);
      }
      await output.flush();
      await output.close();
      output = null;
      if (bytesWritten == 0) {
        throw const ApiException('The server returned an empty book asset.');
      }
      if (await destination.exists()) await destination.delete();
      await temporary.rename(destinationPath);
    } on Exception {
      if (output != null) await output.close();
      if (await temporary.exists()) await temporary.delete();
      rethrow;
    }

    return FileDownloadResult(
      statusCode: finalResponse.statusCode,
      etag: finalResponse.headers['etag'],
      bytesWritten: bytesWritten,
    );
  }

  Future<http.Response> putFile(
    String path,
    File file, {
    required String contentType,
    void Function(double fraction)? onProgress,
  }) async {
    final uri = resolveUri(path);
    final request = http.StreamedRequest('PUT', uri);
    request.headers.addAll(
      await _headers({'Content-Type': contentType}, target: uri),
    );
    request.contentLength = await file.length();
    final responseFuture = _client.send(request).timeout(uploadTimeout);
    var uploadedBytes = 0;
    try {
      await request.sink
          .addStream(
            file.openRead().map((chunk) {
              uploadedBytes += chunk.length;
              final totalBytes = request.contentLength!;
              if (totalBytes > 0) onProgress?.call(uploadedBytes / totalBytes);
              return chunk;
            }),
          )
          .timeout(uploadTimeout);
      await request.sink.close();
      return await http.Response.fromStream(await responseFuture)
          .timeout(uploadTimeout);
    } on Exception catch (error) {
      try {
        await request.sink.close();
      } on Exception {
        // The request may already have closed after a stream failure.
      }
      throw ApiException(
        'Could not upload the PDF: $error',
        isNetworkError: true,
      );
    }
  }

  Future<Map<String, dynamic>> postJson(
    String path,
    Map<String, Object?> body, {
    bool includeSession = true,
  }) async {
    final uri = resolveUri(path);
    final requestHeaders = await _headers(
      const {'Content-Type': 'application/json'},
      target: uri,
      includeSession: includeSession,
    );
    try {
      final response = await _client
          .post(uri, headers: requestHeaders, body: jsonEncode(body))
          .timeout(requestTimeout);
      return _decodeObject(response);
    } on ApiException {
      rethrow;
    } on Exception catch (error) {
      throw ApiException(
        'Could not reach the server: $error',
        isNetworkError: true,
      );
    }
  }

  Future<Map<String, dynamic>> putJson(
    String path,
    Map<String, Object?> body,
  ) async {
    final uri = resolveUri(path);
    final requestHeaders = await _headers(const {
      'Content-Type': 'application/json',
    }, target: uri);
    try {
      final response = await _client
          .put(uri, headers: requestHeaders, body: jsonEncode(body))
          .timeout(requestTimeout);
      return _decodeObject(response);
    } on ApiException {
      rethrow;
    } on Exception catch (error) {
      throw ApiException(
        'Could not reach the server: $error',
        isNetworkError: true,
      );
    }
  }

  Future<Map<String, dynamic>> patchJson(
    String path,
    Map<String, Object?> body,
  ) async {
    final uri = resolveUri(path);
    final requestHeaders = await _headers(const {
      'Content-Type': 'application/json',
    }, target: uri);
    try {
      final response = await _client
          .patch(uri, headers: requestHeaders, body: jsonEncode(body))
          .timeout(requestTimeout);
      return _decodeObject(response);
    } on ApiException {
      rethrow;
    } on Exception catch (error) {
      throw ApiException(
        'Could not reach the server: $error',
        isNetworkError: true,
      );
    }
  }

  Future<Map<String, dynamic>> deleteJson(String path) async {
    final uri = resolveUri(path);
    final requestHeaders = await _headers(null, target: uri);
    try {
      final response = await _client
          .delete(uri, headers: requestHeaders)
          .timeout(requestTimeout);
      return _decodeObject(response);
    } on ApiException {
      rethrow;
    } on Exception catch (error) {
      throw ApiException(
        'Could not reach the server: $error',
        isNetworkError: true,
      );
    }
  }

  Future<Map<String, dynamic>> postMultipartFile(
    String path, {
    required String fieldName,
    required File file,
  }) async {
    final uri = resolveUri(path);
    final request = http.MultipartRequest('POST', uri)
      ..headers.addAll(await _headers(null, target: uri));
    request.files.add(
      await http.MultipartFile.fromPath(fieldName, file.path),
    );
    try {
      final streamed = await _client.send(request).timeout(uploadTimeout);
      final response = await http.Response.fromStream(streamed)
          .timeout(requestTimeout);
      return _decodeObject(response);
    } on ApiException {
      rethrow;
    } on Exception catch (error) {
      throw ApiException(
        'Could not upload the cover image: $error',
        isNetworkError: true,
      );
    }
  }

  Future<Map<String, dynamic>> login({
    required String username,
    required String password,
  }) => _authenticate(
    path: '/api/auth/login',
    username: username,
    password: password,
  );

  Future<Map<String, dynamic>> register({
    required String username,
    required String password,
  }) => _authenticate(
    path: '/api/auth/register',
    username: username,
    password: password,
  );

  Future<Map<String, dynamic>> _authenticate({
    required String path,
    required String username,
    required String password,
  }) async {
    final response = await _client
        .post(
          resolveUri(path),
          headers: const {
            'Accept': 'application/json',
            'Content-Type': 'application/json',
          },
          body: jsonEncode({'username': username, 'password': password}),
        )
        .timeout(requestTimeout);
    final result = _decodeObject(response);
    // package:http joins repeated Set-Cookie headers; session may not be first.
    final cookie = _sessionCookiePattern
        .firstMatch(response.headers['set-cookie'] ?? '')
        ?.group(1);
    if (cookie == null) {
      throw const ApiException('The server did not return a login session.');
    }
    await _sessionStore.saveSession(cookie: cookie, username: username);
    return result;
  }

  Future<void> logout() async {
    try {
      final uri = resolveUri('/api/auth/logout');
      final requestHeaders = await _headers(null, target: uri);
      await _client.post(uri, headers: requestHeaders).timeout(requestTimeout);
    } on Exception {
      // Local sign-out must still lock account-bound downloads when offline.
    } finally {
      await _sessionStore.clear();
    }
  }

  Future<Map<String, String>> _headers(
    Map<String, String>? extra, {
    required Uri target,
    bool includeSession = true,
  }) async {
    final cookie = includeSession ? await _sessionStore.readCookie() : null;
    final base = _baseUri;
    final isBackendOrigin =
        base != null &&
        target.scheme == base.scheme &&
        target.host == base.host &&
        target.port == base.port;
    return {
      'Accept': 'application/json',
      if (isBackendOrigin && cookie != null && cookie.isNotEmpty)
        'Cookie': cookie,
      ...?extra,
    };
  }

  Map<String, dynamic> _decodeObject(http.Response response) {
    Map<String, dynamic> body = const {};
    if (response.body.isNotEmpty) {
      try {
        final decoded = jsonDecode(utf8.decode(response.bodyBytes));
        if (decoded is Map<String, dynamic>) body = decoded;
      } on FormatException {
        throw ApiException(
          'The server returned invalid JSON (HTTP ${response.statusCode}).',
          statusCode: response.statusCode,
        );
      }
    }
    if (response.statusCode < 200 || response.statusCode >= 300) {
      throw ApiException(
        (body['error'] as String?) ??
            'Request failed (HTTP ${response.statusCode}).',
        statusCode: response.statusCode,
      );
    }
    return body;
  }

  static Uri? _parseBaseUrl(String value) {
    final clean = value.trim();
    if (clean.isEmpty) return null;
    final uri = Uri.tryParse(clean);
    if (uri == null ||
        !uri.hasScheme ||
        !{'http', 'https'}.contains(uri.scheme) ||
        !uri.hasAuthority ||
        uri.host.isEmpty ||
        uri.userInfo.isNotEmpty ||
        uri.hasQuery ||
        uri.hasFragment ||
        (uri.path.isNotEmpty && uri.path != '/')) {
      throw ArgumentError.value(
        value,
        'API_BASE_URL',
        'Must be an absolute HTTP(S) origin without credentials, path, query, or fragment.',
      );
    }
    return uri;
  }
}
