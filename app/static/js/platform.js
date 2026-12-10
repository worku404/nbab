document.addEventListener('DOMContentLoaded', () => {
    const langBtn = document.getElementById('lang-btn');
    const langBtnText = document.getElementById('lang-btn-text');
    const themeToggle = document.getElementById('theme-toggle');
    const moonIcon = themeToggle ? themeToggle.querySelector('.moon-icon') : null;
    const sunIcon = themeToggle ? themeToggle.querySelector('.sun-icon') : null;
    const toast = document.getElementById('toast-notification');

    let currentLang = localStorage.getItem('lang') || document.documentElement.getAttribute('lang') || 'am';
    if (currentLang !== 'en' && currentLang !== 'am') currentLang = 'am';

    function setCookieLang(lang) {
        document.cookie = `lang=${lang}; path=/; max-age=31536000; SameSite=Lax`;
    }

    function applyLanguage(lang) {
        currentLang = lang;
        localStorage.setItem('lang', lang);
        setCookieLang(lang);
        document.documentElement.setAttribute('lang', lang);
        if (langBtnText) {
            langBtnText.textContent = lang === 'en' ? 'ወደ አማርኛ ቀይር' : 'Switch to English';
        }
        document.querySelectorAll('[data-am][data-en]').forEach((el) => {
            const val = el.getAttribute(lang === 'en' ? 'data-en' : 'data-am');
            if (val !== null && val !== '') {
                el.textContent = val;
            }
        });
    }

    applyLanguage(currentLang);

    if (langBtn) {
        langBtn.addEventListener('click', () => {
            applyLanguage(currentLang === 'en' ? 'am' : 'en');
        });
    }

    function setTheme(theme) {
        const safeTheme = (theme === 'dark' || theme === 'sepia') ? theme : 'light';
        document.documentElement.setAttribute('data-theme', safeTheme);
        localStorage.setItem('theme', safeTheme);
        if (moonIcon && sunIcon) {
            moonIcon.style.display = safeTheme === 'dark' ? 'none' : 'block';
            sunIcon.style.display = safeTheme === 'dark' ? 'block' : 'none';
        }
    }

    const storedTheme = localStorage.getItem('theme')
        || (window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
    setTheme(storedTheme);

    if (themeToggle) {
        themeToggle.addEventListener('click', () => {
            const currentTheme = document.documentElement.getAttribute('data-theme');
            setTheme(currentTheme === 'dark' ? 'light' : 'dark');
        });
    }

    // Toast controller
    let toastTimeout;
    function showToast(message, variant) {
        if (!toast) return;
        clearTimeout(toastTimeout);
        toast.textContent = message;
        toast.classList.remove('toast-success', 'toast-error');
        if (variant === 'success') toast.classList.add('toast-success');
        if (variant === 'error') toast.classList.add('toast-error');
        toast.classList.add('show');
        toastTimeout = setTimeout(() => toast.classList.remove('show'), 3800);
    }

    // Interactive Library Search & Filter (/books)
    function initLibraryFilter() {
        const searchInput = document.getElementById('library-search-input');
        const clearBtn = document.getElementById('library-search-clear');
        const grid = document.getElementById('library-book-grid');
        const noMatches = document.getElementById('library-no-matches');
        const resetBtn = document.getElementById('library-reset-filter');
        const chips = Array.from(document.querySelectorAll('[data-lib-filter]'));
        if (!grid || !searchInput) return;

        const cards = Array.from(grid.querySelectorAll('.book-card'));
        let activeFilter = 'all';

        function applyFilter() {
            const query = (searchInput.value || '').trim().toLowerCase();
            if (clearBtn) clearBtn.classList.toggle('hidden', !query);
            let visible = 0;
            cards.forEach((card) => {
                const hay = card.dataset.searchText || '';
                const enrolled = card.dataset.enrolled === 'true';
                const matchesText = !query || hay.includes(query);
                const matchesChip = activeFilter === 'all' || (activeFilter === 'enrolled' && enrolled);
                const show = matchesText && matchesChip;
                card.classList.toggle('hidden', !show);
                if (show) visible += 1;
            });
            if (noMatches) noMatches.classList.toggle('hidden', visible > 0 || cards.length === 0);
        }

        searchInput.addEventListener('input', applyFilter);
        if (clearBtn) {
            clearBtn.addEventListener('click', () => {
                searchInput.value = '';
                applyFilter();
                searchInput.focus();
            });
        }
        chips.forEach((chip) => {
            chip.addEventListener('click', () => {
                activeFilter = chip.dataset.libFilter || 'all';
                chips.forEach((c) => c.classList.toggle('active', c === chip));
                applyFilter();
            });
        });
        if (resetBtn) {
            resetBtn.addEventListener('click', () => {
                searchInput.value = '';
                activeFilter = 'all';
                chips.forEach((c) => c.classList.toggle('active', c.dataset.libFilter === 'all'));
                applyFilter();
            });
        }
    }

    // Interactive Book Detail TOC Filter (/books/<slug>)
    function initTocFilter() {
        const input = document.getElementById('toc-filter-input');
        const list = document.getElementById('book-toc-list');
        if (!input || !list) return;
        const items = Array.from(list.querySelectorAll('li[data-toc-text]'));
        input.addEventListener('input', () => {
            const q = (input.value || '').trim().toLowerCase();
            items.forEach((li) => {
                const hay = li.dataset.tocText || '';
                li.classList.toggle('hidden', Boolean(q && !hay.includes(q)));
            });
        });
    }

    initLibraryFilter();
    initTocFilter();

    // Auth Modal
    const authModal = document.getElementById('auth-modal');
    const loginForm = document.getElementById('login-form');
    const registerForm = document.getElementById('register-form');
    const tabLoginBtn = document.getElementById('tab-login-btn');
    const tabRegisterBtn = document.getElementById('tab-register-btn');
    const closeModalBtn = document.getElementById('close-modal-btn');

    function switchAuthTab(tab) {
        if (!tabLoginBtn || !tabRegisterBtn || !loginForm || !registerForm) return;
        if (tab === 'login') {
            tabLoginBtn.classList.add('active');
            tabRegisterBtn.classList.remove('active');
            loginForm.classList.add('active');
            registerForm.classList.remove('active');
            const err = document.getElementById('login-error-msg');
            if (err) err.style.display = 'none';
        } else {
            tabRegisterBtn.classList.add('active');
            tabLoginBtn.classList.remove('active');
            registerForm.classList.add('active');
            loginForm.classList.remove('active');
            const err = document.getElementById('register-error-msg');
            if (err) err.style.display = 'none';
        }
    }

    function setButtonBusy(btn, busy, busyLabel) {
        if (!btn) return;
        if (busy) {
            if (!btn.dataset.origLabel) {
                btn.dataset.origLabel = btn.textContent;
            }
            btn.disabled = true;
            btn.classList.add('is-loading');
            btn.setAttribute('aria-busy', 'true');
            if (busyLabel) btn.textContent = busyLabel;
        } else {
            if (btn.dataset.origLabel) {
                btn.textContent = btn.dataset.origLabel;
            }
            btn.disabled = false;
            btn.classList.remove('is-loading');
            btn.removeAttribute('aria-busy');
        }
    }

    window.NebabUI = { setButtonBusy, showToast };

    function openAuthModal(initialTab) {
        if (!authModal) return;
        const tab = initialTab === 'register' ? 'register' : 'login';
        authModal.style.display = 'flex';
        requestAnimationFrame(() => authModal.classList.add('show'));
        switchAuthTab(tab);
        setTimeout(() => {
            const input = document.getElementById(tab === 'register' ? 'register-username' : 'login-username');
            if (input) input.focus();
        }, 60);
    }

    window.openAuthModal = openAuthModal;

    function closeAuthModal() {
        if (!authModal) return;
        authModal.classList.remove('show');
        setTimeout(() => {
            authModal.style.display = 'none';
        }, 280);
    }

    const headerLoginBtn = document.getElementById('platform-login-btn');
    if (headerLoginBtn) headerLoginBtn.addEventListener('click', () => openAuthModal('login'));
    document.querySelectorAll('.js-open-auth').forEach((btn) => {
        btn.addEventListener('click', () => openAuthModal(btn.dataset.authTab || 'login'));
    });

    if (closeModalBtn) closeModalBtn.addEventListener('click', closeAuthModal);
    if (tabLoginBtn) tabLoginBtn.addEventListener('click', () => switchAuthTab('login'));
    if (tabRegisterBtn) tabRegisterBtn.addEventListener('click', () => switchAuthTab('register'));

    if (authModal) {
        authModal.addEventListener('click', (e) => {
            if (e.target === authModal) closeAuthModal();
        });
        document.addEventListener('keydown', (e) => {
            if (e.key === 'Escape' && authModal.classList.contains('show')) closeAuthModal();
        });
    }

    async function submitAuth(form, url, errorId) {
        const usernameField = form.querySelector('input[name="username"]');
        const passwordField = form.querySelector('input[name="password"]');
        const errEl = document.getElementById(errorId);
        const submitBtn = form.querySelector('[type="submit"]');

        if (errEl) errEl.style.display = 'none';
        const isRegister = url.includes('register');
        setButtonBusy(submitBtn, true, isRegister ? 'Creating account...' : 'Signing in...');

        try {
            const res = await fetch(url, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    username: usernameField ? usernameField.value : '',
                    password: passwordField ? passwordField.value : ''
                })
            });
            const data = await res.json();
            if (!res.ok) {
                throw new Error(data.error || 'Authentication failed.');
            }
            window.location.reload();
        } catch (err) {
            if (errEl) {
                errEl.textContent = err.message;
                errEl.style.display = 'block';
            }
        } finally {
            setButtonBusy(submitBtn, false);
        }
    }

    if (loginForm) {
        loginForm.addEventListener('submit', (e) => {
            e.preventDefault();
            submitAuth(loginForm, '/api/auth/login', 'login-error-msg');
        });
    }

    if (registerForm) {
        registerForm.addEventListener('submit', (e) => {
            e.preventDefault();
            submitAuth(registerForm, '/api/auth/register', 'register-error-msg');
        });
    }

    const accountMenuBtn = document.getElementById('account-menu-btn');
    const accountMenuDropdown = document.getElementById('account-menu-dropdown');
    if (accountMenuBtn && accountMenuDropdown) {
        function closeAccountMenu() {
            accountMenuDropdown.classList.add('hidden');
            accountMenuBtn.setAttribute('aria-expanded', 'false');
        }
        accountMenuBtn.addEventListener('click', (e) => {
            e.stopPropagation();
            const isHidden = accountMenuDropdown.classList.toggle('hidden');
            accountMenuBtn.setAttribute('aria-expanded', isHidden ? 'false' : 'true');
        });
        document.addEventListener('click', (e) => {
            if (!accountMenuDropdown.classList.contains('hidden') && !e.target.closest('#account-menu-wrap')) {
                closeAccountMenu();
            }
        });
        document.addEventListener('keydown', (e) => {
            if (e.key === 'Escape' && !accountMenuDropdown.classList.contains('hidden')) {
                closeAccountMenu();
                accountMenuBtn.focus();
            }
        });
    }

    const logoutBtn = document.getElementById('platform-logout-btn');
    if (logoutBtn) {
        logoutBtn.addEventListener('click', async () => {
            setButtonBusy(logoutBtn, true, currentLang === 'en' ? 'Logging out...' : 'በመውጣት ላይ...');
            try {
                await fetch('/api/auth/logout', { method: 'POST' });
                window.location.reload();
            } catch (e) {
                setButtonBusy(logoutBtn, false);
                showToast(currentLang === 'en' ? 'Logout failed' : 'መውጣት አልተቻለም', 'error');
            }
        });
    }

    // Book-level like button on Book Overview page
    const bookLikeBtn = document.getElementById('book-like-btn');
    if (bookLikeBtn) {
        bookLikeBtn.addEventListener('click', async () => {
            const slug = bookLikeBtn.getAttribute('data-slug');
            const loggedIn = bookLikeBtn.getAttribute('data-logged-in') === 'true';
            if (!loggedIn) {
                showToast(currentLang === 'en'
                    ? 'Please log in to like this book'
                    : 'መጽሐፉን ለመውደድ እባክዎ ይግቡ');
                openAuthModal();
                return;
            }
            try {
                const res = await fetch(`/api/books/${slug}/like`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' }
                });
                if (res.status === 401) {
                    openAuthModal();
                    return;
                }
                if (!res.ok) throw new Error('Failed');
                const data = await res.json();
                const countEl = document.getElementById('book-likes-count');
                const statEl = document.getElementById('detail-likes-stat');
                if (countEl) countEl.textContent = data.likes;
                if (statEl) statEl.textContent = data.likes;
                bookLikeBtn.classList.toggle('liked', Boolean(data.liked));
                showToast(data.liked
                    ? (currentLang === 'en' ? 'Book liked' : 'መጽሐፉን ወድደውታል')
                    : (currentLang === 'en' ? 'Like removed' : 'ምርጫዎን ሰርዘዋል'), 'success');
            } catch (e) {
                showToast(currentLang === 'en' ? 'Could not update like' : 'ምርጫ ማዘመን አልተቻለም', 'error');
            }
        });
    }

    // Site-wide background PDF job notifications
    function initGlobalJobNotifications() {
        if (document.body.dataset.loggedIn !== 'true') return;
        const banner = document.getElementById('job-global-banner');
        if (!banner) return;

        const STORAGE_KEY = 'nebab_dismissed_jobs_v2';
        let pollTimer = null;
        let hasActiveJobs = false;
        let requestPending = false;

        function stopPolling() {
            if (pollTimer) window.clearTimeout(pollTimer);
            pollTimer = null;
        }

        function schedulePoll(delay = 8000) {
            if (
                !hasActiveJobs ||
                pollTimer ||
                document.visibilityState === 'hidden'
            ) return;
            pollTimer = window.setTimeout(() => {
                pollTimer = null;
                checkJobs();
            }, delay);
        }

        function readDismissed() {
            try {
                return JSON.parse(localStorage.getItem(STORAGE_KEY) || '{}');
            } catch (_) {
                return {};
            }
        }

        function markDismissed(jobId) {
            try {
                const dismissed = readDismissed();
                dismissed[jobId] = true;
                localStorage.setItem(STORAGE_KEY, JSON.stringify(dismissed));
            } catch (_) { }
        }

        function isUserAlreadyViewingJob(job) {
            const path = window.location.pathname;
            if (path === '/jobs/' + job.job_id) return true;
            if (job.book_slug) {
                const slugPrefix = '/books/' + job.book_slug;
                if (path === slugPrefix || path.startsWith(slugPrefix + '/')) return true;
            }
            return false;
        }

        function renderJobBanner(job) {
            const isDone = job.status === 'completed';
            const titleText = isDone
                ? (currentLang === 'en' ? 'Your PDF is ready as a draft' : 'PDF መጽሐፍዎ ተዘጋጅቷል')
                : (currentLang === 'en' ? 'PDF processing failed' : 'የPDF ዝግጅት አልተሳካም');
            const detailText = isDone
                ? (job.book_slug || '')
                : (job.error_message || 'Processing failed');
            const actionHref = (isDone && job.book_slug)
                ? ('/books/' + encodeURIComponent(job.book_slug) + '/edit')
                : ('/jobs/' + encodeURIComponent(job.job_id));
            const actionLabel = isDone
                ? (currentLang === 'en' ? 'Edit Draft' : 'ረቂቁን አርትዕ')
                : (currentLang === 'en' ? 'View Status' : 'ሁኔታውን እይ');

            banner.className = 'job-global-banner ' + (isDone ? 'is-success' : 'is-error');
            banner.innerHTML = '';

            const textWrap = document.createElement('div');
            textWrap.className = 'job-global-banner-text';
            const strong = document.createElement('strong');
            strong.textContent = titleText;
            const sub = document.createElement('span');
            sub.textContent = detailText;
            textWrap.appendChild(strong);
            if (detailText) textWrap.appendChild(sub);

            const actionsWrap = document.createElement('div');
            actionsWrap.className = 'job-global-banner-actions';
            const link = document.createElement('a');
            link.href = actionHref;
            link.className = 'btn-lapis job-global-cta';
            link.textContent = actionLabel;
            link.addEventListener('click', () => {
                markDismissed(job.job_id);
                banner.remove();
            });

            const closeBtn = document.createElement('button');
            closeBtn.type = 'button';
            closeBtn.className = 'job-global-close';
            closeBtn.setAttribute('aria-label', 'Dismiss notification');
            closeBtn.textContent = '×';
            closeBtn.addEventListener('click', () => {
                markDismissed(job.job_id);
                banner.remove();
            });

            actionsWrap.appendChild(link);
            actionsWrap.appendChild(closeBtn);
            banner.appendChild(textWrap);
            banner.appendChild(actionsWrap);
        }

        async function checkJobs() {
            if (document.visibilityState === 'hidden' || requestPending) return;
            requestPending = true;
            try {
                const resp = await fetch('/api/jobs/notifications', {
                    cache: 'no-store',
                    credentials: 'same-origin',
                });
                if (!resp.ok) return;
                const data = await resp.json();
                const dismissed = readDismissed();
                const latestJob = (data.jobs || [])[0];

                if (latestJob && (latestJob.status === 'completed' || latestJob.status === 'failed')) {
                    if (isUserAlreadyViewingJob(latestJob)) {
                        markDismissed(latestJob.job_id);
                    } else if (!dismissed[latestJob.job_id]) {
                        renderJobBanner(latestJob);
                    }
                }

                hasActiveJobs = Boolean(data.has_active);
            } catch (_) {
                // Keep retrying after transient network or server failures.
                hasActiveJobs = true;
            } finally {
                requestPending = false;
                schedulePoll();
            }
        }

        document.addEventListener('visibilitychange', () => {
            if (document.visibilityState === 'hidden') {
                stopPolling();
            } else {
                checkJobs();
            }
        });

        window.addEventListener('load', () => {
            window.setTimeout(checkJobs, 1500);
        }, { once: true });
    }

    initGlobalJobNotifications();
});
