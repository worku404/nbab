(() => {
  function createReaderChapterStream({
    viewport,
    container,
    fetchChapterData,
    renderChapter,
    getCurrentChapterId,
    getAdjacentChapterId,
    getChapterTitle,
    getStrings,
    formatTitle,
  }) {
    const PREFETCH_THRESHOLD = 0.75;
    const TRANSITION_PROGRESS_RANGE = 1 - PREFETCH_THRESHOLD;
    const SCROLL_RUNWAY_RATIO = PREFETCH_THRESHOLD;
    const chapterCache = new Map();
    const pendingRequests = new Map();
    const boundaryRequests = new Map();
    let revision = 0;
    let viewportFillRequest = null;

    function cachedChapter(chapterId) {
      if (chapterCache.has(chapterId))
        return Promise.resolve(chapterCache.get(chapterId));
      if (pendingRequests.has(chapterId)) return pendingRequests.get(chapterId);

      const request = fetchChapterData(chapterId)
        .then((data) => {
          chapterCache.set(chapterId, data);
          return data;
        })
        .finally(() => pendingRequests.delete(chapterId));
      pendingRequests.set(chapterId, request);
      return request;
    }

    function chapterProgress(chapter) {
      const viewportRect = viewport.getBoundingClientRect();
      const chapterRect = chapter.getBoundingClientRect();
      const chapterTop = viewport.scrollTop + chapterRect.top - viewportRect.top;
      const scrollableHeight = chapterRect.height - viewport.clientHeight;
      if (scrollableHeight <= 0) {
        const totalTravel = chapterRect.height + viewport.clientHeight;
        return Math.min(
          1,
          Math.max(0, (viewportRect.bottom - chapterRect.top) / totalTravel),
        );
      }
      return Math.min(
        1,
        Math.max(0, (viewport.scrollTop - chapterTop) / scrollableHeight),
      );
    }

    function transitionCopy(direction, data) {
      const strings = getStrings();
      return {
        label:
          direction === "next"
            ? strings.nextChapter
            : strings.previousChapter,
        title: data.title ? formatTitle(data.title) : strings.label(data.id),
        arrow: direction === "next" ? "\u2193" : "\u2191",
      };
    }

    function createBoundary(direction, anchorId, targetId, state, data) {
      const transition = document.createElement("div");
      transition.className = `chapter-transition chapter-transition--${direction}`;
      transition.dataset.direction = direction;
      transition.dataset.anchorChapterId = String(anchorId);
      transition.dataset.targetChapterId = String(targetId);
      transition.setAttribute("role", "group");

      const copy = document.createElement("div");
      copy.className = "chapter-transition-copy";
      const label = document.createElement("span");
      label.className = "chapter-transition-label";
      const title = document.createElement("strong");
      title.className = "chapter-transition-title";
      const indicator = document.createElement("span");
      indicator.className = "chapter-transition-indicator";
      indicator.setAttribute("aria-hidden", "true");
      copy.append(label, title);
      transition.append(copy, indicator);
      transition.setAttribute("aria-live", "polite");
      setBoundaryState(transition, state, data);
      return transition;
    }

    function setBoundaryState(transition, state, data) {
      const { label, title, arrow } = transitionCopy(
        transition.dataset.direction,
        data || {
          id: Number(transition.dataset.targetChapterId),
          title: "",
        },
      );
      transition.dataset.state = state;
      transition.classList.toggle("is-loading", state === "loading");
      transition.classList.toggle("is-error", state === "error");
      transition.querySelector(".chapter-transition-label").textContent =
        state === "error" ? getStrings().chapterLoadFailed : label;
      transition.querySelector(".chapter-transition-title").textContent = title;
      const indicator = transition.querySelector(".chapter-transition-indicator");
      indicator.replaceChildren();

      if (state === "error") {
        const retry = document.createElement("button");
        retry.type = "button";
        retry.className = "chapter-transition-retry";
        retry.textContent = getStrings().retry || "Retry";
        retry.addEventListener("click", () => {
          const direction = transition.dataset.direction;
          const anchorId = Number(transition.dataset.anchorChapterId);
          ensureBoundary(direction, anchorId, true);
        });
        indicator.appendChild(retry);
        transition.setAttribute("role", "alert");
      } else {
        const arrowNode = document.createElement("span");
        arrowNode.className = "chapter-transition-arrow";
        arrowNode.textContent = arrow;
        indicator.appendChild(arrowNode);
        transition.setAttribute("role", "group");
      }
    }

    function findChapter(chapterId) {
      return container.querySelector(
        `.reader-chapter[data-chapter-id="${chapterId}"]`,
      );
    }

    function preserveViewportAnchor(anchor, insertContent) {
      const beforeTop = anchor.getBoundingClientRect().top;
      insertContent();
      const offset = anchor.getBoundingClientRect().top - beforeTop;
      if (Math.abs(offset) <= 0.5) return;
      const previousBehavior = viewport.style.scrollBehavior;
      viewport.style.scrollBehavior = "auto";
      viewport.scrollTop += offset;
      viewport.style.scrollBehavior = previousBehavior;
    }

    function makeBoundary(direction, anchorId, targetId, state, data) {
      const existing = container.querySelector(
        `.chapter-transition[data-direction="${direction}"][data-anchor-chapter-id="${anchorId}"]`,
      );
      if (existing) {
        setBoundaryState(existing, state, data);
        return existing;
      }
      const boundary = createBoundary(direction, anchorId, targetId, state, data);
      const anchor = findChapter(anchorId);
      if (!anchor) return null;
      if (direction === "next") {
        container.insertBefore(boundary, anchor.nextSibling);
      } else {
        preserveViewportAnchor(anchor, () =>
          container.insertBefore(boundary, anchor),
        );
      }
      return boundary;
    }

    async function ensureBoundary(direction, anchorId, retry = false) {
      const key = `${direction}:${anchorId}`;
      if (boundaryRequests.has(key)) return boundaryRequests.get(key);
      const targetId = getAdjacentChapterId(anchorId, direction === "next" ? 1 : -1);
      if (targetId === null) return null;

      const currentRevision = revision;
      const existing = container.querySelector(
        `.chapter-transition[data-direction="${direction}"][data-anchor-chapter-id="${anchorId}"]`,
      );
      if (findChapter(targetId)) {
        if (!existing) {
          const data = chapterCache.get(targetId) || {
            id: targetId,
            title: getChapterTitle(targetId),
          };
          makeBoundary(direction, anchorId, targetId, "ready", data);
          updateBoundaryProgress();
        }
        return null;
      }
      if (existing && existing.dataset.state === "error" && !retry) return null;
      const boundary =
        existing || makeBoundary(direction, anchorId, targetId, "loading");
      if (!boundary) return null;
      setBoundaryState(boundary, "loading", {
        id: targetId,
        title: getChapterTitle(targetId),
      });

      const request = cachedChapter(targetId)
        .then((data) => {
          if (currentRevision !== revision || !boundary.isConnected) return;
          const anchor = findChapter(anchorId);
          if (!anchor || findChapter(targetId)) {
            boundary.remove();
            return;
          }
          const chapter = renderChapter(data);
          if (direction === "next") {
            container.insertBefore(chapter, boundary.nextSibling);
          } else {
            preserveViewportAnchor(anchor, () =>
              container.insertBefore(chapter, boundary),
            );
          }
          setBoundaryState(boundary, "ready", data);
          updateBoundaryProgress();
        })
        .catch(() => {
          if (currentRevision === revision && boundary.isConnected) {
            setBoundaryState(boundary, "error", {
              id: targetId,
              title: getChapterTitle(targetId),
            });
          }
        })
        .finally(() => {
          if (boundaryRequests.get(key) === request)
            boundaryRequests.delete(key);
        });
      boundaryRequests.set(key, request);
      return request;
    }

    function updateBoundaryProgress() {
      container.querySelectorAll('.chapter-transition[data-state="ready"]').forEach(
        (boundary) => {
          const direction = boundary.dataset.direction;
          const anchor = findChapter(Number(boundary.dataset.anchorChapterId));
          if (!anchor) return;
          const progress = chapterProgress(anchor);
          const indicator = boundary.querySelector(".chapter-transition-indicator");
          const value =
            direction === "next"
              ? Math.min(
                  1,
                  Math.max(
                    0,
                    (progress - PREFETCH_THRESHOLD) /
                      TRANSITION_PROGRESS_RANGE,
                  ),
                )
              : Math.min(
                  1,
                  Math.max(
                    0,
                    (TRANSITION_PROGRESS_RANGE - progress) /
                      TRANSITION_PROGRESS_RANGE,
                  ),
                );
          indicator.style.setProperty("--transition-progress", `${value * 360}deg`);
        },
      );
    }

    function onScroll(scrollingUp) {
      const chapter = findChapter(getCurrentChapterId());
      if (!chapter) return;
      const progress = chapterProgress(chapter);
      if (scrollingUp && progress <= TRANSITION_PROGRESS_RANGE) {
        ensureBoundary("previous", Number(chapter.dataset.chapterId));
      } else if (!scrollingUp && progress >= PREFETCH_THRESHOLD) {
        ensureBoundary("next", Number(chapter.dataset.chapterId));
      }
      updateBoundaryProgress();
    }

    function onActiveChapterChanged(chapterId) {
      container
        .querySelectorAll(
          `.chapter-transition[data-target-chapter-id="${chapterId}"]`,
        )
        .forEach((boundary) => {
          const indicator = boundary.querySelector(
            ".chapter-transition-indicator",
          );
          indicator.style.setProperty("--transition-progress", "360deg");
          boundary.classList.add("is-complete");
          window.setTimeout(() => {
            if (!boundary.isConnected) return;
            boundary.classList.add("is-exiting");
            window.setTimeout(() => boundary.remove(), 280);
          }, 180);
        });
    }

    async function fillViewport(currentRevision) {
      while (
        currentRevision === revision &&
        viewport.scrollHeight -
          viewport.scrollTop -
          viewport.clientHeight <
          viewport.clientHeight * SCROLL_RUNWAY_RATIO
      ) {
        const chapters = container.querySelectorAll(".reader-chapter");
        const lastChapter = chapters[chapters.length - 1];
        if (!lastChapter) return;

        const anchorId = Number(lastChapter.dataset.chapterId);
        const targetId = getAdjacentChapterId(anchorId, 1);
        if (targetId === null) return;

        const boundary = container.querySelector(
          `.chapter-transition[data-direction="next"][data-anchor-chapter-id="${anchorId}"]`,
        );
        if (boundary?.dataset.state === "error") return;

        await ensureBoundary("next", anchorId);
        if (currentRevision !== revision) return;
        if (!findChapter(targetId)) return;
      }
    }

    function ensureViewportScrollable() {
      if (viewportFillRequest?.revision === revision)
        return viewportFillRequest.promise;

      const currentRevision = revision;
      const promise = fillViewport(currentRevision);
      viewportFillRequest = { revision: currentRevision, promise };
      promise.then(
        () => {
          if (viewportFillRequest?.promise === promise)
            viewportFillRequest = null;
        },
        () => {
          if (viewportFillRequest?.promise === promise)
            viewportFillRequest = null;
        },
      );
      return promise;
    }

    function reset() {
      revision += 1;
      chapterCache.clear();
      pendingRequests.clear();
      boundaryRequests.clear();
    }

    return {
      fetchChapterData: cachedChapter,
      onScroll,
      onActiveChapterChanged,
      ensureViewportScrollable,
      reset,
    };
  }

  window.ReaderChapterStream = { createReaderChapterStream };
})();
