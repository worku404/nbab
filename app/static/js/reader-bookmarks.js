document.addEventListener("DOMContentLoaded", () => {
  const viewport = document.getElementById("reader-viewport");
  const button = document.getElementById("reader-bookmark-btn");
  if (!viewport || !button) return;

  const bookSlug = viewport.dataset.bookSlug;
  const enabled = button.dataset.bookmarksEnabled === "true";
  const status = document.getElementById("reader-bookmark-status");
  const bookmarked = new Set(
    JSON.parse(viewport.dataset.bookmarkedChapters || "[]").map(Number),
  );

  function activeChapterId() {
    const activeLink = document.querySelector(".sidebar-link.active");
    const chapterId = Number(activeLink?.dataset.id || viewport.dataset.chapterId);
    return Number.isInteger(chapterId) && chapterId > 0 ? chapterId : null;
  }

  function setMessage(message) {
    if (status) status.textContent = message;
  }

  function render() {
    const chapterId = activeChapterId();
    const isBookmarked = chapterId !== null && bookmarked.has(chapterId);
    button.classList.toggle("is-bookmarked", isBookmarked);
    button.setAttribute("aria-pressed", String(isBookmarked));
    const language = document.documentElement.lang === "en" ? "en" : "am";
    const label = enabled
      ? language === "en"
        ? isBookmarked ? "Remove chapter bookmark" : "Bookmark this chapter"
        : isBookmarked ? "የምዕራፍ ዕልባትን ያስወግዱ" : "ይህን ምዕራፍ ዕልባት ያድርጉ"
      : language === "en"
        ? "Chapter bookmarks are a Pro feature"
        : "የምዕራፍ ዕልባት የPro ባህሪ ነው";
    button.setAttribute("aria-label", label);
    button.dataset.tooltip = label;

    document.querySelectorAll(".sidebar-link").forEach((link) => {
      const marker = link.querySelector(".bookmark-marker");
      if (marker) marker.hidden = !bookmarked.has(Number(link.dataset.id));
    });
  }

  button.addEventListener("click", async () => {
    if (!enabled) {
      window.location.assign("/pro");
      return;
    }
    const chapterId = activeChapterId();
    if (chapterId === null || button.disabled) return;
    const wasBookmarked = bookmarked.has(chapterId);
    button.disabled = true;
    setMessage("");
    try {
      const response = await fetch(
        `/api/books/${encodeURIComponent(bookSlug)}/bookmarks/${chapterId}`,
        { method: wasBookmarked ? "DELETE" : "PUT" },
      );
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || "Bookmark update failed.");
      if (data.bookmarked) bookmarked.add(chapterId);
      else bookmarked.delete(chapterId);
      render();
      setMessage(
        document.documentElement.lang === "en"
          ? data.bookmarked ? "Chapter bookmarked." : "Bookmark removed."
          : data.bookmarked ? "ምዕራፉ ዕልባት ተደርጓል።" : "ዕልባቱ ተወግዷል።",
      );
    } catch (error) {
      setMessage(error.message || "Bookmark update failed.");
    } finally {
      button.disabled = false;
    }
  });

  const chapterList = document.getElementById("sidebar-law-list");
  if (chapterList) {
    new MutationObserver(render).observe(chapterList, {
      attributes: true,
      attributeFilter: ["class"],
      subtree: true,
    });
  }
  render();
});
