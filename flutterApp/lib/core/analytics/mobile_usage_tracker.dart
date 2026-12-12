import 'dart:developer' as developer;
import 'dart:math';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';

import '../api/mobile_api_client.dart';

class MobileUsageTracker {
  MobileUsageTracker({required this.api, FlutterSecureStorage? storage})
    : _storage = storage ?? const FlutterSecureStorage();

  static const _installationIdKey = 'nebab_mobile_installation_id';

  final MobileApiClient api;
  final FlutterSecureStorage _storage;

  Future<void> recordLaunch() async {
    if (!kReleaseMode || !api.isConfigured) return;

    try {
      final installationId = await _installationId();
      await api.postJson('/api/mobile/v1/telemetry/launch', {
        'installation_id': installationId,
      }, includeSession: false);
    } on ApiException catch (error) {
      developer.log(
        'Mobile usage event was not recorded '
        '(status: ${error.statusCode ?? 'network'}).',
        name: 'nebab.mobile_usage',
        level: 900,
      );
    } on PlatformException catch (error) {
      developer.log(
        'Mobile usage installation ID could not be read or stored '
        '(code: ${error.code}).',
        name: 'nebab.mobile_usage',
        level: 1000,
      );
    } on Exception catch (error, stackTrace) {
      developer.log(
        'Mobile usage tracking failed unexpectedly.',
        name: 'nebab.mobile_usage',
        error: error,
        stackTrace: stackTrace,
        level: 1000,
      );
    }
  }

  Future<String> _installationId() async {
    final existing = await _storage.read(key: _installationIdKey);
    if (existing != null && existing.isNotEmpty) return existing;

    final generated = _newUuidV4();
    await _storage.write(key: _installationIdKey, value: generated);
    return generated;
  }

  String _newUuidV4() {
    final random = Random.secure();
    final bytes = List<int>.generate(16, (_) => random.nextInt(256));
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    final hex = bytes
        .map((byte) => byte.toRadixString(16).padLeft(2, '0'))
        .join();
    return '${hex.substring(0, 8)}-'
        '${hex.substring(8, 12)}-'
        '${hex.substring(12, 16)}-'
        '${hex.substring(16, 20)}-'
        '${hex.substring(20)}';
  }
}
