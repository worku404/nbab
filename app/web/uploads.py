"""PDF upload pages, local storage upload endpoint, and job status/cancel/retry routes."""

from __future__ import annotations

from flask import abort, current_app, jsonify, make_response, render_template, request

from app.request_context import viewer_context as _viewer_context
from app.services.dispatcher import DispatcherConfigError, DispatcherError
from app.services.pdf_jobs import (
    JobStatus,
    PdfJobRepository,
    PdfJobValidationError,
    ProcessingMode,
)
from app.services.storage import StorageConfigurationError, StorageOperationError
from app.web import _get_ui_lang, bp


@bp.route('/api/local-storage/upload', methods=['PUT'])
def local_pdf_upload():
    if current_app.config['PDF_RUNTIME'] != 'local':
        abort(404)
    db_available, username, is_admin = _viewer_context()
    if not db_available:
        return jsonify({'error': 'Database offline'}), 503
    if not username:
        return jsonify({'error': 'Unauthorized'}), 401

    object_key = request.args.get('object_key', '')
    try:
        job = current_app.pdf_job_repository.get_job_by_storage_key(object_key)
    except PdfJobValidationError as exc:
        return jsonify({'error': str(exc)}), 400
    if not job or (job['owner_username'] != username and not is_admin):
        return jsonify({'error': 'Job not found'}), 404
    if job['status'] != JobStatus.UPLOADING:
        return jsonify({
            'error': f"Job cannot accept an upload from status '{job['status']}'."
        }), 409
    if request.mimetype != 'application/pdf':
        return jsonify({'error': 'Content-Type must be application/pdf.'}), 400
    content_length = request.content_length
    if content_length is None or content_length != job['file_size_bytes']:
        return jsonify({'error': 'Uploaded file size does not match the upload request.'}), 400
    is_pro = current_app.pro_service.is_pro(username)
    _, max_file_size_bytes, _ = PdfJobRepository.upload_limits_for(
        is_admin=is_admin,
        is_pro=is_pro,
    )
    if (
        max_file_size_bytes is not None
        and content_length > max_file_size_bytes
    ):
        max_size_mb = max_file_size_bytes // (1024 * 1024)
        return jsonify({
            'error': f'PDF exceeds maximum allowed size of {max_size_mb} MB.'
        }), 413

    pdf_bytes = request.get_data(cache=False, as_text=False)
    if len(pdf_bytes) != job['file_size_bytes']:
        return jsonify({'error': 'Uploaded file size does not match the upload request.'}), 400
    try:
        current_app.storage_service.upload_bytes(
            object_key,
            pdf_bytes,
            'application/pdf',
        )
    except StorageOperationError as exc:
        return jsonify({'error': str(exc)}), 500
    return '', 204


def _render_upload_page(processing_mode: str):
    validated_mode = ProcessingMode.validate(processing_mode)
    db_available, username, is_admin = _viewer_context()
    is_pro = bool(username and current_app.pro_service.is_pro(username))
    daily_limit, max_file_size_bytes, max_pages = (
        PdfJobRepository.upload_limits_for(is_admin=is_admin, is_pro=is_pro)
    )
    pro_daily_limit, pro_max_file_size_bytes, pro_max_pages = (
        PdfJobRepository.upload_limits_for(is_pro=True)
    )
    assert pro_daily_limit is not None
    assert pro_max_file_size_bytes is not None
    assert pro_max_pages is not None
    is_unlimited_uploads = max_file_size_bytes is None
    can_upgrade_to_pro = not (is_admin or is_pro)
    max_size_mb = (
        None
        if max_file_size_bytes is None
        else max_file_size_bytes // (1024 * 1024)
    )
    pro_max_size_mb = pro_max_file_size_bytes // (1024 * 1024)
    ui_lang = _get_ui_lang()
    recent_jobs = []
    used_today = 0
    active_job = None
    remaining_today = daily_limit

    if db_available and username:
        recent_jobs = current_app.pdf_job_repository.list_user_jobs(username, limit=10)
        used_today = current_app.pdf_job_repository.count_recent_jobs(username, hours=24)
        active_job = next((j for j in recent_jobs if j.get('status') in JobStatus.ACTIVE), None)
        remaining_today = (
            None
            if daily_limit is None
            else max(0, daily_limit - used_today)
        )

    return render_template(
        'upload.html',
        ui_lang=ui_lang,
        db_available=db_available,
        username=username,
        is_admin=is_admin,
        is_pro=is_pro,
        is_unlimited_uploads=is_unlimited_uploads,
        can_upgrade_to_pro=can_upgrade_to_pro,
        recent_jobs=recent_jobs,
        used_today=used_today,
        remaining_today=remaining_today,
        daily_limit=daily_limit,
        max_size_mb=max_size_mb,
        max_pages=max_pages,
        pro_daily_limit=pro_daily_limit,
        pro_max_size_mb=pro_max_size_mb,
        pro_max_pages=pro_max_pages,
        active_job=active_job,
        processing_mode=validated_mode,
    )


@bp.route('/upload')
def upload_page():
    return _render_upload_page('standard')


@bp.route('/summarize')
def summarize_page():
    return _render_upload_page('summarize')


@bp.route('/jobs/<job_id>')
def job_status_page(job_id):
    db_available, username, is_admin = _viewer_context()
    ui_lang = _get_ui_lang()
    if not db_available:
        abort(503)
    if not username:
        return render_template(
            'job_status.html',
            ui_lang=ui_lang,
            db_available=db_available,
            username=None,
            is_admin=False,
            job=None,
            auth_required=True,
        )

    job = current_app.pdf_job_repository.get_job(job_id)
    if not job or (job['owner_username'] != username and not is_admin):
        abort(404)
    current_app.pdf_job_repository.reconcile_stale_job(job_id)
    job = current_app.pdf_job_repository.get_job(job_id)

    ready_chapters = 0
    ready_chapter_list = []
    if job.get('book_slug'):
        sidebar = current_app.book_repository.get_chapters_sidebar(job['book_slug'])
        by_id = {}
        use_amharic = _get_ui_lang() == 'am'
        for chapter in sidebar:
            chapter_id = int(chapter['id'])
            title = (chapter.get('title') if use_amharic else chapter.get('title_en')) or chapter.get('title') or chapter.get('title_en') or f"Chapter {chapter_id}"
            languages = list(chapter.get('languages') or [])
            by_id[chapter_id] = {
                'id': chapter_id,
                'title': title,
                'needs_review': bool(chapter.get('needs_review')),
                'languages': languages,
                'translation_pending': 'en' in languages and 'am' not in languages,
            }
        ready_chapter_list = list(by_id.values())
        ready_chapters = len(ready_chapter_list)

    return render_template(
        'job_status.html',
        ui_lang=ui_lang,
        db_available=db_available,
        username=username,
        is_admin=is_admin,
        job=job,
        ready_chapters=ready_chapters,
        auth_required=False,
    )


@bp.route('/api/jobs/<job_id>')
def get_job_status(job_id):
    db_available, username, is_admin = _viewer_context()
    if not db_available:
        return jsonify({'error': 'Database offline'}), 503
    if not username:
        return jsonify({'error': 'Unauthorized'}), 401

    job = current_app.pdf_job_repository.get_job(job_id)
    if not job or (job['owner_username'] != username and not is_admin):
        return jsonify({'error': 'Job not found'}), 404
    current_app.pdf_job_repository.reconcile_stale_job(job_id)
    job = current_app.pdf_job_repository.get_job(job_id)

    ready_chapter_list = []
    if job.get('book_slug'):
        sidebar = current_app.book_repository.get_chapters_sidebar(job['book_slug'])
        by_id = {}
        use_amharic = _get_ui_lang() == 'am'
        for chapter in sidebar:
            chapter_id = int(chapter['id'])
            title = (chapter.get('title') if use_amharic else chapter.get('title_en')) or chapter.get('title') or chapter.get('title_en') or f"Chapter {chapter_id}"
            languages = list(chapter.get('languages') or [])
            by_id[chapter_id] = {
                'id': chapter_id,
                'title': title,
                'needs_review': bool(chapter.get('needs_review')),
                'languages': languages,
                'translation_pending': 'en' in languages and 'am' not in languages,
            }
        ready_chapter_list = list(by_id.values())
    ready_chapters = len(ready_chapter_list)

    response_payload = {
        'job_id': job['job_id'],
        'owner_username': job['owner_username'],
        'book_slug': job.get('book_slug'),
        'ready_chapters': ready_chapters,
        'ready_chapter_list': ready_chapter_list,
        'status': job['status'],
        'stage_message': job.get('stage_message'),
        'progress_percent': job.get('progress_percent', 0),
        'page_count': job.get('page_count'),
        'file_size_bytes': job.get('file_size_bytes'),
        'error_message': job.get('error_message'),
        'created_at': job.get('created_at'),
        'updated_at': job.get('updated_at'),
    }
    try:
        after_event_id = max(0, int(request.args.get('after_event_id', '0')))
    except (TypeError, ValueError):
        after_event_id = 0
    if request.args.get('include_events', 'true').strip().lower() == 'false':
        events = []
    else:
        events = current_app.pdf_job_repository.list_events(
            job_id,
            after_event_id=after_event_id,
            limit=500,
        )
    response_payload['events'] = events
    response_payload['events_last_id'] = events[-1]['event_id'] if events else after_event_id
    return jsonify(response_payload), 200


@bp.route('/api/jobs/<job_id>/cancel', methods=['POST'])
def cancel_job_api(job_id):
    db_available, username, is_admin = _viewer_context()
    if not db_available:
        return jsonify({'error': 'Database offline'}), 503
    if not username:
        return jsonify({'error': 'Unauthorized'}), 401

    try:
        job = current_app.pdf_job_repository.get_job(job_id)
    except Exception as exc:
        return jsonify({'error': f'Could not load the job to cancel it: {exc}'}), 503
    if not job or (job['owner_username'] != username and not is_admin):
        return jsonify({'error': 'Job not found'}), 404

    if job['status'] not in JobStatus.ACTIVE:
        return jsonify({'error': f"Job cannot be cancelled from status '{job['status']}'."}), 409

    already_cancelling = job['status'] == JobStatus.CANCELLING
    try:
        if already_cancelling:
            updated = job
        else:
            updated = current_app.pdf_job_repository.update_job(
                job_id,
                status=JobStatus.CANCELLING,
                stage_message='Cancellation requested; waiting for the worker to stop',
                error_message='Cancellation requested by user',
            )
        cancel_worker = getattr(current_app.job_dispatcher, 'cancel_pdf_job', None)
        try:
            stopped_immediately = bool(cancel_worker(job_id)) if callable(cancel_worker) else False
        except Exception as exc:
            current_app.logger.exception('Could not stop PDF worker for job %s', job_id)
            error_message = f'Could not stop the processing worker: {exc}'[:1000]
            try:
                current_app.pdf_job_repository.update_job(
                    job_id,
                    status=JobStatus.FAILED,
                    stage_message='Cancellation failed',
                    error_message=error_message,
                    allow_from_cancelling=True,
                )
                current_app.pdf_job_repository.add_event(
                    job_id,
                    'job_failed',
                    'startup',
                    error_message,
                    {'failure_kind': type(exc).__name__},
                )
            except Exception as persist_exc:
                current_app.logger.exception(
                    'Could not record cancellation failure for job %s', job_id
                )
                return jsonify({
                    'error': f'{error_message} Could not save failure state: {persist_exc}'
                }), 503
            return jsonify({
                'error': error_message,
                'status': JobStatus.FAILED,
            }), 503
        if stopped_immediately:
            updated = current_app.pdf_job_repository.update_job(
                job_id,
                status=JobStatus.CANCELLED,
                stage_message='Processing cancelled by the user',
                error_message='Cancelled by user',
                allow_from_cancelling=True,
            )
            current_app.pdf_job_repository.add_event(
                job_id,
                'job_cancelled',
                'startup',
                'The processing run was stopped or had already ended',
            )
        elif not already_cancelling:
            current_app.pdf_job_repository.add_event(
                job_id,
                'job_cancel_requested',
                'startup',
                'Cancellation requested; waiting for the current operation to finish',
            )
    except Exception as exc:
        try:
            latest = current_app.pdf_job_repository.get_job(job_id)
        except Exception:
            latest = None
        if latest and latest.get('status') not in JobStatus.ACTIVE:
            return jsonify({
                'error': f"The job became '{latest['status']}' before cancellation could be applied.",
                'status': latest['status'],
            }), 409
        return jsonify({'error': f'Could not confirm the cancellation request: {exc}'}), 503
    return jsonify({
        'job_id': updated['job_id'],
        'status': updated['status'],
        'stage_message': updated.get('stage_message'),
        'error_message': updated.get('error_message'),
        'cancellation_complete': stopped_immediately,
    }), 202


@bp.route('/api/jobs/<job_id>/retry', methods=['POST'])
def retry_job_api(job_id):
    db_available, username, is_admin = _viewer_context()
    if not db_available:
        return jsonify({'error': 'Database offline'}), 503
    if not username:
        return jsonify({'error': 'Unauthorized'}), 401

    try:
        job = current_app.pdf_job_repository.get_job(job_id)
    except Exception as exc:
        return jsonify({'error': f'Could not load the job to retry it: {exc}'}), 503
    if not job or (job['owner_username'] != username and not is_admin):
        return jsonify({'error': 'Job not found'}), 404

    current_app.pdf_job_repository.reconcile_stale_job(job_id)
    job = current_app.pdf_job_repository.get_job(job_id)
    if job is None:
        return jsonify({'error': 'Job not found'}), 404

    if job['status'] not in {JobStatus.FAILED, JobStatus.CANCELLED}:
        return jsonify({'error': f"Only failed or cancelled jobs can be retried (current: '{job['status']}')."}), 409

    try:
        if not is_admin and current_app.pdf_job_repository.has_active_job(username):
            return jsonify({'error': 'You already have an active PDF processing job.'}), 409
    except Exception as exc:
        return jsonify({'error': f'Could not check the active job limit: {exc}'}), 503

    try:
        actual_size_bytes = current_app.storage_service.get_object_size(
            job['pdf_b2_key']
        )
    except (StorageConfigurationError, StorageOperationError) as exc:
        return jsonify({'error': str(exc)}), 503

    if actual_size_bytes is None:
        return jsonify({'error': 'Source PDF is no longer in storage. Please upload again.'}), 400
    if actual_size_bytes != job['file_size_bytes']:
        return jsonify({
            'error': 'Source PDF size does not match the size declared before upload.'
        }), 400

    try:
        current_app.pdf_job_repository.update_job(
            job_id,
            status=JobStatus.QUEUED,
            stage_message='Retry queued; resuming from saved progress when available',
            progress_percent=job.get('progress_percent', 5),
            clear_error=True,
            allow_from_failed=True,
            return_updated=False,
        )
    except Exception as exc:
        # update_job commits before it reads the updated row back. If the
        # connection drops during that read, the retry may already be queued.
        # Re-read the authoritative status before returning an error or leaving
        # a queued job without a worker.
        try:
            queued_job = current_app.pdf_job_repository.get_job(job_id)
        except Exception:
            queued_job = None
        if not queued_job or queued_job.get('status') != JobStatus.QUEUED:
            current_app.logger.exception('Could not queue retry for PDF job %s', job_id)
            return jsonify({
                'error': 'The retry could not be confirmed because the job database did not respond. Refresh the job status before trying again; the saved checkpoint is retained.',
                'detail': str(exc),
            }), 503
        current_app.logger.warning(
            'Retry state for PDF job %s was confirmed as queued after an ambiguous database error',
            job_id,
        )

    # Event history is useful to the status page, but it must not prevent an
    # already-queued job from being dispatched if the event insert alone fails.
    try:
        current_app.pdf_job_repository.add_event(
            job_id,
            'job_requeued',
            'startup',
            'Retry queued; the worker will resume from saved progress when available',
        )
    except Exception:
        current_app.logger.exception('Retry was queued but its event could not be recorded for job %s', job_id)

    try:
        current_app.job_dispatcher.dispatch_pdf_job(job_id)
    except DispatcherConfigError as exc:
        try:
            current_app.pdf_job_repository.update_job(
                job_id,
                status=JobStatus.FAILED,
                error_message=str(exc),
            )
            current_app.pdf_job_repository.add_event(
                job_id, 'job_failed', 'startup', 'Could not start the background worker',
                {'failure_kind': type(exc).__name__},
            )
        except Exception:
            current_app.logger.exception('Could not persist retry dispatch failure for job %s', job_id)
        return jsonify({'error': str(exc)}), 503
    except DispatcherError as exc:
        try:
            current_app.pdf_job_repository.update_job(
                job_id,
                status=JobStatus.FAILED,
                error_message=str(exc),
            )
            current_app.pdf_job_repository.add_event(
                job_id, 'job_failed', 'startup', 'Could not start the background worker',
                {'failure_kind': type(exc).__name__},
            )
        except Exception:
            current_app.logger.exception('Could not persist retry dispatch failure for job %s', job_id)
        return jsonify({'error': str(exc)}), 502

    return jsonify({
        'job_id': job_id,
        'status': JobStatus.QUEUED,
        'stage_message': 'Retry queued; resuming from saved progress when available',
    }), 202


@bp.route('/api/jobs/notifications')
def job_notifications_api():
    db_available, username, _ = _viewer_context()
    if not db_available:
        response = make_response(jsonify({'error': 'Database offline'}), 503)
    elif not username:
        response = make_response(jsonify({'error': 'Unauthorized'}), 401)
    else:
        jobs = current_app.pdf_job_repository.list_user_jobs(username, limit=5)
        has_active = any(j.get('status') in JobStatus.ACTIVE for j in jobs)
        response = make_response(jsonify({
            'has_active': has_active,
            'jobs': [
                {
                    'job_id': j['job_id'],
                    'status': j['status'],
                    'book_slug': j.get('book_slug'),
                    'stage_message': j.get('stage_message'),
                    'error_message': j.get('error_message'),
                    'updated_at': j.get('updated_at'),
                }
                for j in jobs
            ],
        }), 200)
    response.headers['Cache-Control'] = 'no-store'
    return response
