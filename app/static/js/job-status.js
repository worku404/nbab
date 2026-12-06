(function () {
    'use strict';

    const stageOrder = ['upload', 'startup', 'toc', 'extract', 'prepare', 'structure', 'finalize'];
    const stageCopy = {
        en: {
            upload: ['PDF uploaded', 'Your file is ready for processing.'],
            startup: ['Starting the background worker', 'The processing worker is preparing the document job.'],
            toc: ['Finding the contents list', 'The opening pages are being checked for chapter structure.'],
            extract: ['Reading the full document', 'Text and scanned pages are being extracted in order.'],
            prepare: ['Preparing the extracted text', 'The text is being cleaned and divided into sections.'],
            structure: ['Organizing the chapters', 'Gemini is cleaning each section; the system checks and saves the result.'],
            finalize: ['Finishing the draft', 'The completed chapters are being checked and prepared for review.'],
            complete: ['Your draft is ready', 'The book has been processed. You can review the draft now.'],
            failed: ['This run stopped', 'The job stopped before the draft was complete. Review the details below.'],
            queued: ['Waiting for the worker', 'Your PDF is queued for background processing.'],
            retrying: ['Retrying this section', 'The previous response did not pass validation. The system is trying a guided recovery.'],
            apiRetry: 'Gemini request retry',
            retryPass: 'Recovery passed validation; continuing',
            attemptFail: 'A response did not pass validation',
            boundaryDeferred: 'Uncertain chapter split kept for review',
            stageDone: 'Stage completed',
            chapterReady: 'New chapter saved and ready to review',
            chunkDone: 'Section saved; checkpoint updated',
            worker: 'Background worker started',
            upload: 'PDF uploaded and queued',
            genericRetry: 'Retrying this section with clearer guidance',
            toc: 'Find the contents list',
            tocDone: 'Contents list detected',
            extractDone: 'Full-document extraction finished',
            prepareDone: 'Text preparation finished',
            metadata: 'Book details prepared',
            draft: 'Draft created; chapters will appear as they are ready',
            completed: 'Your book draft is ready',
            failedEvent: 'Processing stopped',
            progress: 'Pages extracted',
            chunk: 'Text section',
            chapters: 'chapters ready',
            retryOf: 'attempt {attempt} of {max}',
            pageProgress: '{done} of {total} pages',
            chunkProgress: 'Section {done} of {total}',
            apiProgress: 'request {attempt} of up to {max}',
            apiFailed: 'Gemini could not complete this request after its retries',
            failure_coverage: 'Text coverage check',
            failure_boundary: 'Chapter heading check',
            failure_chapter_assignment: 'Chapter assignment check',
            failure_malformed_response: 'Response format check',
            failure_validation: 'Content validation check',
            cancelled: 'Processing cancelled'
        },
        am: {
            upload: 'PDF ተሰቅሏል',
            startup: 'የጀርባ ስራ ማስኬጃው እየተዘጋጀ ነው',
            toc: 'የይዘት ማውጫውን በመፈለግ ላይ',
            extract: 'ሙሉ ሰነዱን በማንበብ ላይ',
            prepare: 'የተወሰደውን ጽሑፍ በማዘጋጀት ላይ',
            structure: 'ምዕራፎቹን በማደራጀት ላይ',
            finalize: 'ረቂቁን በማጠናቀቅ ላይ',
            complete: 'ረቂቁ ዝግጁ ነው',
            failed: 'ይህ ሂደት ቆሟል',
            queued: 'ስራ ማስኬጃውን በመጠበቅ ላይ',
            retrying: 'ይህ ክፍል እንደገና በመሞከር ላይ',
            apiRetry: 'የGemini ጥያቄ እንደገና በመላክ ላይ',
            retryPass: 'የማስተካከያ ሙከራው ተሳክቷል፤ ሂደቱ ይቀጥላል',
            attemptFail: 'ውጤቱ የማረጋገጫ ሂደቱን አላለፈም',
            boundaryDeferred: 'ያልተረጋገጠ የምዕራፍ ድንበር ለግምገማ ተይዟል',
            stageDone: 'ደረጃው ተጠናቋል',
            chapterReady: 'አዲስ ምዕራፍ ተቀምጧል፤ ለግምገማ ዝግጁ ነው',
            chunkDone: 'ክፍሉ ተቀምጧል፤ የመቀጠያ ምልክት ተዘምኗል',
            worker: 'የጀርባ ስራ ማስኬጃው ተጀምሯል',
            upload: 'PDF ተሰቅሎ ወደ ሂደት ገብቷል',
            genericRetry: 'ይህ ክፍል በበለጠ ግልጽ መመሪያ እንደገና ይሞከራል',
            tocDone: 'የይዘት ማውጫ ተገኝቷል',
            extractDone: 'ሙሉ ሰነዱ ተወስዷል',
            prepareDone: 'የጽሑፍ ዝግጅት ተጠናቋል',
            metadata: 'የመጽሐፉ መረጃ ተዘጋጅቷል',
            draft: 'ረቂቅ ተፈጥሯል፤ ምዕራፎች ሲዘጋጁ ይታያሉ',
            completed: 'የመጽሐፍ ረቂቅዎ ዝግጁ ነው',
            failedEvent: 'ሂደቱ ቆሟል',
            progress: 'የወጡ ገጾች',
            chunk: 'የጽሑፍ ክፍል',
            chapters: 'ዝግጁ ምዕራፎች',
            retryOf: 'ሙከራ {attempt} / {max}',
            pageProgress: '{done} / {total} ገጾች',
            chunkProgress: 'ክፍል {done} / {total}',
            apiProgress: 'ጥያቄ {attempt} / {max}',
            apiFailed: 'Gemini ጥያቄውን ከተደጋጋሚ ሙከራ በኋላ ማጠናቀቅ አልቻለም',
            failure_coverage: 'የጽሑፍ ሙሉነት ማረጋገጫ',
            failure_boundary: 'የምዕራፍ ርዕስ ማረጋገጫ',
            failure_chapter_assignment: 'የምዕራፍ መመደብ ማረጋገጫ',
            failure_malformed_response: 'የምላሽ ቅርጽ ማረጋገጫ',
            failure_validation: 'የጽሑፍ ማረጋገጫ',
            cancelled: 'ሂደቱ ተሰርዟል'
        }
    };

    function init() {
        const tracker = document.getElementById('job-tracker');
        if (!tracker) return;
        const jobId = tracker.dataset.jobId;
        const nodes = Object.fromEntries([
            'job-status-pill', 'job-progress-pct', 'job-progress-fill', 'job-progress-track',
            'job-current-stage', 'job-current-title', 'job-current-description', 'job-live-message',
            'job-page-count', 'job-page-ring', 'job-page-ring-value',
            'job-chapter-count', 'job-chunk-count', 'job-file-size', 'job-next-title',
            'job-next-description', 'job-error', 'job-error-message', 'job-error-detail',
            'job-error-title', 'job-retry-btn', 'job-cancel-btn', 'job-edit-button', 'job-read-button',
            'job-action-message', 'job-chapter-panel', 'job-preview-button', 'job-preview-link',
            'job-event-list', 'job-event-count', 'job-toc-preview', 'job-toc-count', 'job-toc-list',
            'job-extract-counter', 'job-prepare-counter', 'job-structure-counter', 'job-pulse-label',
            'job-mobile-step-mirror', 'job-toc-toggle', 'job-sync-label', 'job-heading-buttons',
            'job-ready-heading', 'job-ready-empty', 'job-ready-list'
            , 'job-process-percent', 'job-process-progress-track', 'job-process-progress-fill',
            'job-process-error', 'job-subprocess-summary', 'job-subprogress-track',
            'job-subprogress-fill', 'job-subprocess-list'
        ].map((id) => [id, document.getElementById(id)]));
        const fileNameNode = document.querySelector('.job-file-name');
        let eventCursor = 0;
        let timer = null;
        let status = tracker.dataset.jobStatus || 'queued';
        let progress = Number(tracker.dataset.progress || 0);
        let pageTotal = Number(tracker.dataset.pageCount || 0);
        let pagesDone = 0;
        let chunkTotal = 0;
        let chunksDone = 0;
        let currentChunk = 0;
        let currentAttempt = 0;
        let maxAttempt = 0;
        let readyChapters = Number(tracker.dataset.readyChapters || 0);
        let lastStage = 'startup';
        const eventIds = new Set();
        const language = () => document.documentElement.lang === 'am' ? 'am' : 'en';
        const tr = (key, params) => {
            const pack = stageCopy[language()] || stageCopy.en;
            let value = pack[key] || stageCopy.en[key] || key;
            if (Array.isArray(value)) value = value[0];
            if (params) Object.keys(params).forEach((name) => { value = value.replace('{' + name + '}', params[name]); });
            return value;
        };
        const stageNames = {
            upload: ['PDF uploaded', 'PDF ተሰቅሏል'], startup: ['Starting', 'በመጀመር ላይ'],
            toc: ['Contents list', 'የይዘት ማውጫ'], extract: ['Full extraction', 'ሙሉ ሰነድ ማውጣት'],
            prepare: ['Text preparation', 'የጽሑፍ ዝግጅት'], structure: ['Chapter structuring', 'ምዕራፍ ማደራጀት'],
            finalize: ['Final review', 'የመጨረሻ ግምገማ']
        };
        const tocDescription = document.querySelector('#job-step-list [data-stage="toc"] > div > p');
        if (tocDescription) {
            tocDescription.dataset.en = 'The opening 15 pages are checked for chapter structure.';
            tocDescription.dataset.am = 'የመጀመሪያዎቹ 15 ገጾች የምዕራፍ መዋቅር እንዲገኝ ይመረመራሉ።';
            tocDescription.textContent = tocDescription.dataset[language()];
        }
        const copyMobileSteps = () => {
            const source = document.getElementById('job-step-list');
            if (!source || !nodes['job-mobile-step-mirror']) return;
            const clone = source.cloneNode(true);
            clone.removeAttribute('id');
            clone.querySelectorAll('[id]').forEach((node) => node.removeAttribute('id'));
            nodes['job-mobile-step-mirror'].replaceChildren(clone);
        };
        copyMobileSteps();
        if (nodes['job-heading-buttons']) nodes['job-heading-buttons'].append(nodes['job-retry-btn'], nodes['job-cancel-btn']);
        if (nodes['job-process-error']) nodes['job-process-error'].append(nodes['job-error']);

        const formatBytes = (value) => {
            const bytes = Number(value || 0);
            return bytes >= 1048576 ? (bytes / 1048576).toFixed(2) + ' MB' : Math.max(1, Math.round(bytes / 1024)) + ' KB';
        };
        nodes['job-file-size'].textContent = formatBytes(tracker.dataset.fileSize);
        if (fileNameNode) fileNameNode.textContent = 'PDF document';

        function setProgress(value) {
            progress = Math.max(0, Math.min(100, Number(value || 0)));
            nodes['job-progress-pct'].textContent = Math.round(progress) + '%';
            nodes['job-progress-fill'].style.width = progress + '%';
            nodes['job-progress-track'].setAttribute('aria-valuenow', String(Math.round(progress)));
            nodes['job-process-percent'].textContent = Math.round(progress) + '%';
            nodes['job-process-progress-fill'].style.width = progress + '%';
            nodes['job-process-progress-track'].setAttribute('aria-valuenow', String(Math.round(progress)));
        }
        function setSubprogress(summary, percent = null) {
            nodes['job-subprocess-summary'].textContent = summary;
            if (percent == null) {
                nodes['job-subprogress-track'].classList.add('hidden');
            } else {
                const pct = Math.max(0, Math.min(100, Math.round(percent)));
                nodes['job-subprogress-track'].classList.remove('hidden');
                nodes['job-subprogress-track'].style.setProperty('--subprogress', pct + '%');
                nodes['job-subprogress-track'].setAttribute('aria-valuenow', String(pct));
                nodes['job-subprogress-fill'].style.width = pct + '%';
            }
        }
        function setStatus(nextStatus) {
            status = nextStatus || status;
            nodes['job-status-pill'].dataset.status = status;
            const statusLabels = {
                uploading: ['Uploading', 'በመስቀል ላይ'], queued: ['Queued', 'ተሰልፏል'],
                extracting: ['Extracting', 'በማውጣት ላይ'], formatting: ['Structuring', 'በማደራጀት ላይ'],
                completed: ['Ready', 'ዝግጁ'], failed: ['Stopped', 'ቆሟል']
            };
            nodes['job-status-pill'].textContent = (statusLabels[status] || [status, status])[language() === 'am' ? 1 : 0];
            nodes['job-pulse-label'].textContent = status === 'completed' ? (language() === 'am' ? 'ዝግጁ' : 'Ready') : status === 'failed' ? (language() === 'am' ? 'ቆሟል' : 'Stopped') : (language() === 'am' ? 'ቀጥታ' : 'Live');
            if (status === 'queued' && language() === 'en') nodes['job-pulse-label'].textContent = 'Queued';
            nodes['job-pulse-label'].dataset.state = ['queued', 'uploading', 'extracting', 'formatting'].includes(status) ? 'active' : '';
            nodes['job-cancel-btn'].classList.toggle('hidden', !['queued', 'uploading', 'extracting', 'formatting'].includes(status));
            nodes['job-retry-btn'].classList.toggle('hidden', status !== 'failed');
        }
        function setStage(stage, fallback) {
            if (!stageOrder.includes(stage)) return;
            lastStage = stage;
            const index = stageOrder.indexOf(stage);
            const title = stageNames[stage] ? stageNames[stage][language() === 'am' ? 1 : 0] : fallback || stage;
            const descriptions = {
                upload: ['Your file is ready for processing.', 'ፋይሉ ለሂደቱ ተዘጋጅቷል።'],
                startup: ['The processing worker is preparing the document job.', 'የስራ ማስኬጃው የሰነዱን ሂደት እያዘጋጀ ነው።'],
                toc: ['The opening pages are being checked for chapter structure.', 'የመጀመሪያዎቹ ገጾች የምዕራፍ መዋቅር እንዲገኝ እየተመረመሩ ነው።'],
                extract: ['Text and scanned pages are being extracted in order.', 'ጽሑፍና የተቃኙ ገጾች በቅደም ተከተል እየወጡ ነው።'],
                prepare: ['The text is being cleaned and divided into sections.', 'ጽሑፉ እየጸዳና ወደ ክፍሎች እየተከፈለ ነው።'],
                structure: ['Gemini cleans each section; the system checks and saves the result.', 'Gemini እያንዳንዱን ክፍል ያጸዳል፤ ስርዓቱ ውጤቱን ያረጋግጥና ያስቀምጣል።'],
                finalize: ['The completed chapters are being checked and prepared for review.', 'የተዘጋጁ ምዕራፎች ለግምገማ እየተፈተሹ ነው።']
            };
            nodes['job-current-stage'].textContent = stageNames[stage] ? stageNames[stage][language() === 'am' ? 1 : 0] : stage;
            nodes['job-current-title'].textContent = fallback && stage === 'structure' ? (language() === 'am' ? 'ምዕራፎቹን በማደራጀት ላይ' : 'Organizing the chapters') : title;
            nodes['job-current-description'].textContent = descriptions[stage][language() === 'am' ? 1 : 0];
            setSubprogress(descriptions[stage][language() === 'am' ? 1 : 0]);
            document.querySelectorAll('#job-step-list > li, #job-mobile-step-mirror li').forEach((item) => {
                const itemIndex = stageOrder.indexOf(item.dataset.stage);
                const state = itemIndex < index ? 'complete' : itemIndex === index ? 'active' : 'upcoming';
                item.dataset.state = state;
                if (state === 'active') item.setAttribute('aria-current', 'step');
                else item.removeAttribute('aria-current');
                const label = item.querySelector('.job-step-state');
                if (label) label.textContent = state === 'complete' ? (language() === 'am' ? 'ተጠናቋል' : 'Done') : state === 'active' ? (language() === 'am' ? 'አሁን' : 'Now') : '';
            });
            const next = stageOrder[Math.min(index + 1, stageOrder.length - 1)];
            const nextTitle = next === 'extract' ? ['Full-document text and OCR', 'ሙሉ ሰነድ ጽሑፍና OCR'] : next === 'prepare' ? ['Clean and divide extracted text', 'የወጣውን ጽሑፍ ማጽዳትና መክፈል'] : next === 'structure' ? ['Organize and validate chapters', 'ምዕራፎችን ማደራጀትና ማረጋገጥ'] : next === 'finalize' ? ['Check the completed draft', 'የተጠናቀቀውን ረቂቅ ማረጋገጥ'] : ['Check the contents page', 'የይዘት ማውጫውን ማረጋገጥ'];
            const nextDesc = next === 'extract' ? ['Read every page and extract OCR text where needed.', 'እያንዳንዱን ገጽ ማንበብና በሚያስፈልግበት OCR ጽሑፍ ማውጣት።'] : next === 'structure' ? ['Gemini cleans the text in sections and the system validates chapter boundaries.', 'Gemini ጽሑፉን በክፍል ያጸዳል፤ ስርዓቱም የምዕራፍ ድንበሮችን ያረጋግጣል።'] : next === 'prepare' ? ['Remove recurring margins and prepare text sections.', 'ተደጋጋሚ የገጽ ጠርዞችን ማስወገድና ክፍሎችን ማዘጋጀት።'] : next === 'finalize' ? ['Check chapter completeness and save your draft.', 'የምዕራፎችን ሙሉነት ማረጋገጥና ረቂቁን ማስቀመጥ።'] : ['Find the chapter list in the opening pages.', 'በመጀመሪያዎቹ ገጾች የምዕራፍ ዝርዝሩን ማግኘት።'];
            nodes['job-next-title'].textContent = nextTitle[language() === 'am' ? 1 : 0];
            nodes['job-next-description'].textContent = nextDesc[language() === 'am' ? 1 : 0];
        }
        function refreshLanguage() {
            if (stageOrder.includes(lastStage)) setStage(lastStage);
            setStatus(status);
            nodes['job-event-list'].querySelectorAll('[data-event-type]').forEach((item) => {
                const event = item._jobEvent;
                if (event) item.querySelector('.job-event-title').textContent = eventTitle(event);
            });
            if (chunkTotal) updateChunkCounter();
            if (pageTotal) updatePageCounter();
        }
        function updatePageCounter() {
            const pct = pageTotal ? Math.min(100, Math.round(pagesDone / pageTotal * 100)) : 0;
            nodes['job-page-count'].textContent = pageTotal ? pagesDone + ' / ' + pageTotal : '—';
            nodes['job-page-ring'].style.setProperty('--ring-progress', pct + '%');
            nodes['job-page-ring-value'].textContent = pct + '%';
            const message = language() === 'am' ? `${pagesDone} / ${pageTotal} ገጾች` : `${pagesDone} of ${pageTotal} pages`;
            nodes['job-extract-counter'].textContent = message;
            nodes['job-extract-counter'].classList.remove('hidden');
            // Page totals remain visible during later stages, but only drive
            // the current-step detail while extraction is active. Otherwise
            // each status poll overwrites the active Gemini chunk progress.
            if (lastStage === 'extract') {
                setSubprogress(`${pagesDone} of ${pageTotal} pages processed`, pct);
            }
        }
        function updateChunkCounter() {
            const display = currentChunk ? currentChunk : chunksDone;
            const message = language() === 'am' ? `ክፍል ${display} / ${chunkTotal} · ${readyChapters} ምዕራፎች ዝግጁ` : `Section ${display} / ${chunkTotal} · ${readyChapters} chapters ready`;
            nodes['job-structure-counter'].textContent = currentAttempt > 1 ? `${message} · ${tr('retryOf', { attempt: currentAttempt, max: maxAttempt || currentAttempt })}` : message;
            nodes['job-structure-counter'].classList.remove('hidden');
            nodes['job-chunk-count'].textContent = chunkTotal ? `${chunksDone} / ${chunkTotal}` : '—';
        }
        function eventTitle(event) {
            const type = event.event_type;
            const details = event.details || {};
            if (type === 'job_queued' || type === 'upload_complete') return tr('upload');
            if (type === 'worker_started') return tr('worker');
            if (type === 'stage_completed' && event.stage === 'toc') return tr('tocDone');
            if (type === 'stage_completed' && event.stage === 'extract') return tr('extractDone');
            if (type === 'stage_completed' && event.stage === 'prepare') return tr('prepareDone');
            if (type === 'metadata_completed') return tr('metadata');
            if (type === 'draft_created') return tr('draft');
            if (type === 'chunk_retry_started') return tr('retrying');
            if (type === 'chunk_retry_passed') return tr('retryPass');
            if (type === 'chunk_attempt_failed') return tr('attemptFail');
            if (type === 'boundary_deferred') return tr('boundaryDeferred');
            if (type === 'chunk_fallback_retained' || type === 'toc_chapters_need_review') return event.message || tr('stageDone');
            if (type === 'chunk_completed') return details.new_chapters > 0 ? tr('chapterReady') : tr('chunkDone');
            if (type === 'gemini_api_retry') return tr('apiRetry');
            if (type === 'gemini_api_failed') return tr('apiFailed');
            if (type === 'job_requeued') return language() === 'am' ? 'ስራው እንደገና ተጀምሯል' : `Job retry ${details.retry_number || ''}`;
            if (type === 'job_completed') return tr('completed');
            if (type === 'job_failed') return tr('failedEvent');
            if (type === 'job_cancelled') return tr('cancelled');
            if (type === 'stage_started') return stageNames[event.stage] ? stageNames[event.stage][language() === 'am' ? 1 : 0] : tr('stageDone');
            if (type === 'page_progress') return tr('progress');
            return event.message || tr('stageDone');
        }
        function eventKind(event) {
            if (['chunk_retry_started', 'gemini_api_retry', 'job_requeued'].includes(event.event_type)) return 'retry';
            if (['job_failed', 'gemini_api_failed', 'chunk_attempt_failed'].includes(event.event_type)) return 'error';
            if (['chunk_fallback_retained', 'toc_chapters_need_review'].includes(event.event_type)) return 'review';
            if (['chunk_retry_passed', 'chunk_completed', 'stage_completed', 'job_completed'].includes(event.event_type)) return 'success';
            return 'info';
        }
        function readyChapterCopy(count) {
            const value = Number(count) || 0;
            if (language() === 'am') {
                return value > 0 ? `${value} ምዕራፍ ለግምገማ ዝግጁ` : 'ሙሉ ምዕራፍ ሲዘጋጅ እዚህ ይታያል';
            }
            if (value === 0) return 'No complete chapters are ready yet; the open chapter is still being assembled.';
            return `${value} ${value === 1 ? 'chapter is' : 'chapters are'} ready for review.`;
        }
        function eventMeta(event) {
            const d = event.details || {};
            const parts = [];
            if (event.stage === 'structure' && d.chunk_index && d.chunk_count) parts.push(language() === 'am' ? `ክፍል ${d.chunk_index}/${d.chunk_count}` : `Section ${d.chunk_index}/${d.chunk_count}`);
            if (d.attempt) parts.push(tr('retryOf', { attempt: d.attempt, max: d.max_attempts || d.attempt }));
            if (d.failure_kind) parts.push(tr('failure_' + d.failure_kind));
            if (d.api_attempt) parts.push(tr('apiProgress', { attempt: d.api_attempt, max: d.max_api_attempts || d.api_attempt }));
            if (event.event_type === 'page_progress' && d.pages_completed) parts.push(tr('pageProgress', { done: d.pages_completed, total: d.total_pages }));
            if (event.event_type === 'chunk_completed' && d.ready_chapters != null) parts.push(`${d.ready_chapters} ${tr('chapters')}`);
            if (event.created_at) {
                const parsed = new Date(event.created_at.replace(' ', 'T') + (/[zZ]|[+-]\d\d:\d\d$/.test(event.created_at) ? '' : 'Z'));
                if (!Number.isNaN(parsed.getTime())) parts.push(new Intl.DateTimeFormat(language() === 'am' ? 'am-ET' : 'en', { hour: 'numeric', minute: '2-digit' }).format(parsed));
            }
            return parts.join(' · ');
        }
        const currentStepRows = new Map();
        function addCurrentStepUpdate(event) {
            if (!event) return;
            const list = nodes['job-subprocess-list'];
            const d = event.details || {};
            const updateKey = event.event_type === 'page_progress' ? 'page_progress' : null;
            const existing = updateKey ? currentStepRows.get(updateKey) : null;
            const label = event.event_type === 'stage_started' || event.event_type === 'stage_completed'
                ? (event.message || eventTitle(event))
                : eventTitle(event);

            if (existing && existing.title.isConnected) {
                const oldTop = list.scrollTop;
                const isAtLatest = oldTop <= 12;
                const oldHeight = isAtLatest ? 0 : list.scrollHeight;
                existing.title.textContent = label;
                existing.meta.textContent = eventMeta(event);
                if (existing.detail) existing.detail.textContent = `${d.pages_completed || 0} of ${d.total_pages || pageTotal} pages processed.`;
                list.scrollTop = isAtLatest ? 0 : oldTop + (list.scrollHeight - oldHeight);
                return;
            }

            const oldTop = list.scrollTop;
            const isAtLatest = oldTop <= 12;
            const oldHeight = isAtLatest ? 0 : list.scrollHeight;
            const item = document.createElement('li');
            item.dataset.kind = eventKind(event);
            item.dataset.eventType = event.event_type;
            const title = document.createElement('strong');
            title.className = 'job-subprocess-item-title';
            title.textContent = label;
            const meta = document.createElement('small');
            meta.className = 'job-subprocess-item-meta';
            meta.textContent = eventMeta(event);
            item.append(title, meta);

            let detail = '';
            if (event.event_type === 'stage_started' && event.stage === 'toc') {
                detail = `Checking the first ${d.pages_to_check || 15} PDF pages for the contents list.`;
            } else if (event.event_type === 'stage_started' && event.stage === 'extract') {
                detail = d.chapter_count ? `The contents list has ${d.chapter_count} chapters. Extracting the full document now.` : 'Extracting the full document now.';
            } else if (event.event_type === 'stage_started' && event.stage === 'structure') {
                detail = d.chunk_count ? `Organizing ${d.chapter_count || 'the listed'} chapters across ${d.chunk_count} text sections.` : '';
            } else if (event.event_type === 'stage_completed' && event.stage === 'toc') {
                const source = d.source ? `Detected by ${d.source}.` : '';
                detail = `${d.chapter_count || (d.entries || []).length} chapters found. ${source}`.trim();
            } else if (event.event_type === 'stage_completed' && event.stage === 'extract') {
                detail = `${d.pages_completed || d.total_pages || pageTotal} pages extracted${d.is_scanned ? ' · scanned pages included' : ''}${d.image_count ? ` · ${d.image_count} images retained` : ''}.`;
            } else if (event.event_type === 'chunking_complete') {
                detail = `${d.chunk_count || chunkTotal} text sections prepared for Gemini.`;
            } else if (event.event_type === 'chunk_started') {
                const pages = d.start_page ? (d.end_page && d.end_page !== d.start_page ? ` · PDF pages ${d.start_page}–${d.end_page}` : ` · PDF page ${d.start_page}`) : '';
                detail = `Gemini is processing section ${d.chunk_index} of ${d.chunk_count}${pages}. ${readyChapterCopy(readyChapters)}`;
            } else if (event.event_type === 'chunk_completed') {
                const chapters = Array.isArray(d.closed_chapters) ? d.closed_chapters : [];
                detail = `Section saved. ${readyChapterCopy(d.ready_chapters ?? readyChapters)}`;
                if (chapters.length) {
                    const chapterList = document.createElement('ul');
                    chapterList.className = 'job-subprocess-chapters';
                    chapters.forEach((chapter) => {
                        const row = document.createElement('li');
                        const range = chapter.start_page ? (chapter.end_page && chapter.end_page !== chapter.start_page ? ` · pp. ${chapter.start_page}–${chapter.end_page}` : ` · p. ${chapter.start_page}`) : '';
                        row.textContent = `${chapter.title || 'Chapter'}${range}`;
                        chapterList.append(row);
                    });
                    item.append(chapterList);
                }
            } else if (event.event_type === 'page_progress') {
                detail = `${d.pages_completed || 0} of ${d.total_pages || pageTotal} pages processed.`;
            } else if (event.event_type === 'chunk_retry_started' || event.event_type === 'chunk_attempt_failed' || event.event_type === 'chunk_retry_passed') {
                detail = `Section ${d.chunk_index || currentChunk} of ${d.chunk_count || chunkTotal} · ${tr('retryOf', { attempt: d.attempt || currentAttempt || 1, max: d.max_attempts || maxAttempt || 3 })}.`;
            } else if (event.event_type === 'gemini_api_retry') {
                detail = `Gemini request ${d.api_attempt || 1} of up to ${d.max_api_attempts || d.api_attempt || 1}. The worker will retry automatically.`;
            } else if (event.event_type === 'gemini_api_failed') {
                detail = 'Gemini could not complete this request after its API retries.';
            } else if (event.event_type === 'metadata_started') {
                detail = 'Preparing the book title, language, and display details.';
            } else if (event.event_type === 'metadata_completed') {
                detail = 'Title, language, and display details are ready.';
            } else if (event.event_type === 'draft_created') {
                detail = 'A reusable draft is ready to receive completed chapters.';
            } else if (event.event_type === 'stage_completed' && event.stage === 'prepare') {
                detail = `${chunkTotal || d.chunk_count || 'Text'} sections are prepared for chapter structuring.`;
            } else if (event.event_type === 'stage_started' && event.stage === 'finalize') {
                detail = 'Checking the assembled chapters and preparing the draft for review.';
            } else if (event.event_type === 'toc_chapters_need_review') {
                detail = `${d.missing_count || 0} contents-list entries need a placement check in the draft.`;
            } else if (event.event_type === 'chunk_fallback_retained' || event.event_type === 'boundary_deferred' || event.event_type === 'job_failed' || event.event_type === 'job_cancelled') {
                detail = event.message || '';
            }
            if (detail) {
                const paragraph = document.createElement('p');
                paragraph.textContent = detail;
                item.append(paragraph);
                item._detailParagraph = paragraph;
            }

            if (event.event_type === 'stage_completed' && event.stage === 'toc' && Array.isArray(d.entries)) {
                const toc = document.createElement('ol');
                toc.className = 'job-subprocess-toc';
                d.entries.forEach((entry) => {
                    const row = document.createElement('li');
                    const page = entry.page_hint == null ? '' : ` · p. ${entry.page_hint}`;
                    row.textContent = `${entry.title || `Chapter ${entry.index || ''}`}${page}`;
                    toc.append(row);
                });
                item.append(toc);
            }

            list.prepend(item);
            if (updateKey) currentStepRows.set(updateKey, { title, meta, detail: item._detailParagraph });
            while (list.children.length > 100) list.lastElementChild.remove();
            list.scrollTop = isAtLatest ? 0 : oldTop + (list.scrollHeight - oldHeight);
        }
        function addEvent(event) {
            if (!event || eventIds.has(event.event_id)) return;
            eventIds.add(event.event_id);
            const empty = nodes['job-event-list'].querySelector('.job-empty-event');
            if (empty) empty.remove();
            const item = document.createElement('li');
            item.dataset.kind = eventKind(event);
            item.dataset.eventType = event.event_type;
            item._jobEvent = event;
            const mark = document.createElement('span'); mark.className = 'job-event-mark'; mark.setAttribute('aria-hidden', 'true');
            const copy = document.createElement('div');
            const title = document.createElement('strong'); title.className = 'job-event-title'; title.textContent = eventTitle(event);
            const meta = document.createElement('span'); meta.className = 'job-event-meta'; meta.textContent = eventMeta(event);
            copy.append(title, meta); item.append(mark, copy);
            nodes['job-event-list'].prepend(item);
            nodes['job-event-count'].textContent = String(eventIds.size);
        }
        function renderReadyChapters(job) {
            const chapters = Array.isArray(job.ready_chapter_list) ? job.ready_chapter_list : [];
            const slug = job.book_slug || tracker.dataset.bookSlug;
            readyChapters = Number(job.ready_chapters ?? chapters.length ?? readyChapters);
            nodes['job-chapter-count'].textContent = String(readyChapters);
            nodes['job-ready-heading'].textContent = readyChapters === 0
                ? (language() === 'am' ? 'ምዕራፎች ገና አልተዘጋጁም' : 'No chapters ready yet')
                : language() === 'am'
                    ? `${readyChapters} ምዕራፍ ለግምገማ ዝግጁ`
                    : `${readyChapters} ${readyChapters === 1 ? 'chapter' : 'chapters'} ready for review`;
            const fragment = document.createDocumentFragment();
            chapters.forEach((chapter) => {
                if (!slug || chapter.id == null) return;
                const item = document.createElement('li');
                const link = document.createElement('a');
                link.href = `/books/${encodeURIComponent(slug)}/edit?chapter=${encodeURIComponent(chapter.id)}`;
                link.textContent = chapter.title || `Chapter ${chapter.id}`;
                item.append(link);
                if (chapter.needs_review) {
                    const note = document.createElement('span');
                    note.className = 'job-ready-review-note';
                    note.textContent = 'Review boundary';
                    item.append(note);
                }
                fragment.append(item);
            });
            nodes['job-ready-list'].replaceChildren(fragment);
            nodes['job-ready-empty'].classList.toggle('hidden', nodes['job-ready-list'].children.length > 0);
            if (nodes['job-ready-list'].children.length && slug) {
                const firstChapterId = chapters.find((chapter) => chapter.id != null)?.id || 1;
                nodes['job-preview-button'].href = `/books/${encodeURIComponent(slug)}/edit?chapter=${encodeURIComponent(firstChapterId)}`;
            }
        }
        function handleEvent(event) {
            const d = event.details || {};
            addCurrentStepUpdate(event);
            if (event.event_type === 'upload_complete' && d.filename && fileNameNode) {
                fileNameNode.textContent = d.filename;
                fileNameNode.title = d.filename;
            }
            if (event.event_type === 'stage_started') {
                setStage(event.stage, event.message);
                if (event.message) setSubprogress(event.message);
            }
            if (event.event_type === 'stage_completed') {
                if (event.stage === 'toc' && Array.isArray(d.entries)) renderToc(d.entries);
                if (event.stage === 'extract' && d.total_pages) { pageTotal = Number(d.total_pages); pagesDone = pageTotal; updatePageCounter(); }
            }
            if (event.event_type === 'page_progress') {
                pageTotal = Number(d.total_pages || pageTotal);
                pagesDone = Number(d.pages_completed || pagesDone);
                updatePageCounter();
                const pageProgress = pageTotal ? (pagesDone / pageTotal) * 100 : null;
                const pageSummary = language() === 'am'
                    ? `${pagesDone} / ${pageTotal} ገጾች ተሰርተዋል`
                    : `${pagesDone} of ${pageTotal} pages processed`;
                setSubprogress(pageSummary, pageProgress);
            }
            if (event.event_type === 'chunking_complete') {
                chunkTotal = Number(d.chunk_count || chunkTotal);
                nodes['job-prepare-counter'].textContent = language() === 'am' ? `${chunkTotal} ክፍሎች ተዘጋጅተዋል` : `${chunkTotal} sections prepared`;
                nodes['job-prepare-counter'].classList.remove('hidden');
                setSubprogress(`${chunkTotal} text sections prepared for chapter structuring.`, 100);
            }
            if (event.event_type === 'chunk_started') {
                currentChunk = Number(d.chunk_index || currentChunk); chunkTotal = Number(d.chunk_count || chunkTotal); currentAttempt = 1; maxAttempt = 3;
                setStage('structure'); updateChunkCounter();
                nodes['job-current-task'].classList.remove('hidden');
                const activeRange = d.start_page ? (d.end_page && d.end_page !== d.start_page ? ` · pages ${d.start_page}–${d.end_page}` : ` · page ${d.start_page}`) : '';
                setSubprogress(`Working on section ${currentChunk} of ${chunkTotal}${activeRange}. ${readyChapters} ${readyChapters === 1 ? 'chapter is' : 'chapters are'} ready for review.`, chunkTotal ? ((currentChunk - 1) / chunkTotal) * 100 : null);
                const range = d.start_page ? (d.end_page && d.end_page !== d.start_page ? `${d.start_page}–${d.end_page}` : String(d.start_page)) : '';
                nodes['job-current-task'].textContent = language() === 'am' ? `ክፍል ${currentChunk}/${chunkTotal}${range ? ` · ገጽ ${range}` : ''}` : `Working on section ${currentChunk} of ${chunkTotal}${range ? ` · pages ${range}` : ''}`;
            }
            if (event.event_type === 'chunk_retry_started' || event.event_type === 'chunk_attempt_failed' || event.event_type === 'chunk_retry_passed') {
                currentChunk = Number(d.chunk_index || currentChunk); chunkTotal = Number(d.chunk_count || chunkTotal);
                currentAttempt = Number(d.attempt || currentAttempt); maxAttempt = Number(d.max_attempts || maxAttempt || 3);
                setStage('structure'); updateChunkCounter();
                nodes['job-live-message'].textContent = event.event_type === 'chunk_retry_started' ? tr('retrying') + ' · ' + tr('retryOf', { attempt: currentAttempt, max: maxAttempt }) : eventTitle(event);
                if (event.event_type === 'chunk_retry_started') nodes['job-current-title'].textContent = tr('retrying');
                setSubprogress(eventTitle(event) + ` · section ${currentChunk} of ${chunkTotal} · ${tr('retryOf', { attempt: currentAttempt, max: maxAttempt })}`);
            }
            if (event.event_type === 'chunk_completed') {
                chunksDone = Math.max(chunksDone, Number(d.chunk_index || 0)); currentChunk = 0; currentAttempt = 0;
                readyChapters = Number(d.ready_chapters || readyChapters);
                nodes['job-chapter-count'].textContent = String(readyChapters); updateChunkCounter();
                const pageRange = d.start_page
                    ? (d.end_page && d.end_page !== d.start_page ? ` · pages ${d.start_page}–${d.end_page}` : ` · page ${d.start_page}`)
                    : '';
                setSubprogress(`Section ${d.chunk_index} of ${d.chunk_count}${pageRange} saved. ${readyChapters} ${readyChapters === 1 ? 'chapter is' : 'chapters are'} ready for review.`, d.chunk_count ? (Number(d.chunk_index) / Number(d.chunk_count)) * 100 : null);
                nodes['job-current-task'].classList.add('hidden');
            }
            if (event.event_type === 'gemini_api_retry' || event.event_type === 'gemini_api_failed') {
                setStage(event.stage || 'structure');
                nodes['job-live-message'].textContent = eventTitle(event) + (d.api_attempt ? ' · ' + tr('apiProgress', { attempt: d.api_attempt, max: d.max_api_attempts || d.api_attempt }) : '');
            }
            if (event.event_type === 'job_failed' && stageOrder.includes(event.stage)) {
                setStage(event.stage);
            }
            if (event.event_type === 'stage_completed' && event.stage === 'finalize') {
                nodes['job-current-title'].textContent = tr('complete');
            }
        }
        function renderToc(entries) {
            if (!Array.isArray(entries)) return;
            const cleanEntries = entries.map((entry) => ({
                title: String(entry.title || '').trim(),
                page_hint: entry.page_hint
            })).filter((entry) => entry.title);
            setSubprogress(`${cleanEntries.length} chapters detected in the contents list. The detected titles and page hints are listed below.`);
        }
        function applyJob(job) {
            setStatus(job.status);
            setProgress(job.progress_percent || 0);
            // The error panel describes the current job state. A retry can move a
            // failed job back to queued while the old failure text is still in DOM.
            if (job.status !== 'failed') {
                nodes['job-error'].classList.add('hidden');
                nodes['job-error-message'].textContent = '';
                nodes['job-error-detail'].textContent = '';
            }
            if (job.page_count) {
                pageTotal = Number(job.page_count);
                // Do not infer pages from overall percentage. Historical page_progress
                // events replay the real count; until then show 0 / total.
                updatePageCounter();
            }
            renderReadyChapters(job);
            nodes['job-live-message'].textContent = job.stage_message || job.status;
            const slug = job.book_slug || tracker.dataset.bookSlug;
            if (slug && readyChapters > 0) {
                const firstChapterId = job.ready_chapter_list?.find((chapter) => chapter.id != null)?.id || 1;
                const url = '/books/' + encodeURIComponent(slug) + '/edit?chapter=' + encodeURIComponent(firstChapterId);
                nodes['job-preview-button'].href = url;
            }
            if (job.status === 'completed') {
                if (timer) clearInterval(timer);
                setStage('finalize'); nodes['job-current-title'].textContent = tr('complete');
                document.querySelectorAll('#job-step-list > li, #job-mobile-step-mirror li').forEach((item) => {
                    item.dataset.state = 'complete';
                    const label = item.querySelector('.job-step-state');
                    if (label) label.textContent = language() === 'am' ? 'ተጠናቋል' : 'Done';
                });
                nodes['job-action-message'].textContent = language() === 'am' ? 'ረቂቁ ለግምገማ ዝግጁ ነው።' : 'Your draft is ready for review.';
                if (slug) { nodes['job-edit-button'].href = '/books/' + encodeURIComponent(slug) + '/edit'; nodes['job-read-button'].href = '/books/' + encodeURIComponent(slug); }
                nodes['job-edit-button'].classList.toggle('hidden', !slug); nodes['job-read-button'].classList.toggle('hidden', !slug);
                nodes['job-cancel-btn'].classList.add('hidden'); setProgress(100);
            } else if (job.status === 'failed') {
                if (timer) clearInterval(timer);
                const errorText = String(job.error_message || '');
                const chunkFailure = errorText.match(/Chunk\s+(\d+)\s*\/\s*(\d+)\s+failed/i);
                const failedStage = stageOrder.includes(lastStage) ? lastStage : 'startup';
                const stageLabel = stageNames[failedStage]?.[language() === 'am' ? 1 : 0] || failedStage;
                nodes['job-error'].classList.remove('hidden');
                nodes['job-error-title'].textContent = chunkFailure
                    ? 'Gemini response could not be accepted'
                    : (language() === 'am' ? 'ሂደቱ ቆሟል' : 'Processing stopped');
                nodes['job-error-message'].textContent = chunkFailure
                    ? `Gemini could not complete section ${chunkFailure[1]} of ${chunkFailure[2]} after retry. Processing stopped during ${stageLabel}.`
                    : (job.error_message || tr('failed'));
                nodes['job-error-detail'].textContent = errorText || tr('failed');
                nodes['job-current-stage'].textContent = language() === 'am' ? 'ሂደቱ ቆሟል' : `Stopped · ${stageLabel}`;
                nodes['job-current-title'].textContent = chunkFailure
                    ? `Section ${chunkFailure[1]} of ${chunkFailure[2]} failed`
                    : tr('failed');
                nodes['job-current-description'].textContent = chunkFailure
                    ? 'The response did not pass validation. The job is stopped; it is not still processing.'
                    : (job.error_message || tr('failed'));
                setSubprogress(
                    chunkFailure
                        ? `Section ${chunkFailure[1]} of ${chunkFailure[2]} failed after retry. No further sections are being processed.`
                        : (job.error_message || 'Processing stopped.'),
                    null
                );
                nodes['job-action-message'].textContent = language() === 'am' ? 'ስራውን እንደገና ማስኬድ ወይም ሌላ PDF መስቀል ይችላሉ።' : 'You can retry this job or upload a different PDF.';
                document.querySelectorAll('#job-step-list > li, #job-mobile-step-mirror li').forEach((item) => {
                    if (item.dataset.stage === failedStage) {
                        item.dataset.state = 'failed';
                        item.removeAttribute('aria-current');
                        const label = item.querySelector('.job-step-state');
                        if (label) label.textContent = language() === 'am' ? 'ቆሟል' : 'Stopped';
                    }
                });
            }
        }
        async function pollOnce() {
            try {
                const response = await fetch('/api/jobs/' + encodeURIComponent(jobId) + '?after_event_id=' + eventCursor, { headers: { 'Accept': 'application/json' } });
                if (!response.ok) return;
                const job = await response.json();
                (job.events || []).forEach((event) => {
                    try {
                        handleEvent(event);
                    } catch (error) {
                        // A malformed/stale event must not block applying the
                        // authoritative job status returned alongside it.
                        console.error('Could not render PDF job event', event.event_id, error);
                    }
                    eventCursor = Math.max(eventCursor, Number(event.event_id || 0));
                });
                applyJob(job);
            } catch (_) { /* A later poll recovers temporary connection failures. */ }
        }
        async function postAction(action, button) {
            if (button) button.disabled = true;
            try {
                const response = await fetch('/api/jobs/' + encodeURIComponent(jobId) + '/' + action, { method: 'POST', headers: { 'Accept': 'application/json' } });
                const data = await response.json();
                if (!response.ok) throw new Error(data.error || 'Request failed');
                nodes['job-error'].classList.add('hidden');
                nodes['job-live-message'].textContent = data.stage_message || (action === 'retry' ? tr('queued') : tr('cancelled'));
                setStatus(data.status);
                if (action === 'retry') {
                    nodes['job-current-title'].textContent = tr('queued');
                    if (timer) clearInterval(timer);
                    await pollOnce(); timer = setInterval(pollOnce, 3500);
                } else {
                    await pollOnce();
                }
            } catch (error) {
                // A failed job cannot be cancelled. Poll for the authoritative
                // state instead of replacing its useful failure with that stale
                // cancellation response (or showing it after a retry was queued).
                if (action === 'cancel') {
                    await pollOnce();
                    return;
                }
                nodes['job-error'].classList.remove('hidden');
                nodes['job-error-message'].textContent = error.message || 'Could not complete the request.';
                nodes['job-error-detail'].textContent = error.message || '';
            } finally { if (button) button.disabled = false; }
        }
        nodes['job-retry-btn'].addEventListener('click', (event) => postAction('retry', event.currentTarget));
        nodes['job-cancel-btn'].addEventListener('click', (event) => postAction('cancel', event.currentTarget));
        document.addEventListener('click', (event) => {
            const button = event.target.closest('.job-toc-toggle');
            if (!button) return;
            const list = button.parentElement.querySelector('ol');
            if (!list) return;
            const open = list.classList.toggle('hidden') === false;
            button.setAttribute('aria-expanded', String(open));
        });
        setStatus(status); setProgress(progress); setStage(status === 'extracting' ? 'extract' : status === 'formatting' ? 'structure' : status === 'completed' ? 'finalize' : 'startup');
        if (pageTotal) { pagesDone = 0; updatePageCounter(); }
        const langObserver = new MutationObserver(refreshLanguage);
        langObserver.observe(document.documentElement, { attributes: true, attributeFilter: ['lang'] });
        pollOnce();
        if (!['completed', 'failed'].includes(status)) timer = setInterval(pollOnce, 3500);
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init, { once: true });
    else init();
})();
