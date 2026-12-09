/* Inline Draft Editor & Admin Moderation (v3.0.0) */
(function () {
    'use strict';

    function setBusy(btn, busy, label) {
        if (window.NebabUI && typeof window.NebabUI.setButtonBusy === 'function') {
            window.NebabUI.setButtonBusy(btn, busy, label);
        } else if (btn) {
            btn.disabled = busy;
            if (busy && label) btn.textContent = label;
        }
    }

    function notify(msg, variant) {
        if (window.NebabUI && typeof window.NebabUI.showToast === 'function') {
            window.NebabUI.showToast(msg, variant || 'info');
        }
    }

    function getUiLang() {
        return document.documentElement.getAttribute('lang') === 'en' ? 'en' : 'am';
    }

    function serializeInline(node) {
        if (node.nodeType === Node.TEXT_NODE) return node.nodeValue || '';
        if (node.nodeType !== Node.ELEMENT_NODE) return '';
        const tag = node.tagName.toLowerCase();
        if (tag === 'br') return '\n';
        if (tag === 'img') {
            const alt = node.getAttribute('alt') || '';
            const src = node.getAttribute('src') || '';
            return src ? `![${alt}](${src})` : '';
        }
        const inner = Array.from(node.childNodes).map(serializeInline).join('');
        if (tag === 'strong' || tag === 'b') return inner ? `**${inner}**` : '';
        if (tag === 'em' || tag === 'i') return inner ? `*${inner}*` : '';
        if (tag === 'del' || tag === 's' || tag === 'strike') return inner ? `~~${inner}~~` : '';
        if (tag === 'code') return inner ? `\`${inner}\`` : '';
        if (tag === 'a') {
            const href = node.getAttribute('href') || '';
            return href ? `[${inner}](${href})` : inner;
        }
        return inner;
    }

    function serializeList(list, depth) {
        const isOrdered = list.tagName.toLowerCase() === 'ol';
        const start = Math.max(1, Number.parseInt(list.getAttribute('start') || '1', 10) || 1);
        const indent = '    '.repeat(depth || 0);
        const items = Array.from(list.children).filter((child) => child.tagName.toLowerCase() === 'li');
        return items.map((li, index) => {
            const nestedLists = Array.from(li.children).filter((child) => ['ul', 'ol'].includes(child.tagName.toLowerCase()));
            const contentNodes = Array.from(li.childNodes).filter((child) => (
                child.nodeType !== Node.ELEMENT_NODE || !['ul', 'ol'].includes(child.tagName.toLowerCase())
            ));
            const content = contentNodes.map(serializeInline).join('').trim();
            const itemValue = Number.parseInt(li.getAttribute('value') || '', 10);
            const marker = isOrdered ? `${Number.isFinite(itemValue) ? itemValue : start + index}.` : '-';
            const lines = [`${indent}${marker}${content ? ` ${content}` : ''}`];
            nestedLists.forEach((nested) => lines.push(serializeList(nested, (depth || 0) + 1)));
            return lines.join('\n');
        }).filter(Boolean).join('\n');
    }

    function escapeTableCell(value) {
        return value.replace(/\|/g, '\\|').replace(/\r?\n/g, '<br>').trim();
    }

    function serializeTable(table) {
        const rows = Array.from(table.querySelectorAll('tr')).map((row) =>
            Array.from(row.children)
                .filter((cell) => ['th', 'td'].includes(cell.tagName.toLowerCase()))
                .map((cell) => ({
                    value: escapeTableCell(serializeInline(cell)),
                    align: (cell.getAttribute('align') || '').toLowerCase(),
                }))
        ).filter((row) => row.length);
        if (!rows.length) return '';

        const columnCount = Math.max(...rows.map((row) => row.length));
        const formatRow = (row) => `| ${Array.from({ length: columnCount }, (_, i) => row[i]?.value || '').join(' | ')} |`;
        const headers = rows[0];
        const separator = Array.from({ length: columnCount }, (_, i) => {
            const align = headers[i]?.align;
            if (align === 'center') return ':---:';
            if (align === 'right') return '---:';
            if (align === 'left') return ':---';
            return '---';
        });
        return [formatRow(headers), `| ${separator.join(' | ')} |`, ...rows.slice(1).map(formatRow)].join('\n');
    }

    function serializeCodeBlock(pre) {
        const codeNode = pre.querySelector('code') || pre;
        const languageClass = Array.from(codeNode.classList || []).find((name) => name.startsWith('language-'));
        const language = languageClass ? languageClass.slice('language-'.length).replace(/[^a-zA-Z0-9_+-]/g, '') : '';
        const code = (codeNode.textContent || '').replace(/\s+$/, '');
        if (!code) return '';
        const longestFence = Math.max(2, ...Array.from(code.matchAll(/`+/g), (match) => match[0].length));
        const fence = '`'.repeat(longestFence + 1);
        return `${fence}${language}\n${code}\n${fence}`;
    }

    function serializeBlocks(nodes) {
        return Array.from(nodes).map(serializeBlock).filter(Boolean).join('\n\n');
    }

    function quoteMarkdown(value) {
        return value.split('\n').map((line) => `> ${line}`).join('\n');
    }

    function serializeBlock(node) {
        if (node.nodeType === Node.TEXT_NODE) return (node.nodeValue || '').trim();
        if (node.nodeType !== Node.ELEMENT_NODE) return '';
        const tag = node.tagName.toLowerCase();
        if (/^h[1-6]$/.test(tag)) {
            const level = Number(tag.slice(1));
            const title = serializeInline(node).trim();
            return title ? `${'#'.repeat(level)} ${title}` : '';
        }
        if (tag === 'p') return serializeInline(node).trim();
        if (tag === 'blockquote') {
            const calloutClass = Array.from(node.classList).find((name) => /^callout-(note|tip|important|warning|caution)$/.test(name));
            const titleNode = node.querySelector(':scope > .callout-title');
            const bodyNodes = Array.from(node.childNodes).filter((child) => child !== titleNode);
            const body = serializeBlocks(bodyNodes);
            if (calloutClass) {
                const type = calloutClass.slice('callout-'.length).toUpperCase();
                return [`> [!${type}]`, body ? quoteMarkdown(body) : ''].filter(Boolean).join('\n');
            }
            return quoteMarkdown(serializeBlocks(node.childNodes));
        }
        if (tag === 'pre') return serializeCodeBlock(node);
        if (tag === 'ul' || tag === 'ol') return serializeList(node, 0);
        if (tag === 'table') return serializeTable(node);
        if (tag === 'details') {
            const summary = node.querySelector(':scope > summary');
            if (!summary) return serializeBlocks(node.childNodes);
            const content = Array.from(node.childNodes).filter((child) => child !== summary);
            const body = serializeBlocks(content);
            const open = node.hasAttribute('open') ? ' open' : '';
            return `<details${open}>\n<summary>${serializeInline(summary).trim()}</summary>${body ? `\n\n${body}` : ''}\n</details>`;
        }
        if (tag === 'hr') return '---';
        if (tag === 'div' || tag === 'section') return serializeBlocks(node.childNodes);
        return serializeInline(node).trim();
    }

    function domToMarkdown(root) {
        return serializeBlocks(root.childNodes).trim();
    }

    function initInlineDraftEditor() {
        const shell = document.querySelector('.draft-shell[data-slug]');
        if (!shell) return;

        const slug = shell.dataset.slug;
        const titleEl = document.getElementById('edit-title');
        const authorEl = document.getElementById('edit-author');
        const descEl = document.getElementById('edit-description');
        const chapterArticle = document.getElementById('chapter-editor');
        const selectedContentLanguage = chapterArticle?.dataset.language || shell.dataset.contentLanguage || 'am';
        const chapterTitleEl = document.getElementById('edit-chapter-title');
        const chapterBodyEl = document.getElementById('edit-chapter-body');
        const eyebrowEl = document.getElementById('chapter-eyebrow-label');
        const floatingSaveBtn = document.getElementById('floating-save-btn');
        const dirtyPill = document.getElementById('editor-dirty-pill');
        const wordCountEl = document.getElementById('editor-word-count');
        const saveButtons = Array.from(document.querySelectorAll('.js-save-all'));
        const sidebarTitleInputs = Array.from(document.querySelectorAll('.draft-sidebar-title-input'));

        const metaState = {
            title_en: shell.dataset.titleEn || '',
            title_am: shell.dataset.titleAm || '',
            author_en: shell.dataset.authorEn || '',
            author_am: shell.dataset.authorAm || '',
            description_en: shell.dataset.descEn || '',
            description_am: shell.dataset.descAm || '',
        };
        let activeLang = getUiLang();
        let isDirty = false;

        function updateWordCount() {
            if (!wordCountEl || !chapterBodyEl) return;
            const text = (chapterBodyEl.innerText || '').trim();
            const count = text ? text.split(/\s+/).filter(Boolean).length : 0;
            wordCountEl.textContent = `${count.toLocaleString()} words`;
        }
        updateWordCount();

        function captureCurrentLangMetadata() {
            const suf = activeLang === 'en' ? 'en' : 'am';
            if (titleEl) metaState['title_' + suf] = titleEl.textContent.trim();
            if (authorEl) metaState['author_' + suf] = authorEl.textContent.trim();
            if (descEl) metaState['description_' + suf] = descEl.textContent.trim();
        }

        function renderMetadataForLang(lang) {
            const suf = lang === 'en' ? 'en' : 'am';
            if (titleEl) titleEl.textContent = metaState['title_' + suf] || '';
            if (authorEl) authorEl.textContent = metaState['author_' + suf] || '';
            if (descEl) descEl.textContent = metaState['description_' + suf] || '';
        }

        const langBtn = document.getElementById('lang-btn');
        if (langBtn) {
            langBtn.addEventListener('click', function () {
                captureCurrentLangMetadata();
                setTimeout(() => {
                    activeLang = getUiLang();
                    renderMetadataForLang(activeLang);
                }, 0);
            });
        }

        function markDirty() {
            isDirty = true;
            if (floatingSaveBtn) floatingSaveBtn.classList.remove('hidden');
            if (dirtyPill) dirtyPill.classList.remove('hidden');
            updateWordCount();
        }

        function clearDirty() {
            isDirty = false;
            if (floatingSaveBtn) floatingSaveBtn.classList.add('hidden');
            if (dirtyPill) dirtyPill.classList.add('hidden');
        }

        [titleEl, authorEl, descEl, chapterTitleEl, chapterBodyEl].forEach((el) => {
            if (!el) return;
            el.addEventListener('input', markDirty);
        });

        // Rich formatting toolbar actions
        document.querySelectorAll('.fmt-btn[data-fmt]').forEach((btn) => {
            btn.addEventListener('mousedown', (e) => e.preventDefault()); // keep editor focus
            btn.addEventListener('click', () => {
                if (!chapterBodyEl) return;
                chapterBodyEl.focus();
                const cmd = btn.dataset.fmt;
                if (cmd === 'bold') document.execCommand('bold');
                else if (cmd === 'italic') document.execCommand('italic');
                else if (cmd === 'ul') document.execCommand('insertUnorderedList');
                else if (cmd === 'ol') document.execCommand('insertOrderedList');
                else if (cmd === 'h3') document.execCommand('formatBlock', false, 'H3');
                else if (cmd === 'quote') document.execCommand('formatBlock', false, 'BLOCKQUOTE');
                else if (cmd === 'p') document.execCommand('formatBlock', false, 'P');
                markDirty();
            });
        });

        // Ctrl/Cmd + S shortcut to save
        document.addEventListener('keydown', (e) => {
            if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') {
                e.preventDefault();
                saveAll();
            }
        });

        window.addEventListener('beforeunload', (e) => {
            if (isDirty) {
                e.preventDefault();
                e.returnValue = '';
            }
        });

        if (chapterTitleEl && eyebrowEl) {
            chapterTitleEl.addEventListener('input', () => {
                eyebrowEl.textContent = chapterTitleEl.textContent.trim();
                const currentSidebarTitle = sidebarTitleInputs.find((input) => input.dataset.chapterId === chapterArticle?.dataset.chapterId);
                if (currentSidebarTitle) currentSidebarTitle.value = chapterTitleEl.textContent.trim();
            });
        }

        sidebarTitleInputs.forEach((input) => {
            const row = input.closest('.draft-sidebar-item');
            const link = row?.querySelector('.sidebar-link');
            const name = link?.querySelector('.law-name');
            const toggle = row?.querySelector('.draft-sidebar-title-toggle');
            toggle?.addEventListener('click', () => {
                const opening = input.hidden;
                input.hidden = !opening;
                if (name) name.hidden = opening;
                toggle.textContent = opening ? 'Done' : 'Edit';
                if (opening) input.focus();
                else if (name) name.textContent = input.value.trim();
            });
            input.addEventListener('input', () => {
                markDirty();
                if (name) name.textContent = input.value;
                if (chapterArticle?.dataset.chapterId === input.dataset.chapterId && chapterTitleEl) {
                    chapterTitleEl.textContent = input.value;
                    if (eyebrowEl) eyebrowEl.textContent = input.value;
                }
            });
        });

        const sidebarToggle = document.getElementById('sidebar-toggle');
        const sidebarClose = document.getElementById('sidebar-close');
        const appContainer = document.querySelector('.app-container');
        if (sidebarToggle && appContainer) {
            sidebarToggle.addEventListener('click', () => {
                if (window.innerWidth <= 767) appContainer.classList.toggle('sidebar-open');
                else appContainer.classList.toggle('sidebar-collapsed');
            });
        }
        if (sidebarClose && appContainer) {
            sidebarClose.addEventListener('click', () => appContainer.classList.remove('sidebar-open'));
        }
        if (appContainer) {
            appContainer.addEventListener('click', (e) => {
                if (window.innerWidth <= 767 && appContainer.classList.contains('sidebar-open') && e.target === appContainer) {
                    appContainer.classList.remove('sidebar-open');
                }
            });
        }

        async function saveAll() {
            captureCurrentLangMetadata();
            if (!metaState.title_en || !metaState.title_am) {
                notify('Both English and Amharic titles are required.', 'error');
                return;
            }
            if (sidebarTitleInputs.some((input) => !input.value.trim())) {
                notify('Chapter headings cannot be empty.', 'error');
                return;
            }

            saveButtons.forEach((b) => setBusy(b, true, 'Saving...'));
            try {
                const metaResp = await fetch('/api/books/' + encodeURIComponent(slug) + '/metadata', {
                    method: 'PATCH',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(metaState),
                });
                const metaData = await metaResp.json();
                if (!metaResp.ok) throw new Error(metaData.error || 'Could not save metadata.');

                if (chapterArticle && chapterTitleEl && chapterBodyEl) {
                    const chapterId = chapterArticle.dataset.chapterId;
                    const chTitle = chapterTitleEl.textContent.trim();
                    const chMarkdown = domToMarkdown(chapterBodyEl);
                    if (!chTitle || !chMarkdown) {
                        throw new Error('Chapter title and content cannot be empty.');
                    }
                    const chResp = await fetch(
                        '/api/books/' + encodeURIComponent(slug) + '/chapters/' + encodeURIComponent(chapterId),
                        {
                            method: 'PUT',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({
                                title: chTitle,
                                body_markdown: chMarkdown,
                                language: selectedContentLanguage,
                            }),
                        }
                    );
                    const chData = await chResp.json();
                    if (!chResp.ok) throw new Error(chData.error || 'Could not save chapter.');

                    // Remove review warning UI once cleanly saved
                    const reviewBanner = chapterArticle.querySelector('.boundary-review-note');
                    if (reviewBanner) reviewBanner.remove();
                    const activeDot = document.querySelector(`.sidebar-link[data-chapter-id="${chapterId}"] .boundary-review-dot`);
                    if (activeDot) activeDot.remove();
                }

                for (const input of sidebarTitleInputs) {
                    const title = input.value.trim();
                    const link = input.closest('.draft-sidebar-item')?.querySelector('.sidebar-link');
                    if (title === (input.dataset.savedTitle || '').trim()) continue;
                    const response = await fetch(
                        '/api/books/' + encodeURIComponent(slug) + '/chapters/' + encodeURIComponent(input.dataset.chapterId),
                        {
                            method: 'PUT',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({ title, language: input.dataset.language }),
                        }
                    );
                    const data = await response.json();
                    if (!response.ok) throw new Error(data.error || 'Could not save a chapter heading.');
                    if (link?.querySelector('.law-name')) link.querySelector('.law-name').textContent = title;
                    if (link) {
                        if (link.dataset.titleLanguage === 'en') link.dataset.titleEn = title;
                        else link.dataset.titleAm = title;
                    }
                    input.dataset.savedTitle = title;
                }

                sidebarTitleInputs.forEach((input) => {
                    if (!input.hidden) input.closest('.draft-sidebar-item')?.querySelector('.draft-sidebar-title-toggle')?.click();
                });

                clearDirty();
                notify('Saved book details, chapter content, and headings', 'success');
            } catch (err) {
                notify(err.message || 'Save failed.', 'error');
            } finally {
                saveButtons.forEach((b) => setBusy(b, false));
            }
        }

        saveButtons.forEach((btn) => btn.addEventListener('click', saveAll));

        const coverInput = document.getElementById('draft-cover-file');
        const coverButton = document.getElementById('draft-cover-change');
        const coverImage = document.getElementById('draft-cover-image');
        const coverPlaceholder = document.getElementById('draft-cover-placeholder');
        if (coverButton && coverInput) {
            coverButton.addEventListener('click', () => coverInput.click());
            coverInput.addEventListener('change', async () => {
                const file = coverInput.files?.[0];
                if (!file) return;
                const formData = new FormData();
                formData.append('cover', file);
                setBusy(coverButton, true, 'Uploading...');
                try {
                    const response = await fetch('/api/books/' + encodeURIComponent(slug) + '/cover', {
                        method: 'POST',
                        body: formData,
                    });
                    const data = await response.json();
                    if (!response.ok) throw new Error(data.error || 'Could not update the cover.');
                    if (coverImage) {
                        coverImage.src = data.cover_url + (data.cover_url.includes('?') ? '&' : '?') + 'v=' + Date.now();
                        coverImage.hidden = false;
                    }
                    if (coverPlaceholder) coverPlaceholder.hidden = true;
                    notify('Book cover updated', 'success');
                } catch (err) {
                    notify(err.message || 'Cover upload failed.', 'error');
                } finally {
                    setBusy(coverButton, false);
                    coverInput.value = '';
                }
            });
        }

        const delChapterBtn = document.getElementById('delete-chapter-btn');
        if (delChapterBtn && chapterArticle) {
            delChapterBtn.addEventListener('click', async function () {
                if (!window.confirm('Delete this chapter permanently?')) return;
                setBusy(delChapterBtn, true, 'Deleting...');
                try {
                    const chapterId = chapterArticle.dataset.chapterId;
                    const resp = await fetch(
                        '/api/books/' + encodeURIComponent(slug) + '/chapters/' + encodeURIComponent(chapterId),
                        { method: 'DELETE' }
                    );
                    const data = await resp.json();
                    if (!resp.ok) throw new Error(data.error || 'Could not delete chapter.');
                    clearDirty();
                    window.location.href = '/books/' + encodeURIComponent(slug) + '/edit?lang='
                        + encodeURIComponent(selectedContentLanguage);
                } catch (err) {
                    notify(err.message, 'error');
                    setBusy(delChapterBtn, false);
                }
            });
        }

        const submitBtn = document.getElementById('submit-review-btn');
        if (submitBtn) {
            submitBtn.addEventListener('click', async function () {
                setBusy(submitBtn, true, 'Submitting...');
                try {
                    const resp = await fetch('/api/books/' + encodeURIComponent(slug) + '/submit-review', {
                        method: 'POST',
                    });
                    const data = await resp.json();
                    if (!resp.ok) throw new Error(data.error || 'Could not submit for review.');
                    const pill = document.getElementById('book-status-pill');
                    const sidebarPill = document.getElementById('sidebar-status-pill');
                    const stat = document.getElementById('detail-status-stat');
                    if (pill) {
                        pill.textContent = data.book.status;
                        pill.className = 'job-status-pill status-' + data.book.status;
                    }
                    if (sidebarPill) {
                        sidebarPill.textContent = data.book.status;
                        sidebarPill.className = 'job-status-pill status-' + data.book.status;
                    }
                    if (stat) stat.textContent = data.book.status;
                    setBusy(submitBtn, false);
                    submitBtn.disabled = true;
                    submitBtn.textContent = 'Pending Admin Review';
                    notify('Submitted for public review', 'success');
                } catch (err) {
                    notify(err.message, 'error');
                    setBusy(submitBtn, false);
                }
            });
        }

        const deleteBookBtn = document.getElementById('delete-book-btn');
        if (deleteBookBtn) {
            deleteBookBtn.addEventListener('click', async function () {
                if (!window.confirm('Delete this entire draft book permanently?')) return;
                setBusy(deleteBookBtn, true, 'Deleting...');
                try {
                    const resp = await fetch('/api/books/' + encodeURIComponent(slug), { method: 'DELETE' });
                    const data = await resp.json();
                    if (!resp.ok) throw new Error(data.error || 'Could not delete book.');
                    clearDirty();
                    window.location.href = '/books';
                } catch (err) {
                    notify(err.message, 'error');
                    setBusy(deleteBookBtn, false);
                }
            });
        }
    }

    function initModerationQueue() {
        const modError = document.getElementById('mod-error');
        function showModError(msg) {
            if (modError) {
                modError.textContent = msg;
                modError.classList.remove('hidden');
            }
            notify(msg, 'error');
        }

        function removeCardSmoothly(card) {
            if (!card) return;
            card.classList.add('is-removing');
            setTimeout(() => card.remove(), 240);
        }

        // Quick rejection reason chips
        document.querySelectorAll('.js-mod-preset').forEach(function (chip) {
            chip.addEventListener('click', function () {
                const slug = chip.dataset.slug;
                const reasonInput = document.querySelector('.js-mod-reason[data-slug="' + slug + '"]');
                if (reasonInput) {
                    reasonInput.value = chip.dataset.reason || '';
                    reasonInput.focus();
                }
            });
        });

        document.querySelectorAll('.js-mod-approve').forEach(function (btn) {
            btn.addEventListener('click', async function () {
                if (modError) modError.classList.add('hidden');
                const slug = btn.dataset.slug;
                setBusy(btn, true, 'Publishing...');
                try {
                    const resp = await fetch('/api/admin/books/' + encodeURIComponent(slug) + '/moderate', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ action: 'approve' }),
                    });
                    const data = await resp.json();
                    if (!resp.ok) throw new Error(data.error || 'Approval failed.');
                    removeCardSmoothly(btn.closest('.mod-card'));
                    notify('Book approved and published', 'success');
                } catch (err) {
                    showModError(err.message);
                    setBusy(btn, false);
                }
            });
        });

        document.querySelectorAll('.js-mod-reject').forEach(function (btn) {
            btn.addEventListener('click', async function () {
                if (modError) modError.classList.add('hidden');
                const slug = btn.dataset.slug;
                const reasonInput = document.querySelector('.js-mod-reason[data-slug="' + slug + '"]');
                const reason = reasonInput ? reasonInput.value.trim() : '';
                if (!reason) {
                    showModError('Please enter a rejection reason.');
                    return;
                }
                setBusy(btn, true, 'Rejecting...');
                try {
                    const resp = await fetch('/api/admin/books/' + encodeURIComponent(slug) + '/moderate', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ action: 'reject', reason: reason }),
                    });
                    const data = await resp.json();
                    if (!resp.ok) throw new Error(data.error || 'Rejection failed.');
                    removeCardSmoothly(btn.closest('.mod-card'));
                    notify('Book rejected with feedback.', 'info');
                } catch (err) {
                    showModError(err.message);
                    setBusy(btn, false);
                }
            });
        });
    }

    document.addEventListener('DOMContentLoaded', function () {
        initInlineDraftEditor();
        initModerationQueue();
    });
})();
