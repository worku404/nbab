(function () {
    const messages = {
        loading: { en: 'Loading…', am: 'በመጫን ላይ…' },
        loadError: { en: 'Could not load users.', am: 'ተጠቃሚዎችን መጫን አልተቻለም።' },
        empty: { en: 'No user accounts found.', am: 'ምንም የተጠቃሚ መለያ አልተገኘም።' },
        admin: { en: 'Admin', am: 'አስተዳዳሪ' },
        user: { en: 'User', am: 'ተጠቃሚ' },
        pro: { en: 'Pro', am: 'Pro' },
        standard: { en: 'Standard', am: 'መደበኛ' },
        grantedBy: { en: 'Granted by ', am: 'የሰጠው ' },
        unknown: { en: '—', am: '—' },
    };
    const admin = window.NebabAdmin;

    function appendBadge(cell, label, className) {
        const badge = document.createElement('span');
        badge.className = className;
        badge.textContent = label;
        cell.appendChild(badge);
    }

    function updateOverview(summary) {
        const values = {
            'users-total-count': summary.total_users,
            'users-enrolled-count': summary.enrolled_users,
            'users-standard-count': summary.standard_users,
            'users-pro-count': summary.pro_users,
            'users-admin-count': summary.admins,
            'user-chart-total': summary.total_users,
        };
        Object.entries(values).forEach(([id, value]) => {
            document.getElementById(id).textContent = Number(value).toLocaleString();
        });

        const circumference = 2 * Math.PI * 66;
        const categories = [
            ['standard', summary.standard_users],
            ['pro', summary.pro_users],
            ['admin', summary.admins],
        ];
        let offset = 0;
        categories.forEach(([category, count]) => {
            const segment = document.querySelector(`[data-user-segment="${category}"]`);
            const length = summary.total_users > 0
                ? (circumference * Number(count)) / Number(summary.total_users)
                : 0;
            const visibleLength = Math.max(0, length - 1.5);
            segment.style.strokeDasharray = `${visibleLength} ${circumference - visibleLength}`;
            segment.style.strokeDashoffset = String(-offset);
            offset += length;
        });

        const chartDescription = document.getElementById('user-chart-description');
        chartDescription.textContent = [
            `${summary.standard_users} standard users`,
            `${summary.pro_users} Pro users`,
            `${summary.admins} admins`,
        ].join(', ');
    }

    function renderUser(user) {
        const row = document.createElement('tr');
        const username = document.createElement('td');
        username.textContent = user.username;
        row.appendChild(username);

        const role = document.createElement('td');
        const isAdmin = user.role === 'admin';
        appendBadge(
            role,
            admin.text(messages, isAdmin ? 'admin' : 'user'),
            `admin-user-role${isAdmin ? ' is-admin' : ''}`,
        );
        row.appendChild(role);

        const plan = document.createElement('td');
        appendBadge(
            plan,
            admin.text(messages, user.is_pro ? 'pro' : 'standard'),
            `admin-user-plan${user.is_pro ? ' is-pro' : ''}`,
        );
        if (user.is_pro && (user.pro_granted_by || user.pro_granted_at)) {
            const details = document.createElement('small');
            details.className = 'admin-user-detail';
            const grantor = user.pro_granted_by
                ? `${admin.text(messages, 'grantedBy')}${user.pro_granted_by}`
                : '';
            details.textContent = [grantor, user.pro_granted_at].filter(Boolean).join(' · ');
            plan.appendChild(details);
        }
        row.appendChild(plan);

        [user.enrolled_book_count, user.uploaded_book_count, user.pdf_job_count].forEach((count) => {
            const cell = document.createElement('td');
            cell.textContent = Number(count).toLocaleString();
            row.appendChild(cell);
        });

        const lastRead = document.createElement('td');
        lastRead.textContent = user.last_read_at || admin.text(messages, 'unknown');
        row.appendChild(lastRead);
        return row;
    }

    async function loadUsers() {
        const list = document.getElementById('admin-users-list');
        const feedback = document.getElementById('admin-users-feedback');
        const refresh = document.getElementById('admin-users-refresh');
        admin.setBusy(refresh, true, admin.text(messages, 'loading'));
        admin.setFeedback(feedback, '', null);
        list.replaceChildren();
        try {
            const result = await admin.request('/api/admin/users');
            updateOverview(result.summary);
            if (result.users.length === 0) {
                const row = document.createElement('tr');
                const cell = document.createElement('td');
                cell.className = 'admin-users-empty';
                cell.colSpan = 7;
                cell.textContent = admin.text(messages, 'empty');
                row.appendChild(cell);
                list.appendChild(row);
            } else {
                result.users.forEach((user) => list.appendChild(renderUser(user)));
            }
        } catch (error) {
            admin.setFeedback(feedback, error.message || admin.text(messages, 'loadError'), 'is-error');
        } finally {
            admin.setBusy(refresh, false);
        }
    }

    document.addEventListener('DOMContentLoaded', () => {
        document.getElementById('admin-users-refresh')?.addEventListener('click', loadUsers);
        loadUsers();
    });
})();
