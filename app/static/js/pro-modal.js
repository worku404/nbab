(() => {
    function setProModalOpen(open) {
        const modal = document.getElementById('mobile-pro-modal');
        if (!modal) return;
        const lang = document.documentElement.getAttribute('lang') === 'en' ? 'en' : 'am';
        modal.querySelectorAll('[data-am][data-en]').forEach((el) => {
            const val = el.getAttribute(lang === 'en' ? 'data-en' : 'data-am');
            if (val !== null && val !== '') el.textContent = val;
        });
        modal.classList.toggle('hidden', !open);
    }

    window.openNebabProModal = () => setProModalOpen(true);

    document.addEventListener('DOMContentLoaded', () => {
        document.querySelectorAll('[data-pro-modal-trigger]').forEach((el) => {
            el.addEventListener('click', () => {
                document.getElementById('account-menu-dropdown')?.classList.add('hidden');
                document.getElementById('account-menu-btn')?.setAttribute('aria-expanded', 'false');
                setProModalOpen(true);
            });
        });
        document.querySelectorAll('[data-mobile-pro-close]').forEach((el) => {
            el.addEventListener('click', () => setProModalOpen(false));
        });
        document.addEventListener('keydown', (event) => {
            if (event.key === 'Escape') setProModalOpen(false);
        });
    });
})();
