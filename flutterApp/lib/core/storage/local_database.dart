import 'dart:convert';

import 'package:path/path.dart' as p;
import 'package:path_provider/path_provider.dart';
import 'package:sqflite/sqflite.dart';

import 'reading_stats_store.dart';

class LocalDatabase implements ReadingStatsStore {
  LocalDatabase._(this._database);

  final Database _database;

  static Future<LocalDatabase> open() async {
    final appDirectory = await getApplicationSupportDirectory();
    final databasePath = p.join(appDirectory.path, 'nebab_offline.db');
    final database = await openDatabase(
      databasePath,
      version: 8,
      onConfigure: (db) => db.execute('PRAGMA foreign_keys = ON'),
      onUpgrade: (db, oldVersion, newVersion) async {
        if (oldVersion < 2) {
          await db.execute(
            "ALTER TABLE books ADD COLUMN manifest_json TEXT NOT NULL DEFAULT '{}'",
          );
          await db.execute(
            "ALTER TABLE books ADD COLUMN manifest_etag TEXT NOT NULL DEFAULT ''",
          );
        }
        if (oldVersion < 3) {
          await _createPendingPdfUploads(db);
        }
        if (oldVersion < 4) {
          await _createChapterVersions(db);
        }
        if (oldVersion < 5) {
          await _createAppSettings(db);
        }
        if (oldVersion < 6) {
          await db.execute(
            "ALTER TABLE pending_pdf_uploads ADD COLUMN processing_mode TEXT NOT NULL DEFAULT 'standard'",
          );
        }
        if (oldVersion < 7) {
          await _createPendingReadingCompletions(db);
        }
        if (oldVersion < 8) {
          await _createReadingCompletionHistory(db);
          await db.execute('''
            INSERT OR IGNORE INTO reading_completion_history
              (account_id, book_slug, chapter_id, language, completed_at)
            SELECT account_id, book_slug, chapter_id, language, completed_at
            FROM pending_reading_completions
          ''');
        }
      },
      onCreate: (db, version) async {
        await db.execute('''
          CREATE TABLE books (
            account_id TEXT NOT NULL,
            slug TEXT NOT NULL,
            metadata_json TEXT NOT NULL,
            revision TEXT NOT NULL DEFAULT '',
            manifest_json TEXT NOT NULL DEFAULT '{}',
            manifest_etag TEXT NOT NULL DEFAULT '',
            downloaded INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (account_id, slug)
          )
        ''');
        await db.execute('''
          CREATE TABLE chapters (
            account_id TEXT NOT NULL,
            book_slug TEXT NOT NULL,
            chapter_id INTEGER NOT NULL,
            language TEXT NOT NULL,
            title TEXT NOT NULL,
            body_markdown TEXT NOT NULL,
            etag TEXT NOT NULL DEFAULT '',
            reading_seconds INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (account_id, book_slug, chapter_id, language),
            FOREIGN KEY (account_id, book_slug)
              REFERENCES books(account_id, slug) ON DELETE CASCADE
          )
        ''');
        await db.execute('''
          CREATE TABLE reading_progress (
            account_id TEXT NOT NULL,
            book_slug TEXT NOT NULL,
            language TEXT NOT NULL,
            last_chapter_id INTEGER NOT NULL DEFAULT 1,
            scroll_fraction REAL NOT NULL DEFAULT 0,
            completed_chapters_json TEXT NOT NULL DEFAULT '[]',
            updated_at TEXT NOT NULL,
            PRIMARY KEY (account_id, book_slug, language)
          )
        ''');
        await _createPendingReadingCompletions(db);
        await _createReadingCompletionHistory(db);
        await db.execute('''
          CREATE TABLE pending_mutations (
            mutation_id TEXT PRIMARY KEY,
            account_id TEXT NOT NULL,
            book_slug TEXT NOT NULL,
            chapter_id INTEGER NOT NULL,
            language TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            base_revision TEXT NOT NULL DEFAULT '',
            state TEXT NOT NULL DEFAULT 'pending',
            attempts INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
          )
        ''');
        await _createPendingPdfUploads(db);
        await _createChapterVersions(db);
        await _createAppSettings(db);
        await db.execute('''
          CREATE TABLE downloaded_assets (
            account_id TEXT NOT NULL,
            book_slug TEXT NOT NULL,
            remote_url TEXT NOT NULL,
            local_path TEXT NOT NULL,
            etag TEXT NOT NULL DEFAULT '',
            byte_length INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (account_id, book_slug, remote_url)
          )
        ''');
        await db.execute(
          'CREATE INDEX idx_chapters_book_language '
          'ON chapters(account_id, book_slug, language, chapter_id)',
        );
      },
    );
    return LocalDatabase._(database);
  }

  Future<void> close() => _database.close();

  static Future<void> _createAppSettings(DatabaseExecutor db) => db.execute('''
    CREATE TABLE app_settings (
      setting_key TEXT PRIMARY KEY,
      setting_value TEXT NOT NULL
    )
  ''');

  Future<String?> getSetting(String key) async {
    final rows = await _database.query(
      'app_settings',
      columns: ['setting_value'],
      where: 'setting_key = ?',
      whereArgs: [key],
      limit: 1,
    );
    return rows.isEmpty ? null : rows.single['setting_value'] as String;
  }

  Future<void> saveSetting(String key, String value) => _database.insert(
    'app_settings',
    {'setting_key': key, 'setting_value': value},
    conflictAlgorithm: ConflictAlgorithm.replace,
  );

  static Future<void> _createPendingPdfUploads(DatabaseExecutor db) async {
    await db.execute('''
      CREATE TABLE pending_pdf_uploads (
        upload_id TEXT PRIMARY KEY,
        account_id TEXT NOT NULL,
        filename TEXT NOT NULL,
        local_path TEXT NOT NULL,
        file_size_bytes INTEGER NOT NULL,
        source_language TEXT NOT NULL DEFAULT 'auto',
        processing_mode TEXT NOT NULL DEFAULT 'standard',
        state TEXT NOT NULL DEFAULT 'queued',
        remote_job_id TEXT NOT NULL DEFAULT '',
        progress_percent INTEGER NOT NULL DEFAULT 0,
        stage_message TEXT NOT NULL DEFAULT '',
        error_message TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
      )
    ''');
    await db.execute(
      'CREATE INDEX idx_pdf_uploads_account_state '
      'ON pending_pdf_uploads(account_id, state, created_at)',
    );
  }

  static Future<void> _createPendingReadingCompletions(
    DatabaseExecutor db,
  ) async {
    await db.execute('''
      CREATE TABLE pending_reading_completions (
        account_id TEXT NOT NULL,
        book_slug TEXT NOT NULL,
        chapter_id INTEGER NOT NULL,
        language TEXT NOT NULL,
        completed_at TEXT NOT NULL,
        PRIMARY KEY (account_id, book_slug, chapter_id, language)
      )
    ''');
    await db.execute(
      'CREATE INDEX idx_pending_reading_completions_account '
      'ON pending_reading_completions(account_id, completed_at)',
    );
  }

  static Future<void> _createReadingCompletionHistory(
    DatabaseExecutor db,
  ) async {
    await db.execute('''
      CREATE TABLE reading_completion_history (
        account_id TEXT NOT NULL,
        book_slug TEXT NOT NULL,
        chapter_id INTEGER NOT NULL,
        language TEXT NOT NULL,
        completed_at TEXT NOT NULL,
        PRIMARY KEY (account_id, book_slug, chapter_id, language)
      )
    ''');
    await db.execute(
      'CREATE INDEX idx_reading_completion_history_account '
      'ON reading_completion_history(account_id, completed_at)',
    );
  }

  static Future<void> _createChapterVersions(DatabaseExecutor db) async {
    await db.execute('''
      CREATE TABLE chapter_versions (
        version_id INTEGER PRIMARY KEY AUTOINCREMENT,
        account_id TEXT NOT NULL,
        book_slug TEXT NOT NULL,
        chapter_id INTEGER NOT NULL,
        language TEXT NOT NULL,
        title TEXT NOT NULL,
        body_markdown TEXT NOT NULL,
        etag TEXT NOT NULL DEFAULT '',
        reason TEXT NOT NULL DEFAULT '',
        captured_at TEXT NOT NULL
      )
    ''');
    await db.execute(
      'CREATE INDEX idx_chapter_versions_lookup '
      'ON chapter_versions(account_id, book_slug, chapter_id, language, captured_at)',
    );
  }

  Future<List<Map<String, dynamic>>> getPdfUploads(String accountId) =>
      _database.query(
        'pending_pdf_uploads',
        where: 'account_id = ?',
        whereArgs: [accountId],
        orderBy: 'created_at DESC',
      );

  Future<void> enqueuePdfUpload({
    required String uploadId,
    required String accountId,
    required String filename,
    required String localPath,
    required int fileSizeBytes,
    String processingMode = 'standard',
  }) async {
    final now = DateTime.now().toUtc().toIso8601String();
    await _database.insert('pending_pdf_uploads', {
      'upload_id': uploadId,
      'account_id': accountId,
      'filename': filename,
      'local_path': localPath,
      'file_size_bytes': fileSizeBytes,
      'processing_mode': processingMode,
      'state': 'queued',
      'remote_job_id': '',
      'progress_percent': 0,
      'stage_message': 'Waiting to upload',
      'error_message': '',
      'created_at': now,
      'updated_at': now,
    }, conflictAlgorithm: ConflictAlgorithm.replace);
  }

  Future<void> updatePdfUpload({
    required String uploadId,
    required String state,
    String? remoteJobId,
    String? localPath,
    int? progressPercent,
    String? stageMessage,
    String? errorMessage,
  }) => _database.update(
    'pending_pdf_uploads',
    {
      'state': state,
      'updated_at': DateTime.now().toUtc().toIso8601String(),
      'remote_job_id': ?remoteJobId,
      'local_path': ?localPath,
      'progress_percent': ?progressPercent,
      'stage_message': ?stageMessage,
      'error_message': ?errorMessage,
    },
    where: 'upload_id = ?',
    whereArgs: [uploadId],
  );

  Future<void> removePdfUpload(String uploadId) => _database.delete(
    'pending_pdf_uploads',
    where: 'upload_id = ?',
    whereArgs: [uploadId],
  );

  Future<Map<String, dynamic>?> getDownloadedAsset({
    required String accountId,
    required String slug,
    required String remoteUrl,
  }) async {
    final rows = await _database.query(
      'downloaded_assets',
      where: 'account_id = ? AND book_slug = ? AND remote_url = ?',
      whereArgs: [accountId, slug, remoteUrl],
      limit: 1,
    );
    return rows.isEmpty ? null : rows.single;
  }

  Future<String?> getDownloadedAssetPath({
    required String accountId,
    required String slug,
    required String remoteUrl,
  }) async =>
      (await getDownloadedAsset(
            accountId: accountId,
            slug: slug,
            remoteUrl: remoteUrl,
          ))?['local_path']
          as String?;

  Future<void> saveDownloadedAsset({
    required String accountId,
    required String slug,
    required String remoteUrl,
    required String localPath,
    required String etag,
    required int byteLength,
  }) => _database.insert('downloaded_assets', {
    'account_id': accountId,
    'book_slug': slug,
    'remote_url': remoteUrl,
    'local_path': localPath,
    'etag': etag,
    'byte_length': byteLength,
  }, conflictAlgorithm: ConflictAlgorithm.replace);

  Future<List<Map<String, dynamic>>> getCachedBooks(String accountId) async {
    final rows = await _database.query(
      'books',
      where: 'account_id = ?',
      whereArgs: [accountId],
      orderBy: 'updated_at DESC',
    );
    return rows.map((row) {
      final metadata =
          jsonDecode(row['metadata_json']! as String) as Map<String, dynamic>;
      return {
        ...metadata,
        'revision': row['revision'],
        'is_downloaded': (row['downloaded'] as int) == 1,
      };
    }).toList();
  }

  Future<Map<String, dynamic>?> getBook(String accountId, String slug) async {
    final rows = await _database.query(
      'books',
      where: 'account_id = ? AND slug = ?',
      whereArgs: [accountId, slug],
      limit: 1,
    );
    if (rows.isEmpty) return null;
    final row = rows.single;
    return {
      ...jsonDecode(row['metadata_json']! as String) as Map<String, dynamic>,
      'revision': row['revision'],
      'is_downloaded': (row['downloaded'] as int) == 1,
    };
  }

  Future<void> saveBook({
    required String accountId,
    required Map<String, dynamic> book,
    String? revision,
    bool? downloaded,
  }) async {
    final slug = book['slug'] as String;
    await _database.transaction((txn) async {
      final existing = await txn.query(
        'books',
        columns: ['downloaded', 'revision'],
        where: 'account_id = ? AND slug = ?',
        whereArgs: [accountId, slug],
        limit: 1,
      );
      final previousDownloaded = existing.isNotEmpty
          ? existing.single['downloaded'] as int
          : 0;
      final previousRevision = existing.isNotEmpty
          ? existing.single['revision'] as String
          : '';
      final values = {
        'metadata_json': jsonEncode(book),
        'revision': revision ?? previousRevision,
        'downloaded': downloaded == null
            ? previousDownloaded
            : (downloaded ? 1 : 0),
        'updated_at': DateTime.now().toUtc().toIso8601String(),
      };
      if (existing.isNotEmpty) {
        await txn.update(
          'books',
          values,
          where: 'account_id = ? AND slug = ?',
          whereArgs: [accountId, slug],
        );
      } else {
        await txn.insert('books', {
          'account_id': accountId,
          'slug': slug,
          ...values,
          'manifest_json': '{}',
          'manifest_etag': '',
        });
      }
    });
  }

  Future<Map<String, dynamic>?> getManifest(
    String accountId,
    String slug,
  ) async {
    final rows = await _database.query(
      'books',
      columns: ['manifest_json', 'manifest_etag'],
      where: 'account_id = ? AND slug = ?',
      whereArgs: [accountId, slug],
      limit: 1,
    );
    if (rows.isEmpty) return null;
    final row = rows.single;
    final manifest = jsonDecode(row['manifest_json']! as String);
    if (manifest is! Map<String, dynamic> || manifest.isEmpty) return null;
    return {...manifest, '_etag': row['manifest_etag'] as String};
  }

  Future<void> saveManifest({
    required String accountId,
    required Map<String, dynamic> manifest,
    required String etag,
  }) async {
    final book = manifest['book'];
    if (book is! Map<String, dynamic> || book['slug'] is! String) {
      throw const FormatException('Book manifest has no valid book metadata.');
    }
    await saveBook(
      accountId: accountId,
      book: book,
      revision: manifest['revision'] as String? ?? '',
    );
    await _database.update(
      'books',
      {'manifest_json': jsonEncode(manifest), 'manifest_etag': etag},
      where: 'account_id = ? AND slug = ?',
      whereArgs: [accountId, book['slug']],
    );
  }

  Future<bool> hasPendingChapterEdit({
    required String accountId,
    required String slug,
    required int chapterId,
    required String language,
  }) async {
    final rows = await _database.query(
      'pending_mutations',
      columns: ['mutation_id'],
      where: 'account_id = ? AND book_slug = ? AND chapter_id = ? AND language = ?',
      whereArgs: [accountId, slug, chapterId, language],
      limit: 1,
    );
    return rows.isNotEmpty;
  }

  Future<Map<String, dynamic>?> getChapter(
    String accountId,
    String slug,
    int chapterId,
    String language,
  ) async {
    final rows = await _database.query(
      'chapters',
      where: 'account_id = ? AND book_slug = ? AND chapter_id = ? AND language = ?',
      whereArgs: [accountId, slug, chapterId, language],
      limit: 1,
    );
    return rows.isEmpty ? null : rows.single;
  }

  Future<List<Map<String, dynamic>>> getChapters(
    String accountId,
    String slug,
    String language,
  ) => _database.query(
    'chapters',
    where: 'account_id = ? AND book_slug = ? AND language = ?',
    whereArgs: [accountId, slug, language],
    orderBy: 'chapter_id ASC',
  );

  Future<void> saveChapter({
    required String accountId,
    required String slug,
    required int chapterId,
    required String language,
    required String title,
    required String bodyMarkdown,
    required String etag,
    required int readingSeconds,
  }) async {
    await _database.insert('chapters', {
      'account_id': accountId,
      'book_slug': slug,
      'chapter_id': chapterId,
      'language': language,
      'title': title,
      'body_markdown': bodyMarkdown,
      'etag': etag,
      'reading_seconds': readingSeconds,
    }, conflictAlgorithm: ConflictAlgorithm.replace);
  }

  Future<void> deleteMissingChapters(
    String accountId,
    String slug,
    String language,
    Set<int> chapterIds,
  ) async {
    if (chapterIds.isEmpty) {
      await _database.delete(
        'chapters',
        where: 'account_id = ? AND book_slug = ? AND language = ?',
        whereArgs: [accountId, slug, language],
      );
      return;
    }
    final placeholders = List.filled(chapterIds.length, '?').join(',');
    await _database.delete(
      'chapters',
      where:
          'account_id = ? AND book_slug = ? AND language = ? '
          'AND chapter_id NOT IN ($placeholders)',
      whereArgs: [accountId, slug, language, ...chapterIds],
    );
  }

  Future<void> deleteCachedChapter(
    String accountId,
    String slug,
    int chapterId,
  ) async {
    await _database.transaction((txn) async {
      await txn.delete(
        'chapters',
        where: 'account_id = ? AND book_slug = ? AND chapter_id = ?',
        whereArgs: [accountId, slug, chapterId],
      );
      await txn.delete(
        'chapter_versions',
        where: 'account_id = ? AND book_slug = ? AND chapter_id = ?',
        whereArgs: [accountId, slug, chapterId],
      );
      await txn.delete(
        'pending_mutations',
        where: 'account_id = ? AND book_slug = ? AND chapter_id = ?',
        whereArgs: [accountId, slug, chapterId],
      );
    });
  }

  Future<List<String>> deleteCachedBook(String accountId, String slug) async {
    return _database.transaction((txn) async {
      final assets = await txn.query(
        'downloaded_assets',
        columns: ['local_path'],
        where: 'account_id = ? AND book_slug = ?',
        whereArgs: [accountId, slug],
      );
      await txn.delete(
        'chapters',
        where: 'account_id = ? AND book_slug = ?',
        whereArgs: [accountId, slug],
      );
      await txn.delete(
        'chapter_versions',
        where: 'account_id = ? AND book_slug = ?',
        whereArgs: [accountId, slug],
      );
      await txn.delete(
        'pending_mutations',
        where: 'account_id = ? AND book_slug = ?',
        whereArgs: [accountId, slug],
      );
      await txn.delete(
        'reading_progress',
        where: 'account_id = ? AND book_slug = ?',
        whereArgs: [accountId, slug],
      );
      await txn.delete(
        'downloaded_assets',
        where: 'account_id = ? AND book_slug = ?',
        whereArgs: [accountId, slug],
      );
      await txn.delete(
        'books',
        where: 'account_id = ? AND slug = ?',
        whereArgs: [accountId, slug],
      );
      return assets
          .map((asset) => asset['local_path'] as String?)
          .whereType<String>()
          .toList(growable: false);
    });
  }

  Future<void> markBookDownloaded(
    String accountId,
    String slug,
    bool downloaded,
  ) => _database.update(
    'books',
    {'downloaded': downloaded ? 1 : 0},
    where: 'account_id = ? AND slug = ?',
    whereArgs: [accountId, slug],
  );

  Future<Map<String, dynamic>?> getProgress(
    String accountId,
    String slug,
    String language,
  ) async {
    final rows = await _database.query(
      'reading_progress',
      where: 'account_id = ? AND book_slug = ? AND language = ?',
      whereArgs: [accountId, slug, language],
      limit: 1,
    );
    if (rows.isEmpty) return null;
    return {
      ...rows.single,
      'completed_chapters': (jsonDecode(
        rows.single['completed_chapters_json']! as String,
      ) as List<dynamic>).map((value) => value as int).toSet(),
    };
  }

  Future<List<Map<String, dynamic>>> getRecentProgress(
    String accountId, {
    int limit = 4,
  }) async {
    final rows = await _database.query(
      'reading_progress',
      where: 'account_id = ?',
      whereArgs: [accountId],
      orderBy: 'updated_at DESC',
      limit: limit,
    );
    return rows
        .map(
          (row) => {
            ...row,
            'completed_chapters': (jsonDecode(
              row['completed_chapters_json']! as String,
            ) as List<dynamic>).map((value) => value as int).toSet(),
          },
        )
        .toList(growable: false);
  }

  @override
  Future<List<Map<String, dynamic>>> getReadingProgressForStats(
    String accountId,
  ) async {
    final rows = await _database.query(
      'reading_progress',
      where: 'account_id = ?',
      whereArgs: [accountId],
    );
    return rows
        .map(
          (row) => {
            ...row,
            'completed_chapters': (jsonDecode(
              row['completed_chapters_json']! as String,
            ) as List<dynamic>).map((value) => value as int).toSet(),
          },
        )
        .toList(growable: false);
  }

  @override
  Future<List<Map<String, dynamic>>> getReadingCompletionHistoryForStats(
    String accountId,
  ) => _database.query(
    'reading_completion_history',
    where: 'account_id = ?',
    whereArgs: [accountId],
    orderBy: 'completed_at ASC',
  );

  @override
  Future<List<Map<String, dynamic>>> getCachedChapterDurationsForStats(
    String accountId,
  ) => _database.query(
    'chapters',
    columns: ['book_slug', 'chapter_id', 'language', 'reading_seconds'],
    where: 'account_id = ?',
    whereArgs: [accountId],
  );

  @override
  Future<List<Map<String, dynamic>>> getCachedBooksForStats(
    String accountId,
  ) async {
    final rows = await _database.query(
      'books',
      columns: ['slug', 'metadata_json', 'manifest_json'],
      where: 'account_id = ?',
      whereArgs: [accountId],
    );
    return rows
        .map((row) {
          final metadata = jsonDecode(
            row['metadata_json']! as String,
          ) as Map<String, dynamic>;
          final manifest = jsonDecode(row['manifest_json']! as String);
          if (manifest is! Map<String, dynamic>) {
            throw const FormatException('Cached book manifest is invalid.');
          }
          return {...metadata, 'slug': row['slug'], 'manifest': manifest};
        })
        .toList(growable: false);
  }

  Future<void> saveProgress({
    required String accountId,
    required String slug,
    required String language,
    required int lastChapterId,
    required double scrollFraction,
    required Set<int> completedChapters,
    DateTime? completionAt,
  }) => _database.transaction((txn) async {
    final now = DateTime.now().toUtc().toIso8601String();
    await txn.insert('reading_progress', {
      'account_id': accountId,
      'book_slug': slug,
      'language': language,
      'last_chapter_id': lastChapterId,
      'scroll_fraction': scrollFraction.clamp(0, 1),
      'completed_chapters_json': jsonEncode(completedChapters.toList()..sort()),
      'updated_at': now,
    }, conflictAlgorithm: ConflictAlgorithm.replace);

    if (completionAt != null) {
      final completion = {
        'account_id': accountId,
        'book_slug': slug,
        'chapter_id': lastChapterId,
        'language': language,
        'completed_at': completionAt.toUtc().toIso8601String(),
      };
      await txn.insert(
        'reading_completion_history',
        completion,
        conflictAlgorithm: ConflictAlgorithm.ignore,
      );
      await txn.insert(
        'pending_reading_completions',
        completion,
        conflictAlgorithm: ConflictAlgorithm.ignore,
      );
    }
  });

  Future<List<Map<String, dynamic>>> getPendingReadingCompletions(
    String accountId,
  ) => _database.query(
    'pending_reading_completions',
    where: 'account_id = ?',
    whereArgs: [accountId],
    orderBy: 'completed_at ASC',
  );

  Future<void> removePendingReadingCompletion({
    required String accountId,
    required String slug,
    required int chapterId,
    required String language,
  }) => _database.delete(
    'pending_reading_completions',
    where:
        'account_id = ? AND book_slug = ? AND chapter_id = ? AND language = ?',
    whereArgs: [accountId, slug, chapterId, language],
  );

  Future<void> saveLocalChapterEdit({
    required String mutationId,
    required String accountId,
    required String slug,
    required int chapterId,
    required String language,
    required String title,
    required String bodyMarkdown,
    required String etag,
    required int readingSeconds,
    required Map<String, dynamic> payload,
  }) async {
    final now = DateTime.now().toUtc().toIso8601String();
    await _database.transaction((txn) async {
      await txn.insert('chapters', {
        'account_id': accountId,
        'book_slug': slug,
        'chapter_id': chapterId,
        'language': language,
        'title': title,
        'body_markdown': bodyMarkdown,
        'etag': etag,
        'reading_seconds': readingSeconds,
      }, conflictAlgorithm: ConflictAlgorithm.replace);
      await txn.delete(
        'pending_mutations',
        where: 'account_id = ? AND book_slug = ? AND chapter_id = ? AND language = ?',
        whereArgs: [accountId, slug, chapterId, language],
      );
      await txn.insert('pending_mutations', {
        'mutation_id': mutationId,
        'account_id': accountId,
        'book_slug': slug,
        'chapter_id': chapterId,
        'language': language,
        'payload_json': jsonEncode(payload),
        'base_revision': etag,
        'state': 'pending',
        'attempts': 0,
        'created_at': now,
      }, conflictAlgorithm: ConflictAlgorithm.replace);
    });
  }

  Future<List<Map<String, dynamic>>> getPendingChapterEdits(
    String accountId,
  ) async {
    final rows = await _database.query(
      'pending_mutations',
      where: 'account_id = ? AND state = ?',
      whereArgs: [accountId, 'pending'],
      orderBy: 'created_at ASC',
    );
    return rows
        .map(
          (row) => {
            ...row,
            'payload': jsonDecode(
              row['payload_json']! as String,
            ) as Map<String, dynamic>,
          },
        )
        .toList();
  }

  Future<String?> getChapterEditState({
    required String accountId,
    required String slug,
    required int chapterId,
    required String language,
  }) async {
    final rows = await _database.query(
      'pending_mutations',
      columns: ['state'],
      where: 'account_id = ? AND book_slug = ? AND chapter_id = ? AND language = ?',
      whereArgs: [accountId, slug, chapterId, language],
      orderBy: 'created_at DESC',
      limit: 1,
    );
    return rows.isEmpty ? null : rows.single['state'] as String?;
  }

  Future<void> setChapterEditState(String mutationId, String state) async {
    await _database.update(
      'pending_mutations',
      {'state': state, 'attempts': 1},
      where: 'mutation_id = ?',
      whereArgs: [mutationId],
    );
  }

  Future<void> removeChapterEdit(String mutationId) => _database.delete(
    'pending_mutations',
    where: 'mutation_id = ?',
    whereArgs: [mutationId],
  );

  Future<void> saveChapterVersion({
    required String accountId,
    required String slug,
    required int chapterId,
    required String language,
    required String title,
    required String bodyMarkdown,
    required String etag,
    required String reason,
  }) async {
    await _database.insert('chapter_versions', {
      'account_id': accountId,
      'book_slug': slug,
      'chapter_id': chapterId,
      'language': language,
      'title': title,
      'body_markdown': bodyMarkdown,
      'etag': etag,
      'reason': reason,
      'captured_at': DateTime.now().toUtc().toIso8601String(),
    });
  }

  Future<List<Map<String, dynamic>>> getChapterVersions({
    required String accountId,
    required String slug,
    required int chapterId,
    required String language,
  }) => _database.query(
    'chapter_versions',
    where:
        'account_id = ? AND book_slug = ? AND chapter_id = ? AND language = ?',
    whereArgs: [accountId, slug, chapterId, language],
    orderBy: 'captured_at DESC, version_id DESC',
  );

  Future<void> queueChapterEdit({
    required String mutationId,
    required String accountId,
    required String slug,
    required int chapterId,
    required String language,
    required Map<String, dynamic> payload,
    required String baseRevision,
  }) async {
    await _database.insert('pending_mutations', {
      'mutation_id': mutationId,
      'account_id': accountId,
      'book_slug': slug,
      'chapter_id': chapterId,
      'language': language,
      'payload_json': jsonEncode(payload),
      'base_revision': baseRevision,
      'state': 'pending',
      'attempts': 0,
      'created_at': DateTime.now().toUtc().toIso8601String(),
    }, conflictAlgorithm: ConflictAlgorithm.replace);
  }
}
