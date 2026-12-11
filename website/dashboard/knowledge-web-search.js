(function () {
  'use strict';

  var active = null;
  var shell = null;
  var state = { run: null, offset: 0, selected: 0, gapId: '', knowledgeId: '', mode: 'saved_keywords', candidateOffset: 0, candidateTotal: 0, candidateSelectedIds: new Set(), importSummary: null };
  var observer = null;
  var selectedProviderChecks = {};

  function fa() { return (document.documentElement.lang || 'en').slice(0, 2) === 'fa' || document.documentElement.dir === 'rtl'; }
  function tr(en, faText) { return fa() ? faText : en; }
  function formatCount(value) { return new Intl.NumberFormat(fa() ? 'fa-IR' : 'en-US').format(Number(value) || 0); }
  function node(tag, cls, text) {
    var value = document.createElement(tag);
    if (cls) value.className = cls;
    if (text !== undefined && text !== null) value.textContent = String(text);
    return value;
  }
  function live() { return window.AIOL_LIVE_STATE && window.AIOL_LIVE_STATE(); }
  function api(path, method, body, raw) {
    var session = live();
    if (!session) return Promise.reject(new Error(tr('Connect to Cloud Core first.', 'ابتدا به Cloud Core متصل شوید.')));
    var headers = { Authorization: 'Bearer ' + session.token };
    if (body && !raw) headers['Content-Type'] = 'application/json';
    return fetch(String(session.base).replace(/\/+$/, '') + '/api/v1' + path, {
      method: method || 'GET', headers: headers,
      body: body ? (raw ? body : JSON.stringify(body)) : undefined
    }).then(function (response) {
      if (response.status === 204) return null;
      return response.text().then(function (rawText) {
        var payload = null;
        try { payload = rawText ? JSON.parse(rawText) : null; } catch (_) {}
        if (!response.ok) {
          var detail = payload && (payload.detail || payload.message);
          throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail || ('HTTP ' + response.status)));
        }
        return payload;
      });
    });
  }
  function button(label, primary) {
    var value = node('button', primary ? 'btn btn--primary' : 'btn btn--quiet', label);
    value.type = 'button';
    return value;
  }
  function labelField(caption, input) {
    var wrapper = node('label', 'field');
    wrapper.appendChild(node('span', 'field__label', caption));
    wrapper.appendChild(input);
    return wrapper;
  }
  function makeSelect(caption, placeholder) {
    var input = node('select');
    var option = node('option', null, placeholder || tr('Choose…', 'انتخاب کنید…'));
    option.value = '';
    input.appendChild(option);
    return { input: input, wrapper: labelField(caption, input) };
  }
  function appendOption(select, value, caption) {
    var option = node('option', null, caption);
    option.value = value;
    select.appendChild(option);
  }
  function statusText(target, message, error) {
    target.textContent = message || '';
    target.classList.toggle('is-error', !!error);
    target.setAttribute(error ? 'role' : 'aria-live', error ? 'alert' : 'polite');
  }
  function ensureStyle() {
    if (document.getElementById('aiol-web-search-style')) return;
    var style = node('style');
    style.id = 'aiol-web-search-style';
    style.textContent = [
      '.aiol-ws{position:fixed;inset:0;z-index:100000;display:flex;flex-direction:column;background:var(--surface,#0b1020);color:var(--text,#edf1fa);font:500 14px/1.55 var(--font-sans,system-ui,sans-serif);overflow:auto}',
      '.aiol-ws[hidden]{display:none}.aiol-ws *{box-sizing:border-box}.aiol-ws__top{position:sticky;top:0;z-index:2;display:flex;justify-content:space-between;align-items:center;padding:14px clamp(16px,4vw,48px);border-bottom:1px solid var(--border,rgba(255,255,255,.12));background:color-mix(in srgb,var(--surface,#0b1020) 92%,transparent);backdrop-filter:blur(14px)}',
      '.aiol-ws__brand{display:flex;align-items:center;gap:12px}.aiol-ws__mark{display:grid;place-items:center;width:38px;height:38px;border-radius:13px;background:linear-gradient(135deg,#7357f5,#18b6c9);color:#fff;font-weight:700}.aiol-ws__brand strong{display:block;font-size:15px}.aiol-ws__brand small{color:var(--text-muted,#9aa5b8)}.aiol-ws__main{width:min(1180px,100%);margin:0 auto;padding:clamp(18px,4vw,42px)}',
      '.aiol-ws__heading{display:flex;justify-content:space-between;align-items:flex-start;gap:18px;margin-bottom:22px}.aiol-ws__heading h1{font-size:clamp(24px,3vw,34px);margin:0 0 6px}.aiol-ws__heading p{max-width:720px;color:var(--text-muted,#9aa5b8);margin:0}.aiol-ws__tabs{display:flex;gap:8px;flex-wrap:wrap;margin:22px 0}.aiol-ws__tab[aria-selected=true]{background:var(--accent,#7357f5);color:#fff;border-color:transparent}.aiol-ws__panel{padding:clamp(16px,3vw,28px);border:1px solid var(--border,rgba(255,255,255,.12));border-radius:20px;background:var(--surface-raised,rgba(255,255,255,.035));box-shadow:0 18px 55px rgba(0,0,0,.16);margin-block:16px}.aiol-ws__toolbar{display:flex;gap:12px;align-items:end;flex-wrap:wrap}.aiol-ws__toolbar>.field{flex:1 1 180px}.aiol-ws__toolbar .field textarea{min-height:98px}.aiol-ws__notice{color:var(--text-muted,#9aa5b8);min-height:24px;margin:10px 0}.aiol-ws__notice.is-error{color:#ff8b8b}.aiol-ws__stats{display:flex;gap:8px;flex-wrap:wrap;margin-block:14px}.aiol-ws__pill{display:inline-flex;gap:6px;align-items:center;border:1px solid var(--border,rgba(255,255,255,.12));border-radius:99px;padding:5px 10px;color:var(--text-muted,#9aa5b8);font-size:12px}.aiol-ws__pill--new{color:#76e1ae}.aiol-ws__pill--changed{color:#ffd27c}.aiol-ws__pill--saved{color:#93b6ff}.aiol-ws__result{display:grid;grid-template-columns:24px minmax(0,1fr);gap:12px;padding:18px 4px;border-top:1px solid var(--border,rgba(255,255,255,.1))}.aiol-ws__result h3{font-size:17px;margin:2px 0 4px}.aiol-ws__result a{color:#87a9ff;text-decoration:none}.aiol-ws__result a:hover{text-decoration:underline}.aiol-ws__url{color:#70cda7;font-size:12px;overflow-wrap:anywhere}.aiol-ws__snippet{color:var(--text-muted,#a5afbf);margin:8px 0}.aiol-ws__match{font-size:12px;color:var(--text-subtle,#8993a5)}.aiol-ws__pager{display:flex;justify-content:space-between;align-items:center;gap:10px;padding-top:14px}.aiol-ws__card{border:1px solid var(--border,rgba(255,255,255,.1));border-radius:14px;padding:14px;margin-block:10px}.aiol-ws__card p{margin:6px 0;color:var(--text-muted,#a5afbf)}.aiol-ws__credential{display:grid;grid-template-columns:minmax(180px,1fr) minmax(220px,1fr) auto auto;gap:10px;align-items:end}.aiol-ws__provider-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}.aiol-ws__provider-option{display:flex;gap:8px;align-items:flex-start;border:1px solid var(--border,rgba(255,255,255,.1));border-radius:10px;padding:9px}.aiol-ws__provider-option input{margin-top:4px}.aiol-ws__manual{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}.aiol-ws__manual>.aiol-ws__panel{margin:0}.aiol-ws__hidden{display:none!important}.aiol-ws__close{border-radius:50%;width:42px;height:42px;padding:0;font-size:20px}.aiol-ws__select-all{display:flex;gap:9px;align-items:center}.aiol-ws__empty{padding:24px;border:1px dashed var(--border,rgba(255,255,255,.16));border-radius:14px;text-align:center;color:var(--text-muted,#9aa5b8)}.aiol-ws__history{display:grid;gap:10px}.aiol-ws__history button{width:100%;text-align:start}.aiol-ws__file{display:block;border:1px dashed var(--border,rgba(255,255,255,.2));padding:14px;border-radius:12px;width:100%}.aiol-ws__summary{display:flex;justify-content:space-between;gap:10px;align-items:center}.aiol-ws__summary h2{margin:0}.aiol-ws__muted{color:var(--text-muted,#9aa5b8)}@media(max-width:720px){.aiol-ws__heading{display:block}.aiol-ws__manual,.aiol-ws__provider-grid{grid-template-columns:1fr}.aiol-ws__credential{grid-template-columns:1fr}.aiol-ws__toolbar>.field{flex-basis:100%}}'
    ].join('\n');
    document.head.appendChild(style);
  }
  function createShell() {
    if (shell) return shell;
    ensureStyle();
    shell = node('div', 'aiol-ws');
    shell.id = 'aiol-knowledge-web-search';
    shell.hidden = true;
    shell.setAttribute('role', 'dialog');
    shell.setAttribute('aria-modal', 'true');
    shell.setAttribute('aria-labelledby', 'aiol-ws-title');
    var top = node('header', 'aiol-ws__top');
    var brand = node('div', 'aiol-ws__brand');
    brand.appendChild(node('span', 'aiol-ws__mark', 'A'));
    var brandCopy = node('div');
    brandCopy.appendChild(node('strong', null, tr('Knowledge source discovery', 'کشف منابع دانش')));
    brandCopy.appendChild(node('small', null, tr('Search · compare · review · update', 'جست‌وجو · مقایسه · بازبینی · به‌روزرسانی')));
    brand.appendChild(brandCopy);
    var close = button('×'); close.classList.add('aiol-ws__close'); close.setAttribute('aria-label', tr('Close search workspace', 'بستن صفحه جست‌وجو'));
    close.addEventListener('click', closeWorkspace);
    top.appendChild(brand); top.appendChild(close); shell.appendChild(top);
    var main = node('main', 'aiol-ws__main');
    var heading = node('div', 'aiol-ws__heading');
    var headingCopy = node('div');
    headingCopy.appendChild(node('h1', null, tr('Search and update with traceable sources', 'جست‌وجو و به‌روزرسانی با منابع قابل‌ردیابی')));
    headingCopy.appendChild(node('p', null, tr(
      'Searches are saved with their terms and results. Compare new, changed, repeated, and already saved pages before choosing what to read into this knowledge.',
      'عبارت‌ها و نتیجه‌های جست‌وجو ثبت می‌شوند. پیش از خواندن منابع در دانش، نتیجه‌های تازه، تغییرکرده، تکراری و ازقبل‌ذخیره‌شده را مقایسه و انتخاب کنید.'
    )));
    heading.appendChild(headingCopy); main.appendChild(heading);
    var notice = node('p', 'aiol-ws__notice'); notice.setAttribute('role', 'status'); main.appendChild(notice);
    var tabs = node('div', 'aiol-ws__tabs');
    var tabSpecs = [
      ['search', tr('Search results', 'نتایج جست‌وجو')],
      ['manual', tr('Add URL or file', 'افزودن لینک یا فایل')],
      ['analyze', tr('Analyze into knowledge', 'تحلیل در دانش')],
      ['history', tr('Search history', 'سابقهٔ جست‌وجو')]
    ];
    var panels = {};
    tabSpecs.forEach(function (spec) {
      var tab = button(spec[1]); tab.classList.add('aiol-ws__tab'); tab.setAttribute('aria-selected', 'false');
      tab.addEventListener('click', function () { showTab(spec[0]); });
      tabs.appendChild(tab); panels[spec[0]] = { tab: tab, panel: node('section', 'aiol-ws__panel') };
    });
    main.appendChild(tabs);
    shell.appendChild(main);
    document.body.appendChild(shell);

    buildSearchPanel(panels.search.panel, notice);
    buildManualPanel(panels.manual.panel, notice);
    buildAnalyzePanel(panels.analyze.panel, notice);
    buildHistoryPanel(panels.history.panel, notice);
    Object.keys(panels).forEach(function (key) { main.appendChild(panels[key].panel); });
    active = { notice: notice, panels: panels };
    showTab('search');
    shell.addEventListener('click', function (event) { if (event.target === shell) closeWorkspace(); });
    document.addEventListener('keydown', function (event) { if (!shell.hidden && event.key === 'Escape') closeWorkspace(); });
    return shell;
  }
  function showTab(name) {
    if (!active) return;
    Object.keys(active.panels).forEach(function (key) {
      var chosen = key === name;
      active.panels[key].panel.hidden = !chosen;
      active.panels[key].tab.setAttribute('aria-selected', chosen ? 'true' : 'false');
    });
    if (name === 'history') loadHistory();
    if (name === 'analyze') loadCandidateDocuments();
  }
  function closeWorkspace() {
    if (shell) shell.hidden = true;
    document.body.style.overflow = '';
  }
  function openWorkspace(options) {
    createShell();
    options = options || {};
    var priorKnowledgeId = state.knowledgeId;
    state.knowledgeId = options.knowledgeObjectId || state.knowledgeId || '';
    if (priorKnowledgeId && state.knowledgeId !== priorKnowledgeId) {
      state.candidateSelectedIds.clear(); state.candidateUpdateQueued = false; state.candidateOffset = 0;
    }
    state.gapId = options.gapId || '';
    state.run = null; state.offset = 0; state.selected = 0;
    state.candidateSelectedIds.clear(); state.candidateUpdateQueued = false; state.candidateOffset = 0;
    shell.hidden = false;
    document.body.style.overflow = 'hidden';
    statusText(active.notice, tr('Loading your knowledge and search settings…', 'در حال بارگذاری دانش و تنظیمات جست‌وجو…'));
    loadKnowledgeOptions().then(function () {
      if (options.mode) searchMode.value = options.mode;
      else searchMode.value = state.gapId ? 'gap_auto' : 'saved_keywords';
      state.mode = searchMode.value;
      return loadGaps();
    }).then(function () { return loadProviderStatus(); })
      .then(function () { renderMode(); statusText(active.notice, tr('Ready. Search history and source choices are scoped to this knowledge.', 'آماده است. سابقهٔ جست‌وجو و انتخاب منابع به همین دانش محدود است.')); })
      .catch(function (error) { statusText(active.notice, error.message, true); });
    showTab('search');
  }
  function buildSearchPanel(panel, notice) {
    panel.appendChild(node('div', 'aiol-ws__summary'));
    var intro = node('div'); intro.appendChild(node('h2', null, tr('Search the web', 'جست‌وجوی وب')));
    intro.appendChild(node('p', 'aiol-ws__muted', tr('Knowledge refresh reruns saved keyword and long-tail queries. Gap searches can be generated from the selected gap or entered manually.', 'به‌روزرسانی دانش، کلیدواژه‌ها و عبارت‌های طولانی ذخیره‌شده را دوباره جست‌وجو می‌کند. جست‌وجوی شکاف از خود شکاف ساخته می‌شود یا می‌توانید عبارت را دستی وارد کنید.')));
    panel.firstChild.appendChild(intro);
    var row = node('div', 'aiol-ws__toolbar');
    var knowledge = makeSelect(tr('Knowledge object', 'دانش'), tr('Choose knowledge', 'انتخاب دانش'));
    knowledge.input.id = 'aiol-ws-knowledge';
    var mode = makeSelect(tr('Search mode', 'نوع جست‌وجو'), '');
    [['saved_keywords', tr('Refresh saved keywords and long-tail terms', 'به‌روزرسانی کلیدواژه‌ها و عبارت‌های طولانی')],
      ['manual_update', tr('Manual query for a knowledge update', 'عبارت دستی برای به‌روزرسانی دانش')],
      ['gap_auto', tr('Search a selected gap automatically', 'جست‌وجوی خودکار بر اساس شکاف')],
      ['gap_manual', tr('Manual query for a selected gap', 'عبارت دستی برای شکاف انتخاب‌شده')]
    ].forEach(function (item) { appendOption(mode.input, item[0], item[1]); });
    mode.input.id = 'aiol-ws-mode';
    var gap = makeSelect(tr('Knowledge gap', 'شکاف دانش'), tr('Choose an open gap', 'انتخاب شکاف باز'));
    gap.input.id = 'aiol-ws-gap';
    row.appendChild(knowledge.wrapper); row.appendChild(mode.wrapper); row.appendChild(gap.wrapper);
    panel.appendChild(row);
    var query = document.createElement('textarea'); query.rows = 3; query.dir = 'auto'; query.placeholder = tr('One query per line. Long-tail terms can be entered separately.', 'هر عبارت را در یک خط بنویسید. عبارت‌های طولانی را جداگانه وارد کنید.');
    var queryField = labelField(tr('Search terms', 'عبارت‌های جست‌وجو'), query); queryField.classList.add('aiol-ws__manual-query'); panel.appendChild(queryField);
    var importCard = node('section', 'aiol-ws__card');
    importCard.appendChild(node('h3', null, tr('Import a keyword workbook', 'واردکردن فایل کلیدواژه‌ها')));
    importCard.appendChild(node('p', 'aiol-ws__muted', tr(
      'Upload up to 10 .xlsx, .csv, .json or .txt files. Excel workbooks support multiple sheets and separate keyword / long-tail columns. Each file supports up to 5,000 terms and 2 MB; one search run supports 5,000 distinct terms.',
      'حداکثر ۱۰ فایل .xlsx یا .csv یا .json یا .txt بارگذاری کنید. اکسل از چند شیت و ستون‌های جداگانهٔ کلیدواژه و عبارت طولانی پشتیبانی می‌کند. هر فایل تا ۵۰۰۰ عبارت و ۲ مگابایت و هر نوبت جست‌وجو تا ۵۰۰۰ عبارت یکتا را می‌پذیرد.'
    )));
    var keywordFiles = document.createElement('input'); keywordFiles.type = 'file'; keywordFiles.multiple = true;
    keywordFiles.accept = '.xlsx,.csv,.json,.txt';
    var importStatus = node('p', 'aiol-ws__muted'); importStatus.setAttribute('aria-live', 'polite');
    var importActions = node('div', 'aiol-ws__toolbar');
    var templateButton = button(tr('Download Excel template', 'دریافت الگوی اکسل'));
    var uploadKeywords = button(tr('Import selected files', 'واردکردن فایل‌های انتخاب‌شده'), true);
    importActions.appendChild(templateButton); importActions.appendChild(uploadKeywords);
    importCard.appendChild(labelField(tr('Keyword files', 'فایل‌های کلیدواژه'), keywordFiles));
    importCard.appendChild(importActions); importCard.appendChild(importStatus); panel.appendChild(importCard);
    templateButton.addEventListener('click', function () {
      var session = live();
      if (!state.knowledgeId) { statusText(importStatus, tr('Choose a knowledge object first.', 'ابتدا یک دانش را انتخاب کنید.'), true); return; }
      if (!session) { statusText(importStatus, tr('Connect to Cloud Core first.', 'ابتدا به Cloud Core متصل شوید.'), true); return; }
      templateButton.disabled = true;
      fetch(String(session.base).replace(/\/+$/, '') + '/api/v1/knowledge/' + encodeURIComponent(state.knowledgeId) + '/keywords/import-template',
        {headers: {Authorization: 'Bearer ' + session.token}})
        .then(function (response) { if (!response.ok) throw new Error(tr('Could not download the template.', 'دریافت الگو ناموفق بود.')); return response.blob(); })
        .then(function (blob) {
          var url = URL.createObjectURL(blob), link = document.createElement('a');
          link.href = url; link.download = 'aiol-keyword-import-template.xlsx';
          document.body.appendChild(link); link.click(); link.remove();
          window.setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
          statusText(importStatus, tr('Excel template downloaded.', 'الگوی اکسل دریافت شد.'));
        }).catch(function (error) { statusText(importStatus, error.message, true); })
        .then(function () { templateButton.disabled = false; });
    });
    uploadKeywords.addEventListener('click', function () {
      var selected = Array.prototype.slice.call(keywordFiles.files || []);
      if (!state.knowledgeId) { statusText(importStatus, tr('Choose a knowledge object first.', 'ابتدا یک دانش را انتخاب کنید.'), true); return; }
      if (!selected.length) { statusText(importStatus, tr('Choose one or more files first.', 'ابتدا یک یا چند فایل انتخاب کنید.'), true); return; }
      if (selected.length > 10) { statusText(importStatus, tr('Choose at most 10 files per upload.', 'در هر بار حداکثر ۱۰ فایل انتخاب کنید.'), true); return; }
      var unsupported = selected.find(function (file) { return !/\.(xlsx|csv|json|txt)$/i.test(file.name); });
      var oversized = selected.find(function (file) { return file.size > 2000000; });
      if (unsupported || oversized) {
        statusText(importStatus, unsupported
          ? tr('Unsupported file: ', 'نوع فایل پشتیبانی نمی‌شود: ') + unsupported.name
          : tr('Each file must be 2 MB or smaller: ', 'حجم هر فایل باید حداکثر ۲ مگابایت باشد: ') + oversized.name, true);
        return;
      }
      uploadKeywords.disabled = true;
      statusText(importStatus, tr('Uploading and checking files…', 'در حال بارگذاری و بررسی فایل‌ها…'));
      var form = new FormData();
      selected.forEach(function (file) { form.append('files', file, file.name); });
      form.append('source', 'upload');
      api('/knowledge/' + encodeURIComponent(state.knowledgeId) + '/keywords/import', 'POST', form, true).then(function (report) {
        importStatus.textContent = '';
        importStatus.appendChild(node('p', null, tr('Files: ', 'فایل‌ها: ') + formatCount(report.file_count) +
          ' · ' + tr('Terms: ', 'عبارت‌ها: ') + formatCount(report.received) +
          ' · ' + tr('Added: ', 'افزوده: ') + formatCount(report.inserted) +
          ' · ' + tr('Duplicates: ', 'تکراری: ') + formatCount(report.duplicates) +
          ' · ' + tr('Rejected: ', 'ردشده: ') + formatCount((report.rejected || []).length) +
          ' · ' + tr('Failed files: ', 'فایل ناموفق: ') + formatCount(report.failed_files)));
        var list = node('ul', 'aiol-ws__muted');
        (report.files || []).forEach(function (item) {
          var summary = item.filename + ': ' + (item.status === 'failed'
            ? tr('failed — ', 'ناموفق — ') + (item.error || '')
            : tr('added ', 'افزوده ') + formatCount(item.inserted) +
              tr(', duplicates ', '، تکراری ') + formatCount(item.duplicates) +
              tr(', rejected ', '، ردشده ') + formatCount((item.rejected || []).length));
          list.appendChild(node('li', null, summary));
        });
        importStatus.appendChild(list);
        if ((report.rejected || []).length) {
          var details = node('details'); details.appendChild(node('summary', null, tr('Show rejected rows', 'نمایش ردیف‌های ردشده')));
          var rejectedList = node('ul', 'aiol-ws__muted');
          report.rejected.slice(0, 100).forEach(function (item) {
            rejectedList.appendChild(node('li', null, (item.filename || '') + (item.sheet ? ' · ' + item.sheet : '') +
              tr(' · row ', ' · ردیف ') + formatCount(item.row) + ': ' + item.reason));
          });
          details.appendChild(rejectedList); importStatus.appendChild(details);
        }
        if (report.inserted) statusText(searchStatus, tr('Keywords imported. Choose “Refresh saved keywords” and start search to review sources.', 'کلیدواژه‌ها وارد شدند. «به‌روزرسانی کلیدواژه‌های ذخیره‌شده» را انتخاب و جست‌وجو را شروع کنید تا منابع را ببینید.'));
      }).catch(function (error) { statusText(importStatus, error.message, true); })
        .then(function () { uploadKeywords.disabled = false; });
    });
    var optionsRow = node('div', 'aiol-ws__toolbar');
    var depth = makeSelect(tr('Maximum results per phrase', 'حداکثر نتیجه برای هر عبارت'), '');
    [20, 50, 100, 200].forEach(function (n) { appendOption(depth.input, String(n), String(n)); }); depth.input.value = '200';
    var expansionLimit = document.createElement('input'); expansionLimit.type = 'number'; expansionLimit.min = '0'; expansionLimit.max = '20'; expansionLimit.step = '1'; expansionLimit.value = '20'; expansionLimit.inputMode = 'numeric';
    var country = document.createElement('input'); country.value = 'US'; country.maxLength = 3; country.dir = 'ltr';
    var lang = document.createElement('input'); lang.value = 'en'; lang.maxLength = 12; lang.dir = 'ltr';
    optionsRow.appendChild(depth.wrapper);
    optionsRow.appendChild(labelField(tr('Related phrases to add (0–20)', 'عبارت‌های مرتبط برای افزودن (۰ تا ۲۰)'), expansionLimit));
    optionsRow.appendChild(labelField(tr('Country code', 'کد کشور'), country)); optionsRow.appendChild(labelField(tr('Search language', 'زبان جست‌وجو'), lang));
    panel.appendChild(optionsRow);
    var providerCard = node('section', 'aiol-ws__card');
    providerCard.appendChild(node('h3', null, tr('Choose sources for this search', 'منابع این جست‌وجو را انتخاب کنید')));
    providerCard.appendChild(node('p', 'aiol-ws__muted', tr(
      'Every selected source is queried for each phrase. SerpApi is a paid third-party service; Google, Bing, Yahoo, Google Scholar and the other SerpApi engines each create separate billable searches. Subscription sources are optional and return at most 25 records per phrase in this connector. Pagination may add more requests.',
      'هر منبع انتخاب‌شده برای تک‌تک عبارت‌ها جست‌وجو می‌شود. SerpApi سرویس شخص ثالثِ پولی است؛ Google، Bing، Yahoo، Google Scholar و سایر موتورهای آن هرکدام درخواست جداگانه و قابل‌محاسبه ایجاد می‌کنند. منابع اشتراکی اختیاری‌اند و در این اتصال حداکثر ۲۵ رکورد برای هر عبارت برمی‌گردانند. صفحه‌بندی ممکن است درخواست‌ها را بیشتر کند.'
    )));
    var providerGrid = node('div', 'aiol-ws__provider-grid');
    var providerSpecs = [
      ['brave', 'Brave Web', 'وب‌عمومی'],
      ['deepseek', 'DeepSeek Search API (admin key; global results)', 'DeepSeek Search API (کلید مدیر؛ نتایج جهانی)', false],
      ['exa', 'Exa Search Lite (admin key; up to 100 results/phrase)', 'Exa Search Lite (کلید مدیر؛ حداکثر ۱۰۰ نتیجه برای هر عبارت)', false],
      ['tavily', 'Tavily Search (admin key; up to 20 results/phrase)', 'Tavily Search (کلید مدیر؛ حداکثر ۲۰ نتیجه برای هر عبارت)', false],
      ['google', 'Google via SerpApi', 'Google از مسیر SerpApi'],
      ['bing', 'Bing via SerpApi', 'Bing از مسیر SerpApi'],
      ['yahoo', 'Yahoo via SerpApi', 'Yahoo از مسیر SerpApi'],
      ['duckduckgo', 'DuckDuckGo via SerpApi', 'DuckDuckGo از مسیر SerpApi'],
      ['yandex', 'Yandex via SerpApi', 'Yandex از مسیر SerpApi'],
      ['baidu', 'Baidu via SerpApi', 'Baidu از مسیر SerpApi'],
      ['google_scholar', 'Google Scholar via SerpApi', 'Google Scholar از مسیر SerpApi'],
      ['crossref', 'Crossref', 'Crossref'],
      ['pubmed', 'PubMed', 'PubMed'],
      ['europepmc', 'Europe PMC', 'Europe PMC'],
      ['openalex', 'OpenAlex', 'OpenAlex'],
      ['semantic_scholar', 'Semantic Scholar', 'Semantic Scholar'],
      ['arxiv', 'arXiv', 'arXiv'],
      ['openaire', 'OpenAIRE Graph', 'OpenAIRE Graph'],
      ['doaj', 'DOAJ', 'DOAJ'],
      ['clinicaltrials', 'ClinicalTrials.gov', 'ClinicalTrials.gov'],
      ['eric', 'ERIC Education', 'ERIC (آموزش)'],
      ['datacite', 'DataCite', 'DataCite'],
      ['zenodo', 'Zenodo', 'Zenodo'],
      ['core', 'CORE (API key)', 'CORE (کلید API)', false],
      ['scopus', 'Scopus (API key)', 'Scopus (کلید API)', false],
      ['wos_starter', 'Web of Science Starter (API key)', 'Web of Science Starter (کلید API)', false],
      ['ieee_xplore', 'IEEE Xplore (API key)', 'IEEE Xplore (کلید API)', false],
      ['sciencedirect', 'ScienceDirect (Elsevier API key)', 'ScienceDirect (کلید API Elsevier)', false],
      ['springer_nature', 'Springer Nature Metadata API (API key)', 'Springer Nature Metadata API (کلید API)', false],
      ['wiley_sru', 'Wiley Online Library (SRU)', 'Wiley Online Library (SRU)'],
      ['wiley_nexus', 'Wiley Nexus (API key)', 'Wiley Nexus (کلید API)', false]
    ];
    selectedProviderChecks = {};
    var sourceEstimate = node('small', 'aiol-ws__muted');
    function refreshSourceEstimate() {
      var chosen = Object.keys(selectedProviderChecks).filter(function (id) { return selectedProviderChecks[id].checked; });
      var serps = chosen.filter(function (id) { return ['google', 'bing', 'yahoo', 'duckduckgo', 'yandex', 'baidu', 'google_scholar'].indexOf(id) >= 0; });
      var termCount = (mode.input.value === 'manual_update' || mode.input.value === 'gap_manual')
        ? Math.max(1, (query.value || '').split(/[\n\r]+/).filter(function (value) { return value.trim(); }).length + Number(expansionLimit.value || 0))
        : 5000 + Number(expansionLimit.value || 0);
      var perTermRequests = serps.reduce(function (total, id) {
        var pageSize = id === 'baidu' ? 50 : (id === 'google_scholar' ? 20 : 10);
        var cap = 100;
        var depthValue = Math.min(Number(depth.input.value) || 200, cap);
        return total + Math.ceil(depthValue / pageSize);
      }, 0);
      var estimate = perTermRequests * termCount;
      var baseRequests = chosen.length * termCount;
      sourceEstimate.textContent = tr(
        'Selected sources: ' + chosen.length + ' · Base provider requests before pagination/retries: about ' + baseRequests.toLocaleString() + ' · SerpApi billable-request upper bound with pagination: about ' + estimate.toLocaleString() + '. The 50,000-result cap may stop the run sooner; check quotas and billing for every selected provider, including SerpApi, DeepSeek, Exa, and Tavily.',
        'منابع انتخاب‌شده: ' + chosen.length + ' · درخواست پایهٔ ارائه‌دهندگان پیش از صفحه‌بندی و تلاش مجدد: حدود ' + baseRequests.toLocaleString() + ' · سقف برآورد درخواست‌های پولی SerpApi با صفحه‌بندی: حدود ' + estimate.toLocaleString() + '. سقف ۵۰٬۰۰۰ نتیجه ممکن است اجرا را زودتر متوقف کند؛ سهمیه و هزینهٔ همهٔ سرویس‌های انتخاب‌شده، از جمله SerpApi، DeepSeek، Exa و Tavily، را پیش از جست‌وجوی بزرگ بررسی کنید.'
      );
    }
    providerSpecs.forEach(function (spec) {
      var label = node('label', 'aiol-ws__provider-option');
      var checkbox = document.createElement('input'); checkbox.type = 'checkbox'; checkbox.value = spec[0]; checkbox.checked = spec.length < 4 || spec[3] === true;
      checkbox.addEventListener('change', refreshSourceEstimate);
      selectedProviderChecks[spec[0]] = checkbox;
      label.appendChild(checkbox);
      label.appendChild(node('span', null, tr(spec[1], spec[2])));
      providerGrid.appendChild(label);
    });
    providerCard.appendChild(providerGrid); providerCard.appendChild(sourceEstimate); panel.appendChild(providerCard);
    mode.input.addEventListener('change', refreshSourceEstimate);
    query.addEventListener('input', refreshSourceEstimate);
    expansionLimit.addEventListener('input', refreshSourceEstimate);
    refreshSourceEstimate();
    panel.appendChild(node('small', 'aiol-ws__muted', tr(
      'Related phrases use Brave Autosuggest and may depend on the administrator’s subscription. The phrases actually searched are shown in the results.',
      'عبارت‌های مرتبط از Brave Autosuggest می‌آیند و ممکن است به نوع اشتراک مدیر وابسته باشند. عبارت‌هایی که واقعاً جست‌وجو شده‌اند در نتیجه‌ها دیده می‌شوند.'
    )));
    var go = button(tr('Search sources', 'جست‌وجوی منابع'), true); go.id = 'aiol-ws-search-go'; panel.appendChild(go);
    var provider = node('div', 'aiol-ws__card'); provider.id = 'aiol-ws-provider'; panel.appendChild(provider);
    var stats = node('div', 'aiol-ws__stats'); panel.appendChild(stats);
    panel.appendChild(node('p', 'aiol-ws__muted', tr(
      'Results are deduplicated by URL across the selected search engines and scientific indexes. Large runs lower provider depth and stop at a 50,000 unique-result budget. Exa Lite is an official metadata-only API capped at 100 results per phrase and can localize by country. Tavily is an official API capped at 20 results per phrase; it returns short excerpts, omits raw page content, and does not apply the country filter. DeepSeek Search is capped at 50 results per phrase and does not apply the country filter. Search indexes are incomplete snapshots, so this cannot prove every relevant online source was found.',
      'نتیجه‌ها بر اساس نشانی در میان موتورهای انتخاب‌شده و پایگاه‌های علمی تکرارزدایی می‌شوند. در جست‌وجوی بزرگ، عمق هر منبع کاهش می‌یابد و سقف ۵۰٬۰۰۰ نتیجهٔ یکتا اعمال می‌شود. Exa Lite یک API رسمیِ فراداده‌محور است، برای هر عبارت حداکثر ۱۰۰ نتیجه می‌دهد و می‌تواند نتایج را بر اساس کشور بومی‌سازی کند. Tavily یک API رسمی با سقف ۲۰ نتیجه برای هر عبارت است؛ گزیده‌های کوتاه می‌دهد، متن خام صفحه را نمی‌گیرد و فیلتر کشور را اعمال نمی‌کند. DeepSeek Search حداکثر ۵۰ نتیجه برای هر عبارت می‌دهد و فیلتر کشور را اعمال نمی‌کند. نمایه‌های جست‌وجو کامل نیستند؛ بنابراین یافتن همهٔ منابع مرتبط تضمین نمی‌شود.'
    )));
    var resultsHeader = node('div', 'aiol-ws__toolbar');
    var selectAllWrap = node('label', 'aiol-ws__select-all'), selectAll = document.createElement('input'); selectAll.type = 'checkbox';
    var selectAllLabel = node('span', null, tr('Select all results', 'انتخاب همهٔ نتیجه‌ها'));
    selectAllWrap.appendChild(selectAll); selectAllWrap.appendChild(selectAllLabel);
    var topCount = document.createElement('input'); topCount.type = 'number'; topCount.min = '1'; topCount.max = '50000'; topCount.step = '1'; topCount.value = '100'; topCount.inputMode = 'numeric';
    var selectTop = button(tr('Select this many', 'انتخاب همین تعداد'));
    var importButton = button(tr('Read selected sources', 'خواندن منابع انتخاب‌شده'), true); importButton.disabled = true;
    resultsHeader.appendChild(selectAllWrap);
    resultsHeader.appendChild(labelField(tr('Number to select', 'تعداد مورد انتخاب'), topCount));
    [100, 120, 1000].forEach(function (count) {
      var preset = button(String(count));
      preset.setAttribute('aria-label', tr('Select first ', 'انتخاب ') + count + tr(' results', ' نتیجه'));
      preset.addEventListener('click', function () { topCount.value = String(count); selectTop.click(); });
      resultsHeader.appendChild(preset);
    });
    resultsHeader.appendChild(selectTop); resultsHeader.appendChild(importButton); panel.appendChild(resultsHeader);
    var list = node('div'); panel.appendChild(list);
    var pager = node('div', 'aiol-ws__pager'); panel.appendChild(pager);
    searchKnowledge = knowledge.input; searchMode = mode.input; searchGap = gap.input; searchGapWrapper = gap.wrapper; searchQueries = query; searchDepth = depth.input;
    searchExpansionLimit = expansionLimit; searchCountry = country; searchLanguage = lang; resultStats = stats; resultList = list; resultPager = pager;
    selectionAll = selectAll; selectionAllLabel = selectAllLabel; importSelected = importButton; searchStatus = notice;
    searchMode.addEventListener('change', renderMode);
    knowledge.input.addEventListener('change', function () {
      state.knowledgeId = knowledge.input.value; state.run = null; state.candidateSelectedIds.clear();
      state.candidateUpdateQueued = false; state.candidateOffset = 0;
      loadGaps().then(loadHistory); renderMode(); loadCandidateDocuments(false);
    });
    gap.input.addEventListener('change', function () { state.gapId = gap.input.value; });
    go.addEventListener('click', startSearch);
    selectAll.addEventListener('change', function () {
      if (!state.run) return;
      api('/knowledge-web-search/runs/' + encodeURIComponent(state.run.id) + '/selection', 'PATCH', { select_all: selectAll.checked })
        .then(function (page) { state.selected = Number(page.selected_count) || 0; loadResults(); })
        .catch(function (error) { statusText(searchStatus, error.message, true); });
    });
    selectTop.addEventListener('click', function () {
      if (!state.run) return;
      var count = Number(topCount.value);
      if (!Number.isInteger(count) || count < 1 || count > 50000) {
        statusText(searchStatus, tr('Enter a whole number from 1 to 50,000.', 'یک عدد صحیح از ۱ تا ۵۰٬۰۰۰ وارد کنید.'), true);
        return;
      }
      selectTop.disabled = true;
      api('/knowledge-web-search/runs/' + encodeURIComponent(state.run.id) + '/selection', 'PATCH', { select_top_n: count })
        .then(function (page) {
          state.selected = Number(page.selected_count) || 0;
          statusText(searchStatus, tr('Selected ', 'انتخاب شد: ') + state.selected + tr(' result(s) by query-plan order and rank.', ' نتیجه بر پایهٔ ترتیب عبارت‌ها و رتبهٔ آن‌ها.'));
          return loadResults();
        }).catch(function (error) { statusText(searchStatus, error.message, true); })
        .then(function () { selectTop.disabled = false; });
    });
    importButton.addEventListener('click', importResults);
  }
  function renderMode() {
    if (!searchMode) return;
    state.mode = searchMode.value;
    var isGap = state.mode === 'gap_auto' || state.mode === 'gap_manual';
    searchGapWrapper.classList.toggle('aiol-ws__hidden', !isGap);
    searchQueries.parentNode.classList.toggle('aiol-ws__hidden', state.mode === 'saved_keywords' || state.mode === 'gap_auto');
    if (isGap && !state.gapId && searchGap.value) state.gapId = searchGap.value;
    if (state.mode === 'gap_auto' && state.gapId) searchGap.value = state.gapId;
  }
  function loadKnowledgeOptions() {
    return api('/knowledge?limit=100&offset=0').then(function (page) {
      searchKnowledge.textContent = '';
      appendOption(searchKnowledge, '', tr('Choose knowledge', 'انتخاب دانش'));
      (page.items || []).forEach(function (item) { appendOption(searchKnowledge, item.id, (item.canonical_name || item.title || item.id) + ' · v' + (item.version || 1)); });
      if (state.knowledgeId && (page.items || []).some(function (item) { return item.id === state.knowledgeId; })) searchKnowledge.value = state.knowledgeId;
      else if (!state.knowledgeId && page.items && page.items.length) { state.knowledgeId = page.items[0].id; searchKnowledge.value = state.knowledgeId; }
      return page;
    });
  }
  function loadGaps() {
    if (!state.knowledgeId) return Promise.resolve();
    return api('/knowledge/' + encodeURIComponent(state.knowledgeId) + '/gaps?limit=100&offset=0').then(function (page) {
      searchGap.textContent = ''; appendOption(searchGap, '', tr('Choose an open gap', 'انتخاب شکاف باز'));
      var gaps = (page.items || []).filter(function (item) { return ['open', 'in_progress'].indexOf(item.status) >= 0; });
      gaps.forEach(function (item) { appendOption(searchGap, item.id, '[' + (item.priority || 'medium') + '] ' + item.description); });
      if (state.gapId && gaps.some(function (item) { return item.id === state.gapId; })) searchGap.value = state.gapId;
      else if (state.gapId) state.gapId = '';
    });
  }
  function loadProviderStatus() {
    var card = document.getElementById('aiol-ws-provider');
    return api('/knowledge-web-search/provider').then(function (info) {
      card.textContent = '';
      var providerNames = {
        brave: 'Brave Search', serpapi: 'SerpApi (Google / Bing / Yahoo / others)', deepseek: 'DeepSeek Search API', exa: 'Exa Search Lite', tavily: 'Tavily Search', core: 'CORE API',
        scopus: 'Scopus / Elsevier', wos_starter: 'Web of Science Starter', ieee_xplore: 'IEEE Xplore',
        sciencedirect: 'ScienceDirect', springer_nature: 'Springer Nature Metadata API',
        wiley_nexus: 'Wiley Nexus'
      };
      var statusList = node('div', 'aiol-ws__stats');
      (info.providers || [{provider: 'brave', configured: info.configured, credential_last4: info.credential_last4}]).forEach(function (entry) {
        var label = providerNames[entry.provider] || entry.provider;
        var stateText = entry.configured
          ? tr('configured', 'تنظیم‌شده') + (info.can_configure && entry.credential_last4 ? ' · ••••' + entry.credential_last4 : '')
          : tr('not configured', 'تنظیم‌نشده');
        statusList.appendChild(node('span', 'aiol-ws__pill', label + ': ' + stateText));
      });
      card.appendChild(statusList);
      card.appendChild(node('p', 'aiol-ws__muted', tr(
        'Google, Bing and Yahoo use the paid third-party SerpApi integration, not official raw-result APIs. DeepSeek Search uses the official API and an administrator-managed key; it returns metadata and short snippets, is capped at 50 results per phrase, and does not apply a country filter. Crossref, PubMed, Europe PMC, OpenAlex, Semantic Scholar, arXiv, OpenAIRE Graph, DOAJ, ClinicalTrials.gov, ERIC, DataCite, Zenodo, and Wiley SRU use direct search interfaces. CORE, Scopus, ScienceDirect, Web of Science Starter, IEEE Xplore, Springer Nature, and Wiley Nexus require administrator-managed API keys; product entitlements, terms, and quotas apply. These connectors return metadata and, for Wiley Nexus, short provider passages; full text is not fetched. Connection tests send a real request and may also incur provider charges.',
        'نتایج Google، Bing و Yahoo از مسیر سرویس شخص ثالث پولی SerpApi می‌آیند و API رسمی نتایج خام نیستند. DeepSeek Search از API رسمی و کلید تحت مدیریت مدیر استفاده می‌کند؛ فراداده و گزیده‌های کوتاه برمی‌گرداند، برای هر عبارت به ۵۰ نتیجه محدود است و فیلتر کشور را اعمال نمی‌کند. Crossref، PubMed، Europe PMC، OpenAlex، Semantic Scholar، arXiv، OpenAIRE Graph، DOAJ، ClinicalTrials.gov، ERIC، DataCite، Zenodo و Wiley SRU از رابط‌های جست‌وجوی مستقیم استفاده می‌کنند. CORE، Scopus، ScienceDirect، Web of Science Starter، IEEE Xplore، Springer Nature و Wiley Nexus به کلیدهای API تحت مدیریت مدیر نیاز دارند و سطح دسترسی محصول، شرایط استفاده و سهمیه اعمال می‌شود. این اتصال‌ها فراداده و در Wiley Nexus گزیده‌های کوتاهِ ارائه‌شده توسط سرویس را می‌دهند؛ متن کامل واکشی نمی‌شود. آزمون اتصال نیز درخواست واقعی ارسال می‌کند و ممکن است هزینه داشته باشد.'
      )));
      if (info.can_configure) {
        var provider = document.createElement('select');
        [
          ['brave', 'Brave Search'], ['serpapi', 'SerpApi'], ['deepseek', 'DeepSeek Search API'], ['exa', 'Exa Search Lite'], ['tavily', 'Tavily Search'], ['core', 'CORE API'],
          ['scopus', 'Scopus / Elsevier'], ['wos_starter', 'Web of Science Starter'], ['ieee_xplore', 'IEEE Xplore'],
          ['sciencedirect', 'ScienceDirect / Elsevier'], ['springer_nature', 'Springer Nature Metadata API'],
          ['wiley_nexus', 'Wiley Nexus']
        ].forEach(function (item) {
          appendOption(provider, item[0], item[1]);
        });
        var key = document.createElement('input'); key.type = 'password'; key.autocomplete = 'new-password';
        key.placeholder = tr('Provider API key', 'کلید API سرویس'); key.dir = 'ltr';
        var save = button(tr('Save key', 'ذخیرهٔ کلید'), true); var test = button(tr('Test connection', 'آزمون اتصال'));
        var row = node('div', 'aiol-ws__credential');
        row.appendChild(labelField(tr('Administrator provider setup', 'تنظیم سرویس توسط مدیر'), provider));
        row.appendChild(labelField(tr('Encrypted API key', 'کلید API رمزگذاری‌شده'), key));
        row.appendChild(save); row.appendChild(test); card.appendChild(row);
        save.addEventListener('click', function () {
          if (!key.value.trim()) { statusText(searchStatus, tr('Enter the provider key.', 'کلید سرویس را وارد کنید.'), true); return; }
          save.disabled = true;
          api('/knowledge-web-search/provider/credential', 'PUT', {
            provider: provider.value, secret: key.value.trim()
          }).then(function () {
            key.value = ''; statusText(searchStatus, tr('Provider key saved encrypted.', 'کلید سرویس به‌صورت رمزگذاری‌شده ذخیره شد.')); return loadProviderStatus();
          }).catch(function (error) { statusText(searchStatus, error.message, true); }).then(function () { save.disabled = false; });
        });
        test.addEventListener('click', function () {
          test.disabled = true; statusText(searchStatus, tr('Testing the search connection…', 'در حال آزمودن اتصال جست‌وجو…'));
          api('/knowledge-web-search/provider/test?provider=' + encodeURIComponent(provider.value), 'POST').then(function (result) {
            if (result.status !== 'connected') throw new Error(result.message || result.reason || tr('Connection failed.', 'اتصال ناموفق بود.'));
            statusText(searchStatus, tr('Connection is working.', 'اتصال برقرار است.'));
          }).catch(function (error) { statusText(searchStatus, error.message, true); }).then(function () { test.disabled = false; });
        });
      }
    });
  }
  function startSearch() {
    var mode = searchMode.value;
    var queries = (searchQueries.value || '').split(/[\n\r]+/).map(function (item) { return item.trim(); }).filter(Boolean);
    if (!state.knowledgeId) { statusText(searchStatus, tr('Choose a knowledge object first.', 'ابتدا یک دانش را انتخاب کنید.'), true); return; }
    if ((mode === 'gap_auto' || mode === 'gap_manual') && !searchGap.value) { statusText(searchStatus, tr('Choose an open knowledge gap first.', 'ابتدا شکاف باز را انتخاب کنید.'), true); return; }
    if ((mode === 'manual_update' || mode === 'gap_manual') && !queries.length) { statusText(searchStatus, tr('Enter at least one search term.', 'حداقل یک عبارت جست‌وجو وارد کنید.'), true); return; }
    if (queries.length > 5000) { statusText(searchStatus, tr('A run supports at most 5,000 distinct terms.', 'هر نوبت حداکثر ۵۰۰۰ عبارت یکتا دارد.'), true); return; }
    var selectedProviders = Object.keys(selectedProviderChecks).filter(function (id) { return selectedProviderChecks[id].checked; });
    if (!selectedProviders.length) { statusText(searchStatus, tr('Choose at least one source.', 'حداقل یک منبع انتخاب کنید.'), true); return; }
    var expansionLimit = Number(searchExpansionLimit.value);
    if (!Number.isInteger(expansionLimit) || expansionLimit < 0 || expansionLimit > 20) {
      statusText(searchStatus, tr('Related-query expansion must be between 0 and 20.', 'گسترش عبارت‌های مرتبط باید بین ۰ تا ۲۰ باشد.'), true); return;
    }
    var buttonEl = document.getElementById('aiol-ws-search-go');
    buttonEl.disabled = true; statusText(searchStatus, tr('Searching saved and long-tail terms…', 'در حال جست‌وجوی کلیدواژه‌ها و عبارت‌های طولانی…'));
    api('/knowledge-web-search/runs', 'POST', {
      knowledge_object_id: state.knowledgeId,
      gap_id: mode.indexOf('gap_') === 0 ? searchGap.value : null,
      mode: mode,
      queries: mode === 'saved_keywords' || mode === 'gap_auto' ? [] : queries,
      depth: Number(searchDepth.value) || 200,
      query_expansion_limit: expansionLimit,
      country: (searchCountry.value || 'US').trim().toUpperCase(),
      search_lang: (searchLanguage.value || 'en').trim().toLowerCase(),
      selected_providers: selectedProviders
    }).then(function (run) {
      state.run = run; state.offset = 0; state.selected = 0; selectionAll.checked = false; state.importSummary = null;
      state.candidateSelectedIds.clear(); state.candidateUpdateQueued = false; state.candidateOffset = 0;
      resultList.textContent = ''; resultStats.textContent = '';
      statusText(searchStatus, tr('Search queued. Results will appear here and stay in history.', 'جست‌وجو در صف قرار گرفت؛ نتیجه‌ها همین‌جا نمایش داده و در سابقه ذخیره می‌شوند.'));
      pollRun();
    }).catch(function (error) { statusText(searchStatus, error.message, true); })
      .then(function () { buttonEl.disabled = false; });
  }
  function pollRun() {
    var runId = state.run && state.run.id, tries = 0, previousProgress = -1;
    function poll() {
      if (!runId || !shell || shell.hidden || !state.run || state.run.id !== runId) return;
      api('/knowledge-web-search/runs/' + encodeURIComponent(runId)).then(function (run) {
        state.run = run;
        if (run.status === 'queued' || run.status === 'running') {
          var progress = formatCount(run.processed_query_count || 0) + ' / ' + formatCount(run.query_count || (run.queries || []).length);
          statusText(searchStatus, run.status === 'queued'
            ? tr('Search queued · phrases processed: ', 'جست‌وجو در صف · عبارت‌های پردازش‌شده: ') + progress
            : tr('Searching sources · phrases processed: ', 'در حال جست‌وجوی منابع · عبارت‌های پردازش‌شده: ') + progress);
          if (Number(run.processed_query_count) !== previousProgress || tries % 12 === 0) {
            previousProgress = Number(run.processed_query_count) || 0;
            loadResults();
          }
          if (tries++ < 3600) window.setTimeout(poll, 5000);
        } else {
          if (run.status === 'failed') {
            statusText(searchStatus, run.error_message || tr('Search failed.', 'جست‌وجو ناموفق بود.'), true);
          } else if (run.status === 'partial') {
            statusText(searchStatus, tr('Search returned results with a coverage warning: ', 'جست‌وجو با هشدار پوشش نتیجه داد: ') + (run.error_message || ''), true);
          } else {
            statusText(searchStatus, tr('Search finished. Review and select sources below.', 'جست‌وجو تمام شد؛ منابع را در ادامه بازبینی و انتخاب کنید.'));
          }
          loadResults();
        }
      }).catch(function (error) { statusText(searchStatus, error.message, true); });
    }
    poll();
  }
  function loadResults() {
    if (!state.run) return Promise.resolve();
    return api('/knowledge-web-search/runs/' + encodeURIComponent(state.run.id) + '/results?limit=20&offset=' + state.offset).then(function (page) {
      state.selected = Number(page.selected_count) || 0;
      state.importSummary = page.selected_import_counts || state.importSummary;
      resultStats.textContent = '';
      var imports = state.importSummary || {};
      var counts = [
        [tr('Unique results', 'نتیجهٔ یکتا'), page.total || 0, ''],
        [tr('Search phrases', 'عبارت جست‌وجو'), state.run.query_count || (state.run.queries || []).length, ''],
        [tr('Processed', 'پردازش‌شده'), state.run.processed_query_count || 0, ''],
        [tr('Provider depth', 'عمق هر منبع'), state.run.effective_depth || state.run.depth || 0, ''],
        [tr('New', 'تازه'), state.run.new_result_count || 0, 'aiol-ws__pill--new'],
        [tr('Seen before', 'دیده‌شدهٔ قبلی'), state.run.previously_seen_count || 0, ''],
        [tr('Changed', 'تغییرکرده'), state.run.changed_result_count || 0, 'aiol-ws__pill--changed'],
        [tr('Already saved', 'ازقبل‌ذخیره‌شده'), state.run.already_saved_count || 0, 'aiol-ws__pill--saved'],
        [tr('Selected', 'انتخاب‌شده'), state.selected, ''],
        [tr('Readable selected', 'خوانای انتخاب‌شده'), Number(imports.succeeded) || 0, ''],
        [tr('Still reading', 'در حال خواندن'), (Number(imports.queued) || 0) + (Number(imports.not_imported) || 0), ''],
        [tr('Needs review', 'نیازمند بازبینی'), (Number(imports.failed) || 0) + (Number(imports.rejected) || 0), '']
      ];
      counts.forEach(function (item) {
        var value = new Intl.NumberFormat(fa() ? 'fa-IR' : 'en-US').format(Number(item[1]) || 0);
        resultStats.appendChild(node('span', 'aiol-ws__pill ' + item[2], item[0] + ': ' + value));
      });
      var providers = state.run.provider_statuses || {};
      var names = {
        brave: 'Brave Web', google: 'Google · SerpApi', bing: 'Bing · SerpApi',
        yahoo: 'Yahoo · SerpApi', duckduckgo: 'DuckDuckGo · SerpApi',
        yandex: 'Yandex · SerpApi', baidu: 'Baidu · SerpApi',
        google_scholar: 'Google Scholar · SerpApi',
        crossref: 'Crossref', pubmed: 'PubMed', europepmc: 'Europe PMC',
        openalex: 'OpenAlex', semantic_scholar: 'Semantic Scholar',
        arxiv: 'arXiv', openaire: 'OpenAIRE Graph', doaj: 'DOAJ',
        clinicaltrials: 'ClinicalTrials.gov', eric: 'ERIC Education',
        datacite: 'DataCite', zenodo: 'Zenodo', core: 'CORE',
        scopus: 'Scopus / Elsevier', wos_starter: 'Web of Science Starter', ieee_xplore: 'IEEE Xplore',
        sciencedirect: 'ScienceDirect', springer_nature: 'Springer Nature Metadata API',
        deepseek: 'DeepSeek Search API', exa: 'Exa Search Lite', tavily: 'Tavily Search', wiley_sru: 'Wiley SRU', wiley_nexus: 'Wiley Nexus'
      };
      var summary = Object.keys(providers).map(function (name) {
        var provider = providers[name] || {};
        var usage = '';
        if (Number.isFinite(Number(provider.credits_used))) usage += ' · ' + formatCount(provider.credits_used) + ' credits';
        if (Number.isFinite(Number(provider.estimated_cost_usd))) usage += ' · $' + Number(provider.estimated_cost_usd).toFixed(4);
        return (names[name] || name) + ': ' + (provider.status || 'pending') +
          ' (' + formatCount(provider.results_received) + ')' + usage;
      }).join(' · ');
      if (summary) resultStats.appendChild(node('small', 'aiol-ws__muted', summary));
      selectionAll.checked = !!page.total && state.selected === page.total;
      if (selectionAllLabel) {
        var totalLabel = new Intl.NumberFormat(fa() ? 'fa-IR' : 'en-US').format(Number(page.total) || 0);
        selectionAllLabel.textContent = tr('Select all ', 'انتخاب همهٔ ') + totalLabel + tr(' results', ' نتیجه');
      }
      importSelected.disabled = !state.selected;
      resultList.textContent = '';
      if (!page.items || !page.items.length) resultList.appendChild(node('div', 'aiol-ws__empty', tr('No results have been stored for this search yet.', 'هنوز نتیجه‌ای برای این جست‌وجو ثبت نشده است.')));
      (page.items || []).forEach(function (item) {
        var row = node('article', 'aiol-ws__result');
        var check = document.createElement('input'); check.type = 'checkbox'; check.checked = !!item.selected; check.setAttribute('aria-label', tr('Select source', 'انتخاب منبع'));
        check.addEventListener('change', function () {
          check.disabled = true;
          api('/knowledge-web-search/runs/' + encodeURIComponent(state.run.id) + '/selection', 'PATCH', { result_ids: [item.id], selected: check.checked })
            .then(function () { return loadResults(); }).catch(function (error) { statusText(searchStatus, error.message, true); check.checked = !check.checked; })
            .then(function () { check.disabled = false; });
        });
        row.appendChild(check);
        var body = node('div');
        var title = node('h3'); var anchor = node('a', null, item.title || item.url); anchor.href = item.url; anchor.target = '_blank'; anchor.rel = 'noopener noreferrer'; title.appendChild(anchor); body.appendChild(title);
        body.appendChild(node('div', 'aiol-ws__url', item.domain || item.url));
        var badge = compareBadge(item.comparison_state); body.appendChild(badge);
        var titleMatch = titleOverlap(item.title, (item.matched_queries || []).length ? item.matched_queries : (state.run.queries || []));
        var matchBadge = node('span', 'aiol-ws__pill', tr('Title overlap: ', 'هم‌پوشانی عنوان: ') + titleMatch + '%');
        matchBadge.title = tr(
          'Lexical Sørensen–Dice overlap with the matching query; this is not a probability or semantic relevance score.',
          'ضریب هم‌پوشانی واژگانی سورنسن–دایس با عبارت منطبق است؛ احتمال یا امتیاز معنایی ارتباط نیست.'
        );
        body.appendChild(matchBadge);
        (item.source_providers || []).forEach(function (sourceProvider) {
          var labels = {
            brave: 'Brave Web', google: 'Google · SerpApi', bing: 'Bing · SerpApi',
            yahoo: 'Yahoo · SerpApi', duckduckgo: 'DuckDuckGo · SerpApi',
            yandex: 'Yandex · SerpApi', baidu: 'Baidu · SerpApi',
            google_scholar: 'Google Scholar · SerpApi',
            crossref: 'Crossref', pubmed: 'PubMed', europepmc: 'Europe PMC',
            openalex: 'OpenAlex', semantic_scholar: 'Semantic Scholar',
            arxiv: 'arXiv', openaire: 'OpenAIRE Graph', doaj: 'DOAJ',
            clinicaltrials: 'ClinicalTrials.gov', eric: 'ERIC Education',
            datacite: 'DataCite', zenodo: 'Zenodo', core: 'CORE',
            scopus: 'Scopus / Elsevier', wos_starter: 'Web of Science Starter', ieee_xplore: 'IEEE Xplore',
            sciencedirect: 'ScienceDirect', springer_nature: 'Springer Nature Metadata API',
            deepseek: 'DeepSeek Search API', exa: 'Exa Search Lite', tavily: 'Tavily Search', wiley_sru: 'Wiley SRU', wiley_nexus: 'Wiley Nexus'
          };
          body.appendChild(node('span', 'aiol-ws__pill', labels[sourceProvider] || sourceProvider));
        });
        if (item.snippet) body.appendChild(node('p', 'aiol-ws__snippet', item.snippet));
        if (item.matched_queries && item.matched_queries.length) body.appendChild(node('p', 'aiol-ws__match', tr('Matched by: ', 'عبارت‌های منطبق: ') + item.matched_queries.map(function (q) { return q.query; }).join(' · ')));
        if (item.previous_result && item.comparison_state === 'changed') {
          var previous = node('details', 'aiol-ws__previous');
          previous.appendChild(node('summary', null, tr('Previous result and link', 'نتیجه و پیوند قبلی')));
          var prior = item.previous_result, priorAnchor = node('a', null, prior.title || prior.url || tr('Previous title unavailable', 'عنوان قبلی ثبت نشده است'));
          if (prior.url) { priorAnchor.href = prior.url; priorAnchor.target = '_blank'; priorAnchor.rel = 'noopener noreferrer'; }
          previous.appendChild(priorAnchor);
          if (prior.url) previous.appendChild(node('div', 'aiol-ws__url', prior.url));
          if (prior.snippet) previous.appendChild(node('p', 'aiol-ws__snippet', prior.snippet));
          body.appendChild(previous);
        }
        if (item.page_age) body.appendChild(node('small', 'aiol-ws__muted', tr('Page date: ', 'تاریخ صفحه: ') + item.page_age + ' · '));
        if (item.import_status !== 'not_imported') body.appendChild(node('small', 'aiol-ws__muted', tr('Source read state: ', 'وضعیت خواندن منبع: ') + item.import_status + (item.import_error ? ' · ' + item.import_error : '')));
        row.appendChild(body); resultList.appendChild(row);
      });
      renderPager(page);
    });
  }
  function titleOverlap(title, queryValues) {
    function tokens(value) {
      var normalized = String(value || '').normalize ? String(value || '').normalize('NFKC') : String(value || '');
      normalized = normalized.toLocaleLowerCase().replace(/[\u200c\u200d]/g, ' ');
      return new Set(normalized.split(/[^\p{L}\p{N}]+/u).filter(Boolean));
    }
    var titleSet = tokens(title);
    if (!titleSet.size) return 0;
    var best = 0;
    (queryValues || []).forEach(function (entry) {
      var querySet = tokens(typeof entry === 'string' ? entry : entry && entry.query);
      if (!querySet.size) return;
      var overlap = 0;
      querySet.forEach(function (token) { if (titleSet.has(token)) overlap += 1; });
      best = Math.max(best, (200 * overlap) / (titleSet.size + querySet.size));
    });
    return Math.round(best);
  }
  function compareBadge(value) {
    var labels = {
      'new': tr('New result', 'نتیجهٔ تازه'),
      'previously_seen': tr('Seen in prior search', 'در جست‌وجوی قبلی دیده‌شده'),
      'changed': tr('Changed since prior search', 'از جست‌وجوی قبلی تغییرکرده'),
      'already_saved': tr('Already in your sources', 'ازقبل در منابع شماست')
    };
    var cls = value === 'new' ? 'aiol-ws__pill--new' : value === 'changed' ? 'aiol-ws__pill--changed' : value === 'already_saved' ? 'aiol-ws__pill--saved' : '';
    return node('span', 'aiol-ws__pill ' + cls, labels[value] || value);
  }
  function renderPager(page) {
    resultPager.textContent = '';
    var start = page.total ? page.offset + 1 : 0, end = Math.min(page.offset + (page.items || []).length, page.total || 0);
    resultPager.appendChild(node('span', 'aiol-ws__muted', start + '–' + end + ' ' + tr('of', 'از') + ' ' + (page.total || 0)));
    var controls = node('div');
    var previous = button(tr('Previous', 'قبلی')), next = button(tr('Next', 'بعدی'));
    previous.disabled = page.offset <= 0; next.disabled = end >= (page.total || 0);
    previous.addEventListener('click', function () { state.offset = Math.max(0, state.offset - 20); loadResults(); });
    next.addEventListener('click', function () { state.offset += 20; loadResults(); });
    controls.appendChild(previous); controls.appendChild(next); resultPager.appendChild(controls);
  }
  function importResults() {
    if (!state.run) return;
    importSelected.disabled = true; statusText(searchStatus, tr('Queuing secure source reads…', 'در حال صف‌گذاری خواندن امن منابع…'));
    var runId = state.run.id, queuedCount = 0, rejectedCount = 0, allItems = [], rounds = 0;
    function importNextBatch() {
      rounds += 1;
      return api('/knowledge-web-search/runs/' + encodeURIComponent(runId) + '/import', 'POST').then(function (result) {
        queuedCount += Number(result.queued_count) || 0;
        rejectedCount = Math.max(rejectedCount, Number(result.rejected_count) || 0);
        allItems = allItems.concat(result.items || []);
        if (result.dispatch_errors && result.dispatch_errors.length) {
          statusText(searchStatus, tr(
            'Some source-reading jobs could not be queued. Those results are marked with an error; retry them after resolving the queue issue.',
            'صف‌گذاری خواندن بعضی منابع انجام نشد. نتیجه‌های مربوط با خطا مشخص شده‌اند؛ پس از رفع مشکل صف، آن‌ها را دوباره تلاش کنید.'
          ), true);
          return { stopped: true };
        }
        var remaining = Number(result.remaining_count) || 0;
        var attempted = Number(result.attempted_count) || 0;
        if (remaining > 0 && attempted > 0 && rounds < 110) {
          statusText(searchStatus, tr('Queued ', 'صف شد: ') + queuedCount + tr(' sources; ', ' منبع؛ ') + remaining + tr(' remain. Continuing…', ' باقی مانده؛ ادامه دارد…'));
          return importNextBatch();
        }
        if (remaining > 0) {
          statusText(searchStatus, tr(
            'Import stopped before all selected sources were queued. Retry the action to continue.',
            'صف‌گذاری پیش از رسیدن به همهٔ منابع انتخاب‌شده متوقف شد. برای ادامه دوباره اقدام کنید.'
          ), true);
          return { stopped: true };
        }
        return { stopped: false };
      });
    }
    importNextBatch().then(function (outcome) {
      if (!outcome.stopped) {
        var message = queuedCount
          ? tr('Queued ', 'صف شد: ') + queuedCount + tr(' source(s) for secure reading.', ' منبع برای خواندن امن.')
          : tr('No new read job was needed; selected sources may already be queued or completed.', 'کار خواندن تازه‌ای لازم نبود؛ منابع انتخاب‌شده احتمالاً در صف هستند یا خوانده شده‌اند.');
        if (rejectedCount) message += tr(' ', ' ') + rejectedCount + tr(' selected result(s) could not be read and are marked for review.', ' نتیجهٔ انتخاب‌شده قابل‌خواندن نبود و برای بازبینی مشخص شده است.');
        message += tr(' Readable selected results will be preselected on the knowledge-update screen after extraction; review the update policy there and start the update.', 'نتیجه‌های خوانای انتخاب‌شده پس از پایان استخراج به یک به‌روزرسانی دانش منتقل می‌شوند.');
        statusText(searchStatus, message);
      }
      loadResults();
      if (!outcome.stopped) pollSelectedImports(runId, 0);
      else pollIngestion(allItems);
    }).catch(function (error) { statusText(searchStatus, error.message, true); })
      .then(function () { importSelected.disabled = !state.selected; });
  }
  function pollSelectedImports(runId, attempt) {
    if (!state.run || state.run.id !== runId) return;
    api('/knowledge-web-search/runs/' + encodeURIComponent(runId) + '/results?limit=1&offset=0').then(function (page) {
      var counts = page.selected_import_counts || {};
      state.importSummary = counts;
      var pending = (Number(counts.not_imported) || 0) + (Number(counts.queued) || 0);
      var ready = Number(counts.succeeded) || 0;
      var review = (Number(counts.failed) || 0) + (Number(counts.rejected) || 0);
      if (pending > 0) {
        statusText(searchStatus, tr('Reading selected sources: ', 'در حال خواندن منابع انتخاب‌شده: ') + ready + tr(' ready, ', ' آماده، ') + pending + tr(' pending, ', ' در انتظار، ') + review + tr(' need review.', ' نیازمند بازبینی.'));
        if (attempt < 120) window.setTimeout(function () { pollSelectedImports(runId, attempt + 1); }, 2500);
        else statusText(searchStatus, tr('Some selected sources are still processing. Refresh the results later; completed reads remain selected.', 'خواندن بعضی منابع هنوز ادامه دارد. بعداً نتیجه‌ها را تازه کنید؛ خواندن‌های کامل‌شده انتخاب‌شده می‌مانند.'), true);
        return;
      }
      loadResults();
      showTab('analyze');
      loadCandidateDocuments(false).then(function () {
        if (state.candidateTotal > 0) {
          return selectCandidateDocuments('all').then(function () {
            statusText(searchStatus, tr('Extraction finished: ', 'استخراج تمام شد: ') + ready + tr(' selected source(s) are readable; ', ' منبع انتخاب‌شده خواناست؛ ') + review + tr(' need review.', ' نیازمند بازبینی.'));
          });
        }
        statusText(candidateStatus, tr('Selected sources finished reading, but none produced a readable document. Review the result errors before updating knowledge.', 'خواندن منابع انتخاب‌شده تمام شد، اما هیچ‌کدام سند خوانا تولید نکردند. پیش از به‌روزرسانی دانش، خطاهای نتیجه‌ها را بررسی کنید.'), true);
      });
    }).catch(function (error) {
      if (attempt < 120) window.setTimeout(function () { pollSelectedImports(runId, attempt + 1); }, 4000);
      else statusText(searchStatus, error.message, true);
    });
  }
  function pollIngestion(items) {
    if (!items.length) return;
    // Keep browser polling bounded even when thousands of sources were queued;
    // all jobs are already durable in the worker queue and can be checked again
    // from their visible per-result status or by refreshing the ready-source list.
    var remaining = items.slice(0, 100).map(function (item) { return item.job_id; }).filter(Boolean), tries = 0;
    function poll() {
      if (!remaining.length || !shell || shell.hidden || tries++ > 30) { loadResults(); return; }
      Promise.all(remaining.map(function (id) {
        return api('/documents/ingestion-jobs/' + encodeURIComponent(id)).then(function (job) {
          var status = String(job.status || '').toLowerCase();
          if (['succeeded', 'failed', 'cancelled', 'rejected'].indexOf(status) >= 0) remaining = remaining.filter(function (candidate) { return candidate !== id; });
        }).catch(function () { remaining = remaining.filter(function (candidate) { return candidate !== id; }); });
      })).then(function () { loadResults(); if (remaining.length) window.setTimeout(poll, 2500); else loadCandidateDocuments(); });
    }
    window.setTimeout(poll, 1500);
  }
  function buildHistoryPanel(panel, notice) {
    panel.appendChild(node('h2', null, tr('Search sessions for this knowledge', 'جلسه‌های جست‌وجوی این دانش')));
    panel.appendChild(node('p', 'aiol-ws__muted', tr('Open a past session to compare its results and see what was selected, imported, or linked to a knowledge version.', 'جلسهٔ قبلی را باز کنید تا نتیجه‌ها، انتخاب‌ها، منابع واردشده و نسخهٔ دانش مرتبط را ببینید.')));
    var list = node('div', 'aiol-ws__history'); panel.appendChild(list); historyList = list; historyStatus = notice;
  }
  function loadHistory() {
    if (!historyList || !state.knowledgeId) return Promise.resolve();
    historyList.textContent = ''; statusText(historyStatus, tr('Loading search history…', 'در حال بارگذاری سابقهٔ جست‌وجو…'));
    var path = '/knowledge-web-search/runs?knowledge_object_id=' + encodeURIComponent(state.knowledgeId) + '&limit=50&offset=0';
    if (state.gapId && state.mode.indexOf('gap_') === 0) path += '&gap_id=' + encodeURIComponent(state.gapId);
    return api(path).then(function (page) {
      if (!(page.items || []).length) historyList.appendChild(node('div', 'aiol-ws__empty', tr('No online searches have been saved yet.', 'هنوز جست‌وجوی آنلاینی ثبت نشده است.')));
      (page.items || []).forEach(function (run) {
        var card = node('article', 'aiol-ws__card'); var open = button((run.created_at || '') + ' · ' + run.mode + ' · ' + run.status);
        open.addEventListener('click', function () {
          state.run = run; state.offset = 0; state.selected = 0; state.gapId = run.gap_id || '';
          state.candidateSelectedIds.clear(); state.candidateUpdateQueued = false; state.candidateOffset = 0;
          state.mode = run.mode; searchMode.value = run.mode; searchGap.value = state.gapId; renderMode();
          showTab('search'); loadResults();
        });
        card.appendChild(open);
        var meta = tr('Results: ', 'نتیجه‌ها: ') + run.result_count + ' · ' + tr('New: ', 'تازه: ') + run.new_result_count
          + ' · ' + tr('Changed: ', 'تغییرکرده: ') + (run.changed_result_count || 0)
          + ' · ' + tr('Update: ', 'به‌روزرسانی: ') + (run.knowledge_update_status || '—');
        if (run.knowledge_version_id) meta += ' · ' + tr('Version ID: ', 'شناسهٔ نسخه: ') + run.knowledge_version_id;
        card.appendChild(node('p', null, meta));
        card.appendChild(node('small', 'aiol-ws__muted', (run.queries || []).join(' · ')));
        historyList.appendChild(card);
      });
      statusText(historyStatus, (page.total || 0) + ' ' + tr('search session(s) saved.', ' جلسهٔ جست‌وجو ذخیره شده است.'));
    }).catch(function (error) { statusText(historyStatus, error.message, true); });
  }
  function buildManualPanel(panel, notice) {
    panel.appendChild(node('h2', null, tr('Add a source directly', 'افزودن مستقیم منبع')));
    panel.appendChild(node('p', 'aiol-ws__muted', tr('A URL is fetched by the existing guarded ingestion worker. Files of supported types go through the normal upload and extraction path.', 'لینک با کارگر امنِ خواندن منابع دریافت می‌شود. فایل‌های پشتیبانی‌شده نیز از مسیر معمول بارگذاری و استخراج عبور می‌کنند.')));
    var grid = node('div', 'aiol-ws__manual');
    var urlPanel = node('section', 'aiol-ws__panel'); urlPanel.appendChild(node('h3', null, tr('Website or PDF link', 'لینک سایت یا PDF')));
    var url = document.createElement('input'); url.type = 'url'; url.required = true; url.dir = 'ltr'; url.placeholder = 'https://example.com/article';
    var urlTitle = document.createElement('input'); urlTitle.type = 'text'; urlTitle.maxLength = 500; urlTitle.placeholder = tr('Source title (optional)', 'عنوان منبع (اختیاری)');
    urlPanel.appendChild(labelField(tr('URL', 'نشانی اینترنتی'), url)); urlPanel.appendChild(labelField(tr('Title', 'عنوان'), urlTitle));
    var addUrl = button(tr('Add and read URL', 'افزودن و خواندن لینک'), true); urlPanel.appendChild(addUrl);
    addUrl.addEventListener('click', function () {
      if (!state.knowledgeId || !url.value.trim()) { statusText(notice, tr('Choose a knowledge object and enter a URL.', 'دانش را انتخاب و نشانی اینترنتی را وارد کنید.'), true); return; }
      addUrl.disabled = true;
      var clean = url.value.trim();
      var sourceType = /\.pdf(?:$|[?#])/i.test(clean) ? 'pdf' : 'website';
      api('/sources', 'POST', { source_type: sourceType, title: (urlTitle.value.trim() || clean).slice(0, 500), url: clean, metadata: { knowledge_object_id: state.knowledgeId, gap_id: state.gapId || null, added_from: 'knowledge_web_search_manual' } })
        .then(function (source) {
          return api('/documents/ingest-url', 'POST', { source_id: source.id, url: clean, title: urlTitle.value.trim() || null, language: fa() ? 'fa' : 'en', enable_ocr: true, ocr_languages: 'eng+fas', idempotency_key: 'manual-knowledge-url-' + randomId() });
        }).then(function (job) { state.run = null; state.candidateSelectedIds.clear(); state.candidateUpdateQueued = false; statusText(notice, tr('URL accepted for secure reading. Job: ', 'لینک برای خواندن امن پذیرفته شد. کار: ') + job.job_id); url.value = ''; urlTitle.value = ''; showTab('analyze'); loadCandidateDocuments(); })
        .catch(function (error) { statusText(notice, error.message, true); }).then(function () { addUrl.disabled = false; });
    });
    var filePanel = node('section', 'aiol-ws__panel'); filePanel.appendChild(node('h3', null, tr('Upload a file', 'بارگذاری فایل')));
    var file = document.createElement('input'); file.type = 'file'; file.required = true; file.className = 'aiol-ws__file';
    var fileTitle = document.createElement('input'); fileTitle.type = 'text'; fileTitle.maxLength = 500; fileTitle.placeholder = tr('Source title (optional)', 'عنوان منبع (اختیاری)');
    filePanel.appendChild(labelField(tr('File', 'فایل'), file)); filePanel.appendChild(labelField(tr('Title', 'عنوان'), fileTitle));
    var addFile = button(tr('Upload and extract', 'بارگذاری و استخراج'), true); filePanel.appendChild(addFile);
    addFile.addEventListener('click', function () {
      if (!state.knowledgeId || !file.files || !file.files[0]) { statusText(notice, tr('Choose a knowledge object and a file.', 'دانش و فایل را انتخاب کنید.'), true); return; }
      addFile.disabled = true;
      var selectedFile = file.files[0]; var pdf = selectedFile.name.toLowerCase().endsWith('.pdf');
      api('/sources', 'POST', { source_type: pdf ? 'pdf' : 'user_upload', title: (fileTitle.value.trim() || selectedFile.name).slice(0, 500), metadata: { knowledge_object_id: state.knowledgeId, gap_id: state.gapId || null, added_from: 'knowledge_web_search_manual' } })
        .then(function (source) {
          var form = new FormData(); form.append('source_id', source.id); form.append('file', selectedFile); form.append('title', fileTitle.value.trim() || selectedFile.name);
          form.append('language', fa() ? 'fa' : 'en'); form.append('ocr_languages', 'eng+fas'); form.append('enable_ocr', 'true'); form.append('idempotency_key', 'manual-knowledge-file-' + randomId());
          return api('/documents/upload', 'POST', form, true);
        }).then(function (job) { state.run = null; state.candidateSelectedIds.clear(); state.candidateUpdateQueued = false; statusText(notice, tr('File accepted for extraction. Job: ', 'فایل برای استخراج پذیرفته شد. کار: ') + job.job_id); file.value = ''; fileTitle.value = ''; showTab('analyze'); loadCandidateDocuments(); })
        .catch(function (error) { statusText(notice, error.message, true); }).then(function () { addFile.disabled = false; });
    });
    grid.appendChild(urlPanel); grid.appendChild(filePanel); panel.appendChild(grid);
  }
  function randomId() { return window.crypto && window.crypto.randomUUID ? window.crypto.randomUUID() : String(Date.now()) + '-' + Math.random().toString(16).slice(2); }
  function buildAnalyzePanel(panel, notice) {
    panel.appendChild(node('h2', null, tr('Read extracted sources into a new knowledge version', 'خواندن منابع استخراج‌شده در نسخهٔ جدید دانش')));
    panel.appendChild(node('p', 'aiol-ws__muted', tr('Select newly extracted or changed documents. The existing knowledge update pipeline reconciles their evidence and records a point-in-time version; restore remains available from knowledge history.', 'اسناد تازه‌استخراج‌شده یا تغییرکرده را انتخاب کنید. مسیر فعلی به‌روزرسانی دانش شواهد را تطبیق می‌دهد و نسخهٔ تاریخ‌دار می‌سازد؛ بازیابی از سابقهٔ دانش در دسترس می‌ماند.')));
    var controls = node('div', 'aiol-ws__toolbar');
    var refresh = button(tr('Refresh and clear selection', 'تازه‌سازی و پاک‌کردن انتخاب'));
    var candidateCount = document.createElement('input'); candidateCount.type = 'number'; candidateCount.min = '1'; candidateCount.step = '1'; candidateCount.value = '100'; candidateCount.inputMode = 'numeric';
    candidateCount.max = '50000';
    var selectTopCandidates = button(tr('Select first N ready documents', 'انتخاب N سند آمادهٔ اول'));
    var selectAllCandidates = button(tr('Select all ready documents', 'انتخاب همهٔ اسناد آماده'));
    var clearCandidates = button(tr('Clear selection', 'پاک‌کردن انتخاب'));
    controls.appendChild(refresh);
    controls.appendChild(labelField(tr('Number to select, newest first', 'تعداد انتخاب، از جدیدترین'), candidateCount));
    controls.appendChild(selectTopCandidates); controls.appendChild(selectAllCandidates); controls.appendChild(clearCandidates);
    panel.appendChild(controls);
    candidateSelectionLabel = node('p', 'aiol-ws__muted'); panel.appendChild(candidateSelectionLabel);
    candidateSelectTop = selectTopCandidates; candidateSelectAll = selectAllCandidates;
    var list = node('div'); panel.appendChild(list); candidateList = list;
    candidateMore = button(tr('Load the next 100 documents', 'بارگذاری ۱۰۰ سند بعدی')); candidateMore.hidden = true; panel.appendChild(candidateMore);
    var row = node('div', 'aiol-ws__toolbar');
    var policy = makeSelect(tr('AI routing policy', 'سیاست مسیریابی هوش مصنوعی'), tr('Choose policy', 'انتخاب سیاست'));
    var tokens = document.createElement('input'); tokens.type = 'number'; tokens.min = '200'; tokens.max = '4000'; tokens.step = '100'; tokens.value = '900';
    row.appendChild(policy.wrapper); row.appendChild(labelField(tr('Max output tokens', 'حداکثر توکن خروجی'), tokens)); panel.appendChild(row);
    var start = button(tr('Start knowledge update', 'شروع به‌روزرسانی دانش'), true); start.disabled = true; panel.appendChild(start);
    candidateStatus = notice; candidatePolicy = policy.input; candidateTokens = tokens; candidateStart = start;
    refresh.addEventListener('click', function () { state.candidateSelectedIds.clear(); state.candidateUpdateQueued = false; loadCandidateDocuments(false); });
    candidateMore.addEventListener('click', function () { loadCandidateDocuments(true); });
    selectTopCandidates.addEventListener('click', function () { selectCandidateDocuments(Number(candidateCount.value)); });
    selectAllCandidates.addEventListener('click', function () { selectCandidateDocuments('all'); });
    clearCandidates.addEventListener('click', function () { state.candidateSelectedIds.clear(); syncCandidateSelection(); });
    policy.input.addEventListener('change', syncCandidateSelection);
    start.addEventListener('click', startKnowledgeUpdate);
    loadPolicies();
  }
  function syncCandidateSelection() {
    if (candidateSelectionLabel) {
      candidateSelectionLabel.textContent = state.candidateSelectedIds.size + ' ' + tr('selected from', 'انتخاب‌شده از') + ' ' + state.candidateTotal + ' ' + tr('ready documents.', 'سند آماده.');
      if (state.run && state.importSummary) {
        var review = (Number(state.importSummary.failed) || 0) + (Number(state.importSummary.rejected) || 0);
        if (review) candidateSelectionLabel.textContent += ' · ' + review + tr(' selected result(s) need review and are excluded.', ' نتیجهٔ انتخاب‌شده نیازمند بازبینی است و وارد به‌روزرسانی نمی‌شود.');
      }
    }
    if (candidateList) candidateList.querySelectorAll('.aiol-ws__candidate').forEach(function (check) {
      check.checked = state.candidateSelectedIds.has(check.value);
    });
    if (candidateStart) candidateStart.disabled = !state.candidateSelectedIds.size || !candidatePolicy || !candidatePolicy.value || !!state.candidateUpdateQueued;
  }
  function selectCandidateDocuments(requested) {
    if (state.candidateSelectionInProgress) return;
    var total = state.candidateTotal;
    var requestedCount = requested === 'all' ? total : Number(requested);
    if (!Number.isInteger(requestedCount) || requestedCount < 1 || total < 1) {
      statusText(candidateStatus, tr('Enter a positive count after the ready-document list has loaded.', 'پس از بارگذاری فهرست، تعداد صحیح و مثبت وارد کنید.'), true);
      return;
    }
    if (requestedCount > 50000) {
      statusText(candidateStatus, tr('This update accepts at most 50,000 documents at once. Select up to 50,000, or narrow the source set.', 'هر به‌روزرسانی حداکثر ۵۰٬۰۰۰ سند می‌پذیرد. تا ۵۰٬۰۰۰ سند انتخاب کنید یا دامنهٔ منابع را محدودتر کنید.'), true);
      return;
    }
    var target = Math.min(requestedCount, total), offset = 0;
    state.candidateSelectionInProgress = true;
    if (candidateSelectTop) candidateSelectTop.disabled = true;
    if (candidateSelectAll) candidateSelectAll.disabled = true;
    if (candidateMore) candidateMore.disabled = true;
    if (candidateStart) candidateStart.disabled = true;
    state.candidateSelectedIds.clear();
    syncCandidateSelection();
    function collectPage() {
      return api(candidateSourcePath(offset)).then(function (page) {
        (page.items || []).forEach(function (item) {
          if (state.candidateSelectedIds.size < target) state.candidateSelectedIds.add(item.document_id);
        });
        offset = Number(page.offset || 0) + (page.items || []).length;
        statusText(candidateStatus, tr('Selecting ', 'در حال انتخاب ') + state.candidateSelectedIds.size + ' / ' + target + ' ' + tr('documents…', ' سند…'));
        if (state.candidateSelectedIds.size < target && offset < Number(page.total || 0) && (page.items || []).length) return collectPage();
      });
    }
    return collectPage().then(function () {
      state.candidateSelectionInProgress = false;
      syncCandidateSelection();
      if (candidateSelectTop) candidateSelectTop.disabled = false;
      if (candidateSelectAll) candidateSelectAll.disabled = false;
      if (candidateMore) candidateMore.disabled = false;
      statusText(candidateStatus, tr('Selected ', 'انتخاب شد: ') + state.candidateSelectedIds.size + ' ' + tr('ready document(s). They will be processed in one knowledge update.', ' سند آماده؛ همه در یک به‌روزرسانی دانش پردازش می‌شوند.'));
    }).catch(function (error) {
      state.candidateSelectionInProgress = false;
      if (candidateSelectTop) candidateSelectTop.disabled = false;
      if (candidateSelectAll) candidateSelectAll.disabled = false;
      if (candidateMore) candidateMore.disabled = false;
      syncCandidateSelection(); statusText(candidateStatus, error.message, true);
    });
  }
  function loadPolicies() {
    if (!candidatePolicy) return Promise.resolve();
    candidatePolicy.textContent = ''; appendOption(candidatePolicy, '', tr('Choose policy', 'انتخاب سیاست'));
    return api('/ai-center/routing-policies?limit=100').then(function (page) {
      (page.items || []).forEach(function (item) { appendOption(candidatePolicy, item.id, item.name + ' (' + item.mode + ')'); });
      if (!(page.items || []).length) statusText(candidateStatus, tr('No AI routing policy is available for this account.', 'سیاست مسیریابی هوش مصنوعی برای این حساب موجود نیست.'), true);
    }).catch(function (error) { statusText(candidateStatus, error.message, true); });
  }
  function candidateSourcePath(offset) {
    var path = '/knowledge/' + encodeURIComponent(state.knowledgeId) + '/update-sources?limit=100&offset=' + offset;
    if (state.run) path += '&search_run_id=' + encodeURIComponent(state.run.id);
    return path;
  }
  function loadCandidateDocuments(append) {
    if (!candidateList || !state.knowledgeId) return Promise.resolve();
    append = append === true;
    if (!append) { candidateList.textContent = ''; state.candidateOffset = 0; }
    statusText(candidateStatus, tr('Loading newly extracted documents…', 'در حال بارگذاری اسناد تازه‌استخراج‌شده…'));
    return api(candidateSourcePath(state.candidateOffset)).then(function (page) {
      state.candidateTotal = Number(page.total) || 0;
      if (!append && !(page.items || []).length) candidateList.appendChild(node('div', 'aiol-ws__empty', tr('No new or changed extracted documents are ready yet. Wait for source reading to finish, then refresh this list.', 'هنوز سند استخراج‌شدهٔ تازه یا تغییرکرده‌ای آماده نیست. تا پایان خواندن منابع صبر کنید و سپس فهرست را تازه کنید.')));
      (page.items || []).forEach(function (item) {
        var card = node('label', 'aiol-ws__card'); var check = document.createElement('input'); check.type = 'checkbox'; check.value = item.document_id; check.className = 'aiol-ws__candidate';
        check.checked = state.candidateSelectedIds.has(item.document_id);
        check.addEventListener('change', function () {
          if (check.checked) state.candidateSelectedIds.add(check.value);
          else state.candidateSelectedIds.delete(check.value);
          syncCandidateSelection();
        });
        card.appendChild(check); card.appendChild(node('strong', null, ' ' + (item.source_title || item.document_title || item.document_id)));
        card.appendChild(node('p', null, tr('Extraction: ', 'استخراج: ') + item.extraction_status + ' · ' + (item.updated_at || '')));
        candidateList.appendChild(card);
      });
      state.candidateOffset = Number(page.offset || 0) + (page.items || []).length;
      candidateMore.hidden = state.candidateOffset >= state.candidateTotal;
      candidateMore.disabled = false;
      var status = state.candidateTotal + tr(' new or changed readable document(s) are ready. ', ' سند خوانا و تازه یا تغییرکرده آماده است. ');
      if (state.run) status += state.selected + tr(' web result(s) are selected for this search; review failed or pending reads in the results tab. ', ' نتیجهٔ وب در این جست‌وجو انتخاب شده؛ خواندن‌های ناموفق یا در حال انجام را در برگهٔ نتایج بررسی کنید. ');
      status += tr('Pages are loaded without dropping earlier selections.', 'صفحه‌ها بدون حذف انتخاب‌های قبلی بارگذاری می‌شوند.');
      statusText(candidateStatus, status);
      syncCandidateSelection();
    }).catch(function (error) { statusText(candidateStatus, error.message, true); candidateStart.disabled = true; });
  }
  function startKnowledgeUpdate() {
    var ids = Array.from(state.candidateSelectedIds);
    if (!ids.length || !candidatePolicy.value) { statusText(candidateStatus, tr('Select documents and an AI routing policy.', 'اسناد و سیاست مسیریابی هوش مصنوعی را انتخاب کنید.'), true); return; }
    candidateStart.disabled = true; statusText(candidateStatus, tr('Starting the knowledge update…', 'در حال شروع به‌روزرسانی دانش…'));
    api('/knowledge/' + encodeURIComponent(state.knowledgeId) + '/updates', 'POST', { document_ids: ids, policy_id: candidatePolicy.value, max_output_tokens: Number(candidateTokens.value) || 900 })
      .then(function (job) {
        state.candidateUpdateQueued = true;
        statusText(candidateStatus, tr('One update job for ', 'یک کار به‌روزرسانی برای ') + ids.length + tr(' selected document(s): ', ' سند انتخاب‌شده: ') + job.job_id + ' · ' + job.status + tr('. A single knowledge version is recorded after accepted changes.', ' · پس از تأیید تغییرات، یک نسخهٔ دانش ثبت می‌شود.'));
        if (state.run) pollKnowledgeVersion(state.run.id, 0);
      }).catch(function (error) { statusText(candidateStatus, error.message, true); })
      .then(function () { syncCandidateSelection(); });
  }
  function pollKnowledgeVersion(runId, attempt) {
    if (attempt > 120 || !shell || shell.hidden) return;
    api('/knowledge-web-search/runs/' + encodeURIComponent(runId)).then(function (run) {
      state.run = run;
      if (run.knowledge_update_status === 'completed_version') {
        statusText(candidateStatus, tr('New knowledge version recorded: ', 'نسخهٔ جدید دانش ثبت شد: ') + run.knowledge_version_id);
        state.candidateUpdateQueued = false; state.candidateSelectedIds.clear();
        loadCandidateDocuments(false); loadHistory(); return;
      }
      if (run.knowledge_update_status === 'completed_no_change') {
        statusText(candidateStatus, tr('Update completed without accepted content changes; no new version was created.', 'به‌روزرسانی بدون تغییر محتوای پذیرفته‌شده تمام شد؛ نسخهٔ جدیدی ساخته نشد.'));
        state.candidateUpdateQueued = false; state.candidateSelectedIds.clear();
        loadCandidateDocuments(false); loadHistory(); return;
      }
      if (run.knowledge_update_status === 'failed') { statusText(candidateStatus, tr('Knowledge update failed. Review the job history.', 'به‌روزرسانی دانش ناموفق بود؛ سابقهٔ کار را بررسی کنید.'), true); return; }
      if (run.knowledge_update_status === 'paused') { statusText(candidateStatus, tr('Knowledge update is paused. Resume its AI job to continue.', 'به‌روزرسانی دانش متوقف شده است؛ کار هوش مصنوعی را برای ادامه از سر بگیرید.')); return; }
      if (run.knowledge_update_status === 'blocked') { statusText(candidateStatus, tr('Knowledge update is blocked. Review its job details and routing policy.', 'به‌روزرسانی دانش مسدود شده است؛ جزئیات کار و سیاست مسیریابی را بررسی کنید.'), true); return; }
      window.setTimeout(function () { pollKnowledgeVersion(runId, attempt + 1); }, 2500);
    }).catch(function () { window.setTimeout(function () { pollKnowledgeVersion(runId, attempt + 1); }, 4000); });
  }
  function addLauncher(parent, label, options, key, before) {
    if (!parent || parent.querySelector('[data-aiol-web-search-launch="' + key + '"]')) return;
    var launch = button(label, true); launch.dataset.aiolWebSearchLaunch = key;
    launch.addEventListener('click', function () { openWorkspace(options); });
    if (before && before.parentNode === parent) parent.insertBefore(launch, before);
    else parent.appendChild(launch);
  }
  function attachLaunchers() {
    if (!window.AIOL_KNOWLEDGE_WEB_SEARCH) window.AIOL_KNOWLEDGE_WEB_SEARCH = { open: openWorkspace };
    document.querySelectorAll('.kw-workspace[data-aiol-search-context="update"]').forEach(function (section) {
      var updateAction = section.querySelector('button.btn--primary');
      addLauncher(section, tr('Search web for new sources', 'جست‌وجوی وب برای منابع تازه'), { knowledgeObjectId: section.dataset.aiolKnowledgeId, mode: 'saved_keywords' }, 'update-' + section.dataset.aiolKnowledgeId, updateAction);
    });
    document.querySelectorAll('[data-aiol-knowledge-gap-id]').forEach(function (card) {
      var section = card.closest('.kw-workspace[data-aiol-search-context="gaps"]');
      if (!section) return;
      var actions = card.querySelector('.page-actions') || card;
      addLauncher(actions, tr('Search online for this gap', 'جست‌وجوی آنلاین برای این شکاف'), {
        knowledgeObjectId: section.dataset.aiolKnowledgeId, gapId: card.dataset.aiolKnowledgeGapId, mode: 'gap_auto'
      }, 'gap-' + card.dataset.aiolKnowledgeGapId);
    });
    var gapScreen = document.getElementById('screen-gap');
    if (gapScreen) addLauncher(gapScreen.querySelector('.page-header'), tr('Search online sources', 'جست‌وجوی منابع آنلاین'), {}, 'general-gap-screen');
  }
  function setup() {
    attachLaunchers();
    observer = new MutationObserver(attachLaunchers);
    observer.observe(document.body, { childList: true, subtree: true });
  }
  var searchKnowledge, searchMode, searchGap, searchGapWrapper, searchQueries, searchDepth, searchExpansionLimit, searchCountry, searchLanguage;
  var resultStats, resultList, resultPager, selectionAll, selectionAllLabel, importSelected, searchStatus;
  var historyList, historyStatus, candidateList, candidateMore, candidateSelectTop, candidateSelectAll, candidateSelectionLabel, candidateStatus, candidatePolicy, candidateTokens, candidateStart;
  window.AIOL_KNOWLEDGE_WEB_SEARCH = { open: openWorkspace };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', setup); else setup();
})();
