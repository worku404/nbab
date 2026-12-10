(function () {
  "use strict";

  const stageOrder = [
    "upload",
    "startup",
    "toc",
    "extract",
    "prepare",
    "structure",
    "finalize",
  ];
  const stageCopy = {
    en: {
      upload: "PDF uploaded and queued",
      startup: "Background worker started",
      toc: "Find the contents list",
      extract: "Reading the full document",
      prepare: "Preparing the extracted text",
      structure: "Organizing the chapters",
      finalize: "Finishing the draft",
      complete: "Your draft is ready",
      failed: "This run stopped",
      queued: "Waiting for the worker",
      cancelling: "Cancellation requested",
      retryingJob: "Queueing retry…",
      cancelPending:
        "Cancellation requested. Waiting for the current OCR or AI operation to stop safely.",
      cancelComplete:
        "Processing has stopped. Saved progress can be retried, or upload the PDF again.",
      retryUnavailable:
        "The original PDF is no longer available. Upload it again to start a new job.",
      retrying: "Retrying this section",
      bisected: "Splitting dense section into smaller parts",
      tocDeferred:
        "No printed TOC found; chapters will be auto-detected from headings",
      apiRetry: "AI provider request retry",
      retryPass: "Recovery passed validation; continuing",
      attemptFail: "A response did not pass validation",
      boundaryDeferred: "Uncertain chapter split kept for review",
      stageDone: "Stage completed",
      chapterReady: "New chapter saved and ready to review",
      chunkDone: "Section saved; checkpoint updated",
      worker: "Background worker started",
      tocDone: "Contents list detected",
      extractDone: "Full-document extraction finished",
      prepareDone: "Text preparation finished",
      metadata: "Book details prepared",
      draft: "Draft created; chapters will appear as they are ready",
      completed: "Your book draft is ready",
      failedEvent: "Processing stopped",
      progress: "Pages extracted",
      chunk: "Text section",
      chapters: "chapters ready",
      retryOf: "attempt {attempt} of {max}",
      pageProgress: "{done} of {total} pages",
      chunkProgress: "Section {done} of {total}",
      apiProgress: "request {attempt} of up to {max}",
      apiFailed:
        "The AI provider could not complete this request after its retries",
      languageDetected: "Document language detected",
      failure_coverage: "Text coverage check",
      failure_boundary: "Chapter heading check",
      failure_chapter_assignment: "Chapter assignment check",
      failure_malformed_response: "Response format check",
      failure_max_tokens: "Chunk size split",
      failure_validation: "Content validation check",
      cancelled: "Processing cancelled",
    },
    am: {
      upload: "PDF ተሰቅሎ ወደ ሂደት ገብቷል",
      startup: "የጀርባ ስራ ማስኬጃው እየተዘጋጀ ነው",
      toc: "የይዘት ማውጫውን በመፈለግ ላይ",
      extract: "ሙሉ ሰነዱን በማንበብ ላይ",
      prepare: "የተወሰደውን ጽሑፍ በማዘጋጀት ላይ",
      structure: "ምዕራፎቹን በማደራጀት ላይ",
      finalize: "ረቂቁን በማጠናቀቅ ላይ",
      complete: "ረቂቁ ዝግጁ ነው",
      failed: "ይህ ሂደት ቆሟል",
      queued: "ስራ ማስኬጃውን በመጠበቅ ላይ",
      cancelling: "መሰረዝ ተጠይቋል",
      retryingJob: "እንደገና በመጀመር ላይ…",
      retrying: "ይህ ክፍል እንደገና በመሞከር ላይ",
      bisected: "ሰፊው ክፍል ለትክክለኛነት ወደ ሁለት ተከፍሏል",
      tocDeferred: "የይዘት ማውጫ አልተገኘም፤ ምዕራፎች ከርዕሶች በራስ-ሰር ይለያሉ",
      apiRetry: "AI ጥያቄ እንደገና በመላክ ላይ",
      retryPass: "የማስተካከያ ሙከራው ተሳክቷል፤ ሂደቱ ይቀጥላል",
      attemptFail: "ውጤቱ የማረጋገጫ ሂደቱን አላለፈም",
      boundaryDeferred: "ያልተረጋገጠ የምዕራፍ ድንበር ለግምገማ ተይዟል",
      stageDone: "ደረጃው ተጠናቋል",
      chapterReady: "አዲስ ምዕራፍ ተቀምጧል፤ ለግምገማ ዝግጁ ነው",
      chunkDone: "ክፍሉ ተቀምጧል፤ የመቀጠያ ምልክት ተዘምኗል",
      worker: "የጀርባ ስራ ማስኬጃው ተጀምሯል",
      tocDone: "የይዘት ማውጫ ተገኝቷል",
      extractDone: "ሙሉ ሰነዱ ተወስዷል",
      prepareDone: "የጽሑፍ ዝግጅት ተጠናቋል",
      metadata: "የመጽሐፉ መረጃ ተዘጋጅቷል",
      draft: "ረቂቅ ተፈጥሯል፤ ምዕራፎች ሲዘጋጁ ይታያሉ",
      completed: "የመጽሐፍ ረቂቅዎ ዝግጁ ነው",
      failedEvent: "ሂደቱ ቆሟል",
      progress: "የወጡ ገጾች",
      chunk: "የጽሑፍ ክፍል",
      chapters: "ዝግጁ ምዕራፎች",
      retryOf: "ሙከራ {attempt} / {max}",
      pageProgress: "{done} / {total} ገጾች",
      chunkProgress: "ክፍል {done} / {total}",
      apiProgress: "ጥያቄ {attempt} / {max}",
      apiFailed: "AI ጥያቄውን ከተደጋጋሚ ሙከራ በኋላ ማጠናቀቅ አልቻለም",
      languageDetected: "የሰነዱ ቋንቋ ተለይቷል",
      failure_coverage: "የጽሑፍ ሙሉነት ማረጋገጫ",
      failure_boundary: "የምዕራፍ ርዕስ ማረጋገጫ",
      failure_chapter_assignment: "የምዕራፍ መመደብ ማረጋገጫ",
      failure_malformed_response: "የምላሽ ቅርጽ ማረጋገጫ",
      failure_max_tokens: "ክፍሉን በትንሽ መክፈል",
      failure_validation: "የጽሑፍ ማረጋገጫ",
      cancelled: "ሂደቱ ተሰርዟል",
    },
  };

  function init() {
    const tracker = document.getElementById("job-tracker");
    if (!tracker) return;
    const jobId = tracker.dataset.jobId;
    const nodes = Object.fromEntries(
      [
        "job-status-pill",
        "job-progress-pct",
        "job-progress-fill",
        "job-progress-track",
        "job-current-stage",
        "job-current-title",
        "job-current-description",
        "job-live-message",
        "job-page-count",
        "job-page-ring",
        "job-page-ring-value",
        "job-chapter-count",
        "job-chunk-count",
        "job-file-size",
        "job-next-title",
        "job-next-description",
        "job-error",
        "job-error-message",
        "job-error-detail",
        "job-error-title",
        "job-retry-btn",
        "job-cancel-btn",
        "job-edit-button",
        "job-read-button",
        "job-action-message",
        "job-chapter-panel",
        "job-preview-button",
        "job-preview-link",
        "job-event-list",
        "job-event-count",
        "job-toc-preview",
        "job-toc-count",
        "job-toc-list",
        "job-extract-counter",
        "job-prepare-counter",
        "job-structure-counter",
        "job-pulse-label",
        "job-mobile-step-mirror",
        "job-toc-toggle",
        "job-sync-label",
        "job-heading-buttons",
        "job-ready-heading",
        "job-ready-empty",
        "job-ready-list",
        "job-upload-another",
        "job-process-error",
        "job-subprocess-summary",
        "job-live-work-list",
        "job-subprocess-list",
        "job-subprocess-panel",
      ].map((id) => [id, document.getElementById(id)]),
    );
    const fileNameNode = document.querySelector(".job-file-name");
    let eventCursor = 0;
    let timer = null;
    let status = tracker.dataset.jobStatus || "queued";
    let progress = Number(tracker.dataset.progress || 0);
    let pageTotal = Number(tracker.dataset.pageCount || 0);
    let pagesDone = 0;
    let chunkTotal = 0;
    let chunksDone = 0;
    let currentChunk = 0;
    let currentAttempt = 0;
    let maxAttempt = 0;
    let readyChapters = Number(tracker.dataset.readyChapters || 0);
    let lastStage = "startup";
    let cancellationPending = false;
    let cancellationRequestInFlight = false;
    let cancellationConfirmed = false;
    let retryPending = false;
    let stepTimerInterval = null;
    const eventIds = new Set();
    const activeChunkRows = new Map();
    const language = () =>
      document.documentElement.lang === "am" ? "am" : "en";
    const tr = (key, params) => {
      const pack = stageCopy[language()] || stageCopy.en;
      let value = pack[key] || stageCopy.en[key] || key;
      if (Array.isArray(value)) value = value[0];
      if (params)
        Object.keys(params).forEach((name) => {
          value = value.replace("{" + name + "}", params[name]);
        });
      return value;
    };
    const stageNames = {
      upload: ["PDF uploaded", "PDF ተሰቅሏል"],
      startup: ["Starting", "በመጀመር ላይ"],
      toc: ["Contents list", "የይዘት ማውጫ"],
      extract: ["Full extraction", "ሙሉ ሰነድ ማውጣት"],
      prepare: ["Text preparation", "የጽሑፍ ዝግጅት"],
      structure: ["Chapter structuring", "ምዕራፍ ማደራጀት"],
      finalize: ["Final review", "የመጨረሻ ግምገማ"],
    };
    const copyMobileSteps = () => {
      const source = document.getElementById("job-step-list");
      if (!source || !nodes["job-mobile-step-mirror"]) return;
      const clone = source.cloneNode(true);
      clone.removeAttribute("id");
      clone
        .querySelectorAll("[id]")
        .forEach((node) => node.removeAttribute("id"));
      nodes["job-mobile-step-mirror"].replaceChildren(clone);
    };
    copyMobileSteps();
    if (nodes["job-heading-buttons"])
      nodes["job-heading-buttons"].append(
        nodes["job-retry-btn"],
        nodes["job-cancel-btn"],
      );
    if (nodes["job-process-error"])
      nodes["job-process-error"].append(nodes["job-error"]);

    const formatBytes = (value) => {
      const bytes = Number(value || 0);
      return bytes >= 1048576
        ? (bytes / 1048576).toFixed(2) + " MB"
        : Math.max(1, Math.round(bytes / 1024)) + " KB";
    };
    nodes["job-file-size"].textContent = formatBytes(tracker.dataset.fileSize);
    if (fileNameNode) fileNameNode.textContent = "PDF document";

    function setProgress(value) {
      progress = Math.max(0, Math.min(100, Number(value || 0)));
      nodes["job-progress-pct"].textContent = Math.round(progress) + "%";
      nodes["job-progress-fill"].style.width = progress + "%";
      nodes["job-progress-track"].setAttribute(
        "aria-valuenow",
        String(Math.round(progress)),
      );
    }
    function setSubprogress(summary) {
      nodes["job-subprocess-summary"].textContent = summary;
    }
    function setStatus(nextStatus) {
      status = nextStatus || status;
      nodes["job-status-pill"].dataset.status = status;
      nodes["job-subprocess-panel"].dataset.state = [
        "uploading",
        "extracting",
        "formatting",
      ].includes(status)
        ? "active"
        : status;
      const statusLabels = {
        cancelling: ["Cancelling…", "በመሰረዝ ላይ…"],
        retrying: ["Retrying…", "እንደገና በመሞከር ላይ…"],
        uploading: ["Uploading", "በመስቀል ላይ"],
        queued: ["Queued", "ተሰልፏል"],
        extracting: ["Extracting", "በማውጣት ላይ"],
        formatting: ["Structuring", "በማደራጀት ላይ"],
        completed: ["Ready", "ዝግጁ"],
        failed: ["Stopped", "ቆሟል"],
        cancelled: ["Cancelled", "ተሰርዟል"],
      };
      nodes["job-status-pill"].textContent = (statusLabels[status] || [
        status,
        status,
      ])[language() === "am" ? 1 : 0];
      if (status === "cancelling") {
        const cancelButton = nodes["job-cancel-btn"];
        cancelButton.disabled = cancellationRequestInFlight;
        cancelButton.textContent = cancellationRequestInFlight
          ? "Cancelling…"
          : "Try cancel again";
        cancelButton.classList.toggle(
          "is-pending",
          cancellationRequestInFlight,
        );
        if (cancellationRequestInFlight)
          cancelButton.setAttribute("aria-busy", "true");
        else cancelButton.removeAttribute("aria-busy");
      }
      nodes["job-cancel-btn"].classList.toggle(
        "hidden",
        ![
          "queued",
          "uploading",
          "extracting",
          "formatting",
          "cancelling",
        ].includes(status),
      );
      nodes["job-retry-btn"].classList.toggle(
        "hidden",
        cancellationPending ||
          !["failed", "cancelled", "retrying"].includes(status),
      );
    }
    function setStage(stage, fallback) {
      if (!stageOrder.includes(stage)) return;
      lastStage = stage;
      const index = stageOrder.indexOf(stage);
      const title = stageNames[stage]
        ? stageNames[stage][language() === "am" ? 1 : 0]
        : fallback || stage;
      const descriptions = {
        upload: ["Your file is ready for processing.", "ፋይሉ ለሂደቱ ተዘጋጅቷል።"],
        startup: [
          "The processing worker is preparing the document job.",
          "የስራ ማስኬጃው የሰነዱን ሂደት እያዘጋጀ ነው።",
        ],
        toc: [
          "The opening pages are being checked for chapter structure.",
          "የመጀመሪያዎቹ ገጾች የምዕራፍ መዋቅር እንዲገኝ እየተመረመሩ ነው።",
        ],
        extract: [
          "Text and scanned pages are being extracted in order.",
          "ጽሑፍና የተቃኙ ገጾች በቅደም ተከተል እየወጡ ነው።",
        ],
        prepare: [
          "The text is being cleaned and divided into sections.",
          "ጽሑፉ እየጸዳና ወደ ክፍሎች እየተከፈለ ነው።",
        ],
        structure: [
          "The AI cleans each section; the system checks and saves the result.",
          "AI እያንዳንዱን ክፍል ያጸዳል፤ ስርዓቱ ውጤቱን ያረጋግጥና ያስቀምጣል።",
        ],
        finalize: ["Checking chapters for review.", "ምዕራፎቹ እየተፈተሹ ነው።"],
      };
      nodes["job-current-stage"].textContent = stageNames[stage]
        ? stageNames[stage][language() === "am" ? 1 : 0]
        : stage;
      nodes["job-current-title"].textContent =
        fallback && stage === "structure"
          ? language() === "am"
            ? "ምዕራፎቹን በማደራጀት ላይ"
            : "Organizing the chapters"
          : title;
      nodes["job-current-description"].textContent =
        descriptions[stage][language() === "am" ? 1 : 0];
      setSubprogress(descriptions[stage][language() === "am" ? 1 : 0]);
      document
        .querySelectorAll("#job-step-list > li, #job-mobile-step-mirror li")
        .forEach((item) => {
          const itemIndex = stageOrder.indexOf(item.dataset.stage);
          const state =
            itemIndex < index
              ? "complete"
              : itemIndex === index
                ? "active"
                : "upcoming";
          item.dataset.state = state;
          if (state === "active") item.setAttribute("aria-current", "step");
          else item.removeAttribute("aria-current");
          const label = item.querySelector(".job-step-state");
          if (label)
            label.textContent =
              state === "complete"
                ? language() === "am"
                  ? "ተጠናቋል"
                  : "Done"
                : state === "active"
                  ? language() === "am"
                    ? "አሁን"
                    : "Now"
                  : "";
        });
    }
    function refreshLanguage() {
      if (stageOrder.includes(lastStage)) setStage(lastStage);
      setStatus(status);
      nodes["job-ready-list"]
        .querySelectorAll(".job-ready-link-action")
        .forEach((action) => {
          action.textContent = language() === "am" ? "ገምግም →" : "Review →";
        });
      if (chunkTotal) updateChunkCounter();
      if (pageTotal) updatePageCounter();
    }
    function updatePageCounter() {
      const pct = pageTotal
        ? Math.min(100, Math.round((pagesDone / pageTotal) * 100))
        : 0;
      nodes["job-page-count"].textContent = pageTotal
        ? pagesDone + " / " + pageTotal
        : "—";
      nodes["job-page-ring"].style.setProperty("--ring-progress", pct + "%");
      nodes["job-page-ring-value"].textContent = pct + "%";
      nodes["job-extract-counter"].textContent =
        language() === "am"
          ? `${pagesDone} / ${pageTotal} ገጾች`
          : `${pagesDone} of ${pageTotal} pages`;
      nodes["job-extract-counter"].classList.remove("hidden");
    }
    function updateChunkCounter() {
      const display = currentChunk ? currentChunk : chunksDone;
      const message =
        language() === "am"
          ? `ክፍል ${display} / ${chunkTotal} · ${readyChapters} ምዕራፎች ዝግጁ`
          : `Section ${display} / ${chunkTotal} · ${readyChapters} chapters ready`;
      nodes["job-structure-counter"].textContent =
        currentAttempt > 1
          ? `${message} · ${tr("retryOf", { attempt: currentAttempt, max: maxAttempt || currentAttempt })}`
          : message;
      nodes["job-structure-counter"].classList.remove("hidden");
      nodes["job-chunk-count"].textContent = chunkTotal
        ? `${chunksDone} / ${chunkTotal}`
        : "—";
    }
    function eventTitle(event) {
      const type = event.event_type;
      const details = event.details || {};
      if (type === "job_queued" || type === "upload_complete")
        return tr("upload");
      if (type === "worker_started") return tr("worker");
      if (type === "stage_completed" && event.stage === "toc")
        return tr("tocDone");
      if (type === "toc_fallback_deferred") return tr("tocDeferred");
      if (type === "chunk_bisected") return tr("bisected");
      if (type === "stage_completed" && event.stage === "extract")
        return tr("extractDone");
      if (type === "stage_completed" && event.stage === "prepare")
        return tr("prepareDone");
      if (type === "metadata_completed") return tr("metadata");
      if (type === "draft_created") return tr("draft");
      if (type === "chunk_retry_started") return tr("retrying");
      if (type === "chunk_retry_passed") return tr("retryPass");
      if (type === "chunk_attempt_failed") return tr("attemptFail");
      if (type === "boundary_deferred") return tr("boundaryDeferred");
      if (
        type === "chunk_fallback_retained" ||
        type === "toc_chapters_need_review"
      )
        return event.message || tr("stageDone");
      if (type === "chunk_completed")
        return details.new_chapters > 0 ? tr("chapterReady") : tr("chunkDone");
      if (type === "gemini_api_retry" || type === "ai_api_retry")
        return tr("apiRetry");
      if (type === "gemini_api_failed" || type === "ai_api_failed")
        return tr("apiFailed");
      if (type === "language_detected") return tr("languageDetected");
      if (type === "job_requeued")
        return language() === "am" ? "ስራው እንደገና ተጀምሯል" : "Retry queued";
      if (type === "job_cancel_requested") return "Cancellation requested";
      if (type === "job_completed") return tr("completed");
      if (type === "job_failed") return tr("failedEvent");
      if (type === "job_cancelled") return tr("cancelled");
      if (type === "stage_started")
        return stageNames[event.stage]
          ? stageNames[event.stage][language() === "am" ? 1 : 0]
          : tr("stageDone");
      if (type === "page_progress") return tr("progress");
      return event.message || tr("stageDone");
    }
    function eventKind(event) {
      if (event.event_type === "language_detected")
        return event.details?.language_mode === "mixed" ? "info" : "success";
      if (
        [
          "chunk_retry_started",
          "chunk_bisected",
          "gemini_api_retry",
          "ai_api_retry",
          "job_requeued",
        ].includes(event.event_type)
      )
        return "retry";
      if (
        [
          "job_failed",
          "gemini_api_failed",
          "ai_api_failed",
          "chunk_attempt_failed",
        ].includes(event.event_type)
      )
        return "error";
      if (
        [
          "chunk_fallback_retained",
          "toc_chapters_need_review",
          "toc_fallback_deferred",
        ].includes(event.event_type)
      )
        return "review";
      if (
        [
          "chunk_retry_passed",
          "chunk_completed",
          "stage_completed",
          "job_completed",
          "job_cancelled",
        ].includes(event.event_type)
      )
        return "success";
      return "info";
    }
    function readyChapterCopy(count) {
      const value = Number(count) || 0;
      if (language() === "am")
        return value > 0 ? `${value} ምዕራፍ ለግምገማ ዝግጁ` : "ሙሉ ምዕራፍ ሲዘጋጅ እዚህ ይታያል";
      if (value === 0)
        return "No complete chapters are ready yet; the open chapter is still being assembled.";
      return `${value} ${value === 1 ? "chapter is" : "chapters are"} ready for review.`;
    }
    function languageDetectionCopy(details = {}) {
      const mode = details.language_mode;
      if (language() === "am") {
        if (mode === "amharic")
          return "ይህ PDF በዋናነት በአማርኛ እንደተጻፈ ተለይቷል። ስርዓቱ የአማርኛ መመሪያዎችን ይጠቀማል።";
        if (mode === "english")
          return "ይህ PDF በዋናነት በእንግሊዝኛ እንደተጻፈ ተለይቷል። ስርዓቱ የእንግሊዝኛ መመሪያዎችን ይጠቀማል።";
        return "የቋንቋ ናሙናው የተቀላቀለ ነው፤ ስርዓቱ የተቀላቀለ ቋንቋ መመሪያ ይጠቀማል።";
      }
      if (mode === "amharic")
        return "Detected primarily Amharic text. The system will use Amharic-aware cleanup prompts.";
      if (mode === "english")
        return "Detected primarily English text. The system will use English-aware cleanup prompts.";
      return "Detected mixed language content. The system will preserve both Amharic and English prose.";
    }
    function eventMeta(event, includeElapsed = true) {
      const d = event.details || {};
      const parts = [];
      if (event.stage === "structure" && d.chunk_index && d.chunk_count)
        parts.push(
          language() === "am"
            ? `ክፍል ${d.chunk_index}/${d.chunk_count}`
            : `Section ${d.chunk_index}/${d.chunk_count}`,
        );
      if (d.attempt)
        parts.push(
          tr("retryOf", {
            attempt: d.attempt,
            max: d.max_attempts || d.attempt,
          }),
        );
      if (d.failure_kind) parts.push(tr("failure_" + d.failure_kind));
      if (d.api_attempt)
        parts.push(
          tr("apiProgress", {
            attempt: d.api_attempt,
            max: d.max_api_attempts || d.api_attempt,
          }),
        );
      if (d.provider)
        parts.push(`${d.provider}${d.model ? ` · ${d.model}` : ""}`);
      if (d.http_status) parts.push(`HTTP ${d.http_status}`);
      if (d.provider_cause) parts.push(d.provider_cause);
      if (event.event_type === "chunk_completed" && d.ready_chapters != null)
        parts.push(`${d.ready_chapters} ${tr("chapters")}`);
      if (event.event_type === "chunk_started") parts.shift();
      if (includeElapsed && event._elapsed_seconds != null)
        parts.push(formatElapsed(event._elapsed_seconds));
      return parts.join(" · ");
    }

    const currentStepRows = new Map();
    const activeStepTimers = new Map();
    let activeWorkItem = null;

    function eventTimeMs(event) {
      const raw = String(event?.created_at || "");
      if (!raw) return Date.now();
      const normalized = (
        raw.includes("T") ? raw : raw.replace(" ", "T")
      ).replace(/,(\d{1,6})(?=Z|[+-]\d\d:\d\d|$)/, ".$1");
      const timestamp = Date.parse(
        normalized + (/[zZ]|[+-]\d\d:\d\d$/.test(normalized) ? "" : "Z"),
      );
      return Number.isNaN(timestamp) ? Date.now() : timestamp;
    }
    function formatElapsed(seconds) {
      const total = Math.max(0, Math.floor(Number(seconds) || 0));
      const minutes = Math.floor(total / 60);
      const remainder = total % 60;
      return minutes ? `${minutes}m ${remainder}s` : `${total}s`;
    }
    function setItemMeta(item) {
      if (!item?._metaNode) return;
      let elapsed = "";
      if (item._stepTimer) {
        const end = item._stepTimer.endedAt ?? Date.now();
        elapsed = formatElapsed((end - item._stepTimer.startedAt) / 1000);
      } else if (item._elapsedSeconds != null) {
        elapsed = formatElapsed(item._elapsedSeconds);
      }
      item._metaNode.textContent = [item._metaBase, elapsed]
        .filter(Boolean)
        .join(" · ");
    }
    function timerStartKey(event) {
      if (event.event_type === "stage_started") return `stage:${event.stage}`;
      if (event.event_type === "chunk_started")
        return `chunk:${event.details?.chunk_index || 0}`;
      if (event.event_type === "metadata_started") return "metadata";
      return null;
    }
    function timerFinishKey(event) {
      if (event.event_type === "stage_completed") return `stage:${event.stage}`;
      if (event.event_type === "chunk_completed")
        return `chunk:${event.details?.chunk_index || 0}`;
      if (event.event_type === "metadata_completed") return "metadata";
      return null;
    }
    function finishStepTimer(key, event) {
      const timerState = activeStepTimers.get(key);
      if (!timerState) return;
      timerState.endedAt = eventTimeMs(event);
      timerState.row._stepTimer = timerState;
      event._elapsed_seconds = Math.max(
        0,
        Math.round((timerState.endedAt - timerState.startedAt) / 1000),
      );
      activeStepTimers.delete(key);
      setItemMeta(timerState.row);
      if (!activeStepTimers.size && stepTimerInterval) {
        clearInterval(stepTimerInterval);
        stepTimerInterval = null;
      }
    }
    function finishAllStepTimers(event) {
      Array.from(activeStepTimers.keys()).forEach((key) =>
        finishStepTimer(key, event),
      );
    }
    function ensureStepTimerInterval() {
      if (stepTimerInterval) return;
      stepTimerInterval = window.setInterval(() => {
        activeStepTimers.forEach((timerState) => setItemMeta(timerState.row));
        if (!activeStepTimers.size && stepTimerInterval) {
          clearInterval(stepTimerInterval);
          stepTimerInterval = null;
        }
      }, 1000);
    }

    function setWorkDetails(item, lines) {
      if (!item) return;
      if (!item._detailNode) {
        item._detailNode = document.createElement("div");
        item._detailNode.className = "job-subprocess-detail-stack";
        item.append(item._detailNode);
      }
      item._detailNode.replaceChildren(
        ...lines.filter(Boolean).map((line) => {
          const span = document.createElement("span");
          span.textContent = line;
          return span;
        }),
      );
    }
    function setWorkProgress(item, done, total, label) {
      if (!item || !Number(total)) return;
      if (!item._progressTrack) {
        const track = document.createElement("div");
        track.className = "job-subprocess-progress-track";
        track.setAttribute("role", "progressbar");
        track.setAttribute("aria-valuemin", "0");
        const fill = document.createElement("span");
        fill.className = "job-subprocess-progress-fill";
        track.append(fill);
        item.append(track);
        item._progressTrack = track;
        item._progressFill = fill;
      }
      const max = Math.max(1, Number(total));
      const value = Math.max(0, Math.min(max, Number(done) || 0));
      item._progressTrack.setAttribute("aria-valuemax", String(max));
      item._progressTrack.setAttribute("aria-valuenow", String(value));
      item._progressTrack.setAttribute(
        "aria-label",
        label || value + " of " + max,
      );
      item._progressFill.style.width = Math.round((value / max) * 100) + "%";
    }
    function addHistoryItem(item) {
      if (!item) return;
      const list = nodes["job-subprocess-list"];
      const oldTop = list.scrollTop;
      const atLatest = oldTop <= 12;
      const oldHeight = atLatest ? 0 : list.scrollHeight;
      item.dataset.active = "false";
      list.prepend(item);
      while (list.children.length > 100) list.lastElementChild.remove();
      list.scrollTop = atLatest ? 0 : oldTop + (list.scrollHeight - oldHeight);
    }
    function activateWorkItem(item) {
      if (!item) return;
      if (activeWorkItem && activeWorkItem !== item)
        addHistoryItem(activeWorkItem);
      activeWorkItem = item;
      nodes["job-live-work-list"].append(item);
      item.dataset.active = "true";
    }
    function closeWorkItem(item) {
      if (!item) return;
      if (activeWorkItem === item) activeWorkItem = null;
      addHistoryItem(item);
    }
    function makeWorkItem(event, titleText, details = []) {
      const item = document.createElement("li");
      item.dataset.kind = eventKind(event);
      item.dataset.eventType = event.event_type;
      const title = document.createElement("strong");
      title.className = "job-subprocess-item-title";
      title.textContent = titleText;
      const meta = document.createElement("small");
      meta.className = "job-subprocess-item-meta";
      item._titleNode = title;
      item._metaNode = meta;
      item._metaBase = eventMeta(event, false);
      item.append(title, meta);
      setWorkDetails(item, details);
      setItemMeta(item);
      return item;
    }
    function finishChunkRow(chunkIndex, outcome, chunkCount, details = {}) {
      const index = Number(chunkIndex);
      const row = activeChunkRows.get(index);
      if (!row) return null;
      if (outcome === "completed") {
        row._titleNode.textContent =
          details.new_chapters > 0 ? tr("chapterReady") : tr("chunkDone");
        setWorkDetails(row, [
          "Section " + index + " of " + chunkCount + " saved.",
          readyChapterCopy(details.ready_chapters ?? readyChapters),
        ]);
        setWorkProgress(
          row,
          index,
          chunkCount,
          "Section " + index + " of " + chunkCount + " saved",
        );
      } else {
        setWorkDetails(row, [
          outcome === "cancelled"
            ? "Section " +
              index +
              " of " +
              chunkCount +
              " stopped after cancellation."
            : "Section " +
              index +
              " of " +
              chunkCount +
              " stopped before it was saved.",
        ]);
      }
      finishStepTimer("chunk:" + index, {
        created_at: details.created_at || new Date().toISOString(),
      });
      closeWorkItem(row);
      activeChunkRows.delete(index);
      return row;
    }

    function addCurrentStepUpdate(event) {
      if (!event) return;
      const d = event.details || {};
      const type = event.event_type;
      const stageKey = (stage) => "stage:" + stage;
      const rowFor = (key) => currentStepRows.get(key);
      const pageRange = (details) =>
        details.start_page
          ? details.end_page && details.end_page !== details.start_page
            ? "PDF pages " + details.start_page + "–" + details.end_page
            : "PDF page " + details.start_page
          : "";

      const completedTimerKey = timerFinishKey(event);
      if (completedTimerKey) finishStepTimer(completedTimerKey, event);

      if (type === "stage_started" && event.stage !== "structure") {
        const key = stageKey(event.stage);
        const details =
          event.stage === "toc"
            ? [
                "Checking the opening " +
                  (d.pages_to_check || 15) +
                  " PDF pages for the contents list.",
              ]
            : event.stage === "extract"
              ? [
                  d.chapter_count
                    ? "The contents list has " + d.chapter_count + " chapters."
                    : "Extracting the full document now.",
                ]
              : event.stage === "prepare"
                ? [
                    "Cleaning extracted text and preparing sections for chapter structuring.",
                  ]
                : event.stage === "finalize"
                  ? [
                      "Checking the assembled chapters and preparing the draft for review.",
                    ]
                  : [];
        const item = makeWorkItem(
          event,
          event.message || eventTitle(event),
          details,
        );
        if (event.stage === "toc")
          setWorkProgress(
            item,
            0,
            d.pages_to_check || 15,
            "Opening-page preview extraction",
          );
        activateWorkItem(item);
        currentStepRows.set(key, { item, title: item._titleNode });
        const timerKey = timerStartKey(event);
        if (timerKey) {
          const timerState = {
            row: item,
            startedAt: eventTimeMs(event),
            endedAt: null,
          };
          item._stepTimer = timerState;
          activeStepTimers.set(timerKey, timerState);
          ensureStepTimerInterval();
        }
        return;
      }
      if (type === "stage_started" && event.stage === "structure") return;

      if (type === "toc_preview_progress" || type === "page_progress") {
        const isToc = type === "toc_preview_progress";
        const key = stageKey(isToc ? "toc" : "extract");
        let state = rowFor(key);
        if (!state) {
          const item = makeWorkItem(
            event,
            isToc
              ? "Checking opening pages for the contents list"
              : "Reading the full PDF and running OCR on scanned pages",
          );
          state = { item, title: item._titleNode };
          currentStepRows.set(key, state);
          activateWorkItem(item);
        }
        const done = Number(d.pages_completed || 0);
        const total = Number(d.total_pages || (isToc ? 15 : pageTotal));
        setWorkDetails(state.item, [
          isToc
            ? `Preview pages extracted: ${done} / ${total}.`
            : `${done} of ${total} pages processed.`,
        ]);
        setWorkProgress(state.item, done, total);
        return;
      }

      if (type === "stage_completed") {
        const key = stageKey(event.stage);
        let state = rowFor(key);
        if (!state) {
          const item = makeWorkItem(event, event.message || eventTitle(event));
          state = { item, title: item._titleNode };
          activateWorkItem(item);
        }
        const item = state.item;
        item._titleNode.textContent = event.message || eventTitle(event);
        if (event.stage === "toc") {
          const entries = Array.isArray(d.entries) ? d.entries : [];
          const source = d.source ? "Detected by " + d.source + "." : "";
          setWorkDetails(
            item,
            [
              (d.chapter_count || entries.length) + " chapters found.",
              source,
            ].filter(Boolean),
          );
          if (entries.length) {
            const toc = document.createElement("ol");
            toc.className = "job-subprocess-toc";
            entries.forEach((entry) => {
              const row = document.createElement("li");
              const page =
                entry.page_hint == null ? "" : " · p. " + entry.page_hint;
              row.textContent =
                (entry.title || "Chapter " + (entry.index || "")) + page;
              toc.append(row);
            });
            item.append(toc);
          }
          renderToc(entries);
        } else if (event.stage === "extract") {
          const total = Number(d.total_pages || pageTotal);
          setWorkDetails(item, [
            `${d.pages_completed || total} of ${total} pages extracted.`,
          ]);
          if (total) setWorkProgress(item, total, total);
        } else if (event.stage === "prepare") {
          setWorkDetails(item, [
            `${d.chunk_count || chunkTotal || "Text"} sections prepared for chapter structuring.`,
          ]);
        } else if (event.stage === "finalize") {
          setWorkDetails(item, [
            "The completed chapters have been checked and the draft is ready.",
          ]);
        }
        closeWorkItem(item);
        currentStepRows.delete(key);
        return;
      }

      if (type === "chunking_complete") {
        const state = rowFor(stageKey("prepare"));
        if (state) {
          setWorkDetails(state.item, [
            (d.chunk_count || chunkTotal) +
              " text sections prepared for AI cleanup.",
          ]);
          setWorkProgress(
            state.item,
            d.chunk_count || chunkTotal,
            d.chunk_count || chunkTotal,
          );
        }
        return;
      }

      if (type === "chunk_started") {
        const index = Number(d.chunk_index || 0);
        const total = Number(d.chunk_count || chunkTotal);
        const range = pageRange(d);
        const item = makeWorkItem(
          event,
          `AI is processing section ${index} of ${total}`,
          [range, readyChapterCopy(readyChapters)].filter(Boolean),
        );
        setWorkProgress(item, index, total);
        activateWorkItem(item);
        const timerState = {
          row: item,
          startedAt: eventTimeMs(event),
          endedAt: null,
        };
        item._stepTimer = timerState;
        activeStepTimers.set("chunk:" + index, timerState);
        ensureStepTimerInterval();
        item._chunkCount = total;
        item._pageRange = range;
        activeChunkRows.set(index, item);
        return;
      }

      if (
        [
          "chunk_retry_started",
          "chunk_attempt_failed",
          "chunk_retry_passed",
          "chunk_bisected",
          "gemini_api_retry",
          "gemini_api_failed",
          "ai_api_retry",
          "ai_api_failed",
        ].includes(type)
      ) {
        const index = Number(d.chunk_index || currentChunk || 0);
        const item = activeChunkRows.get(index) || activeWorkItem;
        if (item) {
          item.dataset.kind = eventKind(event);
          setWorkDetails(
            item,
            [
              item._pageRange,
              eventTitle(event),
              eventMeta(event, false),
            ].filter(Boolean),
          );
        }
        return;
      }

      if (type === "chunk_completed") {
        const index = Number(d.chunk_index || 0);
        const count = Number(d.chunk_count || chunkTotal);
        const completedRow = finishChunkRow(index, "completed", count, d);
        const chapters = Array.isArray(d.closed_chapters)
          ? d.closed_chapters
          : [];
        if (completedRow && chapters.length) {
          const list = document.createElement("ul");
          list.className = "job-subprocess-chapters";
          chapters.forEach((chapter) => {
            const row = document.createElement("li");
            const range = chapter.start_page
              ? chapter.end_page && chapter.end_page !== chapter.start_page
                ? ` · pp. ${chapter.start_page}–${chapter.end_page}`
                : ` · p. ${chapter.start_page}`
              : "";
            row.textContent = (chapter.title || "Chapter") + range;
            list.append(row);
          });
          completedRow.append(list);
        }
        return;
      }

      if (
        type === "job_failed" ||
        type === "job_cancelled" ||
        type === "job_completed"
      ) {
        activeChunkRows.forEach((row, index) =>
          finishChunkRow(
            index,
            type === "job_cancelled" ? "cancelled" : "failed",
            row._chunkCount || chunkTotal,
          ),
        );
        finishAllStepTimers(event);
        if (activeWorkItem) closeWorkItem(activeWorkItem);
      }

      if (
        [
          "language_detected",
          "metadata_started",
          "metadata_completed",
          "draft_created",
          "job_cancel_requested",
        ].includes(type)
      )
        return;

      const detail =
        type === "toc_chapters_need_review"
          ? `${d.missing_count || 0} contents-list entries need a placement check in the draft.`
          : event.message || eventTitle(event);
      addHistoryItem(makeWorkItem(event, eventTitle(event), [detail]));
    }

    function renderReadyChapters(job) {
      const chapters = Array.isArray(job.ready_chapter_list)
        ? job.ready_chapter_list
        : [];
      const slug = job.book_slug || tracker.dataset.bookSlug;
      readyChapters = Number(
        job.ready_chapters ?? chapters.length ?? readyChapters,
      );
      nodes["job-chapter-count"].textContent = String(readyChapters);
      nodes["job-ready-heading"].textContent =
        readyChapters === 0
          ? language() === "am"
            ? "ምዕራፎች ገና አልተዘጋጁም"
            : "No chapters ready yet"
          : language() === "am"
            ? `${readyChapters} ምዕራፍ ለግምገማ ዝግጁ`
            : `${readyChapters} ${readyChapters === 1 ? "chapter" : "chapters"} ready for review`;
      const fragment = document.createDocumentFragment();
      chapters.forEach((chapter) => {
        if (!slug || chapter.id == null) return;
        const item = document.createElement("li");
        const link = document.createElement("a");
        const availableLanguages = Array.isArray(chapter.languages)
          ? chapter.languages
          : [];
        const targetLanguage = availableLanguages.includes(language())
          ? language()
          : availableLanguages.includes("en")
            ? "en"
            : availableLanguages[0] || language();
        link.href = `/books/${encodeURIComponent(slug)}/edit?chapter=${encodeURIComponent(chapter.id)}&lang=${encodeURIComponent(targetLanguage)}`;
        const title = document.createElement("span");
        title.className = "job-ready-title";
        title.textContent = chapter.title || `Chapter ${chapter.id}`;
        const action = document.createElement("span");
        action.className = "job-ready-link-action";
        action.textContent =
          chapter.translation_pending && language() === "am"
            ? "Review English →"
            : language() === "am"
              ? "ገምግም →"
              : "Review →";
        link.append(title, action);
        item.append(link);
        if (chapter.translation_pending) {
          const pending = document.createElement("span");
          pending.className = "job-ready-review-note";
          pending.textContent =
            language() === "am"
              ? "የአማርኛ ትርጉም በመጠባበቅ ላይ"
              : "Amharic translation pending";
          item.append(pending);
        }
        if (chapter.needs_review) {
          const note = document.createElement("span");
          note.className = "job-ready-review-note";
          note.textContent = "Review boundary";
          item.append(note);
        }
        fragment.append(item);
      });
      nodes["job-ready-list"].replaceChildren(fragment);
      nodes["job-ready-empty"].classList.toggle(
        "hidden",
        nodes["job-ready-list"].children.length > 0,
      );
      if (nodes["job-ready-list"].children.length && slug) {
        const firstReadyChapter = chapters.find(
          (chapter) => chapter.id != null,
        );
        const firstChapterId = firstReadyChapter?.id || 1;
        const previewLanguages = Array.isArray(firstReadyChapter?.languages)
          ? firstReadyChapter.languages
          : [];
        const previewLanguage = previewLanguages.includes(language())
          ? language()
          : previewLanguages.includes("en")
            ? "en"
            : previewLanguages[0] || language();
        nodes["job-preview-button"].href =
          `/books/${encodeURIComponent(slug)}/edit?chapter=${encodeURIComponent(firstChapterId)}&lang=${encodeURIComponent(previewLanguage)}`;
      }
    }

    function handleEvent(event) {
      if (!event || eventIds.has(event.event_id)) return;
      eventIds.add(event.event_id);
      const d = event.details || {};
      if (event.event_type === "job_cancel_requested") {
        cancellationPending = true;
        cancellationConfirmed = false;
      } else if (event.event_type === "job_cancelled") {
        cancellationPending = false;
        cancellationConfirmed = true;
      }
      addCurrentStepUpdate(event);
      if (event.event_type === "language_detected")
        setSubprogress(languageDetectionCopy(d));
      if (
        event.event_type === "upload_complete" &&
        d.filename &&
        fileNameNode
      ) {
        fileNameNode.textContent = d.filename;
        fileNameNode.title = d.filename;
      }
      if (event.event_type === "stage_started") {
        setStage(event.stage, event.message);
        if (event.message) setSubprogress(event.message);
      }
      if (event.event_type === "stage_completed") {
        if (event.stage === "toc" && Array.isArray(d.entries))
          renderToc(d.entries);
        if (event.stage === "extract" && d.total_pages) {
          pageTotal = Number(d.total_pages);
          pagesDone = pageTotal;
          updatePageCounter();
        }
      }
      if (event.event_type === "page_progress") {
        pageTotal = Number(d.total_pages || pageTotal);
        pagesDone = Number(d.pages_completed || pagesDone);
        updatePageCounter();
      }
      if (event.event_type === "chunking_complete") {
        chunkTotal = Number(d.chunk_count || chunkTotal);
        nodes["job-prepare-counter"].textContent =
          language() === "am"
            ? `${chunkTotal} ክፍሎች ተዘጋጅተዋል`
            : `${chunkTotal} sections prepared`;
        nodes["job-prepare-counter"].classList.remove("hidden");
      }
      if (event.event_type === "chunk_started") {
        currentChunk = Number(d.chunk_index || currentChunk);
        chunkTotal = Number(d.chunk_count || chunkTotal);
        currentAttempt = 1;
        maxAttempt = 2;
        setStage("structure");
        updateChunkCounter();
      }
      if (event.event_type === "chunk_completed") {
        chunksDone = Math.max(chunksDone, Number(d.chunk_index || 0));
        currentChunk = 0;
        currentAttempt = 0;
        readyChapters = Number(d.ready_chapters || readyChapters);
        nodes["job-chapter-count"].textContent = String(readyChapters);
        updateChunkCounter();
      }
      if (event.event_type === "job_failed" && stageOrder.includes(event.stage))
        setStage(event.stage);
      if (
        event.event_type === "stage_completed" &&
        event.stage === "finalize"
      ) {
        nodes["job-current-title"].textContent = tr("complete");
      }
    }

    function renderToc(entries) {
      if (!Array.isArray(entries)) return;
      const clean = entries
        .map((e) => ({
          title: String(e.title || "").trim(),
          page_hint: e.page_hint,
        }))
        .filter((e) => e.title);
      setSubprogress(`${clean.length} chapters detected in the contents list.`);
    }

    function applyJob(job) {
      if (job.status === "cancelling") {
        cancellationPending = true;
        cancellationConfirmed = false;
      } else if (job.status === "cancelled") {
        cancellationPending = false;
        cancellationConfirmed = true;
      } else if (
        job.status === "failed" &&
        job.error_message === "Cancelled by user" &&
        !cancellationConfirmed &&
        !cancellationPending
      ) {
        cancellationConfirmed = true;
      }
      const waitingForCancellation =
        cancellationPending &&
        !cancellationConfirmed &&
        !["completed", "cancelled"].includes(job.status);
      if (
        ["completed", "cancelled"].includes(job.status) ||
        (job.status === "failed" && !waitingForCancellation)
      ) {
        finishAllStepTimers({
          created_at: job.updated_at || new Date().toISOString(),
        });
        activeChunkRows.forEach((row, index) =>
          finishChunkRow(
            index,
            job.status === "completed"
              ? "completed"
              : job.status === "cancelled"
                ? "cancelled"
                : "failed",
            row._chunkCount || chunkTotal,
            { ready_chapters: readyChapters, created_at: job.updated_at },
          ),
        );
        if (activeWorkItem) closeWorkItem(activeWorkItem);
      }
      setStatus(waitingForCancellation ? "cancelling" : job.status);
      setProgress(job.progress_percent || 0);
      if (job.status !== "failed") {
        nodes["job-error"].classList.add("hidden");
        nodes["job-error-message"].textContent = "";
        nodes["job-error-detail"].textContent = "";
      }
      if (job.page_count) {
        pageTotal = Number(job.page_count);
        updatePageCounter();
      }
      renderReadyChapters(job);
      nodes["job-live-message"].textContent = job.stage_message || job.status;
      const slug = job.book_slug || tracker.dataset.bookSlug;

      if (waitingForCancellation) {
        nodes["job-current-stage"].textContent = tr("cancelling");
        nodes["job-current-title"].textContent =
          "Stopping the processing worker";
        setSubprogress(tr("cancelPending"));
        if (!timer) timer = setInterval(pollOnce, 3500);
        return;
      }
      if (job.status === "completed") {
        if (timer) {
          clearInterval(timer);
          timer = null;
        }
        setStage("finalize");
        nodes["job-current-title"].textContent = tr("complete");
        document
          .querySelectorAll("#job-step-list > li, #job-mobile-step-mirror li")
          .forEach((item) => {
            item.dataset.state = "complete";
            const label = item.querySelector(".job-step-state");
            if (label)
              label.textContent = language() === "am" ? "ተጠናቋል" : "Done";
          });
        if (slug) {
          nodes["job-edit-button"].href =
            "/books/" + encodeURIComponent(slug) + "/edit";
          nodes["job-read-button"].href = "/books/" + encodeURIComponent(slug);
        }
        nodes["job-edit-button"].classList.toggle("hidden", !slug);
        nodes["job-read-button"].classList.toggle("hidden", !slug);
        nodes["job-cancel-btn"].classList.add("hidden");
        setProgress(100);
      } else if (job.status === "failed" || job.status === "cancelled") {
        if (timer) {
          clearInterval(timer);
          timer = null;
        }
        const errorText = String(job.error_message || "");
        if (
          cancellationConfirmed ||
          job.status === "cancelled" ||
          errorText === "Cancelled by user"
        ) {
          cancellationPending = false;
          nodes["job-error"].classList.add("hidden");
          nodes["job-current-stage"].textContent = "Cancelled";
          nodes["job-current-title"].textContent = "Processing stopped";
          setSubprogress(tr("cancelComplete"));
          nodes["job-retry-btn"].classList.remove("hidden");
          return;
        }
        const failedStage = stageOrder.includes(lastStage)
          ? lastStage
          : "startup";
        const stageLabel =
          stageNames[failedStage]?.[language() === "am" ? 1 : 0] || failedStage;
        nodes["job-error"].classList.remove("hidden");
        nodes["job-error-title"].textContent =
          language() === "am" ? "ሂደቱ ቆሟል" : "Processing stopped";
        nodes["job-error-message"].textContent =
          job.error_message || tr("failed");
        nodes["job-error-detail"].textContent = errorText || tr("failed");
        nodes["job-current-stage"].textContent =
          language() === "am" ? "ሂደቱ ቆሟል" : `Stopped · ${stageLabel}`;
        nodes["job-current-title"].textContent = tr("failed");
        setSubprogress(job.error_message || "Processing stopped.");
        document
          .querySelectorAll("#job-step-list > li, #job-mobile-step-mirror li")
          .forEach((item) => {
            if (item.dataset.stage === failedStage) {
              item.dataset.state = "failed";
              item.removeAttribute("aria-current");
              const label = item.querySelector(".job-step-state");
              if (label)
                label.textContent = language() === "am" ? "ቆሟል" : "Stopped";
            }
          });
      }
    }

    async function pollOnce() {
      try {
        const response = await fetch(
          "/api/jobs/" +
            encodeURIComponent(jobId) +
            "?after_event_id=" +
            eventCursor,
          { headers: { Accept: "application/json" } },
        );
        if (!response.ok) return false;
        const job = await response.json();
        (job.events || []).forEach((event) => {
          try {
            handleEvent(event);
          } catch (err) {
            console.error("Event render error", event.event_id, err);
          }
          eventCursor = Math.max(eventCursor, Number(event.event_id || 0));
        });
        applyJob(job);
        return true;
      } catch (_) {
        return false;
      }
    }

    async function postAction(action, button) {
      const originalLabel =
        button?.dataset.originalLabel || button?.textContent || "";
      const statusBeforeAction = status;
      if (button) {
        button.dataset.originalLabel = originalLabel;
        button.disabled = true;
        button.classList.add("is-pending");
        button.setAttribute("aria-busy", "true");
      }
      if (action === "retry") {
        retryPending = true;
        nodes["job-retry-btn"].textContent = tr("retryingJob");
        setStatus("retrying");
        nodes["job-current-title"].textContent = tr("retryingJob");
        setSubprogress("Queueing a retry from the last saved checkpoint.");
      } else {
        cancellationPending = true;
        cancellationConfirmed = false;
        cancellationRequestInFlight = true;
        nodes["job-cancel-btn"].textContent = "Requesting cancellation…";
        setStatus("cancelling");
        nodes["job-current-title"].textContent = "Requesting cancellation";
        setSubprogress(tr("cancelPending"));
      }
      let failureStatus = 0;
      let failurePayload = {};
      try {
        const response = await fetch(
          "/api/jobs/" + encodeURIComponent(jobId) + "/" + action,
          { method: "POST", headers: { Accept: "application/json" } },
        );
        const data = await response.json().catch(() => ({}));
        if (!response.ok) {
          failureStatus = response.status;
          failurePayload = data;
          throw new Error(data.error || "Request failed");
        }
        nodes["job-error"].classList.add("hidden");
        if (action === "retry") {
          retryPending = false;
          nodes["job-retry-btn"].textContent = originalLabel;
          setStatus(data.status);
          nodes["job-current-title"].textContent = tr("queued");
          setSubprogress(
            data.stage_message ||
              "Retry accepted. Resuming from saved progress.",
          );
          if (timer) {
            clearInterval(timer);
            timer = null;
          }
          await pollOnce();
          if (!["completed", "failed", "cancelled"].includes(status) && !timer)
            timer = setInterval(pollOnce, 3500);
        } else {
          cancellationConfirmed = Boolean(data.cancellation_complete);
          cancellationPending = !cancellationConfirmed;
          nodes["job-cancel-btn"].textContent = cancellationPending
            ? "Cancelling…"
            : originalLabel;
          setStatus(
            cancellationPending
              ? "cancelling"
              : data.status === "cancelled"
                ? "cancelled"
                : "failed",
          );
          await pollOnce();
          if (cancellationPending && !timer)
            timer = setInterval(pollOnce, 3500);
        }
      } catch (error) {
        if (action === "retry") {
          retryPending = false;
          setStatus("failed");
          nodes["job-retry-btn"].textContent = originalLabel;
          const refreshed = await pollOnce();
          if (!refreshed) setStatus(statusBeforeAction);
          if (!["failed", "cancelling"].includes(status)) return;
          if (
            failureStatus === 400 &&
            /no longer in storage|upload again/i.test(error.message || "")
          ) {
            nodes["job-retry-btn"].classList.add("hidden");
            nodes["job-upload-another"].textContent = "Upload PDF again";
            nodes["job-upload-another"].classList.remove("job-button-quiet");
            nodes["job-upload-another"].classList.add("job-button-primary");
            nodes["job-error-title"].textContent =
              "Upload the PDF again to restart";
            nodes["job-error-message"].textContent =
              failurePayload.error || tr("retryUnavailable");
          } else {
            nodes["job-error-title"].textContent = "Retry could not be queued";
            nodes["job-error-message"].textContent =
              error.message || "Could not complete the request.";
          }
          nodes["job-error-detail"].textContent =
            failurePayload.detail || error.message || "";
          nodes["job-error"].classList.remove("hidden");
        } else {
          cancellationPending = false;
          nodes["job-cancel-btn"].textContent = originalLabel;
          const refreshed = await pollOnce();
          if (!refreshed) setStatus(statusBeforeAction);
          nodes["job-error-title"].textContent =
            "Cancellation request was not confirmed";
          nodes["job-error-message"].textContent =
            error.message || "The worker is still running.";
          nodes["job-error-detail"].textContent = error.message || "";
          nodes["job-error"].classList.remove("hidden");
        }
      } finally {
        if (action === "cancel") cancellationRequestInFlight = false;
        if (button) {
          const remainsPending =
            action === "cancel" ? cancellationPending : retryPending;
          button.disabled = remainsPending && action !== "cancel";
          if (remainsPending && action === "cancel") {
            button.classList.remove("is-pending");
            button.removeAttribute("aria-busy");
            button.textContent = "Try cancel again";
          } else if (remainsPending) {
            button.classList.add("is-pending");
            button.setAttribute("aria-busy", "true");
          } else {
            button.classList.remove("is-pending");
            button.removeAttribute("aria-busy");
            button.textContent = originalLabel;
          }
        }
      }
    }

    nodes["job-retry-btn"].addEventListener("click", (event) =>
      postAction("retry", event.currentTarget),
    );
    nodes["job-cancel-btn"].addEventListener("click", (event) =>
      postAction("cancel", event.currentTarget),
    );
    document.addEventListener("click", (event) => {
      const button = event.target.closest(".job-toc-toggle");
      if (!button) return;
      const list = button.parentElement.querySelector("ol");
      if (!list) return;
      const open = list.classList.toggle("hidden") === false;
      button.setAttribute("aria-expanded", String(open));
    });

    setStatus(status);
    setProgress(progress);
    setStage(
      status === "extracting"
        ? "extract"
        : status === "formatting"
          ? "structure"
          : status === "completed"
            ? "finalize"
            : "startup",
    );
    if (pageTotal) {
      pagesDone = 0;
      updatePageCounter();
    }
    new MutationObserver(refreshLanguage).observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["lang"],
    });
    pollOnce();
    if (!["completed", "failed", "cancelled"].includes(status))
      timer = setInterval(pollOnce, 3500);
  }

  if (document.readyState === "loading")
    document.addEventListener("DOMContentLoaded", init, { once: true });
  else init();
})();
