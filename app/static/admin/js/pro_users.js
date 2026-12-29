(function () {
    const messages = {
        loading: { en: 'Loading…', am: 'በመጫን ላይ…' },
        empty: { en: 'No Pro users yet.', am: 'እስካሁን Pro ተጠቃሚዎች የሉም።' },
        loadError: { en: 'Could not load Pro users.', am: 'የPro ተጠቃሚዎችን መጫን አልተቻለም።' },
        grantError: { en: 'Could not grant Pro access.', am: 'የPro መብት መስጠት አልተቻለም።' },
        revokeError: { en: 'Could not remove Pro access.', am: 'የPro መብትን ማስወገድ አልተቻለም።' },
        grantSuccess: { en: 'Pro access granted to {username}.', am: 'ለ{username} Pro መብት ተሰጥቷል።' },
        revokeSuccess: { en: 'Pro access removed from {username}.', am: 'ከ{username} Pro መብት ተወግዷል።' },
        grantedBy: { en: 'Granted by ', am: 'የሰጠው ' },
        remove: { en: 'Remove Pro', am: 'Pro አስወግድ' },
        confirmRevoke: { en: 'Remove Pro access from {username}?', am: 'ከ{username} Pro መብት ይወገድ?' },
    };
    const admin = window.NebabAdmin;

    function initProUsers() {
        const form = document.getElementById('admin-pro-form');
        const list = document.getElementById('admin-pro-user-list');
        const feedback = document.getElementById('admin-pro-feedback');
        const grantButton = document.getElementById('admin-pro-grant');

        async function loadUsers() {
            list.replaceChildren();
            try {
                const data = await admin.request('/api/admin/pro-users');
                if (data.users.length === 0) {
                    const empty = document.createElement('li');
                    empty.className = 'admin-note';
                    empty.textContent = admin.text(messages, 'empty');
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
                        grantInfo.textContent = admin.text(messages, 'grantedBy') + user.granted_by;
                        details.appendChild(grantInfo);
                    }
                    const removeButton = document.createElement('button');
                    removeButton.type = 'button';
                    removeButton.className = 'btn-outline';
                    removeButton.dataset.username = user.username;
                    removeButton.textContent = admin.text(messages, 'remove');
                    row.append(details, removeButton);
                    list.appendChild(row);
                });
            } catch (error) {
                admin.setFeedback(feedback, error.message || admin.text(messages, 'loadError'), 'is-error');
            }
        }

        form.addEventListener('submit', async (event) => {
            event.preventDefault();
            const username = String(new FormData(form).get('username') || '').trim();
            if (!username) return;
            admin.setBusy(grantButton, true, admin.text(messages, 'loading'));
            admin.setFeedback(feedback, '', null);
            try {
                const result = await admin.request('/api/admin/pro-users', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ username, action: 'grant' }),
                });
                admin.setFeedback(
                    feedback,
                    admin.text(messages, 'grantSuccess').replace('{username}', result.username),
                    'is-success',
                );
                form.reset();
                await loadUsers();
            } catch (error) {
                admin.setFeedback(feedback, error.message || admin.text(messages, 'grantError'), 'is-error');
            } finally {
                admin.setBusy(grantButton, false);
            }
        });

        list.addEventListener('click', async (event) => {
            const button = event.target.closest('button[data-username]');
            if (!button) return;
            const username = button.dataset.username;
            if (!window.confirm(admin.text(messages, 'confirmRevoke').replace('{username}', username))) return;
            admin.setBusy(button, true, admin.text(messages, 'loading'));
            admin.setFeedback(feedback, '', null);
            try {
                const result = await admin.request('/api/admin/pro-users', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ username, action: 'revoke' }),
                });
                admin.setFeedback(
                    feedback,
                    admin.text(messages, 'revokeSuccess').replace('{username}', result.username),
                    'is-success',
                );
                await loadUsers();
            } catch (error) {
                admin.setFeedback(feedback, error.message || admin.text(messages, 'revokeError'), 'is-error');
            } finally {
                admin.setBusy(button, false);
            }
        });
        loadUsers();
    }

    document.addEventListener('DOMContentLoaded', initProUsers);
})();
