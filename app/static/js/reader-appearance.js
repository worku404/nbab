const FONT_SIZES = [0.98, 1.06, 1.14, 1.24, 1.36];
const DEFAULTS = { font: "serif", focus: "off" };
const SETTINGS = {
  font: { key: "nebab_reader_font_family", attribute: "readerFont", values: ["serif", "sans", "editorial", "humanist"] },
  focus: { key: "nebab_reader_focus_mode", attribute: "readerFocus", values: ["off", "on"], requiresPro: true },
};

const COPY = {
  en: {
    settings: "Reading controls", title: "Make reading yours", pageTab: "Page", fontsTab: "Fonts", sizeTab: "Size",
    light: "Linen", dark: "Ink", twilight: "Twilight", aurora: "Aurora", ember: "Ember", camellia: "Camellia", midnight: "Midnight",
    previewKicker: "Chapter 1", previewHeading: "The Quiet Hour", previewBody: "Words settle on the page, clear and unhurried.",
    paper: "Page theme", focus: "Focus mode", turnOn: "Turn on", turnOff: "Turn off", font: "Typeface",
    serif: "Serif", sans: "Sans-serif", editorial: "Editorial", humanist: "Humanist",
    serifPreview: "Traditional book lettering", sansPreview: "Clean, modern lettering · Pro",
    editorialPreview: "Modern e-reader serif · Pro", humanistPreview: "Warm reading sans · Pro",
    textSize: "Text size", reset: "Reset reading controls", close: "Close reading controls",
  },
  am: {
    settings: "የንባብ ቅንብሮች", title: "ንባብዎን ያስተካክሉ", pageTab: "ገጽ", fontsTab: "ፊደል", sizeTab: "መጠን",
    light: "ሊነን", dark: "ቀለም", twilight: "ትዋላይት", aurora: "አውሮራ", ember: "እምበር", camellia: "ካሜሊያ", midnight: "ሚድናይት",
    previewKicker: "ምዕራፍ 1", previewHeading: "ጸጥታ የሰፈነበት ንባብ", previewBody: "ቃላት በገጹ ላይ በግልጽ እና በእርጋታ ይቀመጣሉ።",
    paper: "የገጽ ገጽታ", focus: "የትኩረት ሁኔታ", turnOn: "አብራ", turnOff: "አጥፋ", font: "የፊደል ቅርጽ",
    serif: "ሰሪፍ", sans: "ሳንስ-ሰሪፍ", editorial: "መጽሐፋዊ", humanist: "ሂውማኒስት",
    serifPreview: "ባህላዊ የመጽሐፍ ፊደል", sansPreview: "ንጹሕ ዘመናዊ ፊደል · Pro",
    editorialPreview: "ዘመናዊ የመጽሐፍ ሰሪፍ · Pro", humanistPreview: "ግልጽ የንባብ ፊደል · Pro",
    textSize: "የጽሑፍ መጠን", reset: "ቅንብሮችን መልስ", close: "ዝጋ",
  },
};

let initialized = false;
let proEnabled = false;
let proRedirectStarted = false;
let activePanel = "page";
let fontSizeIndex = 2;
const values = { ...DEFAULTS };

function text(key, requestedLanguage = document.documentElement.lang) {
  const language = requestedLanguage === "en" ? "en" : "am";
  return COPY[language][key] || COPY.en[key] || key;
}

function translate(root, language = document.documentElement.lang) {
  root.querySelectorAll("[data-appearance-i18n]").forEach((element) => {
    element.textContent = text(element.dataset.appearanceI18n, language);
  });
  root.querySelectorAll("[data-appearance-i18n-aria]").forEach((element) => {
    element.setAttribute("aria-label", text(element.dataset.appearanceI18nAria, language));
  });
  root.querySelectorAll("[data-appearance-i18n-title]").forEach((element) => {
    element.setAttribute("title", text(element.dataset.appearanceI18nTitle, language));
  });
  const focus = root.querySelector('[data-appearance-setting="focus"]');
  if (focus) focus.textContent = text(values.focus === "on" ? "turnOff" : "turnOn", language);
}

function persist(key, value) {
  try { localStorage.setItem(key, value); } catch (_) {}
}

function redirectToPro() {
  if (typeof window.openNebabProModal === "function") {
    close();
    window.openNebabProModal();
    return;
  }
  if (proRedirectStarted) return;
  proRedirectStarted = true;
  window.location.assign("/pro");
}

function setFontSize(index) {
  if (!Number.isInteger(index) || index < 0 || index >= FONT_SIZES.length) return;
  if (!proEnabled && index !== 2) return;
  fontSizeIndex = index;
  document.documentElement.style.setProperty("--reader-font-size", `${FONT_SIZES[index]}rem`);
  persist("nebab_reader_font_size", `${FONT_SIZES[index]}rem`);
  syncControls();
}

function setSetting(name, value) {
  const setting = SETTINGS[name];
  if (!setting || !setting.values.includes(value)) return;
  if ((setting.requiresPro && !proEnabled) || (name === "font" && value !== "serif" && !proEnabled)) return redirectToPro();
  values[name] = value;
  document.documentElement.dataset[setting.attribute] = value;
  if (name === "focus" && value === "on") {
    document.querySelector(".app-container")?.classList.remove("sidebar-open");
    document.getElementById("reader-more-menu")?.classList.add("hidden");
    document.getElementById("reader-more-toggle")?.setAttribute("aria-expanded", "false");
    close();
  }
  persist(setting.key, value);
  syncControls();
}

function syncControls() {
  const popover = document.getElementById("appearance-popover");
  if (!popover) return;
  const domFocus = document.documentElement.dataset.readerFocus;
  if (domFocus === "on" || domFocus === "off") values.focus = domFocus;
  popover.querySelectorAll("[data-appearance-setting]").forEach((button) => {
    const selected = values[button.dataset.appearanceSetting] === button.dataset.value;
    button.classList.toggle("active", selected);
    button.setAttribute("aria-pressed", selected ? "true" : "false");
  });
  const focus = popover.querySelector('[data-appearance-setting="focus"]');
  if (focus) focus.textContent = text(values.focus === "on" ? "turnOff" : "turnOn");
  const slider = popover.querySelector("#appearance-size-slider");
  const output = popover.querySelector("#appearance-size-output");
  if (slider) {
    slider.value = String(fontSizeIndex);
    slider.style.setProperty("--size-progress", `${fontSizeIndex * 25}%`);
  }
  if (output) output.value = `${Math.round((FONT_SIZES[fontSizeIndex] / FONT_SIZES[2]) * 100)}%`;
  const sample = popover.querySelector(".appearance-size-readout .size-preview");
  if (sample) sample.style.fontSize = `${1.5 * (FONT_SIZES[fontSizeIndex] / FONT_SIZES[2])}rem`;
  const theme = document.documentElement.dataset.theme || "light";
  popover.querySelectorAll("[data-set-theme]").forEach((button) => {
    const selected = button.dataset.setTheme === theme;
    button.classList.toggle("active", selected);
    button.setAttribute("aria-pressed", selected ? "true" : "false");
  });
}

function selectPanel(name, focus = false) {
  activePanel = name;
  const popover = document.getElementById("appearance-popover");
  popover.querySelectorAll("[data-appearance-tab]").forEach((tab) => {
    const selected = tab.dataset.appearanceTab === name;
    tab.setAttribute("aria-selected", selected ? "true" : "false");
    tab.tabIndex = selected ? 0 : -1;
  });
  popover.querySelectorAll("[data-appearance-panel]").forEach((panel) => {
    panel.hidden = panel.dataset.appearancePanel !== name;
  });
  if (focus) popover.querySelector(`[data-appearance-tab="${name}"]`)?.focus();
}

function close() {
  const popover = document.getElementById("appearance-popover");
  const toggle = document.getElementById("appearance-toggle");
  popover.classList.add("hidden");
  toggle?.setAttribute("aria-expanded", "false");
}

function initialize() {
  if (initialized) return;
  const popover = document.getElementById("appearance-popover");
  const template = document.getElementById("reader-controls-template");
  if (!popover || !template) throw new Error("Reader controls template is missing.");
  initialized = true;
  proEnabled = document.body.dataset.readerAppearancePro === "true";
  popover.replaceChildren(template.content.cloneNode(true));

  for (const [name, setting] of Object.entries(SETTINGS)) {
    let saved = null;
    try { saved = localStorage.getItem(setting.key); } catch (_) {}
    values[name] = (proEnabled || !setting.requiresPro) && setting.values.includes(saved)
      ? saved
      : DEFAULTS[name];
    document.documentElement.dataset[setting.attribute] = values[name];
  }
  if (proEnabled) {
    let savedSize = null;
    try { savedSize = localStorage.getItem("nebab_reader_font_size"); } catch (_) {}
    const parsed = Number.parseFloat(savedSize || "");
    const index = FONT_SIZES.findIndex((size) => Math.abs(size - parsed) < 0.001);
    fontSizeIndex = index < 0 ? 2 : index;
  } else {
    fontSizeIndex = 2;
    document.documentElement.style.setProperty("--reader-font-size", `${FONT_SIZES[2]}rem`);
  }

  popover.addEventListener("click", (event) => {
    const target = event.target instanceof Element ? event.target : null;
    const button = target?.closest("button");
    if (!button) return;
    if (button.hasAttribute("data-appearance-close")) return close();
    if (button.dataset.appearanceTab) return selectPanel(button.dataset.appearanceTab);
    if (button.hasAttribute("data-pro-required") && !proEnabled) return redirectToPro();
    if (button.dataset.appearanceSetting) {
      const { appearanceSetting, value } = button.dataset;
      if (appearanceSetting === "focus") return setSetting("focus", values.focus === "on" ? "off" : "on");
      return setSetting(appearanceSetting, value);
    }
    if (button.id === "appearance-reset") {
      for (const [name, value] of Object.entries(DEFAULTS)) {
        if (!SETTINGS[name].requiresPro || proEnabled) setSetting(name, value);
      }
      window.ReaderThemeManager?.reset();
      setFontSize(2);
      selectPanel("page");
    }
  });
  popover.querySelector("#appearance-size-slider")?.addEventListener("input", (event) => {
    const index = Number(event.currentTarget.value);
    if (!proEnabled && index !== 2) {
      event.currentTarget.value = "2";
      syncControls();
      return redirectToPro();
    }
    setFontSize(index);
  });
  popover.addEventListener("keydown", (event) => {
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    const tabs = [...popover.querySelectorAll("[data-appearance-tab]")];
    const index = tabs.findIndex((tab) => tab.dataset.appearanceTab === activePanel);
    const direction = event.key === "ArrowRight" ? 1 : -1;
    selectPanel(tabs[(index + direction + tabs.length) % tabs.length].dataset.appearanceTab, true);
  });
  document.addEventListener("click", (event) => {
    if (!popover.classList.contains("hidden") && !event.target.closest("#appearance-wrap")) close();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !popover.classList.contains("hidden")) {
      close();
      document.getElementById("appearance-toggle")?.focus();
    }
  });
  window.addEventListener("nebab:reader-language-change", (event) => {
    translate(document, event.detail?.language);
  });
  translate(document);
  window.ReaderAppearance = { close, sync: syncControls };
}

export function open() {
  initialize();
  const popover = document.getElementById("appearance-popover");
  const toggle = document.getElementById("appearance-toggle");
  if (!popover.classList.contains("hidden")) {
    close();
    return;
  }
  selectPanel(activePanel);
  syncControls();
  translate(document);
  popover.classList.remove("hidden");
  toggle?.setAttribute("aria-expanded", "true");
  popover.querySelector(`[data-appearance-tab="${activePanel}"]`)?.focus();
}
