(function () {
    const messages = {
        loading: { en: 'Loading…', am: 'በመጫን ላይ…' },
        loaded: { en: 'Usage counts updated.', am: 'የአጠቃቀም ቁጥሮች ታድሰዋል።' },
        error: { en: 'Could not load usage counts.', am: 'የአጠቃቀም ቁጥሮችን መጫን አልተቻለም።' },
    };
    const admin = window.NebabAdmin;

    async function loadUsage() {
        const feedback = document.getElementById('admin-usage-feedback');
        const refresh = document.getElementById('admin-usage-refresh');
        const elements = {
            tracked_installations: document.getElementById('usage-installations'),
            active_installations_24h: document.getElementById('usage-active-24h'),
            active_installations_7d: document.getElementById('usage-active-7d'),
            active_installations_30d: document.getElementById('usage-active-30d'),
            app_opens: document.getElementById('usage-app-opens'),
        };
        admin.setBusy(refresh, true, admin.text(messages, 'loading'));
        admin.setFeedback(feedback, '', null);
        try {
            const data = await admin.request('/api/mobile/v1/admin/usage');
            Object.entries(elements).forEach(([key, element]) => {
                if (!element) return;
                const value = Number(data[key]);
                element.textContent = Number.isFinite(value) ? value.toLocaleString() : '0';
            });
            admin.setFeedback(feedback, admin.text(messages, 'loaded'), 'is-success');
        } catch (error) {
            admin.setFeedback(feedback, error.message || admin.text(messages, 'error'), 'is-error');
        } finally {
            admin.setBusy(refresh, false);
        }
    }

    document.addEventListener('DOMContentLoaded', () => {
        document.getElementById('admin-usage-refresh')?.addEventListener('click', loadUsage);
        loadUsage();
    });
})();
