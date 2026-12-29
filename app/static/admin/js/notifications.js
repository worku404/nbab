(function () {
    const messages = {
        loading: { en: 'Loading…', am: 'በመጫን ላይ…' },
        loaded: { en: 'Announcement settings loaded.', am: 'የማስታወቂያ ቅንብሮች ተጭነዋል።' },
        published: { en: 'Announcement published.', am: 'ማስታወቂያው ታትሟል።' },
        hidden: { en: 'Announcement hidden from the mobile app.', am: 'ማስታወቂያው ከሞባይል መተግበሪያው ተደብቋል።' },
        restored: { en: 'Vercel environment settings restored.', am: 'የVercel ቅንብሮች ተመልሰዋል።' },
        loadError: { en: 'Could not load announcement settings.', am: 'የማስታወቂያ ቅንብሮችን መጫን አልተቻለም።' },
        saveError: { en: 'Could not save the announcement.', am: 'ማስታወቂያውን ማስቀመጥ አልተቻለም።' },
        hideError: { en: 'Could not hide the announcement.', am: 'ማስታወቂያውን መደበቅ አልተቻለም።' },
        resetError: { en: 'Could not restore environment settings.', am: 'የአካባቢ ቅንብሮችን መመለስ አልተቻለም።' },
        hideConfirm: { en: 'Hide this announcement from the mobile app?', am: 'ይህን ማስታወቂያ ከሞባይል መተግበሪያው መደበቅ ይፈልጋሉ?' },
        resetConfirm: { en: 'Discard website settings and restore Vercel environment values?', am: 'የድር ቅንብሮችን ትተው የVercel እሴቶችን መመለስ ይፈልጋሉ?' },
        activeDatabase: { en: 'Published · Website settings', am: 'ታትሟል · የድር ቅንብሮች' },
        activeEnvironment: { en: 'Published · Vercel settings', am: 'ታትሟል · የVercel ቅንብሮች' },
        hiddenDatabase: { en: 'Hidden · Website settings', am: 'ተደብቋል · የድር ቅንብሮች' },
        inactive: { en: 'Not published', am: 'አልታተመም' },
    };
    const admin = window.NebabAdmin;

    function initNotifications() {
        const form = document.getElementById('admin-announcement-form');
        const source = document.getElementById('admin-announcement-source');
        const feedback = document.getElementById('admin-announcement-feedback');
        const saveButton = document.getElementById('admin-announcement-save');
        const hideButton = document.getElementById('admin-announcement-hide');
        const resetButton = document.getElementById('admin-announcement-reset');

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
            if (!source) return;
            const state = settings.enabled
                ? settings.source === 'database' ? 'activeDatabase' : 'activeEnvironment'
                : settings.source === 'database' ? 'hiddenDatabase' : 'inactive';
            source.textContent = admin.text(messages, state);
        }

        async function loadNotifications() {
            try {
                applySettings(await admin.request('/api/mobile/v1/admin/announcement'));
                admin.setFeedback(feedback, admin.text(messages, 'loaded'), 'is-success');
            } catch (error) {
                admin.setFeedback(feedback, error.message || admin.text(messages, 'loadError'), 'is-error');
            }
        }

        async function saveNotifications(enabled) {
            const button = enabled ? saveButton : hideButton;
            admin.setBusy(button, true, admin.text(messages, 'loading'));
            admin.setFeedback(feedback, '', null);
            try {
                const settings = await admin.request('/api/mobile/v1/admin/announcement', {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ enabled, ...currentFields() }),
                });
                applySettings(settings);
                admin.setFeedback(feedback, admin.text(messages, enabled ? 'published' : 'hidden'), 'is-success');
            } catch (error) {
                admin.setFeedback(
                    feedback,
                    error.message || admin.text(messages, enabled ? 'saveError' : 'hideError'),
                    'is-error',
                );
            } finally {
                admin.setBusy(button, false);
            }
        }

        form.addEventListener('submit', (event) => {
            event.preventDefault();
            saveNotifications(true);
        });
        hideButton.addEventListener('click', () => {
            if (window.confirm(admin.text(messages, 'hideConfirm'))) saveNotifications(false);
        });
        resetButton.addEventListener('click', async () => {
            if (!window.confirm(admin.text(messages, 'resetConfirm'))) return;
            admin.setBusy(resetButton, true, admin.text(messages, 'loading'));
            admin.setFeedback(feedback, '', null);
            try {
                applySettings(await admin.request('/api/mobile/v1/admin/announcement', { method: 'DELETE' }));
                admin.setFeedback(feedback, admin.text(messages, 'restored'), 'is-success');
            } catch (error) {
                admin.setFeedback(feedback, error.message || admin.text(messages, 'resetError'), 'is-error');
            } finally {
                admin.setBusy(resetButton, false);
            }
        });
        loadNotifications();
    }

    document.addEventListener('DOMContentLoaded', initNotifications);
})();
