document.addEventListener('DOMContentLoaded', () => {
    const chart = document.getElementById('stats-chart');
    const dataElement = document.getElementById('stats-activity-data');
    const loginButton = document.getElementById('stats-login-button');
    const platformLoginButton = document.getElementById('platform-login-btn');

    if (loginButton && platformLoginButton) {
        loginButton.addEventListener('click', () => platformLoginButton.click());
    }
    if (!chart || !dataElement) return;

    const bars = document.getElementById('stats-chart-bars');
    const labels = document.getElementById('stats-chart-labels');
    const periodLabel = document.getElementById('stats-chart-period');
    const controls = Array.from(document.querySelectorAll('[data-stats-range]'));
    const activity = JSON.parse(dataElement.textContent || '[]').map((entry) => ({
        date: new Date(entry.completed_at),
    }));
    let selectedRange = 'month';

    function dateKey(date) {
        return `${date.getFullYear()}-${date.getMonth()}-${date.getDate()}`;
    }

    function bucketsFor(range, now) {
        const lang = document.documentElement.lang === 'en' ? 'en' : 'am';
        const result = [];
        if (range === 'day') {
            const start = new Date(now.getFullYear(), now.getMonth(), now.getDate());
            for (let hour = 0; hour < 24; hour += 1) {
                const date = new Date(start);
                date.setHours(hour);
                result.push({
                    key: `${dateKey(date)}-${hour}`,
                    label: hour % 3 === 0
                        ? new Intl.DateTimeFormat(lang, { hour: 'numeric' }).format(date)
                        : '',
                    ariaLabel: new Intl.DateTimeFormat(lang, { hour: 'numeric' }).format(date),
                    matches: (item) => dateKey(item.date) === dateKey(date)
                        && item.date.getHours() === hour,
                });
            }
            return result;
        }
        if (range === 'week') {
            const start = new Date(now.getFullYear(), now.getMonth(), now.getDate());
            const day = (start.getDay() + 6) % 7;
            start.setDate(start.getDate() - day);
            for (let offset = 0; offset < 7; offset += 1) {
                const date = new Date(start);
                date.setDate(start.getDate() + offset);
                const label = new Intl.DateTimeFormat(lang, { weekday: 'short' }).format(date);
                const ariaLabel = new Intl.DateTimeFormat(lang, {
                    weekday: 'long',
                    month: 'short',
                    day: 'numeric',
                }).format(date);
                result.push({
                    key: dateKey(date),
                    label,
                    ariaLabel,
                    matches: (item) => dateKey(item.date) === dateKey(date),
                });
            }
            return result;
        }

        for (let month = 0; month < 12; month += 1) {
            const date = new Date(now.getFullYear(), month, 1);
            const label = new Intl.DateTimeFormat(lang, { month: 'short' }).format(date);
            result.push({
                key: `${date.getFullYear()}-${month}`,
                label,
                ariaLabel: new Intl.DateTimeFormat(lang, {
                    month: 'long',
                    year: 'numeric',
                }).format(date),
                matches: (item) => item.date.getFullYear() === date.getFullYear()
                    && item.date.getMonth() === month,
            });
        }
        return result;
    }

    function render(range) {
        selectedRange = range;
        const now = new Date();
        const buckets = bucketsFor(range, now);
        const counts = buckets.map((bucket) => activity.filter(bucket.matches).length);
        const maxCount = Math.max(1, ...counts);
        const currentKey = range === 'day'
            ? `${dateKey(now)}-${now.getHours()}`
            : range === 'week'
                ? dateKey(now)
                : `${now.getFullYear()}-${now.getMonth()}`;
        const lang = document.documentElement.lang === 'en' ? 'en' : 'am';

        bars.replaceChildren();
        labels.replaceChildren();
        bars.style.setProperty('--stats-bucket-count', buckets.length);
        labels.style.setProperty('--stats-bucket-count', buckets.length);

        buckets.forEach((bucket, index) => {
            const column = document.createElement('div');
            column.className = 'stats-chart-column';
            const value = document.createElement('span');
            value.className = 'stats-chart-value';
            value.textContent = counts[index] ? new Intl.NumberFormat(lang).format(counts[index]) : '';
            const bar = document.createElement('div');
            bar.className = 'stats-chart-bar';
            if (bucket.key === currentKey) bar.classList.add('is-current');
            bar.style.height = `${counts[index] ? Math.max(8, (counts[index] / maxCount) * 90) : 3}%`;
            const countLabel = lang === 'en' ? 'chapters' : 'ምዕራፎች';
            column.setAttribute('aria-label', `${bucket.ariaLabel}: ${counts[index]} ${countLabel}`);
            column.append(value, bar);
            bars.append(column);

            const label = document.createElement('span');
            label.textContent = bucket.label;
            labels.append(label);
        });

        const periodText = {
            day: lang === 'en' ? 'Today' : 'ዛሬ',
            week: lang === 'en' ? 'This week' : 'በዚህ ሳምንት',
            month: lang === 'en' ? 'This year' : 'በዚህ ዓመት',
        };
        periodLabel.textContent = periodText[range];
        chart.setAttribute(
            'aria-label',
            `${lang === 'en' ? 'Completed chapters' : 'የተጠናቀቁ ምዕራፎች'}, ${periodText[range]}`,
        );
        controls.forEach((button) => {
            button.setAttribute('aria-pressed', String(button.dataset.statsRange === range));
        });
    }

    controls.forEach((button) => {
        button.addEventListener('click', () => render(button.dataset.statsRange));
    });
    render('month');

    new MutationObserver(() => render(selectedRange)).observe(document.documentElement, {
        attributes: true,
        attributeFilter: ['lang'],
    });
});
