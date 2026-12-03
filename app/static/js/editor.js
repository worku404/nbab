/* Draft Editor & Admin Moderation (Phase 4) */
(function () {
    'use strict';

    function showNotice(el, msg) {
        if (!el) return;
        el.textContent = msg;
        el.classList.remove('hidden');
    }

    function hideNotice(el) {
        if (!el) return;
        el.textContent = '';
        el.classList.add('hidden');
    }

    function initDraftEditor() {
        const page = document.querySelector('.editor-page[data-slug]');
        if (!page) return;
        const slug = page.dataset.slug;
        const feedbackEl = document.getElementById('editor-feedback');
        const errorEl = document.getElementById('editor-error');

        function resetAlerts() {
            hideNotice(feedbackEl);
            hideNotice(errorEl);
        }

        const metaForm = document.getElementById('metadata-form');
        if (metaForm) {
            metaForm.addEventListener('submit', async function (evt) {
                evt.preventDefault();
                resetAlerts();
                const btn = document.getElementById('save-metadata-btn');
                btn.disabled = true;
                try {
                    const formData = new FormData(metaForm);
                    const payload = {};
                    formData.forEach((v, k) => { payload[k] = v; });
                    const resp = await fetch('/api/books/' + encodeURIComponent(slug) + '/metadata', {
                        method: 'PATCH',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify(payload),
                    });
                    const data = await resp.json();
                    if (!resp.ok) throw new Error(data.error || 'Could not save metadata.');
                    showNotice(feedbackEl, 'Book metadata saved.');
                } catch (err) {
                    showNotice(errorEl, err.message);
                } finally {
                    btn.disabled = false;
                }
            });
        }

        const chapterForm = document.getElementById('chapter-form');
        if (chapterForm) {
            const chapterId = chapterForm.dataset.chapterId;
            chapterForm.addEventListener('submit', async function (evt) {
                evt.preventDefault();
                resetAlerts();
                const btn = document.getElementById('save-chapter-btn');
                btn.disabled = true;
                try {
                    const payload = {
                        title: chapterForm.elements.title.value,
                        body_markdown: chapterForm.elements.body_markdown.value,
                    };
                    const resp = await fetch(
                        '/api/books/' + encodeURIComponent(slug) + '/chapters/' + encodeURIComponent(chapterId),
                        {
                            method: 'PUT',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify(payload),
                        }
                    );
                    const data = await resp.json();
                    if (!resp.ok) throw new Error(data.error || 'Could not save chapter.');
                    showNotice(feedbackEl, 'Chapter saved.');
                } catch (err) {
                    showNotice(errorEl, err.message);
                } finally {
                    btn.disabled = false;
                }
            });

            const delChapterBtn = document.getElementById('delete-chapter-btn');
            if (delChapterBtn) {
                delChapterBtn.addEventListener('click', async function () {
                    if (!window.confirm('Delete this chapter permanently?')) return;
                    resetAlerts();
                    delChapterBtn.disabled = true;
                    try {
                        const resp = await fetch(
                            '/api/books/' + encodeURIComponent(slug) + '/chapters/' + encodeURIComponent(chapterId),
                            { method: 'DELETE' }
                        );
                        const data = await resp.json();
                        if (!resp.ok) throw new Error(data.error || 'Could not delete chapter.');
                        window.location.href = '/books/' + encodeURIComponent(slug) + '/edit';
                    } catch (err) {
                        showNotice(errorEl, err.message);
                        delChapterBtn.disabled = false;
                    }
                });
            }
        }

        const submitBtn = document.getElementById('submit-review-btn');
        if (submitBtn) {
            submitBtn.addEventListener('click', async function () {
                resetAlerts();
                submitBtn.disabled = true;
                try {
                    const resp = await fetch('/api/books/' + encodeURIComponent(slug) + '/submit-review', {
                        method: 'POST',
                    });
                    const data = await resp.json();
                    if (!resp.ok) throw new Error(data.error || 'Could not submit for review.');
                    const pill = document.getElementById('book-status-pill');
                    if (pill) {
                        pill.textContent = data.book.status;
                        pill.className = 'job-status-pill status-' + data.book.status;
                    }
                    submitBtn.textContent = 'Pending Admin Review';
                    showNotice(feedbackEl, 'Submitted for admin review.');
                } catch (err) {
                    showNotice(errorEl, err.message);
                    submitBtn.disabled = false;
                }
            });
        }

        const deleteBookBtn = document.getElementById('delete-book-btn');
        if (deleteBookBtn) {
            deleteBookBtn.addEventListener('click', async function () {
                if (!window.confirm('Delete this entire draft book permanently?')) return;
                resetAlerts();
                deleteBookBtn.disabled = true;
                try {
                    const resp = await fetch('/api/books/' + encodeURIComponent(slug), { method: 'DELETE' });
                    const data = await resp.json();
                    if (!resp.ok) throw new Error(data.error || 'Could not delete book.');
                    window.location.href = '/books';
                } catch (err) {
                    showNotice(errorEl, err.message);
                    deleteBookBtn.disabled = false;
                }
            });
        }
    }

    function initModerationQueue() {
        const modError = document.getElementById('mod-error');
        document.querySelectorAll('.js-mod-approve').forEach(function (btn) {
            btn.addEventListener('click', async function () {
                hideNotice(modError);
                const slug = btn.dataset.slug;
                btn.disabled = true;
                try {
                    const resp = await fetch('/api/admin/books/' + encodeURIComponent(slug) + '/moderate', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ action: 'approve' }),
                    });
                    const data = await resp.json();
                    if (!resp.ok) throw new Error(data.error || 'Approval failed.');
                    const card = btn.closest('.mod-card');
                    if (card) card.remove();
                } catch (err) {
                    showNotice(modError, err.message);
                    btn.disabled = false;
                }
            });
        });

        document.querySelectorAll('.js-mod-reject').forEach(function (btn) {
            btn.addEventListener('click', async function () {
                hideNotice(modError);
                const slug = btn.dataset.slug;
                const reasonInput = document.querySelector('.js-mod-reason[data-slug="' + slug + '"]');
                const reason = reasonInput ? reasonInput.value.trim() : '';
                if (!reason) {
                    showNotice(modError, 'Please enter a rejection reason.');
                    return;
                }
                btn.disabled = true;
                try {
                    const resp = await fetch('/api/admin/books/' + encodeURIComponent(slug) + '/moderate', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ action: 'reject', reason: reason }),
                    });
                    const data = await resp.json();
                    if (!resp.ok) throw new Error(data.error || 'Rejection failed.');
                    const card = btn.closest('.mod-card');
                    if (card) card.remove();
                } catch (err) {
                    showNotice(modError, err.message);
                    btn.disabled = false;
                }
            });
        });
    }

    document.addEventListener('DOMContentLoaded', function () {
        initDraftEditor();
        initModerationQueue();
    });
})();
