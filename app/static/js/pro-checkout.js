(function () {
    const form = document.getElementById('pro-pay-form');
    if (!form) return;
    const result = document.getElementById('pro-result');
    const button = form.querySelector('[type="submit"]');
    const lang = () => (document.documentElement.lang === 'en' ? 'en' : 'am');

    form.querySelectorAll('[data-copy]').forEach((el) => {
        el.addEventListener('click', () => navigator.clipboard.writeText(el.dataset.copy).then(() => {
            result.textContent = el.dataset.copy + ' ✓';
        }));
    });

    form.addEventListener('submit', async (event) => {
        event.preventDefault();
        button.disabled = true;
        result.textContent = '…';
        try {
            const response = await fetch(form.dataset.url, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ provider: form.provider.value, sms: form.sms.value }),
            });
            const data = await response.json();
            result.textContent = data['message_' + lang()];
            result.className = response.ok ? 'ok' : 'bad';
            if (response.ok) setTimeout(() => window.location.reload(), 1500);
            else button.disabled = false;
        } catch (error) {
            result.textContent = lang() === 'en' ? 'Connection failed. Try again.' : 'ግንኙነቱ አልተሳካም። እንደገና ይሞክሩ።';
            button.disabled = false;
        }
    });
})();
