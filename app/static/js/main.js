document.addEventListener("DOMContentLoaded", () => {
  function initReaderTooltips() {
    const tooltip = document.createElement("div");
    tooltip.className = "reader-tooltip";
    tooltip.id = "reader-hover-tooltip";
    tooltip.setAttribute("role", "tooltip");
    tooltip.hidden = true;
    document.body.appendChild(tooltip);

    let activeTarget = null;
    let showTimer = 0;
    let hideTimer = 0;

    function upgradeTitle(element) {
      if (!(element instanceof Element)) return;
      const title = element.getAttribute("title");
      if (!title || !title.trim()) return;
      if (!element.hasAttribute("data-tooltip"))
        element.dataset.tooltip = title.trim();
      element.removeAttribute("title");
    }

    function upgradeTitlesIn(node) {
      if (!(node instanceof Element)) return;
      upgradeTitle(node);
      node.querySelectorAll("[title]").forEach(upgradeTitle);
    }

    function tooltipTarget(node) {
      return node instanceof Element ? node.closest("[data-tooltip]") : null;
    }

    function setDescription(target, enabled) {
      const ids = (target.getAttribute("aria-describedby") || "")
        .split(/\s+/)
        .filter(Boolean);
      const tooltipIndex = ids.indexOf(tooltip.id);
      if (enabled && tooltipIndex === -1) ids.push(tooltip.id);
      if (!enabled && tooltipIndex !== -1) ids.splice(tooltipIndex, 1);
      if (ids.length) target.setAttribute("aria-describedby", ids.join(" "));
      else target.removeAttribute("aria-describedby");
    }

    function dismissTooltip() {
      clearTimeout(showTimer);
      clearTimeout(hideTimer);
      if (!activeTarget) return;
      setDescription(activeTarget, false);
      activeTarget = null;
      tooltip.classList.remove("is-visible");
      hideTimer = window.setTimeout(() => {
        if (!activeTarget) tooltip.hidden = true;
      }, 160);
    }

    function showTooltip(target) {
      if (
        !target.isConnected ||
        !target.dataset.tooltip ||
        !target.dataset.tooltip.trim()
      )
        return;
      clearTimeout(hideTimer);
      if (activeTarget && activeTarget !== target)
        setDescription(activeTarget, false);
      activeTarget = target;
      tooltip.textContent = target.dataset.tooltip;
      tooltip.hidden = false;
      setDescription(target, true);

      window.requestAnimationFrame(() => {
        if (activeTarget !== target) return;
        const targetRect = target.getBoundingClientRect();
        const tooltipRect = tooltip.getBoundingClientRect();
        const gap = 9;
        const above = targetRect.top >= tooltipRect.height + gap + 8;
        const top = above
          ? targetRect.top - tooltipRect.height - gap
          : Math.min(
              targetRect.bottom + gap,
              window.innerHeight - tooltipRect.height - 8,
            );
        const left = Math.max(
          8,
          Math.min(
            targetRect.left + (targetRect.width - tooltipRect.width) / 2,
            window.innerWidth - tooltipRect.width - 8,
          ),
        );
        tooltip.style.left = `${left}px`;
        tooltip.style.top = `${Math.max(8, top)}px`;
        tooltip.classList.add("is-visible");
      });
    }

    upgradeTitlesIn(document.body);
    new MutationObserver((records) => {
      records.forEach((record) => {
        if (record.type === "attributes") upgradeTitle(record.target);
        else record.addedNodes.forEach(upgradeTitlesIn);
      });
    }).observe(document.body, {
      attributes: true,
      attributeFilter: ["title"],
      childList: true,
      subtree: true,
    });

    document.addEventListener("pointerover", (event) => {
      if (event.pointerType === "touch") return;
      const target = tooltipTarget(event.target);
      if (
        !target ||
        (event.relatedTarget && target.contains(event.relatedTarget))
      )
        return;
      if (activeTarget === target) return;
      dismissTooltip();
      showTimer = window.setTimeout(() => {
        showTimer = 0;
        showTooltip(target);
      }, 280);
    });

    document.addEventListener("pointerout", (event) => {
      const target = tooltipTarget(event.target);
      if (
        !target ||
        (event.relatedTarget && target.contains(event.relatedTarget))
      )
        return;
      if (activeTarget === target || showTimer) dismissTooltip();
    });

    document.addEventListener("focusin", (event) => {
      const target = tooltipTarget(event.target);
      if (!target) return;
      dismissTooltip();
      showTooltip(target);
    });

    document.addEventListener("focusout", (event) => {
      const target = tooltipTarget(event.target);
      if (
        target &&
        activeTarget === target &&
        (!event.relatedTarget || !target.contains(event.relatedTarget))
      ) {
        dismissTooltip();
      }
    });

    document.addEventListener("scroll", dismissTooltip, true);
    window.addEventListener("blur", dismissTooltip);
  }

  initReaderTooltips();

  const readerViewport = document.getElementById("reader-viewport");
  const bookSlug =
    (readerViewport && readerViewport.dataset.bookSlug) ||
    "the-48-laws-of-power";
  const bookFormat =
    (readerViewport && readerViewport.dataset.bookFormat) || "markdown";
  const TOTAL_CHAPTERS = parseInt(
    (readerViewport && readerViewport.dataset.totalChapters) || "48",
    10,
  );
  const chapterLabelAm =
    (readerViewport && readerViewport.dataset.chapterLabelAm) || "ሕግ";
  const chapterLabelEn =
    (readerViewport && readerViewport.dataset.chapterLabelEn) || "Law";
  const bookTitleAm =
    (readerViewport && readerViewport.dataset.bookTitleAm) || "48ቱ የሥልጣን ሕጎች";
  const bookTitleEn =
    (readerViewport && readerViewport.dataset.bookTitleEn) ||
    "The 48 Laws of Power";

  const ETHIOPIC_RE = /[\u1200-\u137F]/;
  const TERMINAL_RE = /[.!?።፧፨፡"”’»)\]:;…]\s*$/;
  const LAW_NUMBER_ONLY_RE = /^(ሕግ|ህግ|law)\s*\d+\s*[:.\-–—]?$/i;

  const UI = {
    en: {
      label: (n) => `${chapterLabelEn} ${n}`,
      generating: "Preparing audio…",
      share: "Share",
      prev: "Previous",
      next: "Next",
      soon: "Coming soon",
      lawComplete: (n) => `${chapterLabelEn} ${n} complete`,
      closeMenu: "Close menu",
      moreActions: "More reading actions",
      allBooks: "All books",
      backgroundMusic: "Background music",
      stopBackgroundMusic: "Stop background music",
      languageMissing:
        "This chapter is not available in English. Content in another language is not shown.",
      languageMissingTitle: "Unavailable in English",
      chapterLoading: "Loading chapter…",
      chapterLoadFailed: "Unable to load this chapter.",
      nextChapter: "Next chapter",
    },
    am: {
      label: (n) => `${chapterLabelAm} ${n}`,
      listen: "አድምጥ",
      pause: "ቆም አድርግ",
      resume: "ቀጥል",
      generating: "በማዘጋጀት ላይ…",
      share: "አጋራ",
      prev: "ቀዳሚ",
      next: "ቀጣይ",
      soon: "በቅርብ ቀን",
      lawComplete: (n) => `${chapterLabelAm} ${n} ተጠናቋል`,
      closeMenu: "ዝጋ",
      moreActions: "ተጨማሪ የንባብ አማራጮች",
      allBooks: "ሁሉም መጻሕፍት",
      backgroundMusic: "የጀርባ ሙዚቃ",
      stopBackgroundMusic: "የጀርባ ሙዚቃ አቁም",
      languageMissing: "ይህ ምዕራፍ በአማርኛ አይገኝም። በሌላ ቋንቋ ያለው ይዘት አይታይም።",
      languageMissingTitle: "በአማርኛ አይገኝም",
      chapterLoading: "ምዕራፉ በመጫን ላይ…",
      chapterLoadFailed: "ይህን ምዕራፍ መጫን አልተቻለም።",
      nextChapter: "\u1240\u1323\u130b\u12ed \u121d\u12d5\u122b\u134d",
    },
  };

  const appContainer = document.querySelector(".app-container");
  const sidebarEl = document.getElementById("sidebar");
  const sidebarLinks = document.querySelectorAll(".sidebar-link");
  const sidebarToggle = document.getElementById("sidebar-toggle");
  const sidebarClose = document.getElementById("sidebar-close");

  const pageTitle = document.getElementById("page-title");
  let viewLawLabel = document.getElementById("view-law-label");
  let viewLawTitle = document.getElementById("view-law-title");
  let viewLawBody = document.getElementById("view-law-body");
  const readerChapters = document.getElementById("reader-chapters");

  const likeBtn = document.getElementById("like-btn");
  const likesCountEl = document.getElementById("likes-count");
  const shareBtn = document.getElementById("share-btn");
  const shareBtnText = document.getElementById("share-btn-text");
  const toast = document.getElementById("toast-notification");
  let langFallbackNotice = document.getElementById("lang-fallback-notice");
  const readProgressFill = document.getElementById("read-progress-fill");
  const backgroundMusicBtn = document.getElementById("background-music-btn");
  const backgroundMusicBtnText = document.getElementById(
    "background-music-btn-text",
  );
  const backgroundMusicPlayer = document.getElementById(
    "background-music-player",
  );

  const langBtn = document.getElementById("lang-btn");
  const langBtnText = document.getElementById("lang-btn-text");

  const pagerStatus = document.getElementById("pager-status");
  const prevLawBtn = document.getElementById("prev-law-btn");
  const nextLawBtn = document.getElementById("next-law-btn");
  const prevLawHint = document.getElementById("prev-law-hint");
  const nextLawHint = document.getElementById("next-law-hint");
  const prevLawTarget = document.getElementById("prev-law-target");
  const nextLawTarget = document.getElementById("next-law-target");

  let currentChapterId =
    getChapterIdFromUrl() ||
    parseInt(readerViewport ? readerViewport.dataset.chapterId : "", 10) ||
    1;
  let isBackgroundMusicPlaying = false;
  let isLoadingBackgroundMusic = false;
  let streamRevision = 0;
  let isAppendingChapter = false;
  let isPrependingChapter = false;
  let failedAppendAfterChapter = null;
  let failedPrependBeforeChapter = null;
  let transitionTargetChapterId = null;
  let failedTransitionFromChapterId = null;
  let lastReaderScrollTop = readerViewport ? readerViewport.scrollTop : 0;
  const completionAttempts = new Set();

  let completedChapters = new Set();
  let isLoggedIn = false;
  let username = "";
  let isDbAvailable = true;
  let currentLang = localStorage.getItem("lang") || "am";
  const availableLanguages = new Set(
    ((readerViewport && readerViewport.dataset.availableLanguages) || "am,en")
      .split(",")
      .map((lang) => lang.trim())
      .filter(Boolean),
  );

  const strings = () => UI[currentLang] || UI.am;

  const initialProgressContainer = document.getElementById(
    "user-progress-container",
  );
  if (initialProgressContainer) {
    isDbAvailable =
      initialProgressContainer.getAttribute("data-db-available") !== "false";
    isLoggedIn =
      initialProgressContainer.getAttribute("data-logged-in") === "true";
    if (isLoggedIn) {
      const loggedUsernameEl = document.getElementById("logged-username");
      username = loggedUsernameEl ? loggedUsernameEl.textContent.trim() : "";
      try {
        completedChapters = new Set(
          JSON.parse(
            initialProgressContainer.getAttribute("data-completed") || "[]",
          ),
        );
      } catch (e) {
        completedChapters = new Set();
      }
    }
  }

  function escapeHtml(value) {
    return String(value).replace(
      /[&<>"']/g,
      (c) =>
        ({
          "&": "&amp;",
          "<": "&lt;",
          ">": "&gt;",
          '"': "&quot;",
          "'": "&#39;",
        })[c],
    );
  }

  function cleanTitle(title) {
    const raw = (title || "").replace(/\s+/g, " ").trim();
    const stripped = raw
      .replace(/^(ሕግ|ህግ|law)\s*\d+\s*[:.\-–—]?\s*/i, "")
      .trim();
    return stripped || raw;
  }

  function prettyTitle(title) {
    const t = cleanTitle(title);
    const letters = t.replace(/[^A-Za-z]/g, "");
    if (letters.length < 4 || t !== t.toUpperCase()) return t;
    const small = new Set([
      "a",
      "an",
      "and",
      "as",
      "at",
      "but",
      "by",
      "for",
      "if",
      "in",
      "of",
      "on",
      "or",
      "the",
      "to",
      "with",
      "than",
    ]);
    return t
      .toLowerCase()
      .split(" ")
      .map((w, i) => {
        if (i > 0 && small.has(w)) return w;
        return w.replace(/^([^a-z]*)([a-z])/, (m, p, c) => p + c.toUpperCase());
      })
      .join(" ");
  }

  function normalizeText(s) {
    return (s || "")
      .replace(/\s+/g, " ")
      .replace(/[\s!.?።:፡]+$/, "")
      .trim()
      .toLowerCase();
  }

  function isHeadingText(text) {
    if (TERMINAL_RE.test(text) || /[,፣]$/.test(text)) return false;
    const words = text.split(/\s+/).length;
    if (ETHIOPIC_RE.test(text)) {
      if (
        /^(ብያኔ|ሕጉ\s*ሲተገበር|ሕጉ\s*ሲጣስ|ሕጉ\s*ሲገለበጥ|ሕጉን\s*መረዳት|የስልጣን\s*ቁልፎች|ምሳሌ|ስልጣን|የሕጉ\s*መገለበጥ)/.test(
          text,
        )
      )
        return true;
      return text.length <= 60 && words <= 8;
    }
    if (
      /^(JUDGMENT|TRANSGRESSION.*|OBSERVANCE.*|KEYS TO POWER|REVERSAL|INTERPRETATION|AUTHORITY|IMAGE|CRITIQUE|PART\s+[IVX]+[:\s].*)$/i.test(
        text,
      )
    ) {
      return true;
    }
    const hasLetters = /[A-Za-z]/.test(text);
    return (
      hasLetters &&
      text.length <= 60 &&
      words <= 8 &&
      text === text.toUpperCase()
    );
  }

  function renderLawBody(bodyText, title, targetBody) {
    const paragraphs = String(bodyText || "")
      .split(/\n\s*\n/)
      .map((p) => p.replace(/\s*\n\s*/g, " ").trim())
      .filter(Boolean);

    const merged = [];
    paragraphs.forEach((p) => {
      const prev = merged[merged.length - 1];
      if (
        prev &&
        ETHIOPIC_RE.test(prev) &&
        prev.length > 60 &&
        !TERMINAL_RE.test(prev) &&
        !isHeadingText(prev) &&
        !isHeadingText(p)
      ) {
        merged[merged.length - 1] = `${prev} ${p}`;
      } else {
        merged.push(p);
      }
    });

    const duplicates = new Set(
      [title, cleanTitle(title)].filter(Boolean).map(normalizeText),
    );
    while (
      merged.length &&
      (LAW_NUMBER_ONLY_RE.test(merged[0].trim()) ||
        duplicates.has(normalizeText(merged[0])) ||
        duplicates.has(normalizeText(cleanTitle(merged[0]))))
    ) {
      merged.shift();
    }

    const fragment = document.createDocumentFragment();
    let nextIsJudgment = false;
    merged.forEach((text) => {
      if (isHeadingText(text)) {
        const h = document.createElement("h2");
        h.className = "reader-section-title";
        h.textContent = text;
        fragment.appendChild(h);
        nextIsJudgment = /judg|ብያኔ/i.test(text);
        return;
      }
      const p = document.createElement("p");
      p.textContent = text;
      if (nextIsJudgment) {
        p.className = "law-judgment";
        nextIsJudgment = false;
      }
      fragment.appendChild(p);
    });

    targetBody.replaceChildren(fragment);
  }

  // --- Interactive Reading Appearance ---
  const FONT_SIZES = [0.98, 1.06, 1.14, 1.24, 1.36];

  let fontIdx = 2;
  const savedFs = parseFloat(
    localStorage.getItem("nebab_reader_font_size") || "",
  );
  if (Number.isFinite(savedFs)) {
    const closest = FONT_SIZES.reduce(
      (best, val, idx) =>
        Math.abs(val - savedFs) < Math.abs(FONT_SIZES[best] - savedFs)
          ? idx
          : best,
      2,
    );
    fontIdx = closest;
  }

  const appearanceToggle = document.getElementById("appearance-toggle");
  const appearancePopover = document.getElementById("appearance-popover");
  const fontDecBtn = document.getElementById("font-dec-btn");
  const fontIncBtn = document.getElementById("font-inc-btn");
  const fontReadout = document.getElementById("font-size-readout");

  const appearanceResetBtn = document.getElementById("appearance-reset");
  const appearanceSettingButtons = Array.from(
    document.querySelectorAll("[data-appearance-setting]"),
  );
  const APPEARANCE_DEFAULTS = { font: "serif" };
  const APPEARANCE_SETTINGS = {
    font: {
      key: "nebab_reader_font_family",
      attribute: "readerFont",
      values: ["serif", "sans"],
    },
  };
  const APPEARANCE_TEXT = {
    en: {
      toggle: "Reading appearance",
      settings: "Reading settings",
      paper: "Paper surface",
      linen: "Linen",
      ink: "Ink",
      twilight: "Twilight",
      aurora: "Aurora",
      ember: "Ember",
      camellia: "Camellia",
      midnight: "Midnight",
      font: "Typeface",
      serif: "Serif",
      sans: "Sans-serif",
      textSize: "Text size",
      decreaseSize: "Decrease text size",
      increaseSize: "Increase text size",
      reset: "Reset appearance",
      previousNext: "Prev / Next",
    },
    am: {
      toggle: "\u12e8\u1295\u1263\u1265 \u1308\u132d\u1273",
      settings: "\u12e8\u1295\u1263\u1265 \u1265\u1245\u1265\u122e\u127d",
      paper: "\u12e8\u12c8\u1228\u1240\u1275 \u1308\u132d\u1273",
      linen: "\u120a\u1290\u1295",
      ink: "\u1240\u1208\u121d",
      twilight: "\u1275\u12cb\u120b\u12ed\u1275",
      aurora: "\u12a0\u12cd\u122e\u122b",
      ember: "\u12a5\u121d\u1260\u122d",
      camellia: "\u12ab\u121c\u120a\u12eb",
      midnight: "\u121a\u12f5\u1293\u12ed\u1275",
      font: "\u12e8\u134a\u12f0\u120d \u1265\u122d\u132d",
      serif: "\u1230\u122a\u134d",
      sans: "\u1233\u1295\u1235-\u1230\u122a\u134d",
      textSize: "\u12e8\u132d\u1241\u134d \u1218\u1320\u1295",
      decreaseSize: "\u12e8\u132d\u1241\u134d \u1218\u1320\u1295 \u1240\u1295\u1235",
      increaseSize: "\u12e8\u132d\u1241\u134d \u1218\u1320\u1295 \u1328\u121d\u122d",
      reset: "\u12e8\u1308\u132d\u1273 \u1245\u1295\u1265\u122e\u127d\u1295 \u12c8\u12f0 \u1290\u1263\u122a \u1218\u1218\u1208\u1235",
      previousNext: "\u1240\u12f3\u121a / \u1240\u1323\u12ed",
    },
  };
  const appearanceValues = {};
  Object.entries(APPEARANCE_SETTINGS).forEach(([name, setting]) => {
    const saved = localStorage.getItem(setting.key);
    appearanceValues[name] = setting.values.includes(saved)
      ? saved
      : APPEARANCE_DEFAULTS[name];
    document.documentElement.dataset[setting.attribute] =
      appearanceValues[name];
  });

  function applyFontSize() {
    const rem = FONT_SIZES[fontIdx] + "rem";
    document.documentElement.style.setProperty("--reader-font-size", rem);
    localStorage.setItem("nebab_reader_font_size", rem);
    if (fontReadout)
      fontReadout.textContent =
        Math.round((FONT_SIZES[fontIdx] / 1.14) * 100) + "%";
  }

  function syncAppearanceSettings() {
    appearanceSettingButtons.forEach((btn) => {
      const selected =
        appearanceValues[btn.dataset.appearanceSetting] === btn.dataset.value;
      btn.classList.toggle("active", selected);
      btn.setAttribute("aria-pressed", selected ? "true" : "false");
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
    document.querySelectorAll("[data-appearance-i18n]").forEach((element) => {
      const value = text[element.dataset.appearanceI18n];
      if (value) element.textContent = value;
    });
    document
      .querySelectorAll("[data-appearance-i18n-aria]")
      .forEach((element) => {
        const value = text[element.dataset.appearanceI18nAria];
        if (value) element.setAttribute("aria-label", value);
      });
  }

  const moreActionsToggle = document.getElementById("reader-more-toggle");
  const moreActionsMenu = document.getElementById("reader-more-menu");

  if (moreActionsToggle && moreActionsMenu) {
    function closeMoreActions(restoreFocus = false) {
      moreActionsMenu.classList.add("hidden");
      moreActionsToggle.setAttribute("aria-expanded", "false");
      if (restoreFocus) moreActionsToggle.focus();
    }
    moreActionsToggle.addEventListener("click", (event) => {
      event.stopPropagation();
      const hidden = moreActionsMenu.classList.toggle("hidden");
      moreActionsToggle.setAttribute(
        "aria-expanded",
        hidden ? "false" : "true",
      );
    });
    moreActionsMenu.addEventListener("click", (event) => {
      if (event.target.closest("button")) closeMoreActions();
    });
    document.addEventListener("click", (event) => {
      if (
        !moreActionsMenu.classList.contains("hidden") &&
        !event.target.closest("#reader-more-wrap")
      ) {
        closeMoreActions();
      }
    });
    document.addEventListener("keydown", (event) => {
      if (
        event.key === "Escape" &&
        !moreActionsMenu.classList.contains("hidden")
      ) {
        closeMoreActions(true);
      }
    });
  }

  if (appearanceToggle && appearancePopover) {
    function closeAppearance() {
      appearancePopover.classList.add("hidden");
      appearanceToggle.setAttribute("aria-expanded", "false");
    }
    appearanceToggle.addEventListener("click", (e) => {
      e.stopPropagation();
      const hidden = appearancePopover.classList.toggle("hidden");
      appearanceToggle.setAttribute("aria-expanded", hidden ? "false" : "true");
    });
    document.addEventListener("click", (e) => {
      if (
        !appearancePopover.classList.contains("hidden") &&
        !e.target.closest("#appearance-wrap")
      ) {
        closeAppearance();
      }
    });
    document.addEventListener("keydown", (e) => {
      if (
        e.key === "Escape" &&
        !appearancePopover.classList.contains("hidden")
      ) {
        closeAppearance();
        appearanceToggle.focus();
      }
    });
  }

  appearanceSettingButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      setAppearanceSetting(btn.dataset.appearanceSetting, btn.dataset.value);
    });
  });
  if (appearanceResetBtn) {
    appearanceResetBtn.addEventListener("click", () => {
      Object.entries(APPEARANCE_DEFAULTS).forEach(([name, value]) =>
        setAppearanceSetting(name, value),
      );
      if (window.ReaderThemeManager) window.ReaderThemeManager.reset();
      fontIdx = 2;
      applyFontSize();
    });
  }
  if (fontDecBtn) {
    fontDecBtn.addEventListener("click", () => {
      fontIdx = Math.max(0, fontIdx - 1);
      applyFontSize();
    });
  }
  if (fontIncBtn) {
    fontIncBtn.addEventListener("click", () => {
      fontIdx = Math.min(FONT_SIZES.length - 1, fontIdx + 1);
      applyFontSize();
    });
  }
  applyFontSize();
  syncAppearanceSettings();

  // --- Sidebar Chapter Quick-Filter ---
  const sidebarFilter = document.getElementById("sidebar-chapter-filter");
  if (sidebarFilter) {
    const items = Array.from(
      document.querySelectorAll("#sidebar-law-list > li"),
    );
    sidebarFilter.addEventListener("input", () => {
      const q = (sidebarFilter.value || "").trim().toLowerCase();
      items.forEach((li) => {
        const text = (li.textContent || "").toLowerCase();
        li.classList.toggle("hidden", Boolean(q && !text.includes(q)));
      });
    });
  }

  // --- Theme & Language Management ---
  updateLanguageUI();
  updateGlobalStaticTexts();
  enhanceInitialContent();

  function toggleLanguage() {
    const nextLang = currentLang === "en" ? "am" : "en";
    if (!availableLanguages.has(nextLang)) {
      showToast(
        nextLang === "en"
          ? "English is not available for this book."
          : "አማርኛ ለዚህ መጽሐፍ አይገኝም።",
      );
      return;
    }
    currentLang = nextLang;
    localStorage.setItem("lang", currentLang);
    document.cookie = `lang=${currentLang}; path=/; max-age=31536000; SameSite=Lax`;
    updateLanguageUI();
    updateGlobalStaticTexts();
    loadChapter(currentChapterId, true);
  }

  if (langBtn) langBtn.addEventListener("click", toggleLanguage);

  function updateBackgroundMusicUI() {
    if (!backgroundMusicBtn || !backgroundMusicBtnText) return;
    const label = isBackgroundMusicPlaying
      ? strings().stopBackgroundMusic
      : strings().backgroundMusic;
    backgroundMusicBtnText.textContent = label;
    backgroundMusicBtn.setAttribute("aria-label", label);
    backgroundMusicBtn.setAttribute("title", label);
    backgroundMusicBtn.setAttribute(
      "aria-pressed",
      isBackgroundMusicPlaying ? "true" : "false",
    );
    backgroundMusicBtn.setAttribute(
      "aria-busy",
      isLoadingBackgroundMusic ? "true" : "false",
    );
    backgroundMusicBtn.disabled = isLoadingBackgroundMusic;
  }

  function updateLanguageUI() {
    updateAppearanceLanguage();
    updateBackgroundMusicUI();
    if (currentLang === "en") {
      if (langBtnText)
        langBtnText.textContent = "ወደ አማርኛ ቀይር (Switch to Amharic)";
      if (langBtn)
        langBtn.setAttribute("title", "ወደ አማርኛ ቀይር (Switch to Amharic)");
      document.documentElement.setAttribute("lang", "en");
    } else {
      if (langBtnText)
        langBtnText.textContent = "Switch to English / ወደ እንግሊዝኛ ቀይር";
      if (langBtn)
        langBtn.setAttribute("title", "Switch to English / ወደ እንግሊዝኛ ቀይር");
      document.documentElement.setAttribute("lang", "am");
    }
  }

  function updateGlobalStaticTexts() {
    const s = strings();
    const logoText = document.querySelector(".logo-text");
    const sidebarHeaderH2 = document.querySelector(".sidebar-header h2");
    const sidebarHeaderP = document.querySelector(".sidebar-header p");
    const libraryLink = document.getElementById("sidebar-library-link");

    if (currentLang === "en") {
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
    if (sidebarClose) sidebarClose.setAttribute("aria-label", s.closeMenu);
    updateBackgroundMusicUI();
    document
      .querySelectorAll("[data-reader-am][data-reader-en]")
      .forEach((element) => {
        element.textContent =
          currentLang === "en"
            ? element.dataset.readerEn
            : element.dataset.readerAm;
      });
    const moreActionsToggle = document.getElementById("reader-more-toggle");
    const moreActionsMenu = document.getElementById("reader-more-menu");
    if (moreActionsToggle) {
      moreActionsToggle.setAttribute("aria-label", s.moreActions);
      moreActionsToggle.setAttribute("title", s.moreActions);
    }
    if (moreActionsMenu)
      moreActionsMenu.setAttribute("aria-label", s.moreActions);
    const progressTrack = document.getElementById("progress-bar-track");
    if (progressTrack) {
      progressTrack.setAttribute(
        "aria-label",
        currentLang === "en" ? "Reading progress" : "የንባብ እድገት",
      );
    }
    updateProgressUI();

    document.querySelectorAll(".sidebar-link").forEach((link) => {
      const titleEl = link.querySelector(".law-name");
      const dotEl = link.querySelector(".law-dot");
      if (!titleEl) return;

      const titleAm = link.getAttribute("data-title-am") || "";
      const titleEn = link.getAttribute("data-title-en") || "";
      const rawTitle =
        currentLang === "en"
          ? titleEn || (bookFormat === "markdown" ? titleAm : "")
          : titleAm;

      if (rawTitle) {
        titleEl.textContent = prettyTitle(rawTitle);
        titleEl.removeAttribute("data-soon");
        link.classList.remove("is-soon");
        if (dotEl) {
          dotEl.className = "law-dot filled";
          dotEl.setAttribute("title", "Content available");
        }
      } else {
        titleEl.textContent = s.soon;
        titleEl.setAttribute("data-soon", "true");
        link.classList.add("is-soon");
        if (dotEl) {
          dotEl.className = "law-dot empty";
          dotEl.setAttribute("title", s.soon);
        }
      }
    });

    viewLawLabel.textContent = s.label(currentChapterId);
    renderUserProgressContainer();
    updatePager();
  }

  function enhanceInitialContent() {
    document
      .querySelectorAll(".sidebar-link .law-name:not([data-soon])")
      .forEach((el) => {
        el.textContent = prettyTitle(el.textContent);
      });
    if (viewLawBody.classList.contains("coming-soon")) return;
    const rawTitle = viewLawTitle.textContent.trim();
    viewLawTitle.textContent = prettyTitle(rawTitle);
    if (
      bookFormat === "markdown" ||
      viewLawBody.classList.contains("markdown-body")
    ) {
      enhanceReaderMarkdown(viewLawBody);
      return;
    }

    const bodyText = Array.from(viewLawBody.querySelectorAll("p"))
      .map((p) => p.textContent.trim())
      .join("\n\n");
    renderLawBody(bodyText, rawTitle, viewLawBody);
  }

  // --- Sidebar Responsiveness & Keyboard Shortcuts ---
  function openMobileSidebar() {
    appContainer.classList.add("sidebar-open");
    const active = sidebarEl
      ? sidebarEl.querySelector(".sidebar-link.active")
      : null;
    if (active) active.scrollIntoView({ block: "center" });
  }

  function closeMobileSidebar() {
    appContainer.classList.remove("sidebar-open");
  }

  sidebarToggle.addEventListener("click", (e) => {
    e.stopPropagation();
    if (window.innerWidth < 768) {
      if (appContainer.classList.contains("sidebar-open")) closeMobileSidebar();
      else openMobileSidebar();
    } else {
      appContainer.classList.toggle("sidebar-collapsed");
    }
  });

  if (sidebarClose) {
    sidebarClose.addEventListener("click", (e) => {
      e.stopPropagation();
      closeMobileSidebar();
      sidebarToggle.focus();
    });
  }

  document.addEventListener("click", (e) => {
    if (
      window.innerWidth < 768 &&
      appContainer.classList.contains("sidebar-open")
    ) {
      if (
        sidebarEl &&
        !sidebarEl.contains(e.target) &&
        e.target !== sidebarToggle
      ) {
        closeMobileSidebar();
      }
    }
  });

  document.addEventListener("keydown", (e) => {
    const tag =
      e.target && e.target.tagName ? e.target.tagName.toLowerCase() : "";
    const typing =
      tag === "input" ||
      tag === "textarea" ||
      (e.target && e.target.isContentEditable);
    if (e.key === "Escape" && appContainer.classList.contains("sidebar-open")) {
      closeMobileSidebar();
      return;
    }
    if (typing || e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key === "ArrowLeft") goToAdjacentLaw(-1);
    else if (e.key === "ArrowRight") goToAdjacentLaw(1);
    else if (e.key === "[") sidebarToggle.click();
    else if (e.key === "/" && sidebarFilter) {
      e.preventDefault();
      if (window.innerWidth < 768) openMobileSidebar();
      else appContainer.classList.remove("sidebar-collapsed");
      sidebarFilter.focus();
    }
  });

  // --- AJAX Chapter Navigation ---
  sidebarLinks.forEach((link) => {
    link.addEventListener("click", (e) => {
      e.preventDefault();
      const sectionId = parseInt(link.getAttribute("data-id"), 10);
      const dot = link.querySelector(".law-dot");
      if (dot) dot.classList.add("loading");
      loadChapter(sectionId, true, dot);
      if (window.innerWidth < 768) closeMobileSidebar();
    });
  });

  function adjacentSidebarChapterId(chapterId, offset) {
    const links = Array.from(sidebarLinks);
    const index = links.findIndex(
      (link) => Number(link.dataset.id) === chapterId,
    );
    if (index === -1)
      throw new Error(`Chapter ${chapterId} is missing from sidebar order.`);
    const adjacent = links[index + offset];
    return adjacent ? Number(adjacent.dataset.id) : null;
  }

  function goToChapter(chapterId) {
    const link = Array.from(sidebarLinks).find(
      (item) => Number(item.dataset.id) === chapterId,
    );
    if (!link) return;
    const dot = link.querySelector(".law-dot");
    if (dot) dot.classList.add("loading");
    loadChapter(chapterId, true, dot);
  }

  function goToAdjacentLaw(offset) {
    const chapterId = adjacentSidebarChapterId(currentChapterId, offset);
    if (chapterId !== null) goToChapter(chapterId);
  }

  if (prevLawBtn)
    prevLawBtn.addEventListener("click", () => goToAdjacentLaw(-1));
  if (nextLawBtn)
    nextLawBtn.addEventListener("click", () => goToAdjacentLaw(1));

  function updatePager() {
    const s = strings();
    const previousId = adjacentSidebarChapterId(currentChapterId, -1);
    const nextId = adjacentSidebarChapterId(currentChapterId, 1);
    if (prevLawBtn) {
      prevLawBtn.disabled = previousId === null;
      if (prevLawHint && prevLawHint.textContent !== s.prev)
        prevLawHint.textContent = s.prev;
      const label = s.label(previousId ?? currentChapterId);
      if (prevLawTarget && prevLawTarget.textContent !== label)
        prevLawTarget.textContent = label;
    }
    if (nextLawBtn) {
      nextLawBtn.disabled = nextId === null;
      if (nextLawHint && nextLawHint.textContent !== s.next)
        nextLawHint.textContent = s.next;
      const label = s.label(nextId ?? currentChapterId);
      if (nextLawTarget && nextLawTarget.textContent !== label)
        nextLawTarget.textContent = label;
    }
    if (pagerStatus) {
      const done = completedChapters.has(currentChapterId);
      const statusText = done ? s.lawComplete(currentChapterId) : "";
      pagerStatus.hidden = !done;
      if (pagerStatus.textContent !== statusText)
        pagerStatus.textContent = statusText;
    }
  }

  window.addEventListener("popstate", () => {
    const sectionId = getChapterIdFromUrl() || 1;
    loadChapter(sectionId, false);
  });

  function getChapterIdFromUrl() {
    const params = new URLSearchParams(window.location.search);
    const chapter = params.get("chapter");
    return chapter ? parseInt(chapter, 10) : null;
  }

  function chapterUrl(chapterId) {
    return `/api/books/${bookSlug}/chapters/${chapterId}?lang=${encodeURIComponent(currentLang)}`;
  }

  async function fetchChapterData(chapterId) {
    const response = await fetch(chapterUrl(chapterId), {
      signal: AbortSignal.timeout(10000),
    });
    if (response.status === 404) {
      const errorData = await response.json();
      if (errorData.code === "LANGUAGE_UNAVAILABLE") {
        return {
          id: chapterId,
          title: "",
          body: "",
          body_html: null,
          format: bookFormat,
          language: currentLang,
          exact_language: false,
          language_unavailable: true,
        };
      }
    }
    if (!response.ok)
      throw new Error(
        `Chapter ${chapterId} request failed with status ${response.status}.`,
      );
    const data = await response.json();
    if (
      !data ||
      typeof data !== "object" ||
      data.id !== chapterId ||
      typeof data.title !== "string" ||
      typeof data.body !== "string" ||
      typeof data.format !== "string" ||
      typeof data.language !== "string" ||
      typeof data.exact_language !== "boolean" ||
      (typeof data.body_html !== "string" && data.body_html !== null) ||
      !Number.isInteger(data.likes) ||
      typeof data.liked !== "boolean"
    ) {
      throw new Error(
        `Chapter ${chapterId} response is missing required reader data.`,
      );
    }
    return data;
  }

  function showStreamStatus(message) {
    const status = document.createElement("p");
    status.className = "reader-stream-status";
    status.setAttribute("role", "status");
    status.textContent = message;
    readerChapters.replaceChildren(status);
  }

  function appendStreamRetry(message) {
    const status = document.createElement("div");
    status.className = "reader-stream-status";
    status.setAttribute("role", "status");
    const label = document.createElement("p");
    label.textContent = message;
    const retry = document.createElement("button");
    retry.type = "button";
    retry.className = "reader-stream-retry";
    retry.textContent = currentLang === "en" ? "Retry" : "እንደገና ይሞክሩ";
    retry.addEventListener("click", () => {
      failedAppendAfterChapter = null;
      status.remove();
      appendNextChapters();
    });
    status.append(label, retry);
    readerChapters.appendChild(status);
  }

  function enhanceReaderMarkdown(body) {
    body.querySelectorAll("table").forEach((table) => {
      if (table.parentElement?.classList.contains("markdown-table-scroll"))
        return;
      const scroller = document.createElement("div");
      scroller.className = "markdown-table-scroll";
      scroller.tabIndex = 0;
      scroller.setAttribute("role", "region");
      scroller.setAttribute(
        "aria-label",
        currentLang === "en"
          ? "Scrollable chapter table; scroll horizontally"
          : "ሊንሸራተት የሚችል ሰንጠረዥ፤ ወደ ጎን ያንሸራትቱ",
      );
      table.before(scroller);
      scroller.appendChild(table);
    });

    body.querySelectorAll("img").forEach((image) => {
      image.loading = "lazy";
      image.decoding = "async";
      const replaceWithFallback = () => {
        if (!image.isConnected) return;
        const fallback = document.createElement("span");
        fallback.className = "reader-image-fallback";
        fallback.setAttribute("role", "img");
        const description = image.alt.trim();
        const label =
          description ||
          (currentLang === "en" ? "Image unavailable" : "ምስሉ አልተገኘም");
        fallback.setAttribute("aria-label", label);
        fallback.textContent = label;
        image.replaceWith(fallback);
      };
      image.addEventListener("error", replaceWithFallback, { once: true });
      if (image.complete && image.naturalWidth === 0) {
        requestAnimationFrame(() => {
          if (image.isConnected && image.complete && image.naturalWidth === 0)
            replaceWithFallback();
        });
      }
    });
  }

  function createChapterCard(data, headingTag = "h2") {
    const chapter = document.createElement("section");
    chapter.className = "reader-chapter";
    chapter.dataset.chapterId = String(data.id);
    chapter.dataset.title = data.title;
    chapter.dataset.languageMissing = String(
      data.exact_language === false || data.language_unavailable === true,
    );
    chapter.dataset.hasBody = String(Boolean(data.body));
    if (Number.isInteger(data.likes))
      chapter.dataset.likes = String(data.likes);
    if (typeof data.liked === "boolean")
      chapter.dataset.liked = String(data.liked);

    const header = document.createElement("header");
    header.className = "reader-header";
    const label = document.createElement("span");
    label.className = "law-badge";
    label.textContent = strings().label(data.id);
    const title = document.createElement(headingTag);
    title.className = "law-title";
    title.textContent =
      chapter.dataset.languageMissing === "true"
        ? strings().languageMissingTitle
        : data.title
          ? prettyTitle(data.title)
          : strings().soon;
    header.append(label, title);
    chapter.appendChild(header);

    const notice = document.createElement("div");
    notice.className = "lang-fallback-notice";
    notice.setAttribute("role", "status");
    notice.hidden = chapter.dataset.languageMissing !== "true";
    notice.textContent = strings().languageMissing;
    chapter.appendChild(notice);

    const body = document.createElement("div");
    body.className = "reader-body";
    if (chapter.dataset.languageMissing === "true") {
      body.classList.add("coming-soon");
      body.hidden = true;
    } else if (data.format === "markdown" && data.body_html) {
      body.classList.add("markdown-body");
      body.innerHTML = data.body_html;
      enhanceReaderMarkdown(body);
    } else if (data.body) {
      renderLawBody(data.body, data.title, body);
    } else {
      body.classList.add("coming-soon");
      body.textContent =
        currentLang === "en"
          ? "This chapter has not been translated yet. Coming soon!"
          : "ይህ ምዕራፍ ገና አልተተረጎመም። በቅርቡ ይደርሳል!";
    }
    chapter.appendChild(body);
    return chapter;
  }

  function createChapterTransition(fromChapterId, nextChapter) {
    const transition = document.createElement("div");
    transition.className = "chapter-transition";
    transition.setAttribute("role", "group");
    transition.dataset.fromChapterId = String(fromChapterId);
    transition.dataset.nextChapterId = String(nextChapter.id);

    const copy = document.createElement("div");
    copy.className = "chapter-transition-copy";
    const label = document.createElement("span");
    label.className = "chapter-transition-label";
    label.textContent = strings().nextChapter;
    const title = document.createElement("strong");
    title.className = "chapter-transition-title";
    title.textContent = nextChapter.title
      ? prettyTitle(nextChapter.title)
      : strings().label(nextChapter.id);
    copy.append(label, title);

    const progress = document.createElement("span");
    progress.className = "chapter-transition-progress";
    progress.setAttribute("aria-hidden", "true");
    const arrow = document.createElement("span");
    arrow.className = "chapter-transition-arrow";
    arrow.textContent = "↓";
    progress.appendChild(arrow);
    transition.append(copy, progress);
    transition.setAttribute(
      "aria-label",
      `${strings().nextChapter}: ${title.textContent}`,
    );
    return transition;
  }

  function setActiveChapter(chapter, replaceHistory) {
    const chapterId = Number(chapter.dataset.chapterId);
    if (!Number.isInteger(chapterId))
      throw new Error("Active reader chapter has an invalid chapter id.");
    const changed = chapterId !== currentChapterId;
    currentChapterId = chapterId;
    readerChapters
      .querySelectorAll(
        "#view-law-label, #view-law-title, #view-law-body, #lang-fallback-notice",
      )
      .forEach((element) => element.removeAttribute("id"));
    viewLawLabel = chapter.querySelector(".law-badge");
    viewLawTitle = chapter.querySelector(".law-title");
    viewLawBody = chapter.querySelector(".reader-body");
    langFallbackNotice = chapter.querySelector(".lang-fallback-notice");
    viewLawLabel.id = "view-law-label";
    viewLawTitle.id = "view-law-title";
    viewLawBody.id = "view-law-body";
    langFallbackNotice.id = "lang-fallback-notice";
    viewLawLabel.textContent = strings().label(chapterId);

    const missing = chapter.dataset.languageMissing === "true";
    langFallbackNotice.hidden = !missing;
    langFallbackNotice.textContent = strings().languageMissing;
    viewLawTitle.textContent = missing
      ? strings().languageMissingTitle
      : chapter.dataset.title
        ? prettyTitle(chapter.dataset.title)
        : strings().soon;
    const bookTitle = currentLang === "en" ? bookTitleEn : bookTitleAm;
    pageTitle.textContent = `${strings().label(chapterId)} - ${viewLawTitle.textContent} | ${bookTitle}`;
    document.querySelectorAll(".sidebar-link").forEach((link) => {
      const active = parseInt(link.getAttribute("data-id"), 10) === chapterId;
      link.classList.toggle("active", active);
      if (active) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    });
    if (chapter.dataset.likes !== undefined)
      likesCountEl.textContent = chapter.dataset.likes;
    if (chapter.dataset.liked !== undefined)
      likeBtn.classList.toggle("liked", chapter.dataset.liked === "true");
    updatePager();
    updateReadProgress();
    if (replaceHistory && changed) {
      history.replaceState(
        { chapterId: chapterId },
        "",
        `/books/${bookSlug}/read?chapter=${chapterId}`,
      );
    }
  }

  function previousSidebarChapterId(firstChapterId) {
    return adjacentSidebarChapterId(firstChapterId, -1);
  }

  function nextSidebarChapterId(lastChapterId) {
    return adjacentSidebarChapterId(lastChapterId, 1);
  }

  function isNearStreamTop() {
    const viewportRect = readerViewport.getBoundingClientRect();
    const streamRect = readerChapters.getBoundingClientRect();
    return streamRect.top >= viewportRect.top - 40;
  }

  function isNearStreamBottom() {
    const viewportRect = readerViewport.getBoundingClientRect();
    const streamRect = readerChapters.getBoundingClientRect();
    return (
      streamRect.bottom - viewportRect.bottom <=
      readerViewport.clientHeight * 1.5
    );
  }

  function prependStreamRetry(message) {
    const status = document.createElement("div");
    status.className = "reader-stream-status";
    status.setAttribute("role", "status");
    const label = document.createElement("p");
    label.textContent = message;
    const retry = document.createElement("button");
    retry.type = "button";
    retry.className = "reader-stream-retry";
    retry.textContent = currentLang === "en" ? "Retry" : "እንደገና ይሞክሩ";
    retry.addEventListener("click", () => {
      failedPrependBeforeChapter = null;
      status.remove();
      prependPreviousChapter();
    });
    status.append(label, retry);
    const firstChapter = readerChapters.querySelector(".reader-chapter");
    readerChapters.insertBefore(status, firstChapter || readerChapters.firstChild);
  }

  async function prependPreviousChapter() {
    if (
      isPrependingChapter ||
      !isNearStreamTop() ||
      !readerChapters.querySelector(".reader-chapter")
    )
      return;

    const revision = streamRevision;
    const firstChapter = readerChapters.querySelector(".reader-chapter");
    const firstId = Number(firstChapter.dataset.chapterId);
    if (failedPrependBeforeChapter === firstId) return;
    const previousId = previousSidebarChapterId(firstId);
    if (previousId === null) return;

    isPrependingChapter = true;
    try {
      const data = await fetchChapterData(previousId);
      if (revision !== streamRevision) return;
      const currentFirstChapter = readerChapters.querySelector(".reader-chapter");
      if (!currentFirstChapter) return;
      const firstChapterTop = currentFirstChapter.getBoundingClientRect().top;
      const transition = createChapterTransition(previousId, {
        id: firstId,
        title: currentFirstChapter.dataset.title,
      });
      readerChapters.insertBefore(transition, currentFirstChapter);
      readerChapters.insertBefore(createChapterCard(data), transition);
      const anchoredTop = currentFirstChapter.getBoundingClientRect().top;
      const anchorOffset = anchoredTop - firstChapterTop;
      if (Math.abs(anchorOffset) > 0.5) {
        const previousScrollBehavior = readerViewport.style.scrollBehavior;
        readerViewport.style.scrollBehavior = "auto";
        readerViewport.scrollTop += anchorOffset;
        readerViewport.style.scrollBehavior = previousScrollBehavior;
      }
      failedPrependBeforeChapter = null;
      updateActiveChapterFromScroll(false);
      updateReadProgress();
    } catch (error) {
      if (revision === streamRevision) {
        failedPrependBeforeChapter = firstId;
        prependStreamRetry(
          currentLang === "en"
            ? "Unable to load the previous chapter."
            : "ያለፈውን ምዕራፍ መጫን አልተቻለም።",
        );
      }
    } finally {
      if (revision === streamRevision) isPrependingChapter = false;
    }
  }

  async function appendNextChapters() {
    if (
      isAppendingChapter ||
      transitionTargetChapterId !== null ||
      !readerChapters.querySelector(".reader-chapter")
    )
      return;
    const revision = streamRevision;
    let appendAfterChapterId = null;
    isAppendingChapter = true;
    try {
      while (revision === streamRevision && isNearStreamBottom()) {
        const cards = Array.from(
          readerChapters.querySelectorAll(".reader-chapter"),
        );
        const lastId = Number(cards[cards.length - 1].dataset.chapterId);
        if (failedAppendAfterChapter === lastId) break;
        appendAfterChapterId = lastId;
        const nextId = nextSidebarChapterId(lastId);
        if (nextId === null) break;
        const data = await fetchChapterData(nextId);
        if (revision !== streamRevision) return;
        readerChapters.appendChild(createChapterTransition(lastId, data));
        readerChapters.appendChild(createChapterCard(data));
        updateReadProgress();
      }
    } catch (error) {
      if (revision === streamRevision) {
        failedAppendAfterChapter = appendAfterChapterId;
        appendStreamRetry(
          currentLang === "en"
            ? "Unable to load the next chapter."
            : "ቀጣዩን ምዕራፍ መጫን አልተቻለም።",
        );
      }
    } finally {
      if (revision === streamRevision) isAppendingChapter = false;
    }
  }

  async function loadChapter(chapterId, pushState = true, loadingDot = null) {
    const chapterExists = Array.from(sidebarLinks).some(
      (link) => Number(link.dataset.id) === chapterId,
    );
    if (!Number.isInteger(chapterId) || !chapterExists) {
      throw new Error(
        `Chapter id ${chapterId} is not present in the reader navigation.`,
      );
    }
    if (transitionTargetChapterId !== chapterId) {
      transitionTargetChapterId = null;
      failedTransitionFromChapterId = null;
    }
    streamRevision += 1;
    const revision = streamRevision;
    isAppendingChapter = false;
    isPrependingChapter = false;
    failedAppendAfterChapter = null;
    failedPrependBeforeChapter = null;
    lastReaderScrollTop = 0;
    showStreamStatus(strings().chapterLoading);
    readerViewport.scrollTop = 0;
    try {
      const data = await fetchChapterData(chapterId);
      if (revision !== streamRevision) return;
      const chapter = createChapterCard(data, "h1");
      readerChapters.replaceChildren(chapter);
      failedTransitionFromChapterId = null;
      setActiveChapter(chapter, false);
      if (transitionTargetChapterId === data.id)
        transitionTargetChapterId = null;
      if (pushState) {
        history.pushState(
          { chapterId: data.id },
          "",
          `/books/${bookSlug}/read?chapter=${data.id}`,
        );
      }
      updateReadProgress();
      await appendNextChapters();
      await prependPreviousChapter();
    } catch (error) {
      if (revision === streamRevision) {
        if (transitionTargetChapterId === chapterId)
          failedTransitionFromChapterId = currentChapterId;
        if (!readerChapters.querySelector(".reader-chapter")) {
          showStreamStatus(strings().chapterLoadFailed);
        }
        showToast(strings().chapterLoadFailed);
      }
    } finally {
      if (transitionTargetChapterId === chapterId)
        transitionTargetChapterId = null;
      if (loadingDot) loadingDot.classList.remove("loading");
    }
  }

  // --- Likes API ---
  likeBtn.addEventListener("click", async () => {
    if (!isLoggedIn) {
      showToast(
        currentLang === "en"
          ? "Please log in to like this chapter"
          : "ይህንን ክፍል ለመውደድ እባክዎ ይግቡ",
      );
      openAuthModal();
      return;
    }
    try {
      const response = await fetch(
        `/api/books/${bookSlug}/chapters/${currentChapterId}/like`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
        },
      );
      if (response.status === 401) {
        isLoggedIn = false;
        renderUserProgressContainer();
        openAuthModal();
        return;
      }
      if (!response.ok) throw new Error("Failed to toggle like");
      const data = await response.json();
      likesCountEl.textContent = data.likes;
      likeBtn.classList.toggle("liked", Boolean(data.liked));
      const activeChapter = readerChapters.querySelector(
        '.reader-chapter[data-chapter-id="' + currentChapterId + '"]',
      );
      if (activeChapter) {
        activeChapter.dataset.likes = String(data.likes);
        activeChapter.dataset.liked = String(Boolean(data.liked));
      }
      showToast(
        data.liked
          ? currentLang === "en"
            ? "Liked!"
            : "ወድደውታል!"
          : currentLang === "en"
            ? "Like removed"
            : "ምርጫዎን ሰርዘዋል",
      );
    } catch (error) {
      showToast(
        currentLang === "en" ? "Failed to update like" : "ምርጫ ማዘመን አልተቻለም",
      );
    }
  });

  if (backgroundMusicBtn && backgroundMusicPlayer) {
    backgroundMusicBtn.addEventListener("click", toggleBackgroundMusic);
    backgroundMusicPlayer.addEventListener("ended", () => {
      isBackgroundMusicPlaying = false;
      updateBackgroundMusicUI();
    });
  }

  async function toggleBackgroundMusic() {
    if (!backgroundMusicBtn || !backgroundMusicPlayer) return;
    if (isBackgroundMusicPlaying) {
      backgroundMusicPlayer.pause();
      backgroundMusicPlayer.currentTime = 0;
      isBackgroundMusicPlaying = false;
      updateBackgroundMusicUI();
      return;
    }
    isLoadingBackgroundMusic = true;
    updateBackgroundMusicUI();
    try {
      const response = await fetch("/api/reader/background-music", {
        signal: AbortSignal.timeout(10000),
      });
      if (!response.ok) {
        const errorData = await response.json();
        if (!errorData || typeof errorData.error !== "string")
          throw new Error(
            `Background music request failed with status ${response.status}.`,
          );
        throw new Error(errorData.error);
      }
      const data = await response.json();
      if (
        !data ||
        typeof data.url !== "string" ||
        data.url.trim() === "" ||
        data.url.length > 2048
      ) {
        throw new Error(
          "Background music response must include a non-empty url no longer than 2048 characters.",
        );
      }
      const musicUrl = new URL(data.url, window.location.origin);
      if (musicUrl.protocol !== "http:" && musicUrl.protocol !== "https:") {
        throw new Error("Background music url must use HTTP or HTTPS.");
      }
      backgroundMusicPlayer.src = musicUrl.href;
      backgroundMusicPlayer.loop = true;
      backgroundMusicPlayer.volume = 0.12;
      await backgroundMusicPlayer.play();
      isBackgroundMusicPlaying = true;
    } catch (error) {
      console.error("Background music playback failed.", error);
      backgroundMusicPlayer.pause();
      backgroundMusicPlayer.removeAttribute("src");
      backgroundMusicPlayer.load();
      isBackgroundMusicPlaying = false;
      const message =
        currentLang === "en"
          ? "Background music could not be played."
          : "የጀርባ ሙዚቃውን ማጫወት አልተቻለም።";
      showToast(
        error instanceof Error ? `${message} ${error.message}` : message,
      );
    } finally {
      isLoadingBackgroundMusic = false;
      updateBackgroundMusicUI();
    }
  }

  // --- Share ---
  shareBtn.addEventListener("click", () => {
    const shareUrl = `${window.location.origin}/books/${bookSlug}/read?chapter=${currentChapterId}`;
    const activeBookTitle = currentLang === "en" ? bookTitleEn : bookTitleAm;
    if (navigator.share) {
      navigator
        .share({
          title: pageTitle.textContent,
          text: `${activeBookTitle} - ${strings().label(currentChapterId)}`,
          url: shareUrl,
        })
        .catch(() => copyUrlToClipboard(shareUrl));
    } else {
      copyUrlToClipboard(shareUrl);
    }
  });

  function copyUrlToClipboard(url) {
    navigator.clipboard
      .writeText(url)
      .then(() => showToast("የማጋሪያ ሊንክ ተገልብጧል! (Link copied!)"))
      .catch(() => showToast("ሊንኩን መቅዳት አልተቻለም (Failed to copy)"));
  }

  // --- Reading Position & Scroll Completion ---
  function activeChapterCard() {
    return readerChapters.querySelector(
      '.reader-chapter[data-chapter-id="' + currentChapterId + '"]',
    );
  }

  function updateReadProgress() {
    if (!readerViewport || !readProgressFill) return;
    const chapter = activeChapterCard();
    if (!chapter) {
      readProgressFill.style.transform = "scaleX(0)";
      return;
    }
    const viewportRect = readerViewport.getBoundingClientRect();
    const chapterRect = chapter.getBoundingClientRect();
    const chapterTop =
      readerViewport.scrollTop + chapterRect.top - viewportRect.top;
    const scrollableHeight = chapterRect.height - readerViewport.clientHeight;
    const ratio =
      scrollableHeight > 0
        ? Math.min(
            1,
            Math.max(
              0,
              (readerViewport.scrollTop - chapterTop) / scrollableHeight,
            ),
          )
        : chapterRect.bottom <= viewportRect.bottom
          ? 1
          : 0;
    readProgressFill.style.transform = `scaleX(${ratio})`;
  }

  function updateActiveChapterFromScroll(allowTransitionOpen = false) {
    const cards = Array.from(
      readerChapters.querySelectorAll(".reader-chapter"),
    );
    if (!cards.length) return;
    const viewportRect = readerViewport.getBoundingClientRect();
    const activationLine =
      viewportRect.top + Math.min(readerViewport.clientHeight * 0.5, 360);
    let active = cards.find((chapter) => {
      const rect = chapter.getBoundingClientRect();
      return rect.top <= activationLine && rect.bottom > activationLine;
    });
    if (!active) {
      active = cards.reduce((nearest, chapter) => {
        const distance = Math.abs(
          chapter.getBoundingClientRect().top - activationLine,
        );
        return distance <
          Math.abs(nearest.getBoundingClientRect().top - activationLine)
          ? chapter
          : nearest;
      }, cards[0]);
    }
    const activeChapterId = Number(active.dataset.chapterId);
    if (activeChapterId === currentChapterId) return;

    const transition = readerChapters.querySelector(
      `.chapter-transition[data-from-chapter-id="${currentChapterId}"]`,
    );
    const chapterOrder = Array.from(sidebarLinks, (link) =>
      Number(link.dataset.id),
    );
    if (
      transition &&
      chapterOrder.indexOf(activeChapterId) >
        chapterOrder.indexOf(currentChapterId)
    ) {
      updateNextChapterTransition(allowTransitionOpen);
      return;
    }
    setActiveChapter(active, true);
  }

  function updateNextChapterTransition(allowOpen) {
    const transition = Array.from(
      readerChapters.querySelectorAll(".chapter-transition"),
    ).find(
      (item) => Number(item.dataset.fromChapterId) === currentChapterId,
    );
    if (!transition) return;

    const viewportRect = readerViewport.getBoundingClientRect();
    const transitionRect = transition.getBoundingClientRect();
    const travelDistance = Math.max(
      160,
      transitionRect.height + Math.min(96, readerViewport.clientHeight * 0.15),
    );
    const progress = Math.min(
      1,
      Math.max(0, (viewportRect.bottom - transitionRect.top) / travelDistance),
    );
    const ring = transition.querySelector(".chapter-transition-progress");
    ring.style.setProperty("--transition-progress", `${progress * 360}deg`);

    const nextChapterId = Number(transition.dataset.nextChapterId);
    if (
      !allowOpen ||
      progress < 1 ||
      failedTransitionFromChapterId === currentChapterId ||
      transitionTargetChapterId === nextChapterId
    )
      return;

    transitionTargetChapterId = nextChapterId;
    loadChapter(nextChapterId, true);
  }

  if (readerViewport) {
    let scrollUpdatePending = false;
    readerViewport.addEventListener(
      "scroll",
      () => {
        if (scrollUpdatePending) return;
        scrollUpdatePending = true;
        window.requestAnimationFrame(() => {
          scrollUpdatePending = false;
          const currentScrollTop = readerViewport.scrollTop;
          const scrollingUp = currentScrollTop < lastReaderScrollTop;
          lastReaderScrollTop = currentScrollTop;
          updateNextChapterTransition(!scrollingUp);
          const chapterBeforeScroll = activeChapterCard();
          const viewportBottom = readerViewport.getBoundingClientRect().bottom;
          if (
            chapterBeforeScroll &&
            chapterBeforeScroll.dataset.hasBody === "true" &&
            chapterBeforeScroll.dataset.languageMissing !== "true" &&
            chapterBeforeScroll.getBoundingClientRect().bottom <=
              viewportBottom + 40
          ) {
            completeCurrentChapter(Number(chapterBeforeScroll.dataset.chapterId));
          }
          updateActiveChapterFromScroll(!scrollingUp);
          updateReadProgress();
          const chapter = activeChapterCard();
          if (
            chapter &&
            chapter.dataset.hasBody === "true" &&
            chapter.dataset.languageMissing !== "true" &&
            chapter.getBoundingClientRect().bottom <= viewportBottom + 40
          ) {
            completeCurrentChapter(currentChapterId);
          }
          if (scrollingUp) prependPreviousChapter();
          appendNextChapters();
        });
      },
      { passive: true },
    );
  }

  async function completeCurrentChapter(chapterId) {
    if (completedChapters.has(chapterId) || completionAttempts.has(chapterId))
      return;
    completionAttempts.add(chapterId);
    try {
      if (isLoggedIn) {
        const response = await fetch(
          `/api/books/${bookSlug}/progress/complete`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              chapter_id: chapterId,
            }),
            signal: AbortSignal.timeout(10000),
          },
        );
        if (!response.ok)
          throw new Error(
            `Progress sync failed with status ${response.status}.`,
          );
      }
      completedChapters.add(chapterId);
      const sidebarLink = document.getElementById(`sidebar-law-${chapterId}`);
      if (sidebarLink) sidebarLink.classList.add("completed");
      updateProgressUI();
      updatePager();
      const itemLabel = strings().label(chapterId);
      showToast(
        currentLang === "en"
          ? `${itemLabel} completed!`
          : `${itemLabel} ተጠናቋል!`,
      );
    } catch (error) {
      showToast(
        currentLang === "en"
          ? "Unable to save reading progress."
          : "የንባብ እድገትን ማስቀመጥ አልተቻለም።",
      );
      throw error;
    }
  }

  function updateProgressUI() {
    const fillEl = document.getElementById("progress-bar-fill");
    const trackEl = document.getElementById("progress-bar-track");
    const percentEl = document.getElementById("progress-percentage-text");
    const countEl = document.getElementById("progress-chapter-count");
    if (!fillEl || !percentEl || !countEl) return;
    const completedCount = completedChapters.size;
    const percent =
      TOTAL_CHAPTERS > 0
        ? Math.min(100, Math.round((completedCount / TOTAL_CHAPTERS) * 100))
        : 0;
    fillEl.style.width = `${percent}%`;
    percentEl.textContent = `${percent}%`;
    countEl.textContent =
      currentLang === "en"
        ? `${completedCount} of ${TOTAL_CHAPTERS} chapters`
        : `${completedCount}/${TOTAL_CHAPTERS} ምዕራፍ`;
    if (trackEl) {
      trackEl.setAttribute("aria-valuenow", String(completedCount));
      trackEl.setAttribute(
        "aria-valuetext",
        currentLang === "en"
          ? `${completedCount} of ${TOTAL_CHAPTERS} chapters, ${percent}% complete`
          : `${TOTAL_CHAPTERS} ምዕራፎች ውስጥ ${completedCount}, ${percent}% ተጠናቋል`,
      );
    }
  }

  function syncSidebarCompletion() {
    document.querySelectorAll(".sidebar-link").forEach((link) => {
      const linkId = parseInt(link.getAttribute("data-id"), 10);
      link.classList.toggle("completed", completedChapters.has(linkId));
    });
    updatePager();
  }

  // --- Auth Modal ---
  const authModal = document.getElementById("auth-modal");
  const loginForm = document.getElementById("login-form");
  const registerForm = document.getElementById("register-form");
  const tabLoginBtn = document.getElementById("tab-login-btn");
  const tabRegisterBtn = document.getElementById("tab-register-btn");
  const closeModalBtn = document.getElementById("close-modal-btn");
  let lastFocusedBeforeModal = null;

  function openAuthModal() {
    if (!authModal) return;
    lastFocusedBeforeModal = document.activeElement;
    authModal.style.display = "flex";
    requestAnimationFrame(() => authModal.classList.add("show"));
    switchAuthTab("login");
    setTimeout(() => {
      const first = document.getElementById("login-username");
      if (first) first.focus();
    }, 60);
  }

  function closeAuthModal() {
    if (!authModal) return;
    authModal.classList.remove("show");
    setTimeout(() => {
      authModal.style.display = "none";
    }, 300);
    if (
      lastFocusedBeforeModal &&
      typeof lastFocusedBeforeModal.focus === "function"
    ) {
      lastFocusedBeforeModal.focus();
    }
  }

  function switchAuthTab(tab) {
    if (!tabLoginBtn || !tabRegisterBtn || !loginForm || !registerForm) return;
    const isLogin = tab === "login";
    tabLoginBtn.classList.toggle("active", isLogin);
    tabRegisterBtn.classList.toggle("active", !isLogin);
    loginForm.classList.toggle("active", isLogin);
    registerForm.classList.toggle("active", !isLogin);
    const err = document.getElementById(
      isLogin ? "login-error-msg" : "register-error-msg",
    );
    if (err) err.style.display = "none";
  }

  if (tabLoginBtn && tabRegisterBtn) {
    tabLoginBtn.addEventListener("click", () => switchAuthTab("login"));
    tabRegisterBtn.addEventListener("click", () => {
      switchAuthTab("register");
      const first = document.getElementById("register-username");
      if (first) first.focus();
    });
  }
  if (closeModalBtn) closeModalBtn.addEventListener("click", closeAuthModal);
  if (authModal) {
    authModal.addEventListener("click", (e) => {
      if (e.target === authModal) closeAuthModal();
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && authModal.classList.contains("show"))
        closeAuthModal();
    });
  }

  function setFormBusy(form, busy) {
    const btn = form.querySelector('[type="submit"]');
    if (btn) btn.disabled = busy;
  }

  if (loginForm) {
    loginForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const usernameInput = document.getElementById("login-username").value;
      const passwordInput = document.getElementById("login-password").value;
      const errorMsgEl = document.getElementById("login-error-msg");
      errorMsgEl.style.display = "none";
      setFormBusy(loginForm, true);
      try {
        const response = await fetch("/api/auth/login", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            username: usernameInput,
            password: passwordInput,
          }),
        });
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || "Login failed.");
        isLoggedIn = true;
        username = data.username;
        const progressResponse = await fetch(`/api/books/${bookSlug}/progress`);
        if (progressResponse.ok) {
          const progressData = await progressResponse.json();
          completedChapters = new Set(progressData.completed_chapters || []);
        }
        renderUserProgressContainer();
        refreshCurrentLawLikes();
        closeAuthModal();
        showToast("በስኬት ገብተዋል! (Logged in successfully!)");
        loginForm.reset();
      } catch (error) {
        errorMsgEl.textContent = error.message;
        errorMsgEl.style.display = "block";
      } finally {
        setFormBusy(loginForm, false);
      }
    });
  }

  if (registerForm) {
    registerForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const usernameInput = document.getElementById("register-username").value;
      const passwordInput = document.getElementById("register-password").value;
      const errorMsgEl = document.getElementById("register-error-msg");
      errorMsgEl.style.display = "none";
      setFormBusy(registerForm, true);
      try {
        const response = await fetch("/api/auth/register", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            username: usernameInput,
            password: passwordInput,
          }),
        });
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || "Registration failed.");
        isLoggedIn = true;
        username = data.username;
        completedChapters = new Set();
        renderUserProgressContainer();
        refreshCurrentLawLikes();
        closeAuthModal();
        showToast("አካውንትዎ በስኬት ተፈጥሯል! (Account created!)");
        registerForm.reset();
      } catch (error) {
        errorMsgEl.textContent = error.message;
        errorMsgEl.style.display = "block";
      } finally {
        setFormBusy(registerForm, false);
      }
    });
  }

  async function refreshCurrentLawLikes() {
    try {
      const response = await fetch(
        `/api/books/${bookSlug}/chapters/${currentChapterId}?lang=${currentLang}`,
      );
      if (response.ok) {
        const data = await response.json();
        likesCountEl.textContent = data.likes;
        likeBtn.classList.toggle("liked", Boolean(data.liked));
      }
    } catch (_) {}
  }

  async function handleLogout() {
    try {
      await fetch("/api/auth/logout", { method: "POST" });
      isLoggedIn = false;
      username = "";
      completedChapters = new Set();
      likeBtn.classList.remove("liked");
      renderUserProgressContainer();
      showToast("ወጥተዋል! (Logged out)");
    } catch (_) {
      showToast("መውጣት አልተቻለም (Failed to log out)");
    }
  }

  function renderUserProgressContainer() {
    const container = document.getElementById("user-progress-container");
    if (!container) return;
    container.setAttribute(
      "data-completed",
      JSON.stringify([...completedChapters]),
    );

    if (isLoggedIn) {
      container.setAttribute("data-logged-in", "true");
      const safeName = escapeHtml(username);
      const initials = escapeHtml(Array.from(username.trim())[0] || "N");
      const welcomeText = currentLang === "en" ? "Welcome back" : "እንኳን ደህና መጡ";
      const logoutText = currentLang === "en" ? "Log out" : "ውጣ";
      const progressLabel =
        currentLang === "en" ? "Reading progress" : "የንባብ እድገት";
      const chapterCount =
        currentLang === "en"
          ? `${completedChapters.size} of ${TOTAL_CHAPTERS} chapters`
          : `${completedChapters.size}/${TOTAL_CHAPTERS} ምዕራፍ`;
      const progressAriaLabel =
        currentLang === "en" ? "Reading progress" : "የንባብ እድገት";
      container.innerHTML = `
        <div class="account-card account-card--signed-in">
          <div class="account-profile">
            <span class="account-avatar" aria-hidden="true">${initials}</span>
            <div class="user-welcome">
              <span class="account-eyebrow" data-reader-am="እንኳን ደህና መጡ" data-reader-en="Welcome back">${welcomeText}</span>
              <strong id="logged-username">${safeName}</strong>
            </div>
            <button type="button" class="logout-link-btn" id="logout-btn" data-reader-am="ውጣ" data-reader-en="Log out">${logoutText}</button>
          </div>
          <div class="progress-bar-wrapper">
            <div class="progress-copy">
              <span class="progress-label" data-reader-am="የንባብ እድገት" data-reader-en="Reading progress">${progressLabel}</span>
              <div class="progress-reading">
                <strong class="progress-percentage-text" id="progress-percentage-text">0%</strong>
                <span class="progress-chapter-count" id="progress-chapter-count">${chapterCount}</span>
              </div>
            </div>
            <div class="progress-bar-tube" id="progress-bar-track" role="progressbar" aria-label="${progressAriaLabel}" aria-valuemin="0" aria-valuemax="${TOTAL_CHAPTERS}" aria-valuenow="${completedChapters.size}">
              <div class="progress-bar-fill" id="progress-bar-fill" style="width: 0%;"></div>
            </div>
          </div>
        </div>
      `;
      document
        .getElementById("logout-btn")
        .addEventListener("click", handleLogout);
      updateProgressUI();
    } else {
      container.setAttribute("data-logged-in", "false");
      if (isDbAvailable) {
        const heading =
          currentLang === "en" ? "Keep your place" : "የንባብ ቦታዎን ያስቀምጡ";
        const description =
          currentLang === "en"
            ? "Sign in to save your reading progress across devices."
            : "የንባብ እድገትዎን በመሣሪያዎች ሁሉ ለማስቀመጥ ይግቡ።";
        const loginText = currentLang === "en" ? "Sign in" : "ይግቡ";
        container.innerHTML = `
          <div class="account-card account-card--anonymous anon-progress-info">
            <div class="login-prompt-copy">
              <strong data-reader-am="የንባብ ቦታዎን ያስቀምጡ" data-reader-en="Keep your place">${heading}</strong>
              <span data-reader-am="የንባብ እድገትዎን በመሣሪያዎች ሁሉ ለማስቀመጥ ይግቡ።" data-reader-en="Sign in to save your reading progress across devices.">${description}</span>
            </div>
            <button type="button" class="login-link-btn" id="open-login-btn" data-reader-am="ይግቡ" data-reader-en="Sign in">${loginText}</button>
          </div>`;
        document
          .getElementById("open-login-btn")
          .addEventListener("click", (e) => {
            e.stopPropagation();
            if (window.innerWidth < 768) closeMobileSidebar();
            openAuthModal();
          });
      } else {
        const offlineText =
          currentLang === "en"
            ? "Progress saving is temporarily unavailable"
            : "የእድገት አገልግሎት ለጊዜው አይገኝም";
        container.innerHTML = `<div class="account-card account-card--offline anon-progress-info db-offline-msg"><span class="db-offline-badge" data-reader-am="የእድገት አገልግሎት ለጊዜው አይገኝም" data-reader-en="Progress saving is temporarily unavailable">${offlineText}</span></div>`;
      }
    }
    syncSidebarCompletion();
  }

  updateProgressUI();
  syncSidebarCompletion();

  let toastTimeout;
  function showToast(message) {
    clearTimeout(toastTimeout);
    toast.textContent = message;
    toast.classList.add("show");
    toastTimeout = setTimeout(() => toast.classList.remove("show"), 3500);
  }

  const initialChapter = readerChapters.querySelector(".reader-chapter");
  if (
    initialChapter &&
    readerViewport.dataset.renderedLanguage === currentLang
  ) {
    currentChapterId = Number(initialChapter.dataset.chapterId);
    prependPreviousChapter();
    if (window.requestIdleCallback) {
      window.requestIdleCallback(() => appendNextChapters(), { timeout: 1200 });
    } else {
      window.setTimeout(() => appendNextChapters(), 250);
    }
  } else {
    loadChapter(currentChapterId, false);
  }
});
