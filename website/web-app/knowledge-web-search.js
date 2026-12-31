(function () {
  'use strict';

  var active = null;
  var shell = null;
  var state = { run: null, offset: 0, selected: 0, gapId: '', knowledgeId: '', mode: 'saved_keywords', candidateOffset: 0, candidateTotal: 0, candidateSelectedIds: new Set() };
  var observer = null;

  function fa() { return (document.documentElement.lang || 'en').slice(0, 2) === 'fa' || document.documentElement.dir === 'rtl'; }
  function tr(en, faText) { return fa() ? faText : en; }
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
      '.aiol-ws__heading{display:flex;justify-content:space-between;align-items:flex-start;gap:18px;margin-bottom:22px}.aiol-ws__heading h1{font-size:clamp(24px,3vw,34px);margin:0 0 6px}.aiol-ws__heading p{max-width:720px;color:var(--text-muted,#9aa5b8);margin:0}.aiol-ws__tabs{display:flex;gap:8px;flex-wrap:wrap;margin:22px 0}.aiol-ws__tab[aria-selected=true]{background:var(--accent,#7357f5);color:#fff;border-color:transparent}.aiol-ws__panel{padding:clamp(16px,3vw,28px);border:1px solid var(--border,rgba(255,255,255,.12));border-radius:20px;background:var(--surface-raised,rgba(255,255,255,.035));box-shadow:0 18px 55px rgba(0,0,0,.16);margin-block:16px}.aiol-ws__toolbar{display:flex;gap:12px;align-items:end;flex-wrap:wrap}.aiol-ws__toolbar>.field{flex:1 1 180px}.aiol-ws__toolbar .field textarea{min-height:98px}.aiol-ws__notice{color:var(--text-muted,#9aa5b8);min-height:24px;margin:10px 0}.aiol-ws__notice.is-error{color:#ff8b8b}.aiol-ws__stats{display:flex;gap:8px;flex-wrap:wrap;margin-block:14px}.aiol-ws__pill{display:inline-flex;gap:6px;align-items:center;border:1px solid var(--border,rgba(255,255,255,.12));border-radius:99px;padding:5px 10px;color:var(--text-muted,#9aa5b8);font-size:12px}.aiol-ws__pill--new{color:#76e1ae}.aiol-ws__pill--changed{color:#ffd27c}.aiol-ws__pill--saved{color:#93b6ff}.aiol-ws__result{display:grid;grid-template-columns:24px minmax(0,1fr);gap:12px;padding:18px 4px;border-top:1px solid var(--border,rgba(255,255,255,.1))}.aiol-ws__result h3{font-size:17px;margin:2px 0 4px}.aiol-ws__result a{color:#87a9ff;text-decoration:none}.aiol-ws__result a:hover{text-decoration:underline}.aiol-ws__url{color:#70cda7;font-size:12px;overflow-wrap:anywhere}.aiol-ws__snippet{color:var(--text-muted,#a5afbf);margin:8px 0}.aiol-ws__match{font-size:12px;color:var(--text-subtle,#8993a5)}.aiol-ws__pager{display:flex;justify-content:space-between;align-items:center;gap:10px;padding-top:14px}.aiol-ws__card{border:1px solid var(--border,rgba(255,255,255,.1));border-radius:14px;padding:14px;margin-block:10px}.aiol-ws__card p{margin:6px 0;color:var(--text-muted,#a5afbf)}.aiol-ws__credential{display:grid;grid-template-columns:minmax(220px,1fr) auto auto;gap:10px;align-items:end}.aiol-ws__manual{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}.aiol-ws__manual>.aiol-ws__panel{margin:0}.aiol-ws__hidden{display:none!important}.aiol-ws__close{border-radius:50%;width:42px;height:42px;padding:0;font-size:20px}.aiol-ws__select-all{display:flex;gap:9px;align-items:center}.aiol-ws__empty{padding:24px;border:1px dashed var(--border,rgba(255,255,255,.16));border-radius:14px;text-align:center;color:var(--text-muted,#9aa5b8)}.aiol-ws__history{display:grid;gap:10px}.aiol-ws__history button{width:100%;text-align:start}.aiol-ws__file{display:block;border:1px dashed var(--border,rgba(255,255,255,.2));padding:14px;border-radius:12px;width:100%}.aiol-ws__summary{display:flex;justify-content:space-between;gap:10px;align-items:center}.aiol-ws__summary h2{margin:0}.aiol-ws__muted{color:var(--text-muted,#9aa5b8)}@media(max-width:720px){.aiol-ws__heading{display:block}.aiol-ws__manual{grid-template-columns:1fr}.aiol-ws__credential{grid-template-columns:1fr}.aiol-ws__toolbar>.field{flex-basis:100%}}'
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
    state.run = null; updateSelectionBounds(0); state.offset = 0; state.selected = 0;
    state.candidateSelectedIds.clear(); state.candidateUpdateQueued = false; state.candidateOffset = 0;
    shell.hidden = false;
    document.body.style.overflow = 'hidden';
    statusText(active.notice, tr('Loading your knowledge and search settings…', 'در حال بارگذاری دانش و تنظیمات جست‌وجو…'));
    loadKnowledgeOptions().then(function () {
      if (options.mode) searchMode.value = options.mode;
      else searchMode.value = state.gapId ? 'gap_auto' : 'saved_keywords';
      state.mode = searchMode.value;
      return loadGaps();
    }).then(function () { return Promise.all([loadProviderStatus(), state.loadRefreshSchedule ? state.loadRefreshSchedule() : Promise.resolve()]); })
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
    query.id = 'aiol-ws-queries';
    var queryField = labelField(tr('Search terms', 'عبارت‌های جست‌وجو'), query); queryField.classList.add('aiol-ws__manual-query'); panel.appendChild(queryField);
    var optionsRow = node('div', 'aiol-ws__toolbar');
    var depthInput = document.createElement('input'); depthInput.type = 'number';
    depthInput.id = 'aiol-ws-depth';
    depthInput.min = '1'; depthInput.max = '50000'; depthInput.step = '1'; depthInput.value = '20';
    var depth = { input: depthInput, wrapper: labelField(tr('Maximum results per query', 'حداکثر نتیجه برای هر عبارت'), depthInput) };
    var country = document.createElement('input'); country.value = 'US'; country.maxLength = 3; country.dir = 'ltr';
    var lang = document.createElement('input'); lang.value = 'en'; lang.maxLength = 12; lang.dir = 'ltr';
    optionsRow.appendChild(depth.wrapper); optionsRow.appendChild(labelField(tr('Country code', 'کد کشور'), country)); optionsRow.appendChild(labelField(tr('Search language', 'زبان جست‌وجو'), lang));
    panel.appendChild(optionsRow);
    var scholarly = document.createElement('input'); scholarly.type = 'checkbox';
    scholarly.id = 'aiol-ws-scholarly';
    var expansion = document.createElement('input');
    expansion.id = 'aiol-ws-query-expansion'; expansion.type = 'number'; expansion.min = '0';
    expansion.max = '20'; expansion.value = '0'; expansion.step = '1';
    panel.appendChild(labelField(tr('Additional Brave search suggestions (0 to 20)',
      'پیشنهادهای جست‌وجوی Brave (0-20)'), expansion));
    scholarly.addEventListener('change', function () { expansion.disabled = scholarly.checked; });
    panel.appendChild(labelField(tr('Send these queries to Crossref, PubMed and Europe PMC',
      'ارسال عبارت‌ها به Crossref، PubMed و Europe PMC'), scholarly));
    var go = button(tr('Search sources', 'جست‌وجوی منابع'), true); go.id = 'aiol-ws-search-go'; panel.appendChild(go);
    var provider = node('div', 'aiol-ws__card'); provider.id = 'aiol-ws-provider'; panel.appendChild(provider);
    var stats = node('div', 'aiol-ws__stats'); panel.appendChild(stats);
    panel.appendChild(node('p', 'aiol-ws__muted', tr(
      'Total is the number of unique URLs after duplicate results across search phrases are merged. “Top N” follows the search provider’s rank order.',
      'عدد «کل» تعداد نشانی‌های یکتا پس از ادغام نتیجه‌های تکراری بین عبارت‌های جست‌وجو است. «N نتیجهٔ اول» از رتبه‌بندی موتور جست‌وجو پیروی می‌کند.'
    )));
    var resultsHeader = node('div', 'aiol-ws__toolbar');
    var selectAllWrap = node('label', 'aiol-ws__select-all'), selectAll = document.createElement('input'); selectAll.type = 'checkbox';
    selectAllWrap.appendChild(selectAll); selectAllWrap.appendChild(node('span', null, tr('Select all results in this search', 'انتخاب همهٔ نتیجه‌های این جست‌وجو')));
    var topCount = document.createElement('input'); topCount.type = 'number'; topCount.min = '1'; topCount.step = '1'; topCount.disabled = true; topCount.inputMode = 'numeric';
    var selectTop = button(tr('Select top N by search rank', 'انتخاب N نتیجهٔ اول بر پایهٔ رتبهٔ جست‌وجو'));
    selectTop.disabled = true;
    selectAll.disabled = true;
    rankInput = topCount; rankButton = selectTop;
    topCount.addEventListener('keydown', function (event) {
      if (event.key === 'Enter') { event.preventDefault(); selectTop.click(); }
    });
    var importButton = button(tr('Read selected sources', 'خواندن منابع انتخاب‌شده'), true); importButton.disabled = true;
    resultsHeader.appendChild(selectAllWrap);
    resultsHeader.appendChild(labelField(tr('Number of ranked results', 'تعداد نتیجه‌های رتبه‌بندی‌شده'), topCount));
    resultsHeader.appendChild(selectTop); resultsHeader.appendChild(importButton); panel.appendChild(resultsHeader);
    var list = node('div'); panel.appendChild(list);
    var pager = node('div', 'aiol-ws__pager'); panel.appendChild(pager);
    searchKnowledge = knowledge.input; searchMode = mode.input; searchGap = gap.input; searchGapWrapper = gap.wrapper; searchQueries = query; searchDepth = depth.input;
    searchCountry = country; searchLanguage = lang; resultStats = stats; resultList = list; resultPager = pager;
    selectionAll = selectAll; importSelected = importButton; searchStatus = notice;
    searchMode.addEventListener('change', renderMode);
    knowledge.input.addEventListener('change', function () {
      state.knowledgeId = knowledge.input.value; state.run = null; updateSelectionBounds(0); state.candidateSelectedIds.clear();
      state.candidateUpdateQueued = false; state.candidateOffset = 0;
      loadGaps().then(loadHistory); renderMode(); loadCandidateDocuments(false);
      if (state.loadRefreshSchedule) state.loadRefreshSchedule();
    });
    gap.input.addEventListener('change', function () { state.gapId = gap.input.value; });
    go.addEventListener('click', startSearch);
    var revisit = button(tr('Recheck previous URLs', 'بازخوانی نشانی‌های قبلی'));
    go.after(revisit);
    revisit.addEventListener('click', function () {
      var knowledgeId = state.knowledgeId;
      if (!knowledgeId) return statusText(searchStatus, tr('Choose knowledge first.', 'ابتدا دانش را انتخاب کنید.'), true);
      revisit.disabled = true;
      go.disabled = true;
      api('/knowledge-web-search/refresh/' + encodeURIComponent(knowledgeId), 'POST')
        .then(function (run) {
          if (knowledgeId !== state.knowledgeId) return;
          state.run = run; state.offset = 0; state.gapId = ''; updateSelectionBounds(0);
          state.candidateSelectedIds.clear(); state.candidateUpdateQueued = false; state.candidateOffset = 0;
          resultList.textContent = ''; resultStats.textContent = '';
          statusText(searchStatus, run.result_count
            ? tr('Previous URLs selected. Adjust selection and press Read selected sources to compare full extracted text.',
                 'نشانی‌های قبلی انتخاب شدند. انتخاب را تنظیم کنید و برای مقایسهٔ متن استخراج‌شده «خواندن منابع انتخاب‌شده» را بزنید.')
            : tr('No prior web sources for this knowledge.', 'این دانش منبع وب قبلی ندارد.'));
          return Promise.all([loadResults(), loadHistory()]);
        }).catch(function (err) { statusText(searchStatus, err.message, true); })
        .finally(function () { revisit.disabled = false; go.disabled = false; });
    });

    var schedulePanel = node('div', 'aiol-ws__card');
    schedulePanel.appendChild(node('h3', null, tr('Automatic refresh schedule', 'زمان‌بندی به‌روزرسانی خودکار')));
    schedulePanel.appendChild(node('p', 'aiol-ws__muted', tr(
      'Choose when saved queries and previous URLs are revisited. Automatic source reading needs a separate expiring authorization. Source and provider-request caps limit workload and search quota; they are not a currency budget.',
      'زمان اجرای دوبارهٔ عبارت‌های ذخیره‌شده و نشانی‌های قبلی را تعیین کنید. خواندن خودکار منابع به مجوز جداگانه و زمان‌دار نیاز دارد. سقف منابع و درخواست‌های ارائه‌دهنده حجم کار و سهمیهٔ جست‌وجو را محدود می‌کند و بودجهٔ پولی نیست.'
    )));
    var scheduleRow = node('div', 'aiol-ws__toolbar');
    var frequency = makeSelect(tr('Frequency', 'تکرار'), '');
    frequency.input.id = 'aiol-ws-schedule-frequency';
    [['manual', tr('Manual only', 'فقط دستی')], ['daily', tr('Daily', 'روزانه')],
      ['weekly', tr('Weekly', 'هفتگی')], ['monthly', tr('Monthly', 'ماهانه')],
      ['quarterly', tr('Quarterly', 'سه‌ماهه')], ['semiannual', tr('Every six months', 'هر شش ماه')],
      ['annual', tr('Annual', 'سالانه')], ['custom', tr('Custom interval', 'بازهٔ دلخواه')]].forEach(function (x) { appendOption(frequency.input, x[0], x[1]); });
    var timezone = document.createElement('input'); timezone.value = (Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'); timezone.dir = 'ltr'; timezone.maxLength = 80;
    var localTime = document.createElement('input'); localTime.type = 'time'; localTime.value = '03:00';
    var modeSelect = makeSelect(tr('Scheduled paths', 'مسیرهای زمان‌بندی'), '');
    timezone.id = 'aiol-ws-schedule-timezone'; localTime.id = 'aiol-ws-schedule-time'; modeSelect.input.id = 'aiol-ws-schedule-mode';
    [['recheck_urls', tr('Recheck previous URLs', 'بازبینی نشانی‌های قبلی')],
      ['discover', tr('Discover new sources', 'کشف منابع تازه')], ['both', tr('Both paths', 'هر دو مسیر')]].forEach(function (x) { appendOption(modeSelect.input, x[0], x[1]); });
    scheduleRow.appendChild(frequency.wrapper);
    scheduleRow.appendChild(labelField(tr('Timezone (IANA)', 'منطقهٔ زمانی (IANA)'), timezone));
    scheduleRow.appendChild(labelField(tr('Local run time', 'زمان محلی اجرا'), localTime));
    scheduleRow.appendChild(modeSelect.wrapper);
    schedulePanel.appendChild(scheduleRow);
    var scheduleDetails = node('div', 'aiol-ws__toolbar');
    var weekday = makeSelect(tr('Weekday', 'روز هفته'), '');
    [[0, tr('Monday', 'دوشنبه')], [1, tr('Tuesday', 'سه‌شنبه')], [2, tr('Wednesday', 'چهارشنبه')],
      [3, tr('Thursday', 'پنج‌شنبه')], [4, tr('Friday', 'جمعه')], [5, tr('Saturday', 'شنبه')], [6, tr('Sunday', 'یکشنبه')]].forEach(function (x) { appendOption(weekday.input, x[0], x[1]); });
    var day = document.createElement('input'); day.type = 'number'; day.min = '1'; day.max = '28'; day.value = '1';
    var month = makeSelect(tr('Annual month', 'ماه سالانه'), '');
    [[1,'January','ژانویه'],[2,'February','فوریه'],[3,'March','مارس'],[4,'April','آوریل'],[5,'May','مه'],[6,'June','ژوئن'],[7,'July','ژوئیه'],[8,'August','اوت'],[9,'September','سپتامبر'],[10,'October','اکتبر'],[11,'November','نوامبر'],[12,'December','دسامبر']].forEach(function (x) { appendOption(month.input, x[0], tr(x[1], x[2])); });
    var interval = document.createElement('input'); interval.type = 'number'; interval.min = '1'; interval.max = '3650'; interval.value = '7';
    var depthBudget = document.createElement('input'); depthBudget.type = 'number'; depthBudget.min = '1'; depthBudget.max = '50000'; depthBudget.value = '20';
    depthBudget.id = 'aiol-ws-schedule-source-budget';
    var providerBudget = document.createElement('input'); providerBudget.type = 'number'; providerBudget.min = '1'; providerBudget.max = '10000'; providerBudget.value = '100';
    providerBudget.id = 'aiol-ws-schedule-provider-budget';
    scheduleDetails.appendChild(weekday.wrapper);
    scheduleDetails.appendChild(labelField(tr('Day of month (1–28)', 'روز ماه (۱ تا ۲۸)'), day));
    scheduleDetails.appendChild(month.wrapper);
    scheduleDetails.appendChild(labelField(tr('Custom interval in days', 'بازهٔ دلخواه به روز'), interval));
    scheduleDetails.appendChild(labelField(tr('Maximum sources per run', 'سقف منابع در هر اجرا'), depthBudget));
    scheduleDetails.appendChild(labelField(tr('Maximum provider requests per run', 'سقف درخواست به ارائه‌دهنده در هر اجرا'), providerBudget));
    schedulePanel.appendChild(scheduleDetails);
    var discoveryOptions = node('div', 'aiol-ws__toolbar');
    var scheduleDepth = document.createElement('input'); scheduleDepth.type = 'number'; scheduleDepth.min = '1'; scheduleDepth.max = '50000'; scheduleDepth.value = '20';
    var scheduleCountry = document.createElement('input'); scheduleCountry.value = 'US'; scheduleCountry.maxLength = 3; scheduleCountry.dir = 'ltr';
    var scheduleLanguage = document.createElement('input'); scheduleLanguage.value = 'en'; scheduleLanguage.maxLength = 12; scheduleLanguage.dir = 'ltr';
    discoveryOptions.appendChild(labelField(tr('Search results per query', 'نتیجهٔ جست‌وجو برای هر عبارت'), scheduleDepth));
    discoveryOptions.appendChild(labelField(tr('Country code', 'کد کشور'), scheduleCountry));
    discoveryOptions.appendChild(labelField(tr('Search language', 'زبان جست‌وجو'), scheduleLanguage));
    schedulePanel.appendChild(discoveryOptions);
    var autoProcessLabel = node('label', 'aiol-ws__select-all');
    var autoProcess = document.createElement('input'); autoProcess.type = 'checkbox';
    autoProcess.id = 'aiol-ws-schedule-auto-process';
    autoProcessLabel.appendChild(autoProcess); autoProcessLabel.appendChild(node('span', null, tr('Authorize automatic reading and importing of selected sources', 'اجازهٔ خواندن و واردسازی خودکار منابع انتخاب‌شده')));
    schedulePanel.appendChild(autoProcessLabel);
    var authExpiry = document.createElement('input'); authExpiry.type = 'datetime-local';
    authExpiry.id = 'aiol-ws-schedule-auth-expiry';
    schedulePanel.appendChild(labelField(tr('Authorization expires at (your local time)', 'پایان مجوز (به وقت محلی شما)'), authExpiry));
    var scheduleStatus = node('p', 'aiol-ws__notice'); scheduleStatus.setAttribute('role', 'status'); schedulePanel.appendChild(scheduleStatus);
    var scheduleActions = node('div', 'aiol-ws__toolbar');
    var saveSchedule = button(tr('Save schedule', 'ذخیرهٔ زمان‌بندی'), true);
    saveSchedule.id = 'aiol-ws-schedule-save';
    var pauseSchedule = button(tr('Pause', 'توقف موقت'));
    var resumeSchedule = button(tr('Resume', 'ادامه'));
    var cancelSchedule = button(tr('Cancel schedule', 'لغو زمان‌بندی'));
    pauseSchedule.id = 'aiol-ws-schedule-pause'; resumeSchedule.id = 'aiol-ws-schedule-resume'; cancelSchedule.id = 'aiol-ws-schedule-cancel';
    [saveSchedule, pauseSchedule, resumeSchedule, cancelSchedule].forEach(function (x) { scheduleActions.appendChild(x); });
    schedulePanel.appendChild(scheduleActions); panel.appendChild(schedulePanel);
    var scheduleStatusValue = null;
    function applySchedule(value) {
      scheduleStatusValue = value || null;
      frequency.input.value = value ? value.frequency : 'manual';
      timezone.value = value ? value.timezone : (Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC');
      localTime.value = value ? value.local_time : '03:00';
      modeSelect.input.value = value ? value.run_mode : 'both';
      weekday.input.value = String(value && value.weekday !== null ? value.weekday : 0);
      day.value = String(value && value.day_of_month || 1);
      month.input.value = String(value && value.month_of_year || 1);
      interval.value = String(value && value.interval_days || 7);
      depthBudget.value = String(value && value.max_sources_per_run || 100);
      providerBudget.value = String(value && value.max_provider_requests_per_run || 100);
      scheduleDepth.value = String(value && value.depth || 20);
      scheduleCountry.value = value ? value.country : 'US';
      scheduleLanguage.value = value ? value.search_lang : 'en';
      autoProcess.checked = !!(value && value.auto_process_authorized);
      if (value && value.authorization_expires_at) {
        var expiryDate = new Date(value.authorization_expires_at);
        expiryDate = new Date(expiryDate.getTime() - expiryDate.getTimezoneOffset() * 60000);
        authExpiry.value = expiryDate.toISOString().slice(0, 16);
      } else authExpiry.value = '';
      statusText(scheduleStatus, value ? tr('Status: ', 'وضعیت: ') + value.status + (value.next_run_at ? ' · ' + tr('Next run: ', 'اجرای بعدی: ') + new Date(value.next_run_at).toLocaleString() : '') + (value.last_error ? ' · ' + value.last_error : '') : tr('No schedule saved.', 'زمان‌بندی ذخیره‌شده‌ای وجود ندارد.'));
    }
    state.loadRefreshSchedule = function () {
      var knowledgeId = state.knowledgeId;
      if (!knowledgeId) { applySchedule(null); return Promise.resolve(); }
      return api('/knowledge-web-search/schedules/' + encodeURIComponent(knowledgeId), 'GET')
        .then(function (value) { if (knowledgeId === state.knowledgeId) applySchedule(value); })
        .catch(function (err) { statusText(scheduleStatus, err.message, true); });
    };
    saveSchedule.addEventListener('click', function () {
      if (!state.knowledgeId) return statusText(scheduleStatus, tr('Choose knowledge first.', 'ابتدا دانش را انتخاب کنید.'), true);
      if (autoProcess.checked && !authExpiry.value) return statusText(scheduleStatus, tr('Set an expiry before authorizing automatic reading.', 'برای اجازهٔ خواندن خودکار، زمان پایان مجوز را تعیین کنید.'), true);
      var expires = autoProcess.checked ? new Date(authExpiry.value).toISOString() : null;
      var payload = {
        frequency: frequency.input.value, timezone: timezone.value.trim(), local_time: localTime.value,
        weekday: Number(weekday.input.value), day_of_month: Number(day.value), month_of_year: Number(month.input.value),
        interval_days: Number(interval.value), run_mode: modeSelect.input.value, depth: Number(scheduleDepth.value),
        country: scheduleCountry.value.trim().toUpperCase(), search_lang: scheduleLanguage.value.trim().toLowerCase(),
        status: scheduleStatusValue ? scheduleStatusValue.status : 'active', auto_process_authorized: autoProcess.checked,
        authorization_expires_at: expires, max_sources_per_run: Number(depthBudget.value),
        max_provider_requests_per_run: Number(providerBudget.value)
      };
      saveSchedule.disabled = true;
      api('/knowledge-web-search/schedules/' + encodeURIComponent(state.knowledgeId), 'PUT', payload)
        .then(applySchedule).then(function () { statusText(searchStatus, tr('Schedule saved.', 'زمان‌بندی ذخیره شد.')); })
        .catch(function (err) { statusText(scheduleStatus, err.message, true); })
        .finally(function () { saveSchedule.disabled = false; });
    });
    [[pauseSchedule, 'pause'], [resumeSchedule, 'resume'], [cancelSchedule, 'cancel']].forEach(function (entry) {
      entry[0].addEventListener('click', function () {
        if (!state.knowledgeId) return statusText(scheduleStatus, tr('Choose knowledge first.', 'ابتدا دانش را انتخاب کنید.'), true);
        api('/knowledge-web-search/schedules/' + encodeURIComponent(state.knowledgeId) + '/' + entry[1], 'POST')
          .then(applySchedule).catch(function (err) { statusText(scheduleStatus, err.message, true); });
      });
    });
    selectAll.addEventListener('change', function () {
      if (!state.run) return;
      api('/knowledge-web-search/runs/' + encodeURIComponent(state.run.id) + '/selection', 'PATCH', { select_all: selectAll.checked })
        .then(function (page) { state.selected = Number(page.selected_count) || 0; loadResults(); })
        .catch(function (error) { statusText(searchStatus, error.message, true); });
    });
    selectTop.addEventListener('click', function () {
      if (!state.run) return;
      var count = Number(topCount.value), total = Number(topCount.max);
      if (!Number.isSafeInteger(count) || count < 1 || count > total) {
        statusText(searchStatus, tr('Enter a whole number from 1 to ', 'یک عدد صحیح از ۱ تا ') + total + tr('.', ' وارد کنید.'), true);
        return;
      }
      var runId = state.run.id;
      selectTop.disabled = true;
      api('/knowledge-web-search/runs/' + encodeURIComponent(state.run.id) + '/selection', 'PATCH', { select_top_n: count })
        .then(function (page) {
          if (!state.run || state.run.id !== runId) return;
          state.selected = Number(page.selected_count) || 0;
          statusText(searchStatus, tr('Selected ', 'انتخاب شد: ') + state.selected + tr(' result(s) in provider rank order.', ' نتیجه به‌ترتیب رتبهٔ موتور جست‌وجو.'));
          return loadResults();
        }).catch(function (error) { statusText(searchStatus, error.message, true); })
        .then(function () { if (state.run && state.run.id === runId) selectTop.disabled = !Number(topCount.max); });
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
      var configured = node('p', null, info.configured
        ? tr('Online search is configured. Credential ending ', 'جست‌وجوی آنلاین فعال است. پایان کلید: ') + '••••' + (info.credential_last4 || '••••')
        : tr('Online search needs an administrator to configure the provider key.', 'برای فعال‌سازی جست‌وجوی آنلاین، مدیر باید کلید سرویس را تنظیم کند.'));
      card.appendChild(configured);
      if (info.can_configure) {
        var key = document.createElement('input'); key.type = 'password'; key.autocomplete = 'new-password'; key.placeholder = tr('Brave Search API key', 'کلید API سرویس جست‌وجوی Brave'); key.dir = 'ltr';
        var save = button(tr('Save key', 'ذخیرهٔ کلید'), true); var test = button(tr('Test connection', 'آزمون اتصال'));
        var row = node('div', 'aiol-ws__credential'); row.appendChild(labelField(tr('Administrator provider setup', 'تنظیم سرویس توسط مدیر'), key)); row.appendChild(save); row.appendChild(test); card.appendChild(row);
        save.addEventListener('click', function () {
          if (!key.value.trim()) { statusText(searchStatus, tr('Enter the provider key.', 'کلید سرویس را وارد کنید.'), true); return; }
          save.disabled = true;
          api('/knowledge-web-search/provider/credential', 'PUT', { secret: key.value.trim() }).then(function () {
            key.value = ''; statusText(searchStatus, tr('Provider key saved encrypted.', 'کلید سرویس به‌صورت رمزگذاری‌شده ذخیره شد.')); return loadProviderStatus();
          }).catch(function (error) { statusText(searchStatus, error.message, true); }).then(function () { save.disabled = false; });
        });
        test.addEventListener('click', function () {
          test.disabled = true; statusText(searchStatus, tr('Testing the search connection…', 'در حال آزمودن اتصال جست‌وجو…'));
          api('/knowledge-web-search/provider/test', 'POST').then(function (result) {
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
    var buttonEl = document.getElementById('aiol-ws-search-go');
    buttonEl.disabled = true; statusText(searchStatus, tr('Searching saved and long-tail terms…', 'در حال جست‌وجوی کلیدواژه‌ها و عبارت‌های طولانی…'));
    api('/knowledge-web-search/runs', 'POST', {
      knowledge_object_id: state.knowledgeId,
      gap_id: mode.indexOf('gap_') === 0 ? searchGap.value : null,
      mode: mode,
      queries: mode === 'saved_keywords' || mode === 'gap_auto' ? [] : queries,
      depth: Number(searchDepth.value) || 20,
      query_expansion_limit: document.getElementById('aiol-ws-scholarly').checked ? 0 :
        Number(document.getElementById('aiol-ws-query-expansion').value),
      scholarly_federation: document.getElementById('aiol-ws-scholarly').checked,
      country: (searchCountry.value || 'US').trim().toUpperCase(),
      search_lang: (searchLanguage.value || 'en').trim().toLowerCase()
    }).then(function (run) {
      state.run = run; updateSelectionBounds(0); state.offset = 0; state.selected = 0; selectionAll.checked = false;
      state.candidateSelectedIds.clear(); state.candidateUpdateQueued = false; state.candidateOffset = 0;
      resultList.textContent = ''; resultStats.textContent = '';
      statusText(searchStatus, tr('Search queued. Results will appear here and stay in history.', 'جست‌وجو در صف قرار گرفت؛ نتیجه‌ها همین‌جا نمایش داده و در سابقه ذخیره می‌شوند.'));
      pollRun();
    }).catch(function (error) { statusText(searchStatus, error.message, true); })
      .then(function () { buttonEl.disabled = false; });
  }
  function pollRun() {
    var runId = state.run && state.run.id, tries = 0;
    function poll() {
      if (!runId || !shell || shell.hidden || !state.run || state.run.id !== runId) return;
      api('/knowledge-web-search/runs/' + encodeURIComponent(runId)).then(function (run) {
        state.run = run;
        if (run.status === 'queued' || run.status === 'running') {
          statusText(searchStatus, run.status === 'queued' ? tr('Waiting for a search worker…', 'در انتظار کارگر جست‌وجو…') : tr('Searching and comparing results…', 'در حال جست‌وجو و مقایسهٔ نتیجه‌ها…'));
          if (tries++ < 120) window.setTimeout(poll, 1500);
        } else {
          var discovery = run.discovery_metadata || {};
          var incomplete = run.status === 'partial' || discovery.discovery_complete === false;
          var limitation = (discovery.limitations || []).join(' · ');
          statusText(searchStatus, run.status === 'failed'
            ? (run.error_message || tr('Search failed.', 'جست‌وجو ناموفق بود.'))
            : incomplete
              ? tr('Discovery is incomplete within provider limits. Retrieved results are available; run additional queries or continue later. ',
                   'کشف منابع در محدودهٔ ارائه‌دهنده کامل نشد. نتیجه‌های دریافت‌شده در دسترس‌اند؛ عبارت‌های بیشتری اجرا کنید یا بعداً ادامه دهید. ') + limitation
              : tr('Search finished. Review and select sources below.', 'جست‌وجو تمام شد؛ منابع را در ادامه بازبینی و انتخاب کنید.'),
            run.status === 'failed' || incomplete);
        }
        loadResults();
      }).catch(function (error) { statusText(searchStatus, error.message, true); });
    }
    poll();
  }
  var resultRequest = 0, rankInput, rankButton;
  function updateSelectionBounds(total) {
    if (!rankInput) return;
    rankInput.max = String(total);
    rankInput.placeholder = total ? tr('1 to ', 'از ۱ تا ') + total : tr('No results', 'بدون نتیجه');
    rankInput.disabled = rankButton.disabled = selectionAll.disabled = !total;
    if (!total) {
      rankInput.value = '';
      selectionAll.checked = selectionAll.indeterminate = false;
      importSelected.disabled = true;
    }
  }
  function loadResults() {
    if (!state.run) return Promise.resolve();
    var request = ++resultRequest, runId = state.run.id, offset = state.offset;
    return api('/knowledge-web-search/runs/' + encodeURIComponent(runId) + '/results?limit=20&offset=' + offset).then(function (page) {
      if (request !== resultRequest || !state.run || state.run.id !== runId || state.offset !== offset) return;
      state.selected = Number(page.selected_count) || 0;
      updateSelectionBounds(Number(page.total) || 0);
      resultStats.textContent = '';
      var counts = [
        [tr('Total', 'کل'), page.total || 0, ''],
        [tr('New', 'تازه'), state.run.new_result_count || 0, 'aiol-ws__pill--new'],
        [tr('Seen before', 'دیده‌شدهٔ قبلی'), state.run.previously_seen_count || 0, ''],
        [tr('Search listing changed', 'تغییر مشخصات نتیجه'), state.run.changed_result_count || 0, 'aiol-ws__pill--changed'],
        [tr('Already saved', 'ازقبل‌ذخیره‌شده'), state.run.already_saved_count || 0, 'aiol-ws__pill--saved'],
        [tr('Selected', 'انتخاب‌شده'), state.selected, '']
      ];
      if (page.refresh_counts) {
        var audit = page.refresh_counts;
        counts = [
          [tr('Discovered', 'کشف‌شده'), audit.discovered, ''],
          [tr('Unique', 'یکتا'), audit.unique, ''],
          [tr('Selected', 'انتخاب‌شده'), audit.selected, ''],
          [tr('Retrieved', 'دریافت‌شده'), audit.retrieved, ''],
          [tr('Content changed', 'محتوا تغییرکرده'), audit.changed, 'aiol-ws__pill--changed'],
          [tr('Unchanged', 'بدون تغییر'), audit.unchanged, ''],
          [tr('New', 'تازه'), audit.new, 'aiol-ws__pill--new'],
          [tr('Fully analyzed', 'کامل تحلیل‌شده'), audit.fully_analyzed, ''],
          [tr('Partially analyzed', 'ناقص تحلیل‌شده'), audit.partially_analyzed, ''],
          [tr('Inaccessible', 'غیرقابل‌دسترسی'), audit.inaccessible, ''],
          [tr('Failed', 'ناموفق'), audit.failed, ''],
          [tr('Used', 'استفاده‌شده'), audit.used, ''],
          [tr('Pending', 'در انتظار'), audit.pending, ''],
          [tr('Review', 'نیازمند بازبینی'), audit.review, ''],
        ];
      }
      counts.forEach(function (item) { resultStats.appendChild(node('span', 'aiol-ws__pill ' + item[2], item[0] + ': ' + item[1])); });
      selectionAll.indeterminate = state.selected > 0 && state.selected < page.total;
      selectionAll.checked = !!page.total && state.selected === page.total;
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
        var labels = {
          text_changed: tr('Extracted text changed', 'متن استخراج‌شده تغییر کرده'),
          unchanged: tr('Same bytes and extracted text', 'فایل و متن استخراج‌شده یکسان‌اند'),
          raw_changed: tr('File changed; review non-text content', 'فایل تغییر کرده؛ محتوای غیرمتنی بررسی شود'),
          non_text_changed: tr('Image, table, or extracted structure changed', 'تصویر، جدول یا ساختار استخراج‌شده تغییر کرده است'),
          extraction_changed: tr('Extraction artifacts changed', 'اجزای استخراج‌شده تغییر کرده‌اند'),
          formatting_changed: tr('Text formatting changed', 'قالب‌بندی متن تغییر کرده است'),
          http_not_modified_unverified: tr('HTTP says unchanged; full content not verified', 'HTTP تغییر را گزارش نکرد؛ محتوای کامل تأیید نشده است'),
          deleted: tr('Source deleted', 'منبع حذف شده است'),
          inaccessible: tr('Source inaccessible', 'دسترسی به منبع ممکن نیست'),
          unverified: tr('No verified baseline', 'نسخهٔ قبلی قابل تأیید نیست'),
          text_equal_only: tr('Same text; file comparison unavailable', 'متن یکسان است؛ مقایسهٔ فایل ممکن نیست')
        };
        body.appendChild(item.content_check && labels[item.content_check]
          ? node('span', 'aiol-ws__pill', labels[item.content_check]) : compareBadge(item.comparison_state));
        if (item.content_comparison && item.content_comparison.text_components) {
          var changes = item.content_comparison.text_components;
          var changedParts = Object.keys(changes).filter(function (kind) {
            return changes[kind].added_count || changes[kind].removed_count || (changes[kind].modified || []).length;
          });
          if (changedParts.length) {
            var details = document.createElement('details');
            details.appendChild(node('summary', null, tr('Review exact content changes', 'بازبینی تغییرهای دقیق محتوا')));
            changedParts.forEach(function (kind) {
              var part = changes[kind];
              if (part.removed_count) details.appendChild(node('p', 'aiol-ws__muted',
                tr('Removed ', 'حذف‌شده ') + kind + ': ' + part.removed_count));
              part.removed.forEach(function (entry) { details.appendChild(node('del', null, entry.text)); });
              if (part.added_count) details.appendChild(node('p', 'aiol-ws__muted',
                tr('Added ', 'افزوده‌شده ') + kind + ': ' + part.added_count));
              part.added.forEach(function (entry) { details.appendChild(node('ins', null, entry.text)); });
              (part.modified || []).forEach(function (entry) {
                details.appendChild(node('del', null, entry.before.text));
                details.appendChild(node('ins', null, entry.after.text));
                var tokens = (entry.before.critical_tokens || []).concat(entry.after.critical_tokens || []);
                if (tokens.length) details.appendChild(node('small', 'aiol-ws__muted',
                  tr('Numbers, units, dates or qualifiers to review: ', 'عدد، واحد، تاریخ یا قید برای بازبینی: ') +
                  Array.from(new Set(tokens)).join(' · ')));
              });
            });
            body.appendChild(details);
          }
          if (item.content_comparison.semantic_review_required) {
            body.appendChild(node('small', 'aiol-ws__muted', tr(
              'Changes are shown exactly; semantic interpretation needs review.',
              'تغییرها عیناً نمایش داده شده‌اند؛ تفسیر معنایی نیازمند بازبینی است.'
            )));
          }
          var artifacts = item.content_comparison.artifact_components || {};
          var artifactKinds = Object.keys(artifacts).filter(function (kind) {
            return artifacts[kind].added_count || artifacts[kind].removed_count || (artifacts[kind].modified || []).length;
          });
          if (artifactKinds.length) body.appendChild(node('small', 'aiol-ws__muted',
            tr('Changed extracted components: ', 'اجزای استخراج‌شدهٔ تغییرکرده: ') + artifactKinds.join(' · ')));
        }
        var titleMatch = titleOverlap(item.title, (item.matched_queries || []).length ? item.matched_queries : (state.run.queries || []));
        var matchBadge = node('span', 'aiol-ws__pill', tr('Title overlap: ', 'هم‌پوشانی عنوان: ') + titleMatch + '%');
        matchBadge.title = tr(
          'Lexical Sørensen–Dice overlap with the matching query; this is not a probability or semantic relevance score.',
          'ضریب هم‌پوشانی واژگانی سورنسن–دایس با عبارت منطبق است؛ احتمال یا امتیاز معنایی ارتباط نیست.'
        );
        body.appendChild(matchBadge);
        if (item.snippet) body.appendChild(node('p', 'aiol-ws__snippet', item.snippet));
        if (item.matched_queries && item.matched_queries.length) body.appendChild(node('p', 'aiol-ws__match', tr('Matched by: ', 'عبارت‌های منطبق: ') + item.matched_queries.map(function (q) { return q.query; }).join(' · ')));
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
      'changed': tr('Search title or snippet changed', 'عنوان یا خلاصهٔ جست‌وجو تغییر کرده'),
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
    var runId = state.run.id, queuedCount = 0, rejectedCount = 0, allItems = [], lastRemaining = Infinity;
    function importNextBatch() {
      if (!state.run || state.run.id !== runId) return Promise.resolve({ stopped: true });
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
        if (remaining > 0 && attempted > 0 && remaining < lastRemaining) {
            lastRemaining = remaining;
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
        message += tr(' Use Analyze into knowledge after extraction finishes.', ' پس از پایان استخراج، «تحلیل در دانش» را انتخاب کنید.');
        statusText(searchStatus, message);
      }
      loadResults();
      pollIngestion(allItems);
    }).catch(function (error) { statusText(searchStatus, error.message, true); })
      .then(function () { importSelected.disabled = !state.selected; });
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
          state.run = run; updateSelectionBounds(0); state.offset = 0; state.selected = 0; state.gapId = run.gap_id || '';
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
        card.appendChild(node('small', 'aiol-ws__muted', run.provider === 'saved_urls' ? tr('Recheck previous URLs', 'بازخوانی نشانی‌های قبلی') : (run.queries || []).join(' · ')));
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
        }).then(function (job) { state.run = null; updateSelectionBounds(0); state.candidateSelectedIds.clear(); state.candidateUpdateQueued = false; statusText(notice, tr('URL accepted for secure reading. Job: ', 'لینک برای خواندن امن پذیرفته شد. کار: ') + job.job_id); url.value = ''; urlTitle.value = ''; showTab('analyze'); loadCandidateDocuments(); })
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
        }).then(function (job) { state.run = null; updateSelectionBounds(0); state.candidateSelectedIds.clear(); state.candidateUpdateQueued = false; statusText(notice, tr('File accepted for extraction. Job: ', 'فایل برای استخراج پذیرفته شد. کار: ') + job.job_id); file.value = ''; fileTitle.value = ''; showTab('analyze'); loadCandidateDocuments(); })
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
    var candidateCount = document.createElement('input'); candidateCount.type = 'number'; candidateCount.min = '1'; candidateCount.step = '1'; candidateCount.value = ''; candidateCount.inputMode = 'numeric';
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
    collectPage().then(function () {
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
  var searchKnowledge, searchMode, searchGap, searchGapWrapper, searchQueries, searchDepth, searchCountry, searchLanguage;
  var resultStats, resultList, resultPager, selectionAll, importSelected, searchStatus;
  var historyList, historyStatus, candidateList, candidateMore, candidateSelectTop, candidateSelectAll, candidateSelectionLabel, candidateStatus, candidatePolicy, candidateTokens, candidateStart;
  window.AIOL_KNOWLEDGE_WEB_SEARCH = { open: openWorkspace };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', setup); else setup();
})();
