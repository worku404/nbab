/* PDF Upload & Job Status Tracker (Phase 2) */
(function () {
    'use strict';

    function formatBytes(bytes) {
        if (!bytes || bytes <= 0) return '0 B';
        const mb = bytes / (1024 * 1024);
        if (mb >= 1) return mb.toFixed(2) + ' MB';
        return Math.max(1, Math.round(bytes / 1024)) + ' KB';
    }

    function readPdfMagic(file) {
        return new Promise((resolve, reject) => {
            const reader = new FileReader();
            reader.onload = function () {
                const bytes = new Uint8Array(reader.result);
                const header = String.fromCharCode.apply(null, bytes);
                resolve(header === '%PDF-');
            };
            reader.onerror = function () {
                reject(new Error('Could not read the selected file.'));
            };
            reader.readAsArrayBuffer(file.slice(0, 5));
        });
    }

    function putToPresignedUrl(url, file, onProgress) {
        return new Promise((resolve, reject) => {
            const xhr = new XMLHttpRequest();
            xhr.open('PUT', url, true);
            xhr.setRequestHeader('Content-Type', 'application/pdf');
            xhr.upload.onprogress = function (evt) {
                if (evt.lengthComputable && typeof onProgress === 'function') {
                    onProgress(Math.round((evt.loaded / evt.total) * 100));
                }
            };
            xhr.onload = function () {
                if (xhr.status >= 200 && xhr.status < 300) {
                    resolve();
                } else {
                    reject(new Error('Direct storage upload failed (HTTP ' + xhr.status + ').'));
                }
            };
            xhr.onerror = function () {
                reject(new Error('Network error while uploading PDF to storage.'));
            };
            xhr.send(file);
        });
    }

    function initUploadForm() {
        const form = document.getElementById('pdf-upload-form');
        if (!form) return;

        const fileInput = document.getElementById('pdf-file-input');
        const dropzone = document.getElementById('pdf-dropzone');
        const fileNameEl = document.getElementById('pdf-file-name');
        const fileMetaEl = document.getElementById('pdf-file-meta');
        const submitBtn = document.getElementById('upload-submit-btn');
        const errorBox = document.getElementById('upload-error-box');
        const progressWrap = document.getElementById('upload-progress-wrap');
        const progressLabel = document.getElementById('upload-progress-label');
        const progressPct = document.getElementById('upload-progress-pct');
        const progressBar = document.getElementById('upload-progress-bar');

        const maxBytes = parseInt(form.dataset.maxBytes || '26214400', 10);
        const isBlocked = form.dataset.blocked === 'true';
        let selectedFile = null;

        function showError(msg) {
            errorBox.textContent = msg;
            errorBox.classList.remove('hidden');
        }

        function clearError() {
            errorBox.textContent = '';
            errorBox.classList.add('hidden');
        }

        function setProgress(label, pct) {
            progressWrap.classList.remove('hidden');
            progressLabel.textContent = label;
            progressPct.textContent = pct + '%';
            progressBar.style.width = pct + '%';
        }

        async function handleFileSelection(file) {
            clearError();
            selectedFile = null;
            submitBtn.disabled = true;

            if (!file) return;
            if (!file.name.toLowerCase().endsWith('.pdf')) {
                showError('Please select a valid .pdf file.');
                return;
            }
            if (file.size <= 0) {
                showError('The selected PDF file is empty.');
                return;
            }
            if (file.size > maxBytes) {
                showError('File exceeds the ' + Math.round(maxBytes / (1024 * 1024)) + ' MB limit.');
                return;
            }

            try {
                const hasPdfMagic = await readPdfMagic(file);
                if (!hasPdfMagic) {
                    showError('Selected file does not appear to be a valid PDF (%PDF- header missing).');
                    return;
                }
            } catch (err) {
                showError(err.message);
                return;
            }

            selectedFile = file;
            fileNameEl.textContent = file.name;
            fileMetaEl.textContent = formatBytes(file.size) + ' · Ready to upload';
            submitBtn.disabled = isBlocked;
        }

        fileInput.addEventListener('change', function () {
            if (fileInput.files && fileInput.files[0]) {
                handleFileSelection(fileInput.files[0]);
            }
        });

        dropzone.addEventListener('dragover', function (evt) {
            evt.preventDefault();
            dropzone.classList.add('dragover');
        });
        dropzone.addEventListener('dragleave', function () {
            dropzone.classList.remove('dragover');
        });
        dropzone.addEventListener('drop', function (evt) {
            evt.preventDefault();
            dropzone.classList.remove('dragover');
            if (evt.dataTransfer && evt.dataTransfer.files && evt.dataTransfer.files[0]) {
                handleFileSelection(evt.dataTransfer.files[0]);
            }
        });

        function setBusy(btn, busy, label) {
            if (window.NebabUI && typeof window.NebabUI.setButtonBusy === 'function') {
                window.NebabUI.setButtonBusy(btn, busy, label);
            } else if (btn) {
                btn.disabled = busy;
                if (busy && label) btn.textContent = label;
            }
        }

        document.querySelectorAll('.js-cancel-job').forEach(function (btn) {
            btn.addEventListener('click', async function () {
                const jid = btn.dataset.jobId;
                if (!jid) return;
                clearError();
                setBusy(btn, true, 'Cancelling...');
                try {
                    const resp = await fetch('/api/jobs/' + encodeURIComponent(jid) + '/cancel', {
                        method: 'POST',
                    });
                    const data = await resp.json();
                    if (!resp.ok) throw new Error(data.error || 'Could not cancel job.');
                    const banner = btn.closest('#active-job-banner');
                    if (banner) banner.remove();
                    window.location.reload();
                } catch (err) {
                    showError(err.message || 'Could not cancel job.');
                    setBusy(btn, false);
                }
            });
        });

        form.addEventListener('submit', async function (evt) {
            evt.preventDefault();
            if (!selectedFile || isBlocked) return;

            clearError();
            setBusy(submitBtn, true, 'Uploading...');
            setProgress('Requesting upload slot...', 5);

            try {
                const presignResp = await fetch('/api/uploads/presign', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        filename: selectedFile.name,
                        file_size_bytes: selectedFile.size,
                        content_type: 'application/pdf',
                    }),
                });
                const presignData = await presignResp.json();
                if (!presignResp.ok) {
                    throw new Error(presignData.error || 'Could not initialize upload.');
                }

                const destination = presignData.upload_destination;
                setProgress('Uploading PDF to ' + destination + '...', 10);
                await putToPresignedUrl(presignData.upload_url, selectedFile, function (pct) {
                    const scaled = Math.min(90, 10 + Math.round(pct * 0.8));
                    setProgress('Uploading PDF to ' + destination + '...', scaled);
                });

                setProgress('Starting background processing...', 95);
                const startResp = await fetch('/api/uploads/' + encodeURIComponent(presignData.job_id) + '/start', {
                    method: 'POST',
                });
                const startData = await startResp.json();
                if (!startResp.ok) {
                    throw new Error(startData.error || 'Could not start processing job.');
                }

                setProgress('Queued. Opening status...', 100);
                window.location.href = startData.status_url || ('/jobs/' + presignData.job_id);
            } catch (err) {
                showError(err.message || 'Upload failed.');
                setBusy(submitBtn, false);
            }
        });
    }

    function initJobPolling() {
        const tracker = document.getElementById('job-tracker');
        if (!tracker) return;

        const jobId = tracker.dataset.jobId;
        const initialStatus = tracker.dataset.jobStatus;
        if (!jobId) return;

        const pill = document.getElementById('job-status-pill');
        const pctEl = document.getElementById('job-progress-pct');
        const barEl = document.getElementById('job-progress-bar');
        const stageEl = document.getElementById('job-stage-message');
        const pagesWrap = document.getElementById('job-pages-wrap');
        const pageCountEl = document.getElementById('job-page-count');
        const errorBox = document.getElementById('job-error-box');
        const completeActions = document.getElementById('job-complete-actions');
        const failedActions = document.getElementById('job-failed-actions');
        const pendingActions = document.getElementById('job-pending-actions');
        const openBookLink = document.getElementById('job-open-book-link');
        const editBookLink = document.getElementById('job-edit-book-link');
        const previewReadyLink = document.getElementById('job-preview-ready-link');
        const cancelBtn = document.getElementById('job-cancel-btn');
        const retryBtn = document.getElementById('job-retry-btn');
        let timer = null;

        function startPolling() {
            if (timer) clearInterval(timer);
            timer = setInterval(pollOnce, 4000);
        }

        if (retryBtn) {
            retryBtn.addEventListener('click', async function () {
                if (window.NebabUI && typeof window.NebabUI.setButtonBusy === 'function') {
                    window.NebabUI.setButtonBusy(retryBtn, true, 'Retrying...');
                } else {
                    retryBtn.disabled = true;
                    retryBtn.textContent = 'Retrying...';
                }
                try {
                    const resp = await fetch('/api/jobs/' + encodeURIComponent(jobId) + '/retry', {
                        method: 'POST',
                    });
                    const data = await resp.json();
                    if (!resp.ok) throw new Error(data.error || 'Could not retry job.');
                    errorBox.classList.add('hidden');
                    if (failedActions) failedActions.classList.add('hidden');
                    pendingActions.classList.remove('hidden');
                    pill.textContent = data.status;
                    pill.className = 'job-status-pill status-' + data.status;
                    pctEl.textContent = '5%';
                    barEl.style.width = '5%';
                    stageEl.textContent = data.stage_message || 'Re-queued for background worker';
                    startPolling();
                } catch (err) {
                    errorBox.textContent = err.message || 'Could not retry job.';
                    errorBox.classList.remove('hidden');
                } finally {
                    if (window.NebabUI && typeof window.NebabUI.setButtonBusy === 'function') {
                        window.NebabUI.setButtonBusy(retryBtn, false);
                    } else {
                        retryBtn.disabled = false;
                    }
                }
            });
        }

        if (cancelBtn) {
            cancelBtn.addEventListener('click', async function () {
                if (window.NebabUI && typeof window.NebabUI.setButtonBusy === 'function') {
                    window.NebabUI.setButtonBusy(cancelBtn, true, 'Cancelling...');
                } else {
                    cancelBtn.disabled = true;
                    cancelBtn.textContent = 'Cancelling...';
                }
                stageEl.textContent = 'Cancelling job...';
                try {
                    const resp = await fetch('/api/jobs/' + encodeURIComponent(jobId) + '/cancel', {
                        method: 'POST',
                    });
                    const data = await resp.json();
                    if (!resp.ok) throw new Error(data.error || 'Could not cancel job.');
                    if (timer) clearInterval(timer);
                    pill.textContent = data.status;
                    pill.className = 'job-status-pill status-' + data.status;
                    stageEl.textContent = data.stage_message || 'Cancelled by user';
                    pendingActions.classList.add('hidden');
                    if (failedActions) failedActions.classList.remove('hidden');
                    errorBox.textContent = data.error_message || 'Cancelled by user';
                    errorBox.classList.remove('hidden');
                } catch (err) {
                    errorBox.textContent = err.message || 'Could not cancel job.';
                    errorBox.classList.remove('hidden');
                    if (window.NebabUI && typeof window.NebabUI.setButtonBusy === 'function') {
                        window.NebabUI.setButtonBusy(cancelBtn, false);
                    } else {
                        cancelBtn.disabled = false;
                    }
                }
            });
        }

        async function pollOnce() {
            try {
                const resp = await fetch('/api/jobs/' + encodeURIComponent(jobId));
                if (!resp.ok) return;
                const job = await resp.json();

                pill.textContent = job.status;
                pill.className = 'job-status-pill status-' + job.status;
                const pct = job.progress_percent || 0;
                pctEl.textContent = pct + '%';
                barEl.style.width = pct + '%';
                stageEl.textContent = job.stage_message || job.status;

                if (job.page_count) {
                    pageCountEl.textContent = job.page_count;
                    pagesWrap.classList.remove('hidden');
                }

                if (previewReadyLink && job.book_slug && (job.ready_chapters || 0) > 0 && job.status !== 'completed') {
                    previewReadyLink.href = '/books/' + encodeURIComponent(job.book_slug);
                    previewReadyLink.textContent = 'Preview Ready Chapters (' + job.ready_chapters + ')';
                    previewReadyLink.classList.remove('hidden');
                }

                if (job.status === 'completed') {
                    if (timer) clearInterval(timer);
                    pendingActions.classList.add('hidden');
                    if (failedActions) failedActions.classList.add('hidden');
                    if (job.book_slug && openBookLink) {
                        openBookLink.href = '/books/' + encodeURIComponent(job.book_slug);
                    }
                    if (job.book_slug && editBookLink) {
                        editBookLink.href = '/books/' + encodeURIComponent(job.book_slug) + '/edit';
                    }
                    completeActions.classList.remove('hidden');
                } else if (job.status === 'failed') {
                    if (timer) clearInterval(timer);
                    pendingActions.classList.add('hidden');
                    if (failedActions) failedActions.classList.remove('hidden');
                    errorBox.textContent = job.error_message || 'Processing failed.';
                    errorBox.classList.remove('hidden');
                }
            } catch (_) {
                /* Transient poll failure: next tick retries */
            }
        }

        if (initialStatus !== 'completed' && initialStatus !== 'failed') {
            startPolling();
        }
    }

    document.addEventListener('DOMContentLoaded', function () {
        initUploadForm();
        initJobPolling();
    });
})();
