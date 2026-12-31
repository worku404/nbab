(function () {
    const root = document.getElementById('library-book-grid');
    const designSelect = document.getElementById('library-design-select');
    const designStylesheet = document.getElementById('library-design-stylesheet');
    if (!root || !designSelect || !designStylesheet) return;

    const STORAGE_KEY = 'nebab_library_layout_v1';
    const DEFAULT_DESIGN = 'walnut';
    const accountManaged = root.dataset.accountManaged === 'true';
    const isPro = root.dataset.isPro === 'true';
    const feedback = document.createElement('p');
    feedback.className = 'library-feedback';
    feedback.setAttribute('role', 'status');
    feedback.setAttribute('aria-live', 'polite');
    document.querySelector('.bookshelf-page')?.append(feedback);

    let activeDrag = null;

    function announce(message, isError = false) {
        feedback.textContent = message;
        feedback.classList.toggle('is-error', isError);
    }

    function readGuestState() {
        try {
            const raw = localStorage.getItem(STORAGE_KEY);
            if (!raw) return { design_id: DEFAULT_DESIGN, books: {} };
            const state = JSON.parse(raw);
            if (!state || typeof state !== 'object' || !state.books
                || typeof state.books !== 'object' || Array.isArray(state.books)) {
                throw new Error('Saved library layout has an invalid shape.');
            }
            return {
                design_id: typeof state.design_id === 'string' ? state.design_id : DEFAULT_DESIGN,
                books: state.books,
            };
        } catch (error) {
            console.error('Could not read saved library preferences.', error);
            announce('Saved library preferences could not be read. Defaults are shown.', true);
            return { design_id: DEFAULT_DESIGN, books: {} };
        }
    }

    function saveGuestState(state) {
        try {
            localStorage.setItem(STORAGE_KEY, JSON.stringify(state));
            return true;
        } catch (error) {
            console.error('Could not save library preferences.', error);
            announce('Could not save library preferences in this browser.', true);
            return false;
        }
    }

    function setDesign(designId) {
        const option = Array.from(designSelect.options).find((item) => item.value === designId);
        if (!option) throw new Error('The selected shelf design is unavailable.');
        designStylesheet.href = option.dataset.stylesheet;
        document.querySelector('.bookshelf-page').dataset.libraryDesign = designId;
    }

    async function postJson(url, body) {
        const response = await fetch(url, {
            method: 'POST',
            credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body),
        });
        const result = await response.json().catch(() => ({}));
        if (!response.ok) {
            const error = new Error(result.error || 'The library update failed.');
            error.proRequired = result.pro_required === true;
            throw error;
        }
        return result;
    }

    function openProOffer() {
        if (typeof window.openNebabProModal === 'function') {
            window.openNebabProModal();
        } else {
            window.location.assign('/pro');
        }
    }

    function findShelf(shelfId) {
        return root.querySelector(`.library-shelf[data-shelf-id="${shelfId}"]`);
    }

    function applyGuestState(state) {
        root.querySelectorAll('.library-book').forEach((book) => {
            const shelfId = String(state.books[book.dataset.bookSlug] || book.dataset.shelfId || '1');
            const destination = findShelf(shelfId === '2' ? '2' : '1')?.querySelector('.library-shelf-track');
            if (destination && book.parentElement !== destination) destination.append(book);
        });
        setDesign(DEFAULT_DESIGN);
    }

    function placeBook(book, shelfId) {
        const destination = findShelf(String(shelfId))?.querySelector('.library-shelf-track');
        if (!destination) throw new Error('The destination shelf is unavailable.');
        book.dataset.shelfId = String(shelfId);
        destination.append(book);
    }

    async function moveBook(book, shelfId) {
        const currentShelfId = String(book.dataset.shelfId);
        if (currentShelfId === String(shelfId)) return;

        if (accountManaged) {
            await postJson(root.dataset.moveUrl, {
                book_slugs: [book.dataset.bookSlug],
                shelf_id: Number(shelfId),
            });
        } else {
            const state = readGuestState();
            state.books[book.dataset.bookSlug] = Number(shelfId);
            if (!saveGuestState(state)) return;
        }

        placeBook(book, shelfId);
        announce(document.documentElement.lang === 'en'
            ? 'Book moved to the other shelf.'
            : 'መጽሐፉ ወደ ሌላ መደርደሪያ ተንቀሳቅሷል።');
    }

    if (!accountManaged) {
        applyGuestState(readGuestState());
    } else {
        document.querySelector('.bookshelf-page').dataset.libraryDesign = designSelect.value;
    }

    designSelect.dataset.savedValue = designSelect.value;
    designSelect.addEventListener('change', async () => {
        const previousValue = designSelect.dataset.savedValue || DEFAULT_DESIGN;
        const selected = designSelect.value;
        if (!isPro) {
            designSelect.value = previousValue;
            openProOffer();
            announce(document.documentElement.lang === 'en'
                ? 'Changing the shelf design requires Pro.'
                : 'የመደርደሪያ ዲዛይንን ለመቀየር Pro ያስፈልጋል።');
            return;
        }

        try {
            if (accountManaged) {
                await postJson(root.dataset.designUrl, { design_id: selected });
            } else {
                const state = readGuestState();
                state.design_id = selected;
                if (!saveGuestState(state)) throw new Error('Could not save the selected design.');
            }
            setDesign(selected);
            designSelect.dataset.savedValue = selected;
            announce('');
        } catch (error) {
            designSelect.value = previousValue;
            announce(error.message, true);
            if (error.proRequired) openProOffer();
        }
    });

    const editToggle = document.getElementById('library-edit-toggle');
    const editTools = document.getElementById('library-edit-tools');
    editToggle?.addEventListener('click', () => {
        const editing = editToggle.getAttribute('aria-expanded') !== 'true';
        editToggle.setAttribute('aria-expanded', String(editing));
        editTools.hidden = !editing;
        root.classList.toggle('is-editing', editing);
        editToggle.textContent = editing
            ? (document.documentElement.lang === 'en' ? 'Done' : 'ጨርስ')
            : (document.documentElement.lang === 'en' ? 'Edit' : 'አስተካክል');
        editToggle.dataset.en = editing ? 'Done' : 'Edit';
        editToggle.dataset.am = editing ? 'ጨርስ' : 'አስተካክል';
        if (editing) designSelect.focus();
    });

    function clearDrag() {
        if (!activeDrag) return;
        activeDrag.book.classList.remove('is-dragging');
        activeDrag.preview?.remove();
        root.querySelectorAll('.library-shelf.is-drop-target')
            .forEach((shelf) => shelf.classList.remove('is-drop-target'));
        activeDrag = null;
    }

    function updateDropTarget(clientX, clientY) {
        root.querySelectorAll('.library-shelf.is-drop-target')
            .forEach((shelf) => shelf.classList.remove('is-drop-target'));
        const element = document.elementFromPoint(clientX, clientY);
        const shelf = element?.closest('.library-shelf[data-shelf-id]');
        const shelfId = shelf?.dataset.shelfId;
        if (shelf && (shelfId === '1' || shelfId === '2')) {
            shelf.classList.add('is-drop-target');
            activeDrag.targetShelfId = shelfId;
        } else {
            activeDrag.targetShelfId = null;
        }
    }

    function startDrag(clientX, clientY) {
        const bounds = activeDrag.book.getBoundingClientRect();
        const preview = activeDrag.book.cloneNode(true);
        preview.classList.add('library-drag-preview');
        preview.setAttribute('aria-hidden', 'true');
        preview.querySelector('.library-book-drag-handle')?.remove();
        Object.assign(preview.style, {
            position: 'fixed',
            left: `${clientX - activeDrag.offsetX}px`,
            top: `${clientY - activeDrag.offsetY}px`,
            width: `${bounds.width}px`,
            height: `${bounds.height}px`,
            zIndex: '10000',
            opacity: '0.92',
            pointerEvents: 'none',
            transform: 'rotate(-2deg)',
        });
        document.body.append(preview);
        activeDrag.preview = preview;
        activeDrag.started = true;
        activeDrag.book.classList.add('is-dragging');
        root.classList.add('has-active-drag');
    }

    root.addEventListener('pointerdown', (event) => {
        const handle = event.target instanceof Element
            ? event.target.closest('.library-book-drag-handle')
            : null;
        if (!handle || !root.classList.contains('is-editing')) return;
        if (event.pointerType === 'mouse' && event.button !== 0) return;

        const book = handle.closest('.library-book');
        if (!book) return;
        const bounds = book.getBoundingClientRect();
        activeDrag = {
            pointerId: event.pointerId,
            book,
            startX: event.clientX,
            startY: event.clientY,
            offsetX: event.clientX - bounds.left,
            offsetY: event.clientY - bounds.top,
            sourceShelfId: book.dataset.shelfId,
            targetShelfId: null,
            started: false,
            preview: null,
        };
        handle.setPointerCapture(event.pointerId);
    });

    root.addEventListener('pointermove', (event) => {
        if (!activeDrag || event.pointerId !== activeDrag.pointerId) return;
        const deltaX = event.clientX - activeDrag.startX;
        const deltaY = event.clientY - activeDrag.startY;
        if (!activeDrag.started && Math.hypot(deltaX, deltaY) < 8) return;
        if (!activeDrag.started) startDrag(event.clientX, event.clientY);
        event.preventDefault();

        activeDrag.preview.style.left = `${event.clientX - activeDrag.offsetX}px`;
        activeDrag.preview.style.top = `${event.clientY - activeDrag.offsetY}px`;
        updateDropTarget(event.clientX, event.clientY);
    });

    root.addEventListener('pointerup', async (event) => {
        if (!activeDrag || event.pointerId !== activeDrag.pointerId) return;
        const drag = activeDrag;
        const targetShelfId = drag.targetShelfId;
        const shouldMove = drag.started
            && targetShelfId
            && targetShelfId !== drag.sourceShelfId;
        clearDrag();
        root.classList.remove('has-active-drag');
        if (!shouldMove) return;
        try {
            await moveBook(drag.book, targetShelfId);
        } catch (error) {
            announce(error.message, true);
            if (error.proRequired) openProOffer();
        }
    });

    root.addEventListener('pointercancel', (event) => {
        if (activeDrag && event.pointerId === activeDrag.pointerId) {
            clearDrag();
            root.classList.remove('has-active-drag');
        }
    });

    root.addEventListener('keydown', async (event) => {
        const handle = event.target instanceof Element
            ? event.target.closest('.library-book-drag-handle')
            : null;
        if (!handle || !root.classList.contains('is-editing')) return;
        if (event.key !== 'ArrowUp' && event.key !== 'ArrowDown') return;
        event.preventDefault();
        const book = handle.closest('.library-book');
        if (!book) return;
        const targetShelfId = event.key === 'ArrowUp' ? '1' : '2';
        if (targetShelfId === book.dataset.shelfId) return;
        try {
            await moveBook(book, targetShelfId);
            handle.focus();
        } catch (error) {
            announce(error.message, true);
            if (error.proRequired) openProOffer();
        }
    });
})();
