(() => {
  const script = document.currentScript;
  const root = document.documentElement;
  const cssBase =
    (script && script.dataset.themeCssBase) || "/static/css/themes";
  const version = (script && script.dataset.version) || "3.7.0";
  const themeFiles = {
    light: null,
    dark: "ink.css",
    twilight: "twilight.css",
    aurora: "aurora.css",
    ember: "ember.css",
    camellia: "camellia.css",
    midnight: "midnight.css",
  };
  const READER_THEME_STORAGE_KEY = "nebab_reader_theme";
  let activeThemeStylesheet = null;
  let activeTheme = "light";
  let requestRevision = 0;

  function systemPreferredTheme() {
    return window.matchMedia &&
      window.matchMedia("(prefers-color-scheme: dark)").matches
      ? "dark"
      : "light";
  }

  function readPreferredTheme() {
    try {
      const readerTheme = localStorage.getItem(READER_THEME_STORAGE_KEY);
      if (readerTheme === "system") return systemPreferredTheme();
      if (Object.prototype.hasOwnProperty.call(themeFiles, readerTheme) &&
          (isProTheme(readerTheme) === false || readerAppearanceProEnabled()))
        return readerTheme;

    } catch (_) {}
    return systemPreferredTheme();
  }

  function readerAppearanceProEnabled() {
    return document.querySelector('meta[name="reader-appearance-pro"]')?.content === "true";
  }

  function isProTheme(theme) {
    return !["light", "dark", "twilight"].includes(theme) &&
      Object.prototype.hasOwnProperty.call(themeFiles, theme);
  }

  function themeStylesheet(theme) {
    const link = document.createElement("link");
    link.rel = "stylesheet";
    link.dataset.readerThemeStylesheet = theme;
    link.href = `${cssBase.replace(/\/$/, "")}/${themeFiles[theme]}?v=${encodeURIComponent(version)}`;
    return link;
  }

  function syncThemeButtons(theme) {
    document.querySelectorAll("[data-set-theme]").forEach((button) => {
      const selected = button.dataset.setTheme === theme;
      button.classList.toggle("active", selected);
      button.setAttribute("aria-pressed", selected ? "true" : "false");
    });
  }

  function saveTheme(theme) {
    try {
      localStorage.setItem(READER_THEME_STORAGE_KEY, theme);
    } catch (_) {}
  }

  function setTheme(theme, persist = true) {
    if (!Object.prototype.hasOwnProperty.call(themeFiles, theme)) return;
    if (isProTheme(theme) && !readerAppearanceProEnabled()) return;
    const revision = ++requestRevision;

    if (theme === "light") {
      root.dataset.theme = theme;
      activeTheme = theme;
      if (activeThemeStylesheet) activeThemeStylesheet.remove();
      activeThemeStylesheet = null;
      if (persist) saveTheme(theme);
      syncThemeButtons(theme);
      return;
    }

    if (theme === activeTheme && activeThemeStylesheet) {
      if (persist) saveTheme(theme);
      syncThemeButtons(theme);
      return;
    }

    const nextStylesheet = themeStylesheet(theme);
    nextStylesheet.addEventListener("load", () => {
      if (revision !== requestRevision) {
        nextStylesheet.remove();
        return;
      }
      const previousStylesheet = activeThemeStylesheet;
      root.dataset.theme = theme;
      activeTheme = theme;
      activeThemeStylesheet = nextStylesheet;
      if (previousStylesheet && previousStylesheet !== nextStylesheet) {
        previousStylesheet.remove();
      }
      if (persist) saveTheme(theme);
      syncThemeButtons(theme);
    });
    nextStylesheet.addEventListener("error", () => {
      nextStylesheet.remove();
      if (revision === requestRevision) syncThemeButtons(activeTheme);
    });
    document.head.appendChild(nextStylesheet);
  }

  function resetTheme() {
    try {
      localStorage.setItem(READER_THEME_STORAGE_KEY, "system");
    } catch (_) {}
    setTheme(systemPreferredTheme(), false);
  }

  function bindThemeButtons() {
    document.addEventListener("click", (event) => {
      const button = event.target instanceof Element
        ? event.target.closest("[data-set-theme]")
        : null;
      if (!button) return;
      if (button.hasAttribute("data-pro-required") && !readerAppearanceProEnabled()) return;
      setTheme(button.dataset.setTheme);
    });
    syncThemeButtons(activeTheme);
  }

  activeTheme = readPreferredTheme();
  root.dataset.theme = activeTheme;
  if (themeFiles[activeTheme]) {
    activeThemeStylesheet = themeStylesheet(activeTheme);
    activeThemeStylesheet.addEventListener("error", () => {
      activeThemeStylesheet = null;
      activeTheme = "light";
      root.dataset.theme = "light";
    });
    document.head.appendChild(activeThemeStylesheet);
  }

  window.ReaderThemeManager = {
    reset: resetTheme,
    setTheme,
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", bindThemeButtons, {
      once: true,
    });
  } else {
    bindThemeButtons();
  }
})();
