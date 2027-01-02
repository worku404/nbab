import re
import uuid

from flask import Blueprint, abort, current_app, jsonify, request, url_for

from app.request_context import viewer_context
from app.services.dispatcher import DispatcherConfigError, DispatcherError
from app.services.pdf_jobs import (
    ActiveJobExistsError,
    JobStatus,
    PdfJobRepository,
    PdfJobValidationError,
    ProcessingMode,
    UploadQuotaExceededError,
)
from app.services.storage import StorageConfigurationError, StorageOperationError

bp = Blueprint('mobile_uploads', __name__)
_SHA256_RE = re.compile(r'^[0-9a-f]{64}$')


@bp.route('/api/uploads/presign', methods=['POST'])
def presign_pdf_upload():
    db_available, username, is_admin = viewer_context()
    if not db_available:
        return jsonify({'error': 'Database offline'}), 503
    if not username:
        return jsonify({'error': 'Unauthorized'}), 401

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({'error': 'JSON request body is required.'}), 400

    filename = str(data.get('filename') or '').strip()
    if not filename or not filename.lower().endswith('.pdf'):
        return jsonify({'error': 'Only .pdf files are supported.'}), 400

    content_type = str(data.get('content_type') or '').strip().lower()
    if content_type != 'application/pdf':
        return jsonify({'error': 'content_type must be application/pdf.'}), 400

    raw_size = data.get('file_size_bytes')
    if isinstance(raw_size, bool) or not isinstance(raw_size, int):
        return jsonify({'error': 'file_size_bytes must be an integer.'}), 400

    raw_sha256 = data.get('sha256')
    pdf_sha256 = None
    if raw_sha256 is not None and str(raw_sha256).strip() != '':
        pdf_sha256 = str(raw_sha256).strip().lower()
        if not _SHA256_RE.match(pdf_sha256):
            return jsonify({'error': 'sha256 must be a 64-character hex digest.'}), 400

    if data.get('translate_to_amharic') not in (None, False):
        return jsonify({
            'error': 'Translation is selected automatically from the PDF language.'
        }), 400

    raw_processing_mode = data.get('processing_mode')
    try:
        processing_mode = (
            ProcessingMode.STANDARD
            if raw_processing_mode is None
            else ProcessingMode.validate(raw_processing_mode)
        )
    except PdfJobValidationError as exc:
        return jsonify({'error': str(exc)}), 400

    is_pro = current_app.pro_service.is_pro(username)
    _, max_size_bytes, max_pages = PdfJobRepository.upload_limits_for(
        is_admin=is_admin,
        is_pro=is_pro,
    )
    pdf_b2_key = f"uploads/{username}/{uuid.uuid4().hex}.pdf"

    try:
        job = current_app.pdf_job_repository.create_job(
            owner_username=username,
            pdf_b2_key=pdf_b2_key,
            file_size_bytes=raw_size,
            pdf_sha256=pdf_sha256,
            is_admin=is_admin,
            is_pro=is_pro,
            processing_mode=processing_mode,
        )
    except PdfJobValidationError as exc:
        return jsonify({'error': str(exc)}), 400
    except ActiveJobExistsError as exc:
        return jsonify({'error': str(exc)}), 409
    except UploadQuotaExceededError as exc:
        return jsonify({'error': str(exc)}), 429

    try:
        upload_url = current_app.storage_service.create_presigned_upload_url(
            pdf_b2_key,
            content_type='application/pdf',
            expires_in=900,
        )
    except (StorageConfigurationError, StorageOperationError) as exc:
        current_app.pdf_job_repository.update_job(
            job['job_id'],
            status=JobStatus.FAILED,
            error_message=str(exc),
        )
        return jsonify({'error': str(exc)}), 503

    return jsonify({
        'job_id': job['job_id'],
        'upload_url': upload_url,
        'pdf_b2_key': pdf_b2_key,
        'max_size_bytes': max_size_bytes,
        'max_pages': max_pages,
        'upload_destination': (
            'local filesystem'
            if current_app.config['PDF_RUNTIME'] == 'local'
            else 'cloud storage'
        ),
    }), 200


@bp.route('/api/uploads/<job_id>/presign', methods=['POST'])
def refresh_pdf_upload_url(job_id: str):
    db_available, username, is_admin = viewer_context()
    if not db_available:
        return jsonify({'error': 'Database offline'}), 503
    if not username:
        return jsonify({'error': 'Unauthorized'}), 401
    is_pro = current_app.pro_service.is_pro(username)
    _, max_size_bytes, max_pages = PdfJobRepository.upload_limits_for(
        is_admin=is_admin,
        is_pro=is_pro,
    )

    job = current_app.pdf_job_repository.get_job(job_id)
    if not job or (job['owner_username'] != username and not is_admin):
        return jsonify({'error': 'Job not found'}), 404
    if job['status'] != JobStatus.UPLOADING:
        return jsonify({
            'error': f"Job cannot accept an upload from status '{job['status']}'."
        }), 409

    try:
        upload_url = current_app.storage_service.create_presigned_upload_url(
            job['pdf_b2_key'],
            content_type='application/pdf',
            expires_in=900,
        )
    except (StorageConfigurationError, StorageOperationError) as exc:
        return jsonify({'error': str(exc)}), 503

    return jsonify({
        'job_id': job['job_id'],
        'upload_url': upload_url,
        'pdf_b2_key': job['pdf_b2_key'],
        'max_size_bytes': max_size_bytes,
        'max_pages': max_pages,
        'upload_destination': (
            'local filesystem'
            if current_app.config['PDF_RUNTIME'] == 'local'
            else 'cloud storage'
        ),
    }), 200


@bp.route('/api/uploads/<job_id>/start', methods=['POST'])
def start_pdf_upload_job(job_id: str):
    db_available, username, is_admin = viewer_context()
    if not db_available:
        return jsonify({'error': 'Database offline'}), 503
    if not username:
        return jsonify({'error': 'Unauthorized'}), 401

    job = current_app.pdf_job_repository.get_job(job_id)
    if not job or (job['owner_username'] != username and not is_admin):
        return jsonify({'error': 'Job not found'}), 404

    if job['status'] != JobStatus.UPLOADING:
        return jsonify({
            'error': f"Job cannot be started from status '{job['status']}'."
        }), 409

    upload_data = request.get_json(silent=True) or {}
    original_filename = (
        str(upload_data.get('filename') or '')
        .replace('\\', '/')
        .rsplit('/', 1)[-1]
        .strip()[:255]
    )

    try:
        actual_size_bytes = current_app.storage_service.get_object_size(
            job['pdf_b2_key']
        )
    except (StorageConfigurationError, StorageOperationError) as exc:
        return jsonify({'error': str(exc)}), 503

    if actual_size_bytes is None:
        return jsonify({'error': 'Uploaded PDF was not found in object storage.'}), 400
    if actual_size_bytes != job['file_size_bytes']:
        return jsonify({
            'error': 'Uploaded PDF size does not match the size declared before upload.'
        }), 400

    current_app.pdf_job_repository.update_job(
        job_id,
        status=JobStatus.QUEUED,
        stage_message='Queued for background worker',
        progress_percent=5,
    )
    current_app.pdf_job_repository.add_event(
        job_id,
        'upload_complete',
        'upload',
        'PDF uploaded and ready for processing',
        {'file_size_bytes': job['file_size_bytes'], 'filename': original_filename},
    )
    current_app.pdf_job_repository.add_event(
        job_id,
        'job_queued',
        'startup',
        'Waiting for a processing worker',
    )

    try:
        current_app.job_dispatcher.dispatch_pdf_job(job_id)
    except DispatcherConfigError as exc:
        current_app.pdf_job_repository.update_job(
            job_id,
            status=JobStatus.FAILED,
            error_message=str(exc),
        )
        return jsonify({'error': str(exc)}), 503
    except DispatcherError as exc:
        current_app.pdf_job_repository.update_job(
            job_id,
            status=JobStatus.FAILED,
            error_message=str(exc),
        )
        return jsonify({'error': str(exc)}), 502

    return jsonify({
        'job_id': job_id,
        'status': JobStatus.QUEUED,
        'status_url': url_for('main.job_status_page', job_id=job_id),
    }), 202
