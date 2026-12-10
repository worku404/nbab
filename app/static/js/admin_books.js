(function () {
    function initAdminBookDeletion() {
        const list = document.getElementById('admin-books-list');
        const error = document.getElementById('admin-books-error');
        if (!list) return;

        list.querySelectorAll('.js-admin-book-delete').forEach(function (button) {
            button.addEventListener('click', async function () {
                const card = button.closest('.mod-card');
                const slug = card && card.dataset.slug;
                const title = (card && card.dataset.title) || slug || 'this book';
                if (!slug || !window.confirm('Permanently delete “' + title + '” and its stored files?')) return;

                if (error) error.classList.add('hidden');
                button.disabled = true;
                button.textContent = 'Deleting…';
                try {
                    const response = await fetch('/api/books/' + encodeURIComponent(slug), {
                        method: 'DELETE',
                    });
                    const data = await response.json();
                    if (!response.ok) throw new Error(data.error || 'Could not delete the book.');

                    if (card) {
                        card.classList.add('is-removing');
                        window.setTimeout(function () {
                            card.remove();
                            if (!list.querySelector('.mod-card')) {
                                const empty = document.createElement('div');
                                empty.className = 'upload-card';
                                empty.textContent = 'There are no uploaded books to manage.';
                                list.replaceWith(empty);
                            }
                        }, 240);
                    }
                } catch (err) {
                    if (error) {
                        error.textContent = err.message;
                        error.classList.remove('hidden');
                    } else {
                        window.alert(err.message);
                    }
                    button.disabled = false;
                    button.textContent = 'Delete';
                }
            });
        });
    }

    document.addEventListener('DOMContentLoaded', initAdminBookDeletion);
})();
