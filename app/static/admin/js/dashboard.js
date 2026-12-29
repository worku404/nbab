(function () {
    const messages = {
        loading: { en: 'Loading…', am: 'በመጫን ላይ…' },
        usageLoaded: { en: 'Usage counts updated.', am: 'የአጠቃቀም ቁጥሮች ታድሰዋል።' },
        announcementLoaded: { en: 'Announcement settings loaded.', am: 'የማስታወቂያ ቅንብሮች ተጭነዋል።' },
        published: { en: 'Announcement published.', am: 'ማስታወቂያው ታትሟል።' },
        hidden: { en: 'Announcement hidden from the mobile app.', am: 'ማስታወቂያው ከሞባይል መተግበሪያው ተደብቋል።' },
        restored: { en: 'Vercel environment settings restored.', am: 'የVercel ቅንብሮች ተመልሰዋል።' },
        noProUsers: { en: 'No Pro users yet.', am: 'እስካሁን Pro ተጠቃሚ የለም።' },
        proUsersError: { en: 'Could not load Pro users.', am: 'የPro ተጠቃሚዎችን መጫን አልተቻለም።' },
        grantError: { en: 'Could not grant Pro access.', am: 'የPro መብት መስጠት አልተቻለም።' },
        revokeError: { en: 'Could not remove Pro access.', am: 'የPro መብትን ማስወገድ አልተቻለም።' },
        grantProSuccess: { en: 'Pro access granted to {username}.', am: 'ለ{username} Pro መብት ተሰጥቷል።' },
        revokeProSuccess: { en: 'Pro access removed from {username}.', am: 'ከ{username} Pro መብት ተወግዷል።' },
        grantedBy: { en: 'Granted by ', am: 'የሰጠው ' },
        removePro: { en: 'Remove Pro', am: 'Pro አስወግድ' },
        confirmRevoke: { en: 'Remove Pro access from {username}?', am: 'ከ{username} Pro መብት ይወገድ?' },
        usageError: { en: 'Could not load usage counts.', am: 'የአጠቃቀም ቁጥሮችን መጫን አልተቻለም።' },
        announcementError: { en: 'Could not load announcement settings.', am: 'የማስታወቂያ ቅንብሮችን መጫን አልተቻለም።' },
        saveError: { en: 'Could not save the announcement.', am: 'ማስታወቂያውን ማስቀመጥ አልተቻለም።' },
        hideError: { en: 'Could not hide the announcement.', am: 'ማስታወቂያውን መደበቅ አልተቻለም።' },
        resetError: { en: 'Could not restore environment settings.', am: 'የአካባቢ ቅንብሮችን መመለስ አልተቻለም።' },
        hideConfirm: { en: 'Hide this announcement from the mobile app?', am: 'ይህን ማስታወቂያ ከሞባይል መተግበሪያው መደበቅ ይፈልጋሉ?' },
        resetConfirm: { en: 'Discard the website settings and restore Vercel environment values?', am: 'የድር ጣቢያ ቅንብሮቹን አስወግደው የVercel እሴቶችን መመለስ ይፈልጋሉ?' },
        activeDatabase: { en: 'Published · Website settings', am: 'ታትሟል · የድር ጣቢያ ቅንብሮች' },
        activeEnvironment: { en: 'Published · Vercel settings', am: 'ታትሟል · የVercel ቅንብሮች' },
        hiddenDatabase: { en: 'Hidden · Website settings', am: 'ተደብቋል · የድር ጣቢያ ቅንብሮች' },
        inactive: { en: 'Not published', am: 'አልታተመም' },
    };

    function language() {
        return document.documentElement.lang === 'en' ? 'en' : 'am';
    }

    function text(key) {
        return messages[key][language()];
    }

    async function request(url, options) {
        const response = await fetch(url, {
            credentials: 'same-origin',
            headers: { Accept: 'application/json', ...(options && options.headers) },
            ...options,
        });
        let data = {};
        try {
            data = await response.json();
        } catch (_) {
            data = {};
        }
        if (!response.ok) {
            throw new Error(data.error || `Request failed (HTTP ${response.status}).`);
        }
        return data;
    }

    function setFeedback(element, value, variant) {
        if (!element) return;
        element.textContent = value;
        element.classList.remove('is-error', 'is-success');
        if (variant) element.classList.add(variant);
    }

    function setBusy(button, busy, label) {
        if (!button) return;
        if (busy) {
            button.dataset.originalLabel = button.textContent;
            button.textContent = label;
            button.disabled = true;
        } else {
            button.textContent = button.dataset.originalLabel || button.textContent;
            button.disabled = false;
        }
    }

    function initUsage() {
        const feedback = document.getElementById('admin-usage-feedback');
        const refreshButton = document.getElementById('admin-usage-refresh');
        const elements = {
            tracked_installations: document.getElementById('usage-installations'),
            active_installations_24h: document.getElementById('usage-active-24h'),
            active_installations_7d: document.getElementById('usage-active-7d'),
            active_installations_30d: document.getElementById('usage-active-30d'),
            app_opens: document.getElementById('usage-app-opens'),
        };

        async function loadUsage() {
            setBusy(refreshButton, true, text('loading'));
            setFeedback(feedback, '', null);
            try {
                const data = await request('/api/mobile/v1/admin/usage');
                Object.entries(elements).forEach(([key, element]) => {
                    if (element) {
                        const value = Number(data[key]);
                        element.textContent = Number.isFinite(value)
                            ? value.toLocaleString()
                            : '0';
                    }
                });
                setFeedback(feedback, text('usageLoaded'), 'is-success');
            } catch (error) {
                setFeedback(feedback, error.message || text('usageError'), 'is-error');
            } finally {
                setBusy(refreshButton, false);
            }
        }

        if (refreshButton) refreshButton.addEventListener('click', loadUsage);
        loadUsage();
    }

    function initAnnouncement() {
        const form = document.getElementById('admin-announcement-form');
        const source = document.getElementById('admin-announcement-source');
        const feedback = document.getElementById('admin-announcement-feedback');
        const saveButton = document.getElementById('admin-announcement-save');
        const hideButton = document.getElementById('admin-announcement-hide');
        const resetButton = document.getElementById('admin-announcement-reset');
        if (!form) return;

        function currentFields() {
            const data = new FormData(form);
            return {
                id: String(data.get('id') || ''),
                title_en: String(data.get('title_en') || ''),
                title_am: String(data.get('title_am') || ''),
                body_en: String(data.get('body_en') || ''),
                body_am: String(data.get('body_am') || ''),
                action_url: String(data.get('action_url') || ''),
            };
        }

        function applySettings(settings) {
            form.elements.id.value = settings.id || '';
            form.elements.title_en.value = settings.title_en || '';
            form.elements.title_am.value = settings.title_am || '';
            form.elements.body_en.value = settings.body_en || '';
            form.elements.body_am.value = settings.body_am || '';
            form.elements.action_url.value = settings.action_url || '';
            if (source) {
                if (settings.enabled && settings.source === 'database') {
                    source.textContent = text('activeDatabase');
                } else if (settings.enabled) {
                    source.textContent = text('activeEnvironment');
                } else if (settings.source === 'database') {
                    source.textContent = text('hiddenDatabase');
                } else {
                    source.textContent = text('inactive');
                }
            }
        }

        async function loadAnnouncement() {
            try {
                const settings = await request('/api/mobile/v1/admin/announcement');
                applySettings(settings);
                setFeedback(feedback, text('announcementLoaded'), 'is-success');
            } catch (error) {
                setFeedback(feedback, error.message || text('announcementError'), 'is-error');
            }
        }

        async function saveAnnouncement(enabled) {
            const button = enabled ? saveButton : hideButton;
            setBusy(button, true, text('loading'));
            setFeedback(feedback, '', null);
            try {
                const settings = await request('/api/mobile/v1/admin/announcement', {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ enabled, ...currentFields() }),
                });
                applySettings(settings);
                setFeedback(feedback, text(enabled ? 'published' : 'hidden'), 'is-success');
            } catch (error) {
                setFeedback(
                    feedback,
                    error.message || text(enabled ? 'saveError' : 'hideError'),
                    'is-error',
                );
            } finally {
                setBusy(button, false);
            }
        }

        form.addEventListener('submit', (event) => {
            event.preventDefault();
            saveAnnouncement(true);
        });
        if (hideButton) {
            hideButton.addEventListener('click', () => {
                if (window.confirm(text('hideConfirm'))) saveAnnouncement(false);
            });
        }
        if (resetButton) {
            resetButton.addEventListener('click', async () => {
                if (!window.confirm(text('resetConfirm'))) return;
                setBusy(resetButton, true, text('loading'));
                setFeedback(feedback, '', null);
                try {
                    const settings = await request('/api/mobile/v1/admin/announcement', {
                        method: 'DELETE',
                    });
                    applySettings(settings);
                    setFeedback(feedback, text('restored'), 'is-success');
                } catch (error) {
                    setFeedback(feedback, error.message || text('resetError'), 'is-error');
                } finally {
                    setBusy(resetButton, false);
                }
            });
        }
        loadAnnouncement();
    }

    function initProUsers() {
        const form = document.getElementById('admin-pro-form');
        const list = document.getElementById('admin-pro-user-list');
        const feedback = document.getElementById('admin-pro-feedback');
        const grantButton = document.getElementById('admin-pro-grant');
        if (!form || !list) return;

        async function loadUsers() {
            list.replaceChildren();
            try {
                const data = await request('/api/admin/pro-users');
                if (!data.users.length) {
                    const empty = document.createElement('li');
                    empty.className = 'admin-note';
                    empty.textContent = text('noProUsers');
                    list.appendChild(empty);
                    return;
                }

                data.users.forEach((user) => {
                    const row = document.createElement('li');
                    row.className = 'admin-pro-user-row';
                    const details = document.createElement('span');
                    details.className = 'admin-pro-user-details';
                    const name = document.createElement('strong');
                    name.textContent = user.username;
                    details.appendChild(name);
                    if (user.granted_by) {
                        const grantInfo = document.createElement('small');
                        grantInfo.textContent = text('grantedBy') + user.granted_by;
                        details.appendChild(grantInfo);
                    }

                    const removeButton = document.createElement('button');
                    removeButton.type = 'button';
                    removeButton.className = 'btn-outline';
                    removeButton.dataset.username = user.username;
                    removeButton.textContent = text('removePro');
                    row.append(details, removeButton);
                    list.appendChild(row);
                });
            } catch (error) {
                setFeedback(feedback, error.message || text('proUsersError'), 'is-error');
            }
        }

        form.addEventListener('submit', async (event) => {
            event.preventDefault();
            const username = String(new FormData(form).get('username') || '').trim();
            if (!username) return;
            setBusy(grantButton, true, text('loading'));
            setFeedback(feedback, '', null);
            try {
                const result = await request('/api/admin/pro-users', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ username, action: 'grant' }),
                });
                setFeedback(
                    feedback,
                    text('grantProSuccess').replace('{username}', result.username),
                    'is-success',
                );
                form.reset();
                await loadUsers();
            } catch (error) {
                setFeedback(feedback, error.message || text('grantError'), 'is-error');
            } finally {
                setBusy(grantButton, false);
            }
        });

        list.addEventListener('click', async (event) => {
            const button = event.target.closest('button[data-username]');
            if (!button) return;
            const username = button.dataset.username;
            if (!window.confirm(text('confirmRevoke').replace('{username}', username))) return;
            setBusy(button, true, text('loading'));
            setFeedback(feedback, '', null);
            try {
                const result = await request('/api/admin/pro-users', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ username, action: 'revoke' }),
                });
                setFeedback(
                    feedback,
                    text('revokeProSuccess').replace('{username}', result.username),
                    'is-success',
                );
                await loadUsers();
            } catch (error) {
                setFeedback(feedback, error.message || text('revokeError'), 'is-error');
            } finally {
                setBusy(button, false);
            }
        });

        loadUsers();
    }

    document.addEventListener('DOMContentLoaded', () => {
        initUsage();
        initAnnouncement();
        initProUsers();
    });
})();
