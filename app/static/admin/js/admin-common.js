(function () {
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

    function text(messages, key) {
        const language = document.documentElement.lang === 'en' ? 'en' : 'am';
        return messages[key][language];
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
            if (!button.disabled) button.dataset.originalLabel = button.textContent;
            button.textContent = label;
            button.disabled = true;
        } else {
            button.textContent = button.dataset.originalLabel || button.textContent;
            button.disabled = false;
        }
    }

    window.NebabAdmin = Object.freeze({ request, text, setFeedback, setBusy });
})();
