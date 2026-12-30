document.addEventListener("DOMContentLoaded", () => {
  const groups = document.getElementById("bookmarks-groups");
  if (!groups) return;

  const feedback = document.getElementById("bookmarks-feedback");
  const count = document.getElementById("bookmark-count");
  const emptyState = document.getElementById("bookmarks-empty");

  groups.addEventListener("click", async (event) => {
    const button = event.target.closest("[data-remove-url]");
    if (!button) return;

    button.disabled = true;
    feedback.textContent = "";
    try {
      const response = await fetch(button.dataset.removeUrl, {
        method: "DELETE",
        headers: { Accept: "application/json" },
        credentials: "same-origin",
      });
      const result = await response.json();
      if (!response.ok || result.bookmarked !== false) {
        throw new Error(result.error || "Could not remove this bookmark.");
      }

      const item = button.closest("[data-bookmark-item]");
      const group = button.closest("[data-book-group]");
      item.remove();
      const remaining = groups.querySelectorAll("[data-bookmark-item]").length;
      count.textContent = String(remaining);
      if (!group.querySelector("[data-bookmark-item]")) group.remove();
      if (remaining === 0) {
        groups.hidden = true;
        emptyState.hidden = false;
      }
    } catch (error) {
      feedback.textContent = error.message;
      button.disabled = false;
    }
  });
});
