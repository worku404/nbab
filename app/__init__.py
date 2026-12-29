import os
import uuid
from datetime import timedelta
from flask import Flask, request, g
from app.services.background_music import BACKGROUND_MUSIC_FILENAME
from app.services.content import ContentService
from app.services.books import BookService
from app.services.book_repository import DatabaseBookRepository
from app.services.draft_editor import DraftEditorService
from app.services.pdf_jobs import PdfJobRepository
from app.services.storage import B2StorageService
from app.services.local_storage import LocalFileStorage
from app.services.dispatcher import GitHubActionsDispatcher, LocalProcessDispatcher
from app.services.runtime_config import RuntimeConfig, RuntimeConfigurationError
from app.services.likes import LikesService
from app.services.tts import TTSService
from app.services.user import UserService
from app.pro import ProService
from app.services.db import DatabaseService

def create_app(test_config=None):
    # Initialize the Flask application
    app = Flask(__name__, instance_relative_config=True)

    runtime = RuntimeConfig.from_env()
    database_url = os.environ.get('NEON_DB') or os.environ.get('DATABASE_URL')
    is_vercel = bool(os.environ.get('VERCEL'))
    default_db_dir = '/tmp' if is_vercel else app.instance_path
    default_db_path = os.path.join(default_db_dir, 'likes.sqlite3')
    default_cache_dir = os.path.join(app.instance_path, 'audio_cache')
    default_cache_dir_en = os.path.join(app.instance_path, 'audio_cache_en')

    if runtime.mode == 'local':
        if runtime.database_path is None or runtime.storage_root is None:
            raise RuntimeConfigurationError(
                "Local runtime requires LOCAL_DATABASE_PATH and LOCAL_STORAGE_ROOT."
            )
        database_path = str(runtime.database_path)
        default_cache_dir = str(runtime.database_path.parent / 'local_audio_cache')
        default_cache_dir_en = str(runtime.database_path.parent / 'local_audio_cache_en')
        storage_service = LocalFileStorage(runtime.storage_root)
        job_dispatcher = LocalProcessDispatcher(os.path.dirname(app.root_path))
    else:
        database_path = default_db_path
        storage_service = B2StorageService()
        job_dispatcher = GitHubActionsDispatcher()

    secret_key = os.environ.get('SECRET_KEY')
    if runtime.mode == 'local' and (not secret_key or not secret_key.strip()):
        raise RuntimeConfigurationError(
            "Missing required environment variable: SECRET_KEY (required for local runtime)"
        )
    session_cookie_secure = os.environ.get('SESSION_COOKIE_SECURE', '').lower() == 'true'

    # Configure default settings
    app.config.from_mapping(
        DATABASE_PATH=database_path,
        AUDIO_CACHE_DIR=default_cache_dir,
        AUDIO_CACHE_DIR_EN=default_cache_dir_en,
        BACKGROUND_MUSIC_PATH=os.path.join(
            app.root_path, '..', 'audio', BACKGROUND_MUSIC_FILENAME
        ),
        CONTENT_JSON_PATH=os.path.join(app.root_path, '..', 'data', 'sections.json'),
        CONTENT_EN_JSON_PATH=os.path.join(app.root_path, '..', 'data', 'sections_en.json'),
        BOOKS_DIR=os.path.join(app.root_path, '..', 'books'),
        SEND_FILE_MAX_AGE_DEFAULT=31536000,
        SECRET_KEY=secret_key or 'dev-key-placeholder-for-session-fallback',
        DATABASE_URL='' if runtime.mode == 'local' else database_url,
        PDF_RUNTIME=runtime.mode,
        LOCAL_STORAGE_ROOT=str(runtime.storage_root) if runtime.storage_root else None,
        MAX_CONTENT_LENGTH=None,
        PERMANENT_SESSION_LIFETIME=timedelta(days=30),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE='Lax',
        SESSION_COOKIE_SECURE=session_cookie_secure,
        MOBILE_ANNOUNCEMENT_ID=os.environ.get('MOBILE_ANNOUNCEMENT_ID', '').strip(),
        MOBILE_ANNOUNCEMENT_TITLE_EN=os.environ.get('MOBILE_ANNOUNCEMENT_TITLE_EN', '').strip(),
        MOBILE_ANNOUNCEMENT_TITLE_AM=os.environ.get('MOBILE_ANNOUNCEMENT_TITLE_AM', '').strip(),
        MOBILE_ANNOUNCEMENT_BODY_EN=os.environ.get('MOBILE_ANNOUNCEMENT_BODY_EN', '').strip(),
        MOBILE_ANNOUNCEMENT_BODY_AM=os.environ.get('MOBILE_ANNOUNCEMENT_BODY_AM', '').strip(),
        MOBILE_ANNOUNCEMENT_URL=os.environ.get('MOBILE_ANNOUNCEMENT_URL', '').strip(),
    )

    if test_config:
        app.config.from_mapping(test_config)

    # Ensure cache folders exist
    try:
        os.makedirs(app.config['AUDIO_CACHE_DIR'], exist_ok=True)
        os.makedirs(app.config['AUDIO_CACHE_DIR_EN'], exist_ok=True)
    except OSError:
        pass

    # Initialize Services and attach to app context or app config
    db_service = DatabaseService(
        db_path=app.config['DATABASE_PATH'],
        database_url=app.config.get('DATABASE_URL')
    )
    content_service = ContentService(
        data_path=app.config['CONTENT_JSON_PATH'],
        data_path_en=app.config.get('CONTENT_EN_JSON_PATH')
    )
    book_repository = DatabaseBookRepository(db_service=db_service)
    pdf_job_repository = PdfJobRepository(db_service=db_service)
    book_service = BookService(
        books_dir=app.config['BOOKS_DIR'],
        content_service=content_service,
        book_repository=book_repository
    )
    likes_service = LikesService(db_service=db_service)
    tts_service = TTSService(
        cache_dir=app.config['AUDIO_CACHE_DIR'],
        cache_dir_en=app.config.get('AUDIO_CACHE_DIR_EN')
    )
    user_service = UserService(db_service=db_service)
    pro_service = ProService(db_service=db_service)
    draft_editor_service = DraftEditorService(
        book_repository=book_repository,
        pdf_job_repository=pdf_job_repository,
        storage_service=storage_service,
        job_dispatcher=job_dispatcher,
    )
    
    # Store services on the app object for easy retrieval in blueprints/routes
    app.db_service = db_service
    app.content_service = content_service
    app.book_repository = book_repository
    app.pdf_job_repository = pdf_job_repository
    app.storage_service = storage_service
    app.job_dispatcher = job_dispatcher
    app.book_service = book_service
    app.likes_service = likes_service
    app.tts_service = tts_service
    app.user_service = user_service
    app.pro_service = pro_service
    app.draft_editor_service = draft_editor_service

    # Register context teardown for database connections
    app.teardown_appcontext(DatabaseService.close_db)

    # Before request hook to ensure every visitor has a tracking cookie
    @app.before_request
    def ensure_visitor_id():
        if 'visitor_id' not in request.cookies:
            # Generate a new unique tracking identifier
            g.visitor_id = str(uuid.uuid4())
            g.visitor_id_new = True
        else:
            g.visitor_id = request.cookies.get('visitor_id')
            g.visitor_id_new = False

    # After request hook to set the cookie in the browser
    @app.after_request
    def set_visitor_cookie(response):
        if getattr(g, 'visitor_id_new', False):
            # Set cookie for 1 year, secure/httponly for standard tracking
            response.set_cookie(
                'visitor_id',
                g.visitor_id,
                max_age=365 * 24 * 60 * 60,  # 1 year in seconds
                httponly=True,
                samesite='Lax'
            )
        if request.path.startswith('/static/'):
            if request.args.get('v'):
                response.headers['Cache-Control'] = (
                    'public, max-age=31536000, immutable'
                )
            else:
                response.headers['Cache-Control'] = (
                    'public, max-age=3600, stale-while-revalidate=86400'
                )
        return response

    # Register blueprints and routes
    from app.web import bp as main_bp
    from app.admin import bp as admin_bp
    from app.mobile.routes import bp as mobile_bp
    from app.mobile.uploads import bp as mobile_uploads_bp

    app.register_blueprint(main_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(mobile_bp)
    app.register_blueprint(mobile_uploads_bp)

    return app
