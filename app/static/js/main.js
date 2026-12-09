document.addEventListener('DOMContentLoaded', () => {
    const readerViewport = document.getElementById('reader-viewport');
    const bookSlug = (readerViewport && readerViewport.dataset.bookSlug) || 'the-48-laws-of-power';
    const bookFormat = (readerViewport && readerViewport.dataset.bookFormat) || 'sections_json';
    const TOTAL_LAWS = parseInt((readerViewport && readerViewport.dataset.totalChapters) || '48', 10);
    const chapterLabelAm = (readerViewport && readerViewport.dataset.chapterLabelAm) || 'ሕግ';
    const chapterLabelEn = (readerViewport && readerViewport.dataset.chapterLabelEn) || 'Law';
    const bookTitleAm = (readerViewport && readerViewport.dataset.bookTitleAm) || '48ቱ የሥልጣን ሕጎች';
    const bookTitleEn = (readerViewport && readerViewport.dataset.bookTitleEn) || 'The 48 Laws of Power';

    const ETHIOPIC_RE = /[\u1200-\u137F]/;
    const TERMINAL_RE = /[.!?።፧፨፡"”’»)\]:;…]\s*$/;
    const LAW_NUMBER_ONLY_RE = /^(ሕግ|ህግ|law)\s*\d+\s*[:.\-–—]?$/i;

    const UI = {
        en: {
            label: (n) => `${chapterLabelEn} ${n}`,
            listen: 'Listen',
            pause: 'Pause',
            resume: 'Resume',
            generating: 'Preparing audio…',
            share: 'Share',
            prev: 'Previous',
            next: 'Next',
            soon: 'Coming soon',
            lawComplete: (n) => `${chapterLabelEn} ${n} complete`,
            closeMenu: 'Close menu',
            allBooks: 'All books'
        },
        am: {
            label: (n) => `${chapterLabelAm} ${n}`,
            listen: 'አድምጥ',
            pause: 'ቆም አድርግ',
            resume: 'ቀጥል',
            generating: 'በማዘጋጀት ላይ…',
            share: 'አጋራ',
            prev: 'ቀዳሚ',
            next: 'ቀጣይ',
            soon: 'በቅርብ ቀን',
            lawComplete: (n) => `${chapterLabelAm} ${n} ተጠናቋል`,
            closeMenu: 'ዝጋ',
            allBooks: 'ሁሉም መጻሕፍት'
        }
    };

    const ICONS = {
        speaker: `<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"></polygon><path d="M19.07 4.93a10 10 0 0 1 0 14.14M15.54 8.46a5 5 0 0 1 0 7.07"></path></svg>`,
        pause: `<svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor" stroke="none"><rect x="6" y="4" width="4" height="16" rx="1"></rect><rect x="14" y="4" width="4" height="16" rx="1"></rect></svg>`,
        play: `<svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor" stroke="none"><path d="M7 4.5v15a1 1 0 0 0 1.5.86l12-7.5a1 1 0 0 0 0-1.72l-12-7.5A1 1 0 0 0 7 4.5z"></path></svg>`,
        spinner: `<svg class="loading-spinner" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="3"><circle cx="12" cy="12" r="9" stroke-dasharray="40 18" stroke-linecap="round"></circle></svg>`
    };

    const appContainer = document.querySelector('.app-container');
    const sidebarEl = document.getElementById('sidebar');
    const sidebarToggle = document.getElementById('sidebar-toggle');
    const sidebarClose = document.getElementById('sidebar-close');
    const themeToggle = document.getElementById('theme-toggle');
    const moonIcon = themeToggle ? themeToggle.querySelector('.moon-icon') : null;
    const sunIcon = themeToggle ? themeToggle.querySelector('.sun-icon') : null;

    const pageTitle = document.getElementById('page-title');
    const viewLawLabel = document.getElementById('view-law-label');
    const viewLawTitle = document.getElementById('view-law-title');
    const viewLawBody = document.getElementById('view-law-body');

    const likeBtn = document.getElementById('like-btn');
    const likesCountEl = document.getElementById('likes-count');
    const shareBtn = document.getElementById('share-btn');
    const shareBtnText = document.getElementById('share-btn-text');
    const audioBtn = document.getElementById('audio-btn');
    const audioBtnText = document.getElementById('audio-btn-text');
    const audioIconContainer = document.getElementById('audio-icon-container');
    const audioPlayer = document.getElementById('tts-audio-player');
    const toast = document.getElementById('toast-notification');
    const langFallbackNotice = document.getElementById('lang-fallback-notice');
    const readProgressFill = document.getElementById('read-progress-fill');

    const langBtn = document.getElementById('lang-btn');
    const langBtnText = document.getElementById('lang-btn-text');

    const pagerStatus = document.getElementById('pager-status');
    const prevLawBtn = document.getElementById('prev-law-btn');
    const nextLawBtn = document.getElementById('next-law-btn');
    const prevLawHint = document.getElementById('prev-law-hint');
    const nextLawHint = document.getElementById('next-law-hint');
    const prevLawTarget = document.getElementById('prev-law-target');
    const nextLawTarget = document.getElementById('next-law-target');

    let currentLawId = getLawIdFromUrl()
        || parseInt(readerViewport ? readerViewport.dataset.lawId : '', 10)
        || 1;
    let isPlaying = false;
    let audioIsPaused = false;
    let isLoadingAudio = false;

    let completedLaws = new Set();
    let isLoggedIn = false;
    let username = "";
    let isDbAvailable = true;
    let currentLang = localStorage.getItem('lang') || 'am';
    const availableLanguages = new Set(
        ((readerViewport && readerViewport.dataset.availableLanguages) || 'am,en')
            .split(',').map((lang) => lang.trim()).filter(Boolean)
    );

    const strings = () => UI[currentLang] || UI.am;

    const initialProgressContainer = document.getElementById('user-progress-container');
    if (initialProgressContainer) {
        isDbAvailable = initialProgressContainer.getAttribute('data-db-available') !== 'false';
        isLoggedIn = initialProgressContainer.getAttribute('data-logged-in') === 'true';
        if (isLoggedIn) {
            const loggedUsernameEl = document.getElementById('logged-username');
            username = loggedUsernameEl ? loggedUsernameEl.textContent.trim() : "";
            try {
                completedLaws = new Set(JSON.parse(initialProgressContainer.getAttribute('data-completed') || '[]'));
            } catch (e) {
                completedLaws = new Set();
            }
        }
    }

    function escapeHtml(value) {
        return String(value).replace(/[&<>"']/g, (c) => ({
            '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
        }[c]));
    }

    function cleanTitle(title) {
        const raw = (title || '').replace(/\s+/g, ' ').trim();
        const stripped = raw.replace(/^(ሕግ|ህግ|law)\s*\d+\s*[:.\-–—]?\s*/i, '').trim();
        return stripped || raw;
    }

    function prettyTitle(title) {
        const t = cleanTitle(title);
        const letters = t.replace(/[^A-Za-z]/g, '');
        if (letters.length < 4 || t !== t.toUpperCase()) return t;
        const small = new Set(['a', 'an', 'and', 'as', 'at', 'but', 'by', 'for', 'if', 'in', 'of', 'on', 'or', 'the', 'to', 'with', 'than']);
        return t.toLowerCase().split(' ').map((w, i) => {
            if (i > 0 && small.has(w)) return w;
            return w.replace(/^([^a-z]*)([a-z])/, (m, p, c) => p + c.toUpperCase());
        }).join(' ');
    }

    function normalizeText(s) {
        return (s || '').replace(/\s+/g, ' ').replace(/[\s!.?።:፡]+$/, '').trim().toLowerCase();
    }

    function isHeadingText(text) {
        if (TERMINAL_RE.test(text) || /[,፣]$/.test(text)) return false;
        const words = text.split(/\s+/).length;
        if (ETHIOPIC_RE.test(text)) {
            if (/^(ብያኔ|ሕጉ\s*ሲተገበር|ሕጉ\s*ሲጣስ|ሕጉ\s*ሲገለበጥ|ሕጉን\s*መረዳት|የስልጣን\s*ቁልፎች|ምሳሌ|ስልጣን|የሕጉ\s*መገለበጥ)/.test(text)) return true;
            return text.length <= 60 && words <= 8;
        }
        if (/^(JUDGMENT|TRANSGRESSION.*|OBSERVANCE.*|KEYS TO POWER|REVERSAL|INTERPRETATION|AUTHORITY|IMAGE|CRITIQUE|PART\s+[IVX]+[:\s].*)$/i.test(text)) {
            return true;
        }
        const hasLetters = /[A-Za-z]/.test(text);
        return hasLetters && text.length <= 60 && words <= 8 && text === text.toUpperCase();
    }

    function renderLawBody(bodyText, title) {
        const paragraphs = String(bodyText || '')
            .split(/\n\s*\n/)
            .map((p) => p.replace(/\s*\n\s*/g, ' ').trim())
            .filter(Boolean);

        const merged = [];
        paragraphs.forEach((p) => {
            const prev = merged[merged.length - 1];
            if (prev && ETHIOPIC_RE.test(prev) && prev.length > 60 &&
                !TERMINAL_RE.test(prev) && !isHeadingText(prev) && !isHeadingText(p)) {
                merged[merged.length - 1] = `${prev} ${p}`;
            } else {
                merged.push(p);
            }
        });

        const duplicates = new Set([title, cleanTitle(title)].filter(Boolean).map(normalizeText));
        while (merged.length && (
            LAW_NUMBER_ONLY_RE.test(merged[0].trim()) ||
            duplicates.has(normalizeText(merged[0])) ||
            duplicates.has(normalizeText(cleanTitle(merged[0])))
        )) {
            merged.shift();
        }

        const fragment = document.createDocumentFragment();
        let nextIsJudgment = false;
        merged.forEach((text) => {
            if (isHeadingText(text)) {
                const h = document.createElement('h2');
                h.className = 'reader-section-title';
                h.textContent = text;
                fragment.appendChild(h);
                nextIsJudgment = /judg|ብያኔ/i.test(text);
                return;
            }
            const p = document.createElement('p');
            p.textContent = text;
            if (nextIsJudgment) {
                p.className = 'law-judgment';
                nextIsJudgment = false;
            }
            fragment.appendChild(p);
        });

        viewLawBody.replaceChildren(fragment);
    }

    // --- Interactive Reading Appearance Popover (Linen / Branna Sepia / Ink + Font Size) ---
    const FONT_SIZES = [0.98, 1.06, 1.14, 1.24, 1.36];
    let fontIdx = 2;
    const savedFs = parseFloat(localStorage.getItem('nebab_reader_font_size') || '');
    if (Number.isFinite(savedFs)) {
        const closest = FONT_SIZES.reduce((best, val, idx) =>
            Math.abs(val - savedFs) < Math.abs(FONT_SIZES[best] - savedFs) ? idx : best, 2);
        fontIdx = closest;
    }

    const appearanceToggle = document.getElementById('appearance-toggle');
    const appearancePopover = document.getElementById('appearance-popover');
    const fontDecBtn = document.getElementById('font-dec-btn');
    const fontIncBtn = document.getElementById('font-inc-btn');
    const fontReadout = document.getElementById('font-size-readout');
    const swatchButtons = Array.from(document.querySelectorAll('[data-set-theme]'));
    const appearanceResetBtn = document.getElementById('appearance-reset');
    const appearanceSettingButtons = Array.from(document.querySelectorAll('[data-appearance-setting]'));
    const APPEARANCE_DEFAULTS = {
        font: 'serif',
        lineHeight: 'standard',
        paragraphSpacing: 'standard',
        width: 'standard'
    };
    const APPEARANCE_SETTINGS = {
        font: { key: 'nebab_reader_font_family', attribute: 'readerFont', values: ['serif', 'sans'] },
        lineHeight: { key: 'nebab_reader_line_height', attribute: 'readerLineHeight', values: ['compact', 'standard', 'spacious'] },
        paragraphSpacing: { key: 'nebab_reader_paragraph_spacing', attribute: 'readerParagraphSpacing', values: ['compact', 'standard', 'spacious'] },
        width: { key: 'nebab_reader_width', attribute: 'readerWidth', values: ['narrow', 'standard', 'wide'] }
    };
    const APPEARANCE_TEXT = {
        en: {
            toggle: 'Reading appearance', settings: 'Reading settings', paper: 'Paper surface',
            linen: 'Linen', branna: 'Branna', ink: 'Ink', font: 'Typeface', serif: 'Serif',
            sans: 'Sans-serif', lineHeight: 'Line height', paragraphSpacing: 'Paragraph spacing',
            compact: 'Compact', standard: 'Standard', spacious: 'Spacious', readingWidth: 'Reading width',
            narrow: 'Narrow', wide: 'Wide', textSize: 'Text size', decreaseSize: 'Decrease text size',
            increaseSize: 'Increase text size', reset: 'Reset appearance',
            defaults: 'Defaults: system theme, Serif, 100% text size, standard line height, paragraph spacing, and width.',
            previousNext: 'Prev / Next'
        },
        am: {
            toggle: 'የንባብ ገጽታ', settings: 'የንባብ ቅንብሮች', paper: 'የወረቀት ገጽታ',
            linen: 'ሊነን', branna: 'ብራና', ink: 'ቀለም', font: 'የፊደል ቅርጽ', serif: 'ሰሪፍ',
            sans: 'ሳንስ-ሰሪፍ', lineHeight: 'የመስመር ርቀት', paragraphSpacing: 'የአንቀጽ ክፍተት',
            compact: 'ጥቅጥቅ ያለ', standard: 'መደበኛ', spacious: 'ሰፊ', readingWidth: 'የንባብ ስፋት',
            narrow: 'ጠባብ', wide: 'ሰፊ', textSize: 'የጽሑፍ መጠን', decreaseSize: 'የጽሑፍ መጠን ቀንስ',
            increaseSize: 'የጽሑፍ መጠን ጨምር', reset: 'የገጽታ ቅንብሮችን ወደ ነባሪ መመለስ',
            defaults: 'ነባሪዎች፦ የስርዓቱ ገጽታ፣ ሰሪፍ፣ 100% የጽሑፍ መጠን፣ መደበኛ የመስመር፣ የአንቀጽና የንባብ ስፋት።',
            previousNext: 'ቀዳሚ / ቀጣይ'
        }
    };
    const appearanceValues = {};
    Object.entries(APPEARANCE_SETTINGS).forEach(([name, setting]) => {
        const saved = localStorage.getItem(setting.key);
        appearanceValues[name] = setting.values.includes(saved) ? saved : APPEARANCE_DEFAULTS[name];
        document.documentElement.dataset[setting.attribute] = appearanceValues[name];
    });

    function applyFontSize() {
        const rem = FONT_SIZES[fontIdx] + 'rem';
        document.documentElement.style.setProperty('--reader-font-size', rem);
        localStorage.setItem('nebab_reader_font_size', rem);
        if (fontReadout) fontReadout.textContent = Math.round((FONT_SIZES[fontIdx] / 1.14) * 100) + '%';
    }

    function syncThemeSwatches(theme) {
        swatchButtons.forEach((btn) => {
            const selected = btn.dataset.setTheme === theme;
            btn.classList.toggle('active', selected);
            btn.setAttribute('aria-pressed', selected ? 'true' : 'false');
        });
    }

    function syncAppearanceSettings() {
        appearanceSettingButtons.forEach((btn) => {
            const selected = appearanceValues[btn.dataset.appearanceSetting] === btn.dataset.value;
            btn.classList.toggle('active', selected);
            btn.setAttribute('aria-pressed', selected ? 'true' : 'false');
        });
    }

    function setAppearanceSetting(name, value) {
        const setting = APPEARANCE_SETTINGS[name];
        if (!setting || !setting.values.includes(value)) return;
        appearanceValues[name] = value;
        document.documentElement.dataset[setting.attribute] = value;
        localStorage.setItem(setting.key, value);
        syncAppearanceSettings();
    }

    function updateAppearanceLanguage() {
        const text = APPEARANCE_TEXT[currentLang] || APPEARANCE_TEXT.am;
        document.querySelectorAll('[data-appearance-i18n]').forEach((element) => {
            const value = text[element.dataset.appearanceI18n];
            if (value) element.textContent = value;
        });
        document.querySelectorAll('[data-appearance-i18n-aria]').forEach((element) => {
            const value = text[element.dataset.appearanceI18nAria];
            if (value) element.setAttribute('aria-label', value);
        });
    }

    function setTheme(theme, persist = true) {
        const safe = (theme === 'dark' || theme === 'sepia') ? theme : 'light';
        document.documentElement.setAttribute('data-theme', safe);
        if (persist) localStorage.setItem('theme', safe);
        if (moonIcon && sunIcon) {
            moonIcon.style.display = safe === 'dark' ? 'none' : 'block';
            sunIcon.style.display = safe === 'dark' ? 'block' : 'none';
        }
        if (themeToggle) {
            themeToggle.setAttribute('title', safe === 'dark' ? 'Light mode' : 'Dark mode');
        }
        syncThemeSwatches(safe);
    }

    function initializeTheme() {
        const stored = localStorage.getItem('theme');
        if (stored === 'light' || stored === 'dark' || stored === 'sepia') {
            setTheme(stored);
        } else {
            setTheme(window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light', false);
        }
    }

    if (appearanceToggle && appearancePopover) {
        function closeAppearance() {
            appearancePopover.classList.add('hidden');
            appearanceToggle.setAttribute('aria-expanded', 'false');
        }
        appearanceToggle.addEventListener('click', (e) => {
            e.stopPropagation();
            const hidden = appearancePopover.classList.toggle('hidden');
            appearanceToggle.setAttribute('aria-expanded', hidden ? 'false' : 'true');
        });
        document.addEventListener('click', (e) => {
            if (!appearancePopover.classList.contains('hidden') && !e.target.closest('#appearance-wrap')) {
                closeAppearance();
            }
        });
        document.addEventListener('keydown', (e) => {
            if (e.key === 'Escape' && !appearancePopover.classList.contains('hidden')) {
                closeAppearance();
            }
        });
    }

    swatchButtons.forEach((btn) => {
        btn.addEventListener('click', () => setTheme(btn.dataset.setTheme));
    });
    appearanceSettingButtons.forEach((btn) => {
        btn.addEventListener('click', () => {
            setAppearanceSetting(btn.dataset.appearanceSetting, btn.dataset.value);
        });
    });
    if (appearanceResetBtn) {
        appearanceResetBtn.addEventListener('click', () => {
            Object.entries(APPEARANCE_DEFAULTS).forEach(([name, value]) => setAppearanceSetting(name, value));
            localStorage.removeItem('theme');
            setTheme(window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light', false);
            fontIdx = 2;
            applyFontSize();
        });
    }
    if (fontDecBtn) {
        fontDecBtn.addEventListener('click', () => {
            fontIdx = Math.max(0, fontIdx - 1);
            applyFontSize();
        });
    }
    if (fontIncBtn) {
        fontIncBtn.addEventListener('click', () => {
            fontIdx = Math.min(FONT_SIZES.length - 1, fontIdx + 1);
            applyFontSize();
        });
    }
    applyFontSize();
    syncAppearanceSettings();

    // --- Sidebar Chapter Quick-Filter ---
    const sidebarFilter = document.getElementById('sidebar-chapter-filter');
    if (sidebarFilter) {
        const items = Array.from(document.querySelectorAll('#sidebar-law-list > li'));
        sidebarFilter.addEventListener('input', () => {
            const q = (sidebarFilter.value || '').trim().toLowerCase();
            items.forEach((li) => {
                const text = (li.textContent || '').toLowerCase();
                li.classList.toggle('hidden', Boolean(q && !text.includes(q)));
            });
        });
    }

    // --- Theme & Language Management ---
    initializeTheme();
    updateLanguageUI();
    updateGlobalStaticTexts();
    enhanceInitialContent();

    function toggleLanguage() {
        const nextLang = currentLang === 'en' ? 'am' : 'en';
        if (!availableLanguages.has(nextLang)) {
            showToast(nextLang === 'en'
                ? 'English is not available for this book.'
                : 'አማርኛ ለዚህ መጽሐፍ አይገኝም።');
            return;
        }
        currentLang = nextLang;
        localStorage.setItem('lang', currentLang);
        document.cookie = `lang=${currentLang}; path=/; max-age=31536000; SameSite=Lax`;
        updateLanguageUI();
        updateGlobalStaticTexts();
        loadLaw(currentLawId);
    }

    if (langBtn) langBtn.addEventListener('click', toggleLanguage);
    if (themeToggle) {
        themeToggle.addEventListener('click', () => {
            const cur = document.documentElement.getAttribute('data-theme');
            setTheme(cur === 'dark' ? 'light' : 'dark');
        });
    }

    function updateLanguageUI() {
        updateAppearanceLanguage();
        if (currentLang === 'en') {
            if (langBtnText) langBtnText.textContent = 'ወደ አማርኛ ቀይር (Switch to Amharic)';
            if (langBtn) langBtn.setAttribute('title', 'ወደ አማርኛ ቀይር (Switch to Amharic)');
            document.documentElement.setAttribute('lang', 'en');
        } else {
            if (langBtnText) langBtnText.textContent = 'Switch to English / ወደ እንግሊዝኛ ቀይር';
            if (langBtn) langBtn.setAttribute('title', 'Switch to English / ወደ እንግሊዝኛ ቀይር');
            document.documentElement.setAttribute('lang', 'am');
        }
    }

    function updateGlobalStaticTexts() {
        const s = strings();
        const logoText = document.querySelector('.logo-text');
        const sidebarHeaderH2 = document.querySelector('.sidebar-header h2');
        const sidebarHeaderP = document.querySelector('.sidebar-header p');
        const libraryLink = document.getElementById('sidebar-library-link');

        if (currentLang === 'en') {
            if (logoText) logoText.textContent = bookTitleEn;
            if (sidebarHeaderH2) sidebarHeaderH2.textContent = bookTitleEn;
            if (sidebarHeaderP) sidebarHeaderP.textContent = bookTitleAm;
        } else {
            if (logoText) logoText.textContent = bookTitleAm;
            if (sidebarHeaderH2) sidebarHeaderH2.textContent = bookTitleAm;
            if (sidebarHeaderP) sidebarHeaderP.textContent = bookTitleEn;
        }

        if (libraryLink) libraryLink.textContent = s.allBooks;
        if (shareBtnText) shareBtnText.textContent = s.share;
        if (sidebarClose) sidebarClose.setAttribute('aria-label', s.closeMenu);
        if (audioBtnText && !isPlaying && !audioIsPaused && !isLoadingAudio) {
            audioBtnText.textContent = s.listen;
        }

        document.querySelectorAll('.sidebar-link').forEach((link) => {
            const titleEl = link.querySelector('.law-name');
            const dotEl = link.querySelector('.law-dot');
            if (!titleEl) return;

            const titleAm = link.getAttribute('data-title-am') || '';
            const titleEn = link.getAttribute('data-title-en') || '';
            const rawTitle = currentLang === 'en' ? (titleEn || (bookFormat === 'markdown' ? titleAm : '')) : titleAm;

            if (rawTitle) {
                titleEl.textContent = prettyTitle(rawTitle);
                titleEl.removeAttribute('data-soon');
                link.classList.remove('is-soon');
                if (dotEl) {
                    dotEl.className = 'law-dot filled';
                    dotEl.setAttribute('title', 'Content available');
                }
            } else {
                titleEl.textContent = s.soon;
                titleEl.setAttribute('data-soon', 'true');
                link.classList.add('is-soon');
                if (dotEl) {
                    dotEl.className = 'law-dot empty';
                    dotEl.setAttribute('title', s.soon);
                }
            }
        });

        viewLawLabel.textContent = s.label(currentLawId);
        renderUserProgressContainer();
        updatePager();
    }

    function enhanceInitialContent() {
        document.querySelectorAll('.sidebar-link .law-name:not([data-soon])').forEach((el) => {
            el.textContent = prettyTitle(el.textContent);
        });
        if (viewLawBody.classList.contains('coming-soon')) return;
        const rawTitle = viewLawTitle.textContent.trim();
        viewLawTitle.textContent = prettyTitle(rawTitle);
        if (bookFormat === 'markdown' || viewLawBody.classList.contains('markdown-body')) return;

        const bodyText = Array.from(viewLawBody.querySelectorAll('p'))
            .map((p) => p.textContent.trim())
            .join('\n\n');
        renderLawBody(bodyText, rawTitle);
    }

    // --- Sidebar Responsiveness & Keyboard Shortcuts ---
    function openMobileSidebar() {
        appContainer.classList.add('sidebar-open');
        const active = sidebarEl ? sidebarEl.querySelector('.sidebar-link.active') : null;
        if (active) active.scrollIntoView({ block: 'center' });
    }

    function closeMobileSidebar() {
        appContainer.classList.remove('sidebar-open');
    }

    sidebarToggle.addEventListener('click', (e) => {
        e.stopPropagation();
        if (window.innerWidth < 768) {
            if (appContainer.classList.contains('sidebar-open')) closeMobileSidebar();
            else openMobileSidebar();
        } else {
            appContainer.classList.toggle('sidebar-collapsed');
        }
    });

    if (sidebarClose) {
        sidebarClose.addEventListener('click', (e) => {
            e.stopPropagation();
            closeMobileSidebar();
            sidebarToggle.focus();
        });
    }

    document.addEventListener('click', (e) => {
        if (window.innerWidth < 768 && appContainer.classList.contains('sidebar-open')) {
            if (sidebarEl && !sidebarEl.contains(e.target) && e.target !== sidebarToggle) {
                closeMobileSidebar();
            }
        }
    });

    document.addEventListener('keydown', (e) => {
        const tag = (e.target && e.target.tagName) ? e.target.tagName.toLowerCase() : '';
        const typing = tag === 'input' || tag === 'textarea' || (e.target && e.target.isContentEditable);
        if (e.key === 'Escape' && appContainer.classList.contains('sidebar-open')) {
            closeMobileSidebar();
            return;
        }
        if (typing || e.metaKey || e.ctrlKey || e.altKey) return;
        if (e.key === 'ArrowLeft') goToLaw(currentLawId - 1);
        else if (e.key === 'ArrowRight') goToLaw(currentLawId + 1);
        else if (e.key === '[') sidebarToggle.click();
        else if (e.key === '/' && sidebarFilter) {
            e.preventDefault();
            if (window.innerWidth < 768) openMobileSidebar();
            else appContainer.classList.remove('sidebar-collapsed');
            sidebarFilter.focus();
        }
    });

    // --- AJAX Chapter Navigation ---
    const sidebarLinks = document.querySelectorAll('.sidebar-link');
    sidebarLinks.forEach((link) => {
        link.addEventListener('click', (e) => {
            e.preventDefault();
            const sectionId = parseInt(link.getAttribute('data-id'), 10);
            const dot = link.querySelector('.law-dot');
            if (dot) dot.classList.add('loading');
            loadLaw(sectionId, true, dot);
            if (window.innerWidth < 768) closeMobileSidebar();
        });
    });

    function goToLaw(lawId) {
        if (lawId < 1 || lawId > TOTAL_LAWS) return;
        const link = document.getElementById(`sidebar-law-${lawId}`);
        const dot = link ? link.querySelector('.law-dot') : null;
        if (dot) dot.classList.add('loading');
        loadLaw(lawId, true, dot);
    }

    if (prevLawBtn) prevLawBtn.addEventListener('click', () => goToLaw(currentLawId - 1));
    if (nextLawBtn) nextLawBtn.addEventListener('click', () => goToLaw(currentLawId + 1));

    function updatePager() {
        const s = strings();
        if (prevLawBtn) {
            prevLawBtn.disabled = currentLawId <= 1;
            if (prevLawHint) prevLawHint.textContent = s.prev;
            if (prevLawTarget) prevLawTarget.textContent = s.label(Math.max(1, currentLawId - 1));
        }
        if (nextLawBtn) {
            nextLawBtn.disabled = currentLawId >= TOTAL_LAWS;
            if (nextLawHint) nextLawHint.textContent = s.next;
            if (nextLawTarget) nextLawTarget.textContent = s.label(Math.min(TOTAL_LAWS, currentLawId + 1));
        }
        if (pagerStatus) {
            const done = completedLaws.has(currentLawId);
            pagerStatus.hidden = !done;
            pagerStatus.textContent = done ? s.lawComplete(currentLawId) : '';
        }
    }

    window.addEventListener('popstate', () => {
        const sectionId = getLawIdFromUrl() || 1;
        loadLaw(sectionId, false);
    });

    function getLawIdFromUrl() {
        const params = new URLSearchParams(window.location.search);
        const chapter = params.get('chapter') || params.get('law');
        return chapter ? parseInt(chapter, 10) : null;
    }

    async function loadLaw(lawId, pushState = true, loadingDot = null) {
        if (isPlaying || isLoadingAudio || audioIsPaused) stopAudio();
        audioIsPaused = false;

        try {
            const response = await fetch(`/api/books/${bookSlug}/chapters/${lawId}?lang=${currentLang}`);
            if (!response.ok) throw new Error('Section details failed to load.');
            const data = await response.json();

            currentLawId = data.id;
            if (readerViewport) readerViewport.scrollTop = 0;

            viewLawLabel.textContent = strings().label(data.id);
            const activeBookTitle = currentLang === 'en' ? bookTitleEn : bookTitleAm;

            if (data.title) {
                viewLawTitle.textContent = prettyTitle(data.title);
                pageTitle.textContent = `${data.label} - ${data.title} | ${activeBookTitle}`;
            } else {
                const soonLabel = currentLang === 'en' ? 'Coming soon' : 'በቅርብ ቀን (Coming soon)';
                viewLawTitle.textContent = soonLabel;
                pageTitle.textContent = `${data.label} - ${soonLabel} | ${activeBookTitle}`;
            }

            if (langFallbackNotice) langFallbackNotice.hidden = data.exact_language !== false;

            if (data.format === 'markdown' && data.body_html) {
                viewLawBody.innerHTML = data.body_html;
                viewLawBody.classList.add('markdown-body');
                viewLawBody.classList.remove('coming-soon');
            } else if (data.body) {
                viewLawBody.classList.remove('markdown-body');
                renderLawBody(data.body, data.title);
                viewLawBody.classList.remove('coming-soon');
                if (audioBtn) {
                    audioBtn.removeAttribute('disabled');
                    audioBtn.setAttribute('title', currentLang === 'en' ? 'Listen aloud in English' : 'Listen aloud in Amharic');
                }
            } else {
                viewLawBody.classList.remove('markdown-body');
                viewLawBody.textContent = currentLang === 'en'
                    ? 'This chapter has not been translated yet. Coming soon!'
                    : 'ይህ ክፍል ገና አልተተረጎመም። በቅርቡ ይደርሳል! (This chapter has not been translated yet. Coming soon!)';
                viewLawBody.classList.add('coming-soon');
                if (audioBtn) {
                    audioBtn.setAttribute('disabled', 'true');
                    audioBtn.setAttribute('title', 'Audio reader unavailable for coming soon sections');
                }
            }

            sidebarLinks.forEach((link) => {
                const linkId = parseInt(link.getAttribute('data-id'), 10);
                const isActive = linkId === currentLawId;
                link.classList.toggle('active', isActive);
                if (isActive) link.setAttribute('aria-current', 'page');
                else link.removeAttribute('aria-current');
            });

            likesCountEl.textContent = data.likes;
            likeBtn.classList.toggle('liked', Boolean(data.liked));

            if (pushState) {
                history.pushState({ lawId: data.id }, '', `/books/${bookSlug}/read?chapter=${data.id}`);
            }

            updatePager();
            updateReadProgress();
        } catch (error) {
            console.error('Error loading chapter:', error);
            showToast('ይዘት መጫን አልተቻለም (Failed to load content)');
        } finally {
            if (loadingDot) loadingDot.classList.remove('loading');
        }
    }

    // --- Likes API ---
    likeBtn.addEventListener('click', async () => {
        if (!isLoggedIn) {
            showToast(currentLang === 'en' ? 'Please log in to like this chapter' : 'ይህንን ክፍል ለመውደድ እባክዎ ይግቡ');
            openAuthModal();
            return;
        }
        try {
            const response = await fetch(`/api/books/${bookSlug}/chapters/${currentLawId}/like`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' }
            });
            if (response.status === 401) {
                isLoggedIn = false;
                renderUserProgressContainer();
                openAuthModal();
                return;
            }
            if (!response.ok) throw new Error('Failed to toggle like');
            const data = await response.json();
            likesCountEl.textContent = data.likes;
            likeBtn.classList.toggle('liked', Boolean(data.liked));
            showToast(data.liked
                ? (currentLang === 'en' ? 'Liked!' : 'ወድደውታል!')
                : (currentLang === 'en' ? 'Like removed' : 'ምርጫዎን ሰርዘዋል'));
        } catch (error) {
            showToast(currentLang === 'en' ? 'Failed to update like' : 'ምርጫ ማዘመን አልተቻለም');
        }
    });

    // --- Audio Playback ---
    if (audioBtn && audioPlayer) {
        audioBtn.addEventListener('click', () => {
            if (isPlaying) pauseAudio();
            else if (audioIsPaused) resumeAudio();
            else if (!isLoadingAudio) playAudio();
        });
        audioPlayer.addEventListener('ended', stopAudio);
    }

    async function playAudio() {
        if (!audioBtn || !audioPlayer) return;
        isLoadingAudio = true;
        audioBtn.classList.add('playing');
        audioBtn.setAttribute('aria-busy', 'true');
        audioBtnText.textContent = strings().generating;
        audioIconContainer.innerHTML = ICONS.spinner;
        try {
            const audioSrc = `/api/sections/${currentLawId}/audio?lang=${currentLang}`;
            if (!audioPlayer.src.endsWith(audioSrc)) audioPlayer.src = audioSrc;
            await audioPlayer.play();
            isLoadingAudio = false;
            isPlaying = true;
            audioIsPaused = false;
            audioBtn.removeAttribute('aria-busy');
            audioBtnText.textContent = strings().pause;
            audioIconContainer.innerHTML = ICONS.pause;
        } catch (error) {
            stopAudio();
            showToast(currentLang === 'en' ? 'Audio is not available yet' : 'ድምጽ ገና አልተዘጋጀም');
        }
    }

    function pauseAudio() {
        if (!audioBtn || !audioPlayer) return;
        audioPlayer.pause();
        isPlaying = false;
        audioIsPaused = true;
        audioBtn.classList.remove('playing');
        audioBtn.classList.add('paused');
        audioBtnText.textContent = strings().resume;
        audioIconContainer.innerHTML = ICONS.play;
    }

    async function resumeAudio() {
        if (!audioBtn || !audioPlayer) return;
        isPlaying = true;
        audioIsPaused = false;
        audioBtn.classList.add('playing');
        audioBtn.classList.remove('paused');
        audioBtnText.textContent = strings().pause;
        audioIconContainer.innerHTML = ICONS.pause;
        try { await audioPlayer.play(); } catch (_) { stopAudio(); }
    }

    function stopAudio() {
        if (!audioBtn || !audioPlayer) return;
        audioPlayer.pause();
        audioPlayer.currentTime = 0;
        isPlaying = false;
        audioIsPaused = false;
        isLoadingAudio = false;
        audioBtn.classList.remove('playing', 'paused');
        audioBtn.removeAttribute('aria-busy');
        audioBtnText.textContent = strings().listen;
        audioIconContainer.innerHTML = ICONS.speaker;
    }

    // --- Share ---
    shareBtn.addEventListener('click', () => {
        const shareUrl = `${window.location.origin}/books/${bookSlug}/read?chapter=${currentLawId}`;
        const activeBookTitle = currentLang === 'en' ? bookTitleEn : bookTitleAm;
        if (navigator.share) {
            navigator.share({
                title: pageTitle.textContent,
                text: `${activeBookTitle} - ${strings().label(currentLawId)}`,
                url: shareUrl
            }).catch(() => copyUrlToClipboard(shareUrl));
        } else {
            copyUrlToClipboard(shareUrl);
        }
    });

    function copyUrlToClipboard(url) {
        navigator.clipboard.writeText(url)
            .then(() => showToast('የማጋሪያ ሊንክ ተገልብጧል! (Link copied!)'))
            .catch(() => showToast('ሊንኩን መቅዳት አልተቻለም (Failed to copy)'));
    }

    // --- Reading Position & Scroll Completion ---
    function updateReadProgress() {
        if (!readerViewport || !readProgressFill) return;
        const max = readerViewport.scrollHeight - readerViewport.clientHeight;
        const ratio = max > 0 ? Math.min(1, Math.max(0, readerViewport.scrollTop / max)) : 0;
        readProgressFill.style.transform = `scaleX(${ratio})`;
    }

    if (readerViewport) {
        readerViewport.addEventListener('scroll', () => {
            updateReadProgress();
            if (completedLaws.has(currentLawId)) return;
            const scrollPosition = readerViewport.scrollTop + readerViewport.clientHeight;
            if (readerViewport.scrollHeight - scrollPosition <= 50) {
                completeCurrentLaw();
            }
        }, { passive: true });
    }

    async function completeCurrentLaw() {
        if (completedLaws.has(currentLawId)) return;
        completedLaws.add(currentLawId);
        const sidebarLink = document.getElementById(`sidebar-law-${currentLawId}`);
        if (sidebarLink) sidebarLink.classList.add('completed');
        updateProgressUI();
        updatePager();
        if (isLoggedIn) {
            try {
                await fetch(`/api/books/${bookSlug}/progress/complete`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ chapter_id: currentLawId, book_slug: bookSlug })
                });
            } catch (error) {
                console.error('Error syncing completed progress:', error);
            }
        }
        const itemLabel = strings().label(currentLawId);
        showToast(currentLang === 'en' ? `${itemLabel} completed!` : `${itemLabel} ተጠናቋል!`);
    }

    function updateProgressUI() {
        const fillEl = document.getElementById('progress-bar-fill');
        const textEl = document.getElementById('progress-percentage-text');
        if (!fillEl || !textEl) return;
        const completedCount = completedLaws.size;
        const percent = TOTAL_LAWS > 0 ? Math.min(100, Math.round((completedCount / TOTAL_LAWS) * 100)) : 0;
        fillEl.style.width = `${percent}%`;
        textEl.textContent = currentLang === 'en'
            ? `${completedCount} of ${TOTAL_LAWS} read (${percent}%)`
            : `${percent}% ተጠናቋል (${completedCount}/${TOTAL_LAWS})`;
    }

    function syncSidebarCompletion() {
        document.querySelectorAll('.sidebar-link').forEach((link) => {
            const linkId = parseInt(link.getAttribute('data-id'), 10);
            link.classList.toggle('completed', completedLaws.has(linkId));
        });
        updatePager();
    }

    // --- Auth Modal ---
    const authModal = document.getElementById('auth-modal');
    const loginForm = document.getElementById('login-form');
    const registerForm = document.getElementById('register-form');
    const tabLoginBtn = document.getElementById('tab-login-btn');
    const tabRegisterBtn = document.getElementById('tab-register-btn');
    const closeModalBtn = document.getElementById('close-modal-btn');
    let lastFocusedBeforeModal = null;

    function openAuthModal() {
        if (!authModal) return;
        lastFocusedBeforeModal = document.activeElement;
        authModal.style.display = 'flex';
        requestAnimationFrame(() => authModal.classList.add('show'));
        switchAuthTab('login');
        setTimeout(() => {
            const first = document.getElementById('login-username');
            if (first) first.focus();
        }, 60);
    }

    function closeAuthModal() {
        if (!authModal) return;
        authModal.classList.remove('show');
        setTimeout(() => { authModal.style.display = 'none'; }, 300);
        if (lastFocusedBeforeModal && typeof lastFocusedBeforeModal.focus === 'function') {
            lastFocusedBeforeModal.focus();
        }
    }

    function switchAuthTab(tab) {
        if (!tabLoginBtn || !tabRegisterBtn || !loginForm || !registerForm) return;
        const isLogin = tab === 'login';
        tabLoginBtn.classList.toggle('active', isLogin);
        tabRegisterBtn.classList.toggle('active', !isLogin);
        loginForm.classList.toggle('active', isLogin);
        registerForm.classList.toggle('active', !isLogin);
        const err = document.getElementById(isLogin ? 'login-error-msg' : 'register-error-msg');
        if (err) err.style.display = 'none';
    }

    if (tabLoginBtn && tabRegisterBtn) {
        tabLoginBtn.addEventListener('click', () => switchAuthTab('login'));
        tabRegisterBtn.addEventListener('click', () => {
            switchAuthTab('register');
            const first = document.getElementById('register-username');
            if (first) first.focus();
        });
    }
    if (closeModalBtn) closeModalBtn.addEventListener('click', closeAuthModal);
    if (authModal) {
        authModal.addEventListener('click', (e) => { if (e.target === authModal) closeAuthModal(); });
        document.addEventListener('keydown', (e) => {
            if (e.key === 'Escape' && authModal.classList.contains('show')) closeAuthModal();
        });
    }

    function setFormBusy(form, busy) {
        const btn = form.querySelector('[type="submit"]');
        if (btn) btn.disabled = busy;
    }

    if (loginForm) {
        loginForm.addEventListener('submit', async (e) => {
            e.preventDefault();
            const usernameInput = document.getElementById('login-username').value;
            const passwordInput = document.getElementById('login-password').value;
            const errorMsgEl = document.getElementById('login-error-msg');
            errorMsgEl.style.display = 'none';
            setFormBusy(loginForm, true);
            try {
                const response = await fetch('/api/auth/login', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ username: usernameInput, password: passwordInput })
                });
                const data = await response.json();
                if (!response.ok) throw new Error(data.error || 'Login failed.');
                isLoggedIn = true;
                username = data.username;
                const progressResponse = await fetch(`/api/books/${bookSlug}/progress`);
                if (progressResponse.ok) {
                    const progressData = await progressResponse.json();
                    completedLaws = new Set(progressData.completed_chapters || progressData.completed_laws || []);
                }
                renderUserProgressContainer();
                refreshCurrentLawLikes();
                closeAuthModal();
                showToast('በስኬት ገብተዋል! (Logged in successfully!)');
                loginForm.reset();
            } catch (error) {
                errorMsgEl.textContent = error.message;
                errorMsgEl.style.display = 'block';
            } finally {
                setFormBusy(loginForm, false);
            }
        });
    }

    if (registerForm) {
        registerForm.addEventListener('submit', async (e) => {
            e.preventDefault();
            const usernameInput = document.getElementById('register-username').value;
            const passwordInput = document.getElementById('register-password').value;
            const errorMsgEl = document.getElementById('register-error-msg');
            errorMsgEl.style.display = 'none';
            setFormBusy(registerForm, true);
            try {
                const response = await fetch('/api/auth/register', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ username: usernameInput, password: passwordInput })
                });
                const data = await response.json();
                if (!response.ok) throw new Error(data.error || 'Registration failed.');
                isLoggedIn = true;
                username = data.username;
                completedLaws = new Set();
                renderUserProgressContainer();
                refreshCurrentLawLikes();
                closeAuthModal();
                showToast('አካውንትዎ በስኬት ተፈጥሯል! (Account created!)');
                registerForm.reset();
            } catch (error) {
                errorMsgEl.textContent = error.message;
                errorMsgEl.style.display = 'block';
            } finally {
                setFormBusy(registerForm, false);
            }
        });
    }

    async function refreshCurrentLawLikes() {
        try {
            const response = await fetch(`/api/books/${bookSlug}/chapters/${currentLawId}?lang=${currentLang}`);
            if (response.ok) {
                const data = await response.json();
                likesCountEl.textContent = data.likes;
                likeBtn.classList.toggle('liked', Boolean(data.liked));
            }
        } catch (_) { }
    }

    async function handleLogout() {
        try {
            await fetch('/api/auth/logout', { method: 'POST' });
            isLoggedIn = false;
            username = "";
            completedLaws = new Set();
            likeBtn.classList.remove('liked');
            renderUserProgressContainer();
            showToast('ወጥተዋል! (Logged out)');
        } catch (_) {
            showToast('መውጣት አልተቻለም (Failed to log out)');
        }
    }

    function renderUserProgressContainer() {
        const container = document.getElementById('user-progress-container');
        if (!container) return;

        if (isLoggedIn) {
            container.setAttribute('data-logged-in', 'true');
            const safeName = escapeHtml(username);
            const welcomeText = currentLang === 'en'
                ? `Welcome, <strong id="logged-username">${safeName}</strong>`
                : `እንኳን ደህና መጡ፣ <strong id="logged-username">${safeName}</strong>`;
            const logoutText = currentLang === 'en' ? 'Logout' : 'ውጣ';
            container.innerHTML = `
                <div class="user-info">
                    <span class="user-welcome">${welcomeText}</span>
                    <button type="button" class="logout-link-btn" id="logout-btn">${logoutText}</button>
                </div>
                <div class="progress-bar-wrapper">
                    <div class="progress-bar-tube" role="progressbar" aria-valuemin="0" aria-valuemax="${TOTAL_LAWS}" aria-valuenow="${completedLaws.size}">
                        <div class="progress-bar-fill" id="progress-bar-fill" style="width: 0%;"></div>
                    </div>
                    <span class="progress-percentage-text" id="progress-percentage-text">0%</span>
                </div>
            `;
            document.getElementById('logout-btn').addEventListener('click', handleLogout);
            updateProgressUI();
        } else {
            container.setAttribute('data-logged-in', 'false');
            if (isDbAvailable) {
                const loginText = currentLang === 'en'
                    ? 'Login to save progress'
                    : 'እድገትዎን ለማስቀመጥ ይግቡ';
                container.innerHTML = `<div class="anon-progress-info"><button type="button" class="login-link-btn" id="open-login-btn">${loginText}</button></div>`;
                document.getElementById('open-login-btn').addEventListener('click', (e) => {
                    e.stopPropagation();
                    if (window.innerWidth < 768) closeMobileSidebar();
                    openAuthModal();
                });
            } else {
                const offlineText = currentLang === 'en' ? 'Progress offline' : 'የውሂብ ጎታ መስመር ውጪ ነው';
                container.innerHTML = `<div class="anon-progress-info db-offline-msg"><span class="db-offline-badge">${offlineText}</span></div>`;
            }
        }
        syncSidebarCompletion();
    }

    updateReadProgress();

    let toastTimeout;
    function showToast(message) {
        clearTimeout(toastTimeout);
        toast.textContent = message;
        toast.classList.add('show');
        toastTimeout = setTimeout(() => toast.classList.remove('show'), 3500);
    }
});
