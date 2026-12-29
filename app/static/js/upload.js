/* PDF Upload & Direct Storage Transfer (v3.0.2) */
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
                if (xhr.status >= 200 && xhr.status < 300) resolve();
                else reject(new Error('Direct storage upload failed (HTTP ' + xhr.status + ').'));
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
        const sourceLanguageSelect = document.getElementById('pdf-source-language');
        const dropzone = document.getElementById('pdf-dropzone');
        const fileNameEl = document.getElementById('pdf-file-name');
        const fileMetaEl = document.getElementById('pdf-file-meta');
        const submitBtn = document.getElementById('upload-submit-btn');
        const alternateModeBtn = document.getElementById('upload-alternate-mode-btn');
        const clearBtn = document.getElementById('upload-clear-btn');
        const errorBox = document.getElementById('upload-error-box');
        const progressWrap = document.getElementById('upload-progress-wrap');
        const progressLabel = document.getElementById('upload-progress-label');
        const progressPct = document.getElementById('upload-progress-pct');
        const progressBar = document.getElementById('upload-progress-bar');

        const defaultName = fileNameEl ? fileNameEl.textContent : '';
        const defaultMeta = fileMetaEl ? fileMetaEl.textContent : '';
        const processingMode = (form.dataset.processingMode || '').trim();
        const rawMaxBytes = (form.dataset.maxBytes || '').trim();
        const maxBytes = rawMaxBytes ? parseInt(rawMaxBytes, 10) : null;
        const isBlocked = form.dataset.blocked === 'true';
        let selectedFile = null;

        function updateActionButtons(hasValidFile) {
            submitBtn.disabled = !hasValidFile || isBlocked;
            if (!alternateModeBtn) return;
            alternateModeBtn.classList.toggle('hidden', !hasValidFile);
            alternateModeBtn.disabled = !hasValidFile || isBlocked;
        }

        function showError(msg) {
            errorBox.textContent = msg;
            errorBox.classList.remove('hidden');
        }

        function clearError() {
            errorBox.textContent = '';
            errorBox.classList.add('hidden');
        }

        function resetSelection() {
            selectedFile = null;
            fileInput.value = '';
            updateActionButtons(false);
            dropzone.classList.remove('has-file');
            if (fileNameEl) fileNameEl.textContent = defaultName;
            if (fileMetaEl) fileMetaEl.textContent = defaultMeta;
            if (clearBtn) clearBtn.classList.add('hidden');
            clearError();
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
            updateActionButtons(false);
            dropzone.classList.remove('has-file');

            if (!file) return;
            if (!file.name.toLowerCase().endsWith('.pdf')) {
                showError('Please select a valid .pdf file.');
                return;
            }
            if (file.size <= 0) {
                showError('The selected PDF file is empty.');
                return;
            }
            if (maxBytes !== null && file.size > maxBytes) {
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
            dropzone.classList.add('has-file');
            fileNameEl.textContent = file.name;
            fileMetaEl.textContent = formatBytes(file.size) + ' · Verified PDF · Ready to upload';
            if (clearBtn) clearBtn.classList.remove('hidden');
            updateActionButtons(true);
        }

        fileInput.addEventListener('change', function () {
            if (fileInput.files && fileInput.files[0]) handleFileSelection(fileInput.files[0]);
        });
        if (clearBtn) clearBtn.addEventListener('click', resetSelection);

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

        function setActionBusy(btn) {
            btn.dataset.originalActionHtml = btn.innerHTML;
            btn.classList.add('is-loading');
            btn.setAttribute('aria-busy', 'true');
            btn.disabled = true;
            const language = document.documentElement.lang === 'am' ? 'Am' : 'En';
            btn.textContent = btn.dataset['busy' + language] || 'Preparing...';
            submitBtn.disabled = true;
            if (alternateModeBtn) alternateModeBtn.disabled = true;
            if (clearBtn) clearBtn.disabled = true;
        }

        function restoreActionButtons(btn) {
            if (btn.dataset.originalActionHtml) {
                btn.innerHTML = btn.dataset.originalActionHtml;
                delete btn.dataset.originalActionHtml;
            }
            btn.classList.remove('is-loading');
            btn.removeAttribute('aria-busy');
            updateActionButtons(Boolean(selectedFile));
            if (clearBtn) clearBtn.disabled = false;
        }

        document.querySelectorAll('.js-cancel-job').forEach(function (btn) {
            btn.addEventListener('click', async function () {
                const jid = btn.dataset.jobId;
                if (!jid) return;
                clearError();
                setBusy(btn, true, 'Cancelling...');
                try {
                    const resp = await fetch('/api/jobs/' + encodeURIComponent(jid) + '/cancel', { method: 'POST' });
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

            const actionButton = evt.submitter || submitBtn;
            const requestedMode = actionButton.dataset.processingMode || processingMode;

            clearError();
            setActionBusy(actionButton);
            setProgress('Requesting upload slot...', 5);

            try {
                const presignResp = await fetch('/api/uploads/presign', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        filename: selectedFile.name,
                        file_size_bytes: selectedFile.size,
                        content_type: 'application/pdf',
                        source_language: sourceLanguageSelect ? sourceLanguageSelect.value : 'auto',
                        processing_mode: requestedMode,
                    }),
                });
                const presignData = await presignResp.json();
                if (!presignResp.ok) throw new Error(presignData.error || 'Could not initialize upload.');

                const destination = presignData.upload_destination;
                setProgress('Uploading PDF to ' + destination + '...', 10);
                await putToPresignedUrl(presignData.upload_url, selectedFile, function (pct) {
                    const scaled = Math.min(90, 10 + Math.round(pct * 0.8));
                    setProgress('Uploading PDF to ' + destination + '...', scaled);
                });

                setProgress('Starting background processing...', 95);
                const startResp = await fetch('/api/uploads/' + encodeURIComponent(presignData.job_id) + '/start', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ filename: selectedFile.name }),
                });
                const startData = await startResp.json();
                if (!startResp.ok) throw new Error(startData.error || 'Could not start processing job.');

                setProgress('Queued. Opening status...', 100);
                window.location.href = startData.status_url || ('/jobs/' + presignData.job_id);
            } catch (err) {
                showError(err.message || 'Upload failed.');
                restoreActionButtons(actionButton);
            }
        });
    }

    document.addEventListener('DOMContentLoaded', initUploadForm);
})();
