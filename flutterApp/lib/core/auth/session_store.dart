import 'package:flutter_secure_storage/flutter_secure_storage.dart';

class SessionStore {
  SessionStore({FlutterSecureStorage? storage})
    : _storage = storage ?? const FlutterSecureStorage();

  static const _cookieKey = 'nebab_session_cookie';
  static const _usernameKey = 'nebab_username';

  final FlutterSecureStorage _storage;

  Future<String?> readCookie() => _storage.read(key: _cookieKey);

  Future<String?> readUsername() => _storage.read(key: _usernameKey);

  Future<void> saveSession({
    required String cookie,
    required String username,
  }) async {
    await _storage.write(key: _cookieKey, value: cookie);
    await _storage.write(key: _usernameKey, value: username);
  }

  Future<void> clear() async {
    await _storage.delete(key: _cookieKey);
    await _storage.delete(key: _usernameKey);
  }
}
