document.addEventListener('DOMContentLoaded', () => {
    const moreBtn = document.getElementById('mobile-more-btn');
    const morePopover = document.getElementById('mobile-more-popover');
    const headerThemeBtn = document.getElementById('theme-toggle');
    const headerLangBtn = document.getElementById('lang-btn');
    const mobileThemeBtn = document.querySelector('[data-mobile-theme-toggle]');
    const mobileLangBtn = document.querySelector('[data-mobile-lang-toggle]');
    const mobileLangCode = document.querySelector('[data-mobile-lang-code]');
    const mobileMoonIcon = mobileThemeBtn?.querySelector('.mobile-moon-icon');
    const mobileSunIcon = mobileThemeBtn?.querySelector('.mobile-sun-icon');

    function syncThemeIcon() {
        if (!mobileMoonIcon || !mobileSunIcon) return;
        const isDark = document.documentElement.getAttribute('data-theme') === 'dark';
        mobileMoonIcon.style.display = isDark ? 'none' : 'block';
        mobileSunIcon.style.display = isDark ? 'block' : 'none';
    }

    function syncLangCode() {
        if (!mobileLangCode) return;
        const lang = document.documentElement.getAttribute('lang') === 'en' ? 'en' : 'am';
        mobileLangCode.textContent = lang === 'en' ? 'EN' : 'አማ';
    }

    function setMoreOpen(open) {
        if (!moreBtn || !morePopover) return;
        morePopover.classList.toggle('hidden', !open);
        moreBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
        moreBtn.classList.toggle('active', open);
    }

    syncThemeIcon();
    syncLangCode();

    moreBtn?.addEventListener('click', (event) => {
        event.stopPropagation();
        const isOpen = morePopover && !morePopover.classList.contains('hidden');
        setMoreOpen(!isOpen);
    });

    mobileThemeBtn?.addEventListener('click', () => {
        headerThemeBtn?.click();
        syncThemeIcon();
    });

    mobileLangBtn?.addEventListener('click', () => {
        headerLangBtn?.click();
        syncLangCode();
    });

    document.querySelector('[data-mobile-pro-open]')?.addEventListener('click', () => {
        setMoreOpen(false);
        window.openNebabProModal?.();
    });

    document.addEventListener('click', (event) => {
        if (!morePopover || morePopover.classList.contains('hidden')) return;
        const target = event.target instanceof Element ? event.target : null;
        if (target && !target.closest('#mobile-more-popover') && !target.closest('#mobile-more-btn')) {
            setMoreOpen(false);
        }
    });

    document.addEventListener('keydown', (event) => {
        if (event.key !== 'Escape') return;
        setMoreOpen(false);
    });
});
