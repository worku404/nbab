document.addEventListener('DOMContentLoaded', function () {
    const error = document.getElementById('mod-error');

    function showError(message) {
        if (!error) return;
        error.textContent = message;
        error.classList.remove('hidden');
    }

    function setBusy(button, busy, label) {
        if (busy) {
            button.dataset.originalText = button.textContent;
            button.textContent = label;
            button.disabled = true;
        } else {
            button.textContent = button.dataset.originalText || button.textContent;
            button.disabled = false;
        }
    }

    function removeCard(card) {
        if (!card) return;
        card.classList.add('is-removing');
        window.setTimeout(function () { card.remove(); }, 240);
    }

    document.querySelectorAll('.js-mod-preset').forEach(function (chip) {
        chip.addEventListener('click', function () {
            const slug = chip.dataset.slug;
            const input = document.querySelector(
                '.js-mod-reason[data-slug="' + slug + '"]'
            );
            if (input) {
                input.value = chip.dataset.reason || '';
                input.focus();
            }
        });
    });

    document.querySelectorAll('.js-mod-approve').forEach(function (button) {
        button.addEventListener('click', async function () {
            if (error) error.classList.add('hidden');
            const slug = button.dataset.slug;
            setBusy(button, true, 'Publishing...');
            try {
                const response = await fetch(
                    '/api/admin/books/' + encodeURIComponent(slug) + '/moderate',
                    {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ action: 'approve' }),
                    }
                );
                const data = await response.json();
                if (!response.ok) throw new Error(data.error || 'Approval failed.');
                removeCard(button.closest('.mod-card'));
            } catch (exception) {
                showError(exception.message);
                setBusy(button, false);
            }
        });
    });

    document.querySelectorAll('.js-mod-reject').forEach(function (button) {
        button.addEventListener('click', async function () {
            if (error) error.classList.add('hidden');
            const slug = button.dataset.slug;
            const input = document.querySelector(
                '.js-mod-reason[data-slug="' + slug + '"]'
            );
            const reason = input ? input.value.trim() : '';
            if (!reason) {
                showError('Please enter a rejection reason.');
                return;
            }
            setBusy(button, true, 'Rejecting...');
            try {
                const response = await fetch(
                    '/api/admin/books/' + encodeURIComponent(slug) + '/moderate',
                    {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ action: 'reject', reason: reason }),
                    }
                );
                const data = await response.json();
                if (!response.ok) throw new Error(data.error || 'Rejection failed.');
                removeCard(button.closest('.mod-card'));
            } catch (exception) {
                showError(exception.message);
                setBusy(button, false);
            }
        });
    });
});
