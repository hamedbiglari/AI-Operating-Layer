/* Live replacements for the remaining finance, platform and demand design fixtures.
   Every number below comes from Cloud Core. No sample values survive a live connection. */
(function () {
  'use strict';
  var titles = {
    'screen-admin-overview': ['Platform overview', 'نمای کلی مدیر اصلی'],
    'screen-admin-billing': ['Wallets across organizations', 'کیف پول حساب‌ها'],
    'screen-transactions': ['Transactions', 'تراکنش‌ها'],
    'screen-analytics': ['Demand intelligence', 'تحلیل تقاضا'],
    'screen-inbox': ['Support inbox', 'صندوق پشتیبانی'],
    'screen-payment': ['Wallet', 'کیف پول'],
    'screen-detail': ['Source detail', 'جزئیات منبع'],
    'screen-provenance': ['Source provenance', 'منشأ شواهد منبع']
  };
  var views = {}, offsets = { ledger: 0, payments: 0, billing: 0, demand: 0, activity: 0, inbox: 0, inboxMessages: 0 };
  var search = '', serial = 0, billingNotice = '', selectedSource = null;
  var inboxMode = 'admin', inboxQuery = '', inboxStatus = '', selectedInbox = null;
  function fa() { return document.documentElement.lang === 'fa' || document.documentElement.dir === 'rtl'; }
  function tr(en, persian) { return fa() ? persian : en; }
  function el(tag, cls, value) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (value !== undefined) node.textContent = value == null ? '—' : String(value);
    return node;
  }
  function value(v) { return v === null || v === undefined || v === '' ? '—' : String(v); }
  function money(cents, currency) {
    try { return new Intl.NumberFormat(fa() ? 'fa-IR' : 'en-US', {
      style: 'currency', currency: currency || 'USD', maximumFractionDigits: 2
    }).format(Number(cents || 0) / 100); } catch (_) { return value(cents) + ' ' + value(currency); }
  }
  function date(v) { return v ? new Date(v).toLocaleString(fa() ? 'fa-IR' : 'en-US') : '—'; }
  function link(label, target) {
    var a = el('a', 'btn', label); a.href = '#' + target; return a;
  }
  function button(label, fn) { var b = el('button', 'btn', label); b.type = 'button'; b.addEventListener('click', fn); return b; }
  function api(path, method, body) {
    var state = window.AIOL_LIVE_STATE && window.AIOL_LIVE_STATE();
    if (!state) return Promise.reject(new Error(tr('Connect to Cloud Core first.', 'ابتدا به Cloud Core متصل شوید.')));
    return fetch(state.base + '/api/v1' + path, { cache: 'no-store', method: method || 'GET',
      headers: Object.assign({ Authorization: 'Bearer ' + state.token }, body ? { 'Content-Type': 'application/json' } : {}),
      body: body ? JSON.stringify(body) : undefined })
      .then(function (response) { return response.json().catch(function () { return {}; }).then(function (body) {
        if (!response.ok) throw new Error(response.status === 403 ? tr('Access denied.', 'دسترسی مجاز نیست.') :
          ((body.error && body.error.message) || (typeof body.detail === 'object' ?
            (body.detail.message || JSON.stringify(body.detail)) : body.detail) || 'HTTP ' + response.status));
        return body;
      }); });
  }
  function setup(id) {
    var screen = document.getElementById(id);
    if (!screen || views[id]) return;
    var payment = id === 'screen-payment', wallet = payment ? document.getElementById('wallet-panel') : null;
    Array.prototype.forEach.call(screen.children, function (child) {
      child.hidden = true;
    });
    screen.removeAttribute('aria-labelledby');
    screen.setAttribute('aria-label', (titles[id] || [id])[fa() ? 1 : 0] || id);
    var panel = el('div', 'remaining-live'); panel.dataset.livePanel = id;
    if (!payment) panel.appendChild(el('h1', null, (titles[id] || [id, id])[fa() ? 1 : 0]));
    var status = el('p', 'remaining-status'); status.setAttribute('role', 'status'); status.setAttribute('aria-live', 'polite');
    panel.appendChild(status);
    screen.insertBefore(panel, screen.firstChild);
    if (wallet) { wallet.hidden = false; panel.appendChild(wallet); }
    views[id] = { screen: screen, panel: panel, status: status };
  }
  function reset(id) {
    var view = views[id];
    Array.prototype.slice.call(view.panel.children).forEach(function (child) { if (child !== view.status && child.tagName !== 'H1') child.remove(); });
    view.status.textContent = tr('Loading…', 'در حال بارگذاری…');
    return view.panel;
  }
  function fail(id, error) { views[id].status.textContent = value(error.message); }
  function note(id, text) { views[id].status.textContent = text; }
  function stat(panel, title, v) {
    var box = el('div', 'stat'); box.appendChild(el('span', 'stat__label', title)); box.appendChild(el('strong', 'stat__value', v)); panel.appendChild(box);
  }
  function table(panel, headings, data, columns) {
    if (!data.length) { panel.appendChild(el('p', 'aic-empty', tr('No records.', 'رکوردی ثبت نشده است.'))); return; }
    var wrap = el('div', 'table-wrap'), tbl = el('table', 'table'), head = el('thead'), hr = el('tr'), body = el('tbody');
    headings.forEach(function (name) { var th = el('th', null, name); th.scope = 'col'; hr.appendChild(th); });
    head.appendChild(hr); tbl.appendChild(head);
    data.forEach(function (item) { var row = el('tr'); columns.forEach(function (column, n) {
      var cell = el('td'); cell.setAttribute('data-label', headings[n]);
      var result = column(item); if (result instanceof Node) cell.appendChild(result); else cell.appendChild(el('bdi', null, value(result)));
      row.appendChild(cell);
    }); body.appendChild(row); });
    tbl.appendChild(body); wrap.appendChild(tbl); panel.appendChild(wrap);
  }
  function appendPaged(panel, headings, initial, endpoint, columns) {
    var loaded = 0, total = initial.total || 0;
    function add(page) {
      table(panel, headings, page.items || [], columns);
      loaded += (page.items || []).length;
      if (loaded >= total || !(page.items || []).length) return;
      var more = button(tr('Load more', 'نمایش بیشتر'), function () {
        more.disabled = true;
        api(endpoint + (endpoint.indexOf('?') < 0 ? '?' : '&') + 'limit=20&offset=' + loaded)
          .then(function (next) { more.remove(); total = next.total; add(next); })
          .catch(function (error) {
            more.disabled = false;
            more.textContent = tr('Retry: ', 'تلاش دوباره: ') + error.message;
          });
      });
      panel.appendChild(more);
    }
    add(initial);
  }
  function pager(panel, total, key, load) {
    var nav = el('div', 'remaining-pager'), start = offsets[key] + 1, end = Math.min(offsets[key] + 20, total);
    nav.appendChild(el('span', null, total ? start + '–' + end + ' / ' + total : '0'));
    var prev = button(tr('Previous', 'قبلی'), function () { offsets[key] = Math.max(0, offsets[key] - 20); load(); });
    prev.disabled = offsets[key] === 0;
    var next = button(tr('Next', 'بعدی'), function () { offsets[key] += 20; load(); });
    next.disabled = offsets[key] + 20 >= total;
    nav.appendChild(prev); nav.appendChild(next); panel.appendChild(nav);
  }
  function overview() {
    var id = 'screen-admin-overview', panel = reset(id), ticket = ++serial;
    api('/admin/overview').then(function (data) {
      if (ticket !== serial) return;
      note(id, tr('As of ', 'به‌روزرسانی: ') + date(data.as_of));
      var grid = el('div', 'stat-grid'); panel.appendChild(grid);
      stat(grid, tr('Organizations', 'حساب‌ها'), data.organizations.total);
      stat(grid, tr('Active organizations', 'حساب‌های فعال'), data.organizations.active);
      stat(grid, tr('Users', 'کاربران'), data.users.total);
      stat(grid, tr('Users with activity in 30 days', 'کاربران دارای فعالیت در ۳۰ روز'), data.users.active);
      stat(grid, tr('Failed sync jobs (24h)', 'همگام‌سازی ناموفق (۲۴ ساعت)'), data.failed_sync_jobs_24h);
      stat(grid, tr('Failed AI jobs (24h)', 'کارهای هوش ناموفق (۲۴ ساعت)'), data.failed_ai_jobs_24h);
      panel.appendChild(el('p', 'subtle', tr('Activity means an audit event, not a login.', 'فعالیت به معنی رویداد ممیزی است، نه ورود به حساب.')));
      panel.appendChild(link(tr('Find a user', 'جست‌وجوی کاربر'), 'screen-admin-users'));
      panel.appendChild(link(tr('Wallets', 'کیف پول‌ها'), 'screen-admin-billing'));
    }).catch(function (error) { fail(id, error); });
  }
  function ledgerFor(org, name, currency, panel) {
    var box = el('section', 'card'); panel.appendChild(box);
    box.appendChild(el('h2', null, name));
    var message = el('p', 'remaining-status', tr('Loading ledger…', 'در حال بارگذاری دفتر کل…')); box.appendChild(message);
    api('/admin/billing/' + encodeURIComponent(org) + '/ledger?limit=20').then(function (data) {
      message.textContent = tr('Entries: ', 'تعداد رکوردها: ') + data.total;
      appendPaged(box, [tr('Date', 'تاریخ'), tr('Entry', 'نوع'), tr('Amount', 'مبلغ'), tr('Reference', 'ارجاع')],
        data, '/admin/billing/' + encodeURIComponent(org) + '/ledger',
        [function (x) { return date(x.created_at); }, function (x) { return x.entry_type; },
          function (x) { return money(x.amount_cents, currency); }, function (x) { return x.reference; }]);
    }).catch(function (error) { message.textContent = error.message; });
    box.appendChild(el('p', 'subtle', tr('Manual credit adjustments change the shared organization wallet. They are audited and are not refunds to a payment method.',
      'اصلاح دستی، کیف پول مشترک حساب را تغییر می‌دهد و ممیزی می‌شود؛ بازپرداخت به روش پرداخت نیست.')));
    var form = el('form', 'remaining-search'), direction = el('select'), amount = el('input'), reason = el('input');
    [['credit', tr('Grant credit', 'افزودن اعتبار')], ['debit', tr('Remove credit', 'کسر اعتبار')]].forEach(function (item) {
      var option = el('option', null, item[1]); option.value = item[0]; direction.appendChild(option);
    });
    direction.setAttribute('aria-label', tr('Adjustment type', 'نوع اصلاح'));
    amount.type = 'text'; amount.inputMode = 'decimal'; amount.placeholder = tr('Amount in ' + currency, 'مبلغ به ' + currency);
    amount.setAttribute('aria-label', amount.placeholder);
    reason.type = 'text'; reason.maxLength = 200; reason.minLength = 10;
    reason.placeholder = tr('Reason (at least 10 characters)', 'دلیل (حداقل ۱۰ نویسه)');
    reason.setAttribute('aria-label', reason.placeholder);
    var submit = el('button', 'btn btn--primary', tr('Record adjustment', 'ثبت اصلاح')); submit.type = 'submit';
    form.appendChild(direction); form.appendChild(amount); form.appendChild(reason); form.appendChild(submit);
    var result = el('p', 'remaining-status'); result.setAttribute('role', 'status'); form.appendChild(result);
    var idempotency = '';
    [direction, amount, reason].forEach(function (field) { field.addEventListener('input', function () { idempotency = ''; }); });
    form.addEventListener('submit', function (event) {
      event.preventDefault();
      var match = amount.value.trim().match(/^(\d{1,6})(?:\.(\d{1,2}))?$/);
      if (!match) { result.textContent = tr('Enter a positive amount with at most two decimals.', 'مبلغ مثبت با حداکثر دو رقم اعشار وارد کنید.'); return; }
      var cents = Number(match[1]) * 100 + Number((match[2] || '').padEnd(2, '0'));
      if (!cents || cents > 10000000 || reason.value.trim().length < 10) {
        result.textContent = tr('Check the amount and the reason.', 'مبلغ و دلیل را بررسی کنید.'); return;
      }
      if (direction.value === 'debit') cents = -cents;
      if (!window.confirm(tr('Record ' + cents + ' cents for ' + name + '?', 'اصلاح ' + cents + ' سنت برای «' + name + '» ثبت شود؟'))) return;
      if (!idempotency) idempotency = 'admin-ui-' + Date.now() + '-' + Math.random().toString(36).slice(2);
      submit.disabled = true; result.textContent = tr('Recording…', 'در حال ثبت…');
      api('/admin/billing/' + encodeURIComponent(org) + '/adjustments', 'POST', {
        amount_cents: cents, currency: currency, reason: reason.value.trim(), idempotency_key: idempotency
      }).then(function (updated) {
        billingNotice = tr('Adjustment recorded. Available: ', 'اصلاح ثبت شد. قابل استفاده: ') + money(updated.available_cents, currency);
        idempotency = ''; billing();
      }).catch(function (error) { result.textContent = error.message; }).finally(function () { submit.disabled = false; });
    });
    box.appendChild(form);
  }
  function billing() {
    var id = 'screen-admin-billing', panel = reset(id), ticket = ++serial;
    var form = el('form', 'remaining-search'), field = el('input'); field.type = 'search'; field.value = search;
    field.placeholder = tr('Organization name or ID', 'نام یا شناسهٔ حساب'); field.setAttribute('aria-label', field.placeholder);
    form.appendChild(field); var searchButton = el('button', 'btn btn--primary', tr('Search', 'جست‌وجو')); searchButton.type = 'submit'; form.appendChild(searchButton);
    form.addEventListener('submit', function (event) { event.preventDefault(); search = field.value.trim(); offsets.billing = 0; billing(); });
    panel.appendChild(form);
    api('/admin/billing?limit=20&offset=' + offsets.billing + '&q=' + encodeURIComponent(search)).then(function (data) {
      if (ticket !== serial) return;
      note(id, billingNotice || tr('Live balances · ', 'موجودی زنده · ') + date(data.as_of));
      billingNotice = '';
      var provider = data.payment_provider || {};
      panel.appendChild(el('p', 'callout', provider.status === 'SANDBOX' ?
        tr('Sandbox only: no real funds move.', 'فقط محیط آزمایشی؛ پول واقعی جابه‌جا نمی‌شود.') :
        tr('Real top-ups are unavailable until a payment provider is configured.', 'شارژ واقعی تا اتصال درگاه پرداخت در دسترس نیست.')));
      if (!data.currency_totals.length) panel.appendChild(el('p', 'aic-empty', tr('No wallets yet.', 'هنوز کیف پولی ایجاد نشده است.')));
      data.currency_totals.forEach(function (row) {
        var grid = el('div', 'stat-grid'); panel.appendChild(el('h2', null, row.currency)); panel.appendChild(grid);
        stat(grid, tr('Wallets', 'کیف پول‌ها'), row.wallet_count);
        stat(grid, tr('Available', 'قابل استفاده'), money(row.available_cents, row.currency));
        stat(grid, tr('Reserved', 'رزروشده'), money(row.reserved_cents, row.currency));
        stat(grid, tr('AI credit spent', 'اعتبار مصرف‌شده'), money(row.consumed_cents, row.currency));
      });
      var section = el('section'); panel.appendChild(section);
      table(section, [tr('Organization', 'حساب'), tr('Currency', 'ارز'), tr('Available', 'قابل استفاده'),
        tr('Reserved', 'رزروشده'), tr('Consumed', 'مصرف‌شده'), tr('Pending payments', 'پرداخت‌های معلق'), ''], data.items,
      [function (x) { return x.organization_name; }, function (x) { return x.currency; },
        function (x) { return money(x.available_cents, x.currency); }, function (x) { return money(x.reserved_cents, x.currency); },
        function (x) { return money(x.consumed_cents, x.currency); }, function (x) { return x.pending_payments; },
        function (x) { return button(tr('Ledger', 'دفتر کل'), function () { ledgerFor(x.organization_id, x.organization_name, x.currency, panel); }); }]);
      pager(panel, data.total, 'billing', billing);
    }).catch(function (error) { fail(id, error); });
  }
  function transactions() {
    var id = 'screen-transactions', panel = reset(id), ticket = ++serial;
    Promise.all([api('/billing/wallet'), api('/billing/wallet/ledger?limit=20&offset=' + offsets.ledger),
      api('/billing/payments?limit=20&offset=' + offsets.payments)]).then(function (r) {
      if (ticket !== serial) return;
      var wallet = r[0], ledger = r[1], payments = r[2], currency = wallet.currency;
      note(id, wallet.payment_provider && wallet.payment_provider.status === 'SANDBOX' ?
        tr('Sandbox payments only; no real money moves.', 'پرداخت‌ها فقط آزمایشی هستند؛ پول واقعی جابه‌جا نمی‌شود.') :
        tr('Real payments are unavailable until a provider is configured.', 'پرداخت واقعی تا اتصال درگاه در دسترس نیست.'));
      panel.appendChild(el('h2', null, tr('Wallet ledger', 'دفتر کل کیف پول')));
      table(panel, [tr('Date', 'تاریخ'), tr('Type', 'نوع'), tr('Amount', 'مبلغ'), tr('Reference', 'ارجاع')], ledger.items,
        [function (x) { return date(x.created_at); }, function (x) { return x.entry_type; },
          function (x) { return money(x.amount_cents, currency); }, function (x) { return x.reference; }]);
      pager(panel, ledger.total, 'ledger', transactions);
      panel.appendChild(el('h2', null, tr('Payments', 'پرداخت‌ها')));
      table(panel, [tr('Date', 'تاریخ'), tr('Provider', 'درگاه'), tr('Amount', 'مبلغ'), tr('Status', 'وضعیت')], payments.items,
        [function (x) { return date(x.created_at); }, function (x) { return x.provider; },
          function (x) { return money(x.amount_cents, x.currency); }, function (x) { return x.status; }]);
      pager(panel, payments.total, 'payments', transactions);
      panel.appendChild(link(tr('Open wallet', 'نمایش کیف پول'), 'screen-payment'));
    }).catch(function (error) { fail(id, error); });
  }
  function demand() {
    var id = 'screen-analytics', panel = reset(id), ticket = ++serial;
    Promise.all([api('/demand/signals?limit=20&offset=' + offsets.demand), api('/demand/connections'), api('/auth/me')]).then(function (r) {
      if (ticket !== serial) return;
      note(id, tr('Recorded demand signals only; unknown traffic is not estimated.', 'فقط سیگنال‌های ثبت‌شده نمایش داده می‌شوند؛ ترافیک نامعلوم تخمین زده نمی‌شود.'));
      var role = r[2].user && r[2].user.role, canEdit = ['owner', 'admin', 'editor'].includes(role);
      panel.appendChild(el('h2', null, tr('Connections', 'اتصال‌ها')));
      table(panel, [tr('Source', 'منبع'), tr('Status', 'وضعیت')], r[1],
        [function (x) { return x.source_type || x.source || x.name; }, function (x) { return x.status; }]);
      panel.appendChild(el('p', 'subtle', tr('Live GSC and GA4 connections require external authorization. An uploaded export is recorded separately from a live connection.',
        'اتصال زندهٔ GSC و GA4 به مجوز بیرونی نیاز دارد. فایل خروجیِ بارگذاری‌شده جدا از اتصال زنده ثبت می‌شود.')));
      var actionStatus = el('p', 'remaining-status'); actionStatus.setAttribute('role', 'status'); panel.appendChild(actionStatus);
      if (canEdit) {
        var actions = el('div', 'remaining-pager');
        var sync = button(tr('Sync internal searches', 'همگام‌سازی جست‌وجوهای داخلی'), function () {
          sync.disabled = true; actionStatus.textContent = tr('Syncing…', 'در حال همگام‌سازی…');
          api('/demand/sync/internal-search', 'POST', {}).then(function () { demand(); })
            .catch(function (error) { actionStatus.textContent = error.message; }).finally(function () { sync.disabled = false; });
        });
        actions.appendChild(sync); panel.appendChild(actions);
        var form = el('form', 'remaining-search'), file = el('input');
        file.type = 'file'; file.accept = '.csv,text/csv'; file.setAttribute('aria-label', tr('Search Console CSV export', 'فایل CSV خروجی Search Console'));
        var importButton = el('button', 'btn', tr('Import export', 'وارد کردن خروجی')); importButton.type = 'submit';
        form.appendChild(file); form.appendChild(importButton); panel.appendChild(form);
        form.addEventListener('submit', function (event) {
          event.preventDefault();
          if (!file.files || !file.files[0]) { actionStatus.textContent = tr('Choose a CSV file.', 'فایل CSV را انتخاب کنید.'); return; }
          if (file.files[0].size > 10 * 1024 * 1024) { actionStatus.textContent = tr('The file is larger than 10 MB.', 'حجم فایل بیش از ۱۰ مگابایت است.'); return; }
          var state = window.AIOL_LIVE_STATE(), formData = new FormData(); formData.append('file', file.files[0]);
          importButton.disabled = true; actionStatus.textContent = tr('Importing…', 'در حال وارد کردن…');
          fetch(state.base + '/api/v1/demand/import/gsc-export', { method: 'POST', cache: 'no-store',
            headers: { Authorization: 'Bearer ' + state.token }, body: formData })
            .then(function (response) { return response.json().catch(function () { return {}; }).then(function (body) {
              if (!response.ok) throw new Error(body.detail || 'HTTP ' + response.status); return body;
            }); }).then(function () { demand(); }).catch(function (error) { actionStatus.textContent = error.message; })
            .finally(function () { importButton.disabled = false; });
        });
      }
      panel.appendChild(el('h2', null, tr('Search demand', 'تقاضای جست‌وجو')));
      table(panel, [tr('Select', 'انتخاب'), tr('Query', 'عبارت'), tr('Source', 'منبع'), tr('Impressions', 'نمایش'), tr('Clicks', 'کلیک'), tr('Searches', 'جست‌وجو'), tr('Status', 'وضعیت')], r[0].items,
        [function (x) { if (!canEdit || x.status !== 'new') return '—';
          var pick = el('input'); pick.type = 'checkbox'; pick.name = 'demand-select'; pick.value = x.id;
          pick.setAttribute('aria-label', tr('Select ', 'انتخاب ') + x.query_text); return pick; },
          function (x) { return x.query_text; }, function (x) { return x.source_type; }, function (x) { return x.impressions; },
          function (x) { return x.clicks; }, function (x) { return x.searches; }, function (x) { return x.status; }]);
      if (canEdit) panel.appendChild(button(tr('Promote selected to research', 'تبدیل موارد منتخب به پژوهش'), function () {
        var ids = Array.prototype.map.call(panel.querySelectorAll('input[name="demand-select"]:checked'), function (x) { return x.value; });
        if (!ids.length) { actionStatus.textContent = tr('Select a new signal first.', 'ابتدا سیگنال جدیدی را انتخاب کنید.'); return; }
        api('/demand/signals/promote', 'POST', { signal_ids: ids }).then(function () { demand(); })
          .catch(function (error) { actionStatus.textContent = error.message; });
      }));
      pager(panel, r[0].total, 'demand', demand);
    }).catch(function (error) { fail(id, error); });
  }
  function requestId() {
    if (window.crypto && window.crypto.randomUUID) return 'web-' + window.crypto.randomUUID();
    var bytes = new Uint8Array(20);
    window.crypto.getRandomValues(bytes);
    return 'web-' + Array.prototype.map.call(bytes, function (x) { return x.toString(16).padStart(2, '0'); }).join('');
  }
  function inboxPath(mode) { return mode === 'admin' ? '/support/admin/threads' : '/support/threads'; }
  function inboxDetail(panel, mode, ticket) {
    if (!selectedInbox) return;
    var section = el('section', 'card remaining-thread'), message = el('p', 'remaining-status', tr('Loading conversation…', 'در حال بارگذاری گفتگو…'));
    panel.appendChild(section); section.appendChild(message);
    var path = inboxPath(mode) + '/' + encodeURIComponent(selectedInbox);
    api(path + '?limit=20&offset=' + offsets.inboxMessages).then(function (data) {
      if (ticket !== serial || !section.isConnected) return;
      section.replaceChildren();
      section.appendChild(el('h2', null, data.thread.subject));
      section.appendChild(el('p', 'subtle', (data.thread.owner_email ? data.thread.owner_name + ' · ' + data.thread.owner_email + ' · ' + data.thread.organization_name + ' · ' : '') +
        (data.thread.status === 'open' ? tr('Open', 'باز') : tr('Closed', 'بسته'))));
      var actions = el('div', 'remaining-pager'), status = el('p', 'remaining-status');
      actions.appendChild(button(data.thread.status === 'open' ? tr('Close conversation', 'بستن گفتگو') : tr('Reopen conversation', 'بازگشایی گفتگو'), function () {
        var next = data.thread.status === 'open' ? 'closed' : 'open';
        api(path + '/status', 'POST', { status: next }).then(inbox).catch(function (error) { status.textContent = error.message; });
      }));
      section.appendChild(actions); section.appendChild(status);
      var messages = el('div', 'remaining-messages'); section.appendChild(messages);
      (data.messages.items || []).forEach(function (item) {
        var card = el('article', 'remaining-message');
        card.appendChild(el('strong', null, item.author_kind === 'platform_admin' ? tr('Support', 'پشتیبانی') : tr('User', 'کاربر')));
        card.appendChild(el('time', 'subtle', date(item.created_at)));
        card.appendChild(el('p', null, item.body));
        messages.appendChild(card);
      });
      if (!data.messages.items.length) messages.appendChild(el('p', 'aic-empty', tr('No messages.', 'پیامی ثبت نشده است.')));
      pager(section, data.messages.total, 'inboxMessages', inbox);
      if (data.thread.status !== 'open') return;
      var form = el('form', 'remaining-compose'), body = el('textarea'), send = el('button', 'btn btn--primary', tr('Send reply', 'ارسال پاسخ'));
      body.required = true; body.maxLength = 10000; body.rows = 4;
      body.setAttribute('aria-label', tr('Reply', 'پاسخ')); send.type = 'submit';
      form.appendChild(body); form.appendChild(send); section.appendChild(form);
      var outcome = el('p', 'remaining-status'); outcome.setAttribute('role', 'status'); section.appendChild(outcome);
      var key = '';
      body.addEventListener('input', function () { key = ''; });
      form.addEventListener('submit', function (event) {
        event.preventDefault();
        if (!body.value.trim()) return;
        if (!key) key = requestId();
        send.disabled = true; outcome.textContent = tr('Sending…', 'در حال ارسال…');
        api(path + '/messages', 'POST', { body: body.value.trim(), request_id: key })
          .then(function () { offsets.inboxMessages = Math.floor(data.messages.total / 20) * 20; inbox(); })
          .catch(function (error) { outcome.textContent = error.message; })
          .finally(function () { send.disabled = false; });
      });
    }).catch(function (error) { message.textContent = error.message; });
  }
  function inbox() {
    var id = 'screen-inbox', panel = reset(id), ticket = ++serial;
    api('/auth/me').then(function (me) {
      if (ticket !== serial) return;
      var isAdmin = !!me.is_platform_admin;
      if (!isAdmin) inboxMode = 'mine';
      var mode = inboxMode;
      note(id, tr('Private in-app support messages. Email replies and messages from visitors are not connected.',
        'پیام‌های خصوصی داخل برنامه. پاسخ‌های ایمیلی و پیام بازدیدکنندگان هنوز متصل نیستند.'));
      if (isAdmin) {
        var tabs = el('div', 'remaining-pager');
        [['admin', tr('Incoming support', 'پیام‌های پشتیبانی')], ['mine', tr('My conversations', 'گفتگوهای من')]].forEach(function (entry) {
          var tab = button(entry[1], function () {
            inboxMode = entry[0]; inboxQuery = ''; inboxStatus = ''; selectedInbox = null;
            offsets.inbox = 0; offsets.inboxMessages = 0; inbox();
          });
          tab.setAttribute('aria-pressed', mode === entry[0] ? 'true' : 'false'); tabs.appendChild(tab);
        });
        panel.appendChild(tabs);
      }
      if (mode === 'mine') {
        var compose = el('form', 'remaining-compose card'), subject = el('input'), body = el('textarea');
        compose.appendChild(el('h2', null, tr('New support conversation', 'گفتگوی تازه با پشتیبانی')));
        subject.type = 'text'; subject.required = true; subject.maxLength = 200;
        subject.placeholder = tr('Subject', 'موضوع'); subject.setAttribute('aria-label', subject.placeholder);
        body.required = true; body.maxLength = 10000; body.rows = 4;
        body.placeholder = tr('Describe the request', 'درخواست خود را بنویسید'); body.setAttribute('aria-label', body.placeholder);
        var submit = el('button', 'btn btn--primary', tr('Send to support', 'ارسال به پشتیبانی')); submit.type = 'submit';
        var result = el('p', 'remaining-status'); result.setAttribute('role', 'status');
        compose.appendChild(subject); compose.appendChild(body); compose.appendChild(submit); compose.appendChild(result);
        panel.appendChild(compose);
        var key = '';
        [subject, body].forEach(function (field) { field.addEventListener('input', function () { key = ''; }); });
        compose.addEventListener('submit', function (event) {
          event.preventDefault();
          if (!subject.value.trim() || !body.value.trim()) return;
          if (!key) key = requestId();
          submit.disabled = true; result.textContent = tr('Sending…', 'در حال ارسال…');
          api('/support/threads', 'POST', { subject: subject.value.trim(), body: body.value.trim(), request_id: key })
            .then(function (created) { selectedInbox = created.id; offsets.inbox = 0; offsets.inboxMessages = 0; inbox(); })
            .catch(function (error) { result.textContent = error.message; })
            .finally(function () { submit.disabled = false; });
        });
      }
      var searchForm = el('form', 'remaining-search'), searchBox = el('input');
      searchBox.type = 'search'; searchBox.maxLength = 100; searchBox.value = inboxQuery;
      searchBox.placeholder = mode === 'admin' ? tr('Subject, name or email', 'موضوع، نام یا ایمیل') : tr('Search subject', 'جست‌وجوی موضوع');
      searchBox.setAttribute('aria-label', searchBox.placeholder); searchForm.appendChild(searchBox);
      if (mode === 'admin') {
        var state = el('select'); state.setAttribute('aria-label', tr('Conversation status', 'وضعیت گفتگو'));
        [['', tr('All statuses', 'همهٔ وضعیت‌ها')], ['open', tr('Open', 'باز')], ['closed', tr('Closed', 'بسته')]].forEach(function (entry) {
          var option = el('option', null, entry[1]); option.value = entry[0]; state.appendChild(option);
        });
        state.value = inboxStatus; searchForm.appendChild(state);
      }
      var searchButton = el('button', 'btn', tr('Search', 'جست‌وجو')); searchButton.type = 'submit'; searchForm.appendChild(searchButton);
      searchForm.addEventListener('submit', function (event) {
        event.preventDefault(); inboxQuery = searchBox.value.trim(); if (state) inboxStatus = state.value;
        offsets.inbox = 0; selectedInbox = null; inbox();
      });
      panel.appendChild(searchForm);
      var listStatus = el('p', 'remaining-status', tr('Loading conversations…', 'در حال بارگذاری گفتگوها…')); panel.appendChild(listStatus);
      var path = inboxPath(mode) + '?limit=20&offset=' + offsets.inbox + '&q=' + encodeURIComponent(inboxQuery);
      if (mode === 'admin' && inboxStatus) path += '&status=' + encodeURIComponent(inboxStatus);
      api(path).then(function (data) {
        if (ticket !== serial) return;
        listStatus.textContent = tr('Conversations: ', 'تعداد گفتگوها: ') + data.total;
        table(panel, [tr('Subject', 'موضوع'), tr('Status', 'وضعیت'), tr('Latest message', 'آخرین پیام'), tr('Account', 'حساب'), ''], data.items,
          [function (x) { return x.subject; }, function (x) { return x.status === 'open' ? tr('Open', 'باز') : tr('Closed', 'بسته'); },
            function (x) { return date(x.last_message_at); },
            function (x) { return mode === 'admin' ? x.owner_name + ' · ' + x.owner_email + ' · ' + x.organization_name : tr('My account', 'حساب من'); },
            function (x) { return button(tr('Open', 'نمایش'), function () { selectedInbox = x.id; offsets.inboxMessages = 0; inbox(); }); }]);
        pager(panel, data.total, 'inbox', inbox);
        inboxDetail(panel, mode, ticket);
      }).catch(function (error) { listStatus.textContent = error.message; });
    }).catch(function (error) { fail(id, error); });
  }
  function sourceDetail() {
    var id = 'screen-detail', panel = reset(id), ticket = ++serial;
    if (!selectedSource) {
      note(id, tr('Choose a row in Sources & Documents to view its live details.',
        'برای دیدن جزئیات زنده، یک ردیف از «منابع و اسناد» انتخاب کنید.'));
      panel.appendChild(link(tr('Browse sources', 'نمایش منابع'), 'screen-sources'));
      return;
    }
    var base = '/sources/' + encodeURIComponent(selectedSource);
    Promise.all([api(base), api(base + '/documents?limit=20'), api('/claims?source_id=' + encodeURIComponent(selectedSource) + '&limit=20'),
      api('/evidence?source_id=' + encodeURIComponent(selectedSource) + '&limit=20'),
      api('/knowledge?source_id=' + encodeURIComponent(selectedSource) + '&limit=20'),
      api(base + '/history?limit=20'), api('/auth/me')]).then(function (parts) {
      if (ticket !== serial) return;
      var source = parts[0], docs = parts[1], claims = parts[2], evidence = parts[3], knowledge = parts[4], history = parts[5];
      var role = parts[6].user && parts[6].user.role;
      note(id, source.is_archived ? tr('Archived source', 'منبع بایگانی‌شده') : tr('Recorded source', 'منبع ثبت‌شده'));
      panel.appendChild(el('h2', null, source.title));
      panel.appendChild(link(tr('View evidence provenance', 'نمایش منشأ شواهد'), 'screen-provenance'));
      var facts = el('dl', 'remaining-facts');
      [[tr('Type', 'نوع'), source.source_type], [tr('Author', 'نویسنده'), source.author],
        [tr('DOI', 'شناسه DOI'), source.doi], [tr('Access', 'دسترسی'), source.access_status],
        [tr('Rights', 'حقوق'), source.rights_status], [tr('Updated', 'به‌روزرسانی'), date(source.updated_at)]]
        .forEach(function (pair) { facts.appendChild(el('dt', null, pair[0])); facts.appendChild(el('dd', null, value(pair[1]))); });
      panel.appendChild(facts);
      if (source.url) {
        try {
          var safeUrl = new URL(source.url);
          if (safeUrl.protocol === 'https:' || safeUrl.protocol === 'http:') {
            var url = el('a', 'btn', tr('Open source URL', 'باز کردن نشانی منبع'));
            url.href = safeUrl.href; url.target = '_blank'; url.rel = 'noopener noreferrer'; panel.appendChild(url);
          }
        } catch (_) { /* Invalid stored URLs are rendered as facts only. */ }
      }
      var actions = el('div', 'remaining-pager'), actionMessage = el('p', 'remaining-status');
      if (role === 'owner' || role === 'admin' || parts[6].is_platform_admin) {
      actions.appendChild(button(source.is_archived ? tr('Unarchive', 'خروج از بایگانی') : tr('Archive', 'بایگانی'), function () {
        if (!window.confirm(tr('Change the archive state of this source?', 'وضعیت بایگانی این منبع تغییر کند؟'))) return;
        api(base + (source.is_archived ? '/unarchive' : '/archive'), 'POST', {}).then(sourceDetail)
          .catch(function (error) { actionMessage.textContent = error.message; });
      }));
      actions.appendChild(button(tr('Move to trash', 'انتقال به سطل'), function () {
        if (!window.confirm(tr('Move this source to trash?', 'این منبع به سطل منتقل شود؟'))) return;
        api(base, 'DELETE').then(function () { selectedSource = null; location.hash = '#screen-sources'; })
          .catch(function (error) { actionMessage.textContent = error.message; });
      }));
      }
      panel.appendChild(actions); panel.appendChild(actionMessage);
      panel.appendChild(el('h2', null, tr('Documents', 'اسناد')));
      appendPaged(panel, [tr('Title', 'عنوان'), tr('Conversion', 'تبدیل'), tr('Artifacts', 'مصنوعات'), tr('Retry', 'تلاش دوباره')],
        docs, base + '/documents',
        [function (x) { return x.title; }, function (x) { return x.current_conversion ? x.current_conversion.status : tr('Unknown', 'نامشخص'); },
          function (x) { return button(tr('Inspect', 'بررسی'), function () {
            var box = el('section', 'card'); panel.appendChild(box);
            box.appendChild(el('h3', null, x.title));
            var status = el('p', 'remaining-status', tr('Loading artifacts…', 'در حال بارگذاری مصنوعات…')); box.appendChild(status);
            api('/documents/' + encodeURIComponent(x.id) + '/artifacts').then(function (data) {
              status.textContent = tr('Tables: ', 'جدول‌ها: ') + data.tables.length + tr(' · Assets: ', ' · دارایی‌ها: ') + data.assets.length;
              table(box, [tr('Page', 'صفحه'), tr('Rows', 'ردیف'), tr('Columns', 'ستون')], data.tables,
                [function (a) { return a.page_number; }, function (a) { return a.row_count; }, function (a) { return a.column_count; }]);
              table(box, [tr('Asset', 'دارایی'), tr('Page', 'صفحه'), tr('Status', 'وضعیت'), tr('OCR', 'بازشناسی متن')], data.assets,
                [function (a) { return a.asset_id; }, function (a) { return a.page_number; },
                  function (a) { return a.status; }, function (a) { return a.ocr_status; }]);
            }).catch(function (error) { status.textContent = error.message; });
          }); }, function (x) {
            if (!['owner', 'admin', 'editor'].includes(role) || source.is_archived || !x.current_conversion || x.current_conversion.status !== 'failed') return '—';
            return button(tr('Retry failed job', 'تکرار کار ناموفق'), function () {
              if (!window.confirm(tr('Retry the failed ingestion job for this document?', 'کار ناموفق این سند دوباره اجرا شود؟'))) return;
              var msg = el('p', 'remaining-status', tr('Checking the job…', 'در حال بررسی کار…')); panel.appendChild(msg);
              api('/documents/' + encodeURIComponent(x.id) + '/processing').then(function (state) {
                if (!state.job || !['failed', 'dead_letter'].includes(state.job.status)) throw new Error(
                  tr('No failed ingestion job can be retried.', 'کار ناموفق قابل تکراری ثبت نشده است.'));
                return api('/documents/ingestion-jobs/' + encodeURIComponent(state.job.id) + '/retry', 'POST');
              }).then(function () { sourceDetail(); }).catch(function (error) { msg.textContent = error.message; });
            });
          }]);
      panel.appendChild(el('h2', null, tr('Evidence and claims', 'شواهد و ادعاها')));
      panel.appendChild(el('p', 'subtle', tr('Evidence: ', 'شواهد: ') + evidence.total +
        tr(' · Claims: ', ' · ادعاها: ') + claims.total + tr(' · Knowledge objects: ', ' · دانش‌ها: ') + knowledge.total));
      appendPaged(panel, [tr('Evidence', 'شاهد'), tr('Status', 'وضعیت')], evidence,
        '/evidence?source_id=' + encodeURIComponent(selectedSource),
        [function (x) { return x.summary; }, function (x) { return x.status; }]);
      appendPaged(panel, [tr('Claim', 'ادعا'), tr('Knowledge ID', 'شناسهٔ دانش')], claims,
        '/claims?source_id=' + encodeURIComponent(selectedSource),
        [function (x) { return x.text || [x.predicate, x.object_value].filter(Boolean).join(' '); },
          function (x) { return x.knowledge_object_id; }]);
      panel.appendChild(el('h2', null, tr('Knowledge objects', 'موضوع‌های دانش')));
      appendPaged(panel, [tr('Name', 'نام'), tr('Status', 'وضعیت')], knowledge,
        '/knowledge?source_id=' + encodeURIComponent(selectedSource),
        [function (x) { return x.canonical_name; }, function (x) { return x.status; }]);
      panel.appendChild(el('h2', null, tr('Recorded source actions', 'عملیات ثبت‌شدهٔ منبع')));
      panel.appendChild(el('p', 'subtle', tr('This is an action history, not a reconstruction of past document contents.',
        'این تاریخچهٔ عملیات است، نه بازسازی محتوای نسخه‌های پیشین سند.')));
      appendPaged(panel, [tr('Date', 'تاریخ'), tr('Action', 'عملیات')], history, base + '/history',
        [function (x) { return date(x.at); }, function (x) { return x.action; }]);
    }).catch(function (error) { fail(id, error); });
  }
  function provenance() {
    var id = 'screen-provenance', panel = reset(id), ticket = ++serial;
    if (!selectedSource) {
      note(id, tr('Choose a source first.', 'ابتدا یک منبع را انتخاب کنید.'));
      panel.appendChild(link(tr('Browse sources', 'نمایش منابع'), 'screen-sources')); return;
    }
    var base = '/sources/' + encodeURIComponent(selectedSource);
    Promise.all([api(base), api(base + '/provenance?limit=20')]).then(function (parts) {
      if (ticket !== serial) return;
      var source = parts[0], records = parts[1];
      note(id, tr('Evidence: ', 'تعداد شواهد: ') + records.total);
      panel.appendChild(el('h2', null, source.title));
      panel.appendChild(el('p', 'subtle', tr('A missing page or location means no precise locator was recorded.',
        'نبود شمارهٔ صفحه یا محل یعنی مکان دقیق هنوز ثبت نشده است.')));
      panel.appendChild(link(tr('Back to source', 'بازگشت به منبع'), 'screen-detail'));
      appendPaged(panel, [tr('Finding', 'یافته'), tr('Review', 'بررسی'), tr('Location', 'محل'), tr('Claims', 'ادعاها')],
        records, base + '/provenance', [function (x) { return x.summary; },
          function (x) { return x.status + ' · ' + x.strength + (x.human_reviewed ? tr(' · human reviewed', ' · بازبینی انسانی') : ''); },
          function (x) {
            var parts = [];
            if (x.document_title) parts.push(x.document_title);
            if (x.page_number != null) parts.push(tr('page ', 'صفحهٔ ') + x.page_number);
            if (x.location) parts.push(JSON.stringify(x.location));
            return parts.join(' · ') || tr('Location not recorded', 'محل ثبت نشده است');
          }, function (x) {
            return button(tr('Show claims (', 'نمایش ادعاها (') + x.claim_links_count + ')', function () {
              var box = el('section', 'card'); panel.appendChild(box);
              box.appendChild(el('h3', null, tr('Claims linked to: ', 'ادعاهای مرتبط با: ') + x.summary));
              var status = el('p', 'remaining-status', tr('Loading…', 'در حال بارگذاری…')); box.appendChild(status);
              var endpoint = base + '/provenance/' + encodeURIComponent(x.id) + '/claims';
              api(endpoint + '?limit=20').then(function (page) {
                status.textContent = tr('Claim links: ', 'پیوندهای ادعا: ') + page.total;
                appendPaged(box, [tr('Relation', 'رابطه'), tr('Claim', 'ادعا'), tr('Status', 'وضعیت'), tr('Knowledge ID', 'شناسهٔ دانش')],
                  page, endpoint, [function (row) { return row.relation; },
                    function (row) { return row.predicate + (row.object_value ? ' · ' + row.object_value :
                      row.object_entity_id ? ' · ' + row.object_entity_id : ''); },
                    function (row) { return row.claim_status; }, function (row) { return row.knowledge_object_id; }]);
              }).catch(function (error) { status.textContent = error.message; });
            });
          }]);
    }).catch(function (error) { fail(id, error); });
  }
  document.getElementById('screen-sources')?.addEventListener('click', function (event) {
    var row = event.target.closest('tr[data-source-id]'); if (!row) return;
    selectedSource = row.dataset.sourceId;
    if (location.hash === '#screen-detail') sourceDetail(); else location.hash = '#screen-detail';
  });
  document.getElementById('screen-sources')?.addEventListener('keydown', function (event) {
    if (event.key !== 'Enter') return;
    var row = event.target.closest('tr[data-source-id]'); if (!row) return;
    event.preventDefault(); selectedSource = row.dataset.sourceId;
    if (location.hash === '#screen-detail') sourceDetail(); else location.hash = '#screen-detail';
  });
  document.addEventListener('aiol:admin-user-selected', function (event) {
    var selected = document.querySelector('#admin-owner-workspace .admin-owner__selected');
    var userId = event.detail && event.detail.id;
    if (!selected || !userId) return;
    offsets.activity = 0;
    var section = el('section', 'admin-owner__section');
    section.appendChild(el('h3', null, tr('Account and sign-in activity', 'فعالیت حساب و ورودها')));
    selected.appendChild(section);
    function forceControl() {
      var force = button(tr('Sign out all devices', 'خروج از همهٔ دستگاه‌ها'), function () {
        if (!window.confirm(tr('Immediately invalidate all access and refresh tokens for this user?',
          'همهٔ توکن‌های دسترسی و نشست‌های این کاربر فوراً باطل شوند؟'))) return;
        force.disabled = true;
        var outcome = el('p', 'remaining-status', tr('Signing out…', 'در حال خروج…')); section.appendChild(outcome);
        api('/admin/users/' + encodeURIComponent(userId) + '/force-signout', 'POST', {})
          .then(function (data) { load(); })
          .catch(function (error) { outcome.textContent = error.message; })
          .finally(function () { force.disabled = false; });
      });
      section.appendChild(force);
      var recovery = button(tr('Email password recovery link', 'ارسال لینک بازیابی گذرواژه'), function () {
        if (!window.confirm(tr('Send a one-use recovery link to this user’s registered email?',
          'لینک یک‌بارمصرف بازیابی به ایمیل ثبت‌شدهٔ این کاربر ارسال شود؟'))) return;
        recovery.disabled = true;
        var outcome = el('p', 'remaining-status', tr('Sending…', 'در حال ارسال…')); section.appendChild(outcome);
        api('/admin/users/' + encodeURIComponent(userId) + '/password-reset', 'POST', {})
          .then(function (data) { outcome.textContent = tr('Recovery email sent to ', 'ایمیل بازیابی ارسال شد به ') + data.email; })
          .catch(function (error) { outcome.textContent = error.message; })
          .finally(function () { recovery.disabled = false; });
      });
      section.appendChild(recovery);
    }
    function load() {
      Array.prototype.slice.call(section.children).forEach(function (child) { if (child.tagName !== 'H3') child.remove(); });
      var message = el('p', 'remaining-status', tr('Loading…', 'در حال بارگذاری…')); section.appendChild(message);
      api('/admin/users/' + encodeURIComponent(userId) + '/activity?limit=20&offset=' + offsets.activity)
        .then(function (data) {
          message.textContent = tr('Recorded events: ', 'رویدادهای ثبت‌شده: ') + data.events_total;
          section.appendChild(el('h4', null, tr('Account events', 'رویدادهای حساب')));
          table(section, [tr('Date', 'تاریخ'), tr('Action', 'عملیات'), tr('Resource', 'منبع')],
            data.events, [function (x) { return date(x.created_at); }, function (x) { return x.action; },
              function (x) { return x.resource_type; }]);
          section.appendChild(el('h4', null, tr('Sign-in sessions', 'نشست‌های ورود')));
          table(section, [tr('Started', 'شروع'), tr('Last used', 'آخرین استفاده'), tr('Kind', 'نوع'), tr('End', 'پایان')],
            data.sessions, [function (x) { return date(x.started_at); }, function (x) { return date(x.last_used_at); },
              function (x) { return x.kind; }, function (x) { return x.revoked_reason || date(x.expires_at); }]);
          pager(section, Math.max(data.events_total, data.sessions_total), 'activity', load);
          section.appendChild(button(tr('Refresh activity', 'تازه‌سازی فعالیت'), load));
          forceControl();
        }).catch(function (error) {
          message.textContent = error.message;
          section.appendChild(button(tr('Retry', 'تلاش دوباره'), load));
        });
    }
    load();
  });
  /* The connected Knowledge list has its own source manager and a real refresh action.
     A successful click only starts durable work; the version changes after audited synthesis. */
  var refreshUI = { panel: null, selected: null, run: null, timer: null, offset: 0, ticket: 0 };
  function knowledgeRefreshPanel() {
    if (refreshUI.panel) return;
    var screen = document.getElementById('screen-knowledge');
    if (!screen) return;
    var panel = el('section', 'card live-panel'); panel.setAttribute('aria-label', tr('Knowledge updates', 'به‌روزرسانی دانش'));
    panel.appendChild(el('h2', 'card__title', tr('Knowledge updates', 'به‌روزرسانی دانش')));
    panel.appendChild(el('p', null, tr('Attach sources, then create a new audited draft version. Previous versions remain available.',
      'منابع را به دانش پیوند دهید و سپس نسخهٔ پیش‌نویس تازه بسازید؛ نسخه‌های قبلی حفظ می‌شوند.')));
    var status = el('p', 'remaining-status'); status.setAttribute('role', 'status'); status.setAttribute('aria-live', 'polite');
    var list = el('div'), editor = el('div'); panel.appendChild(status); panel.appendChild(list); panel.appendChild(editor);
    var original = document.getElementById('live-screen-knowledge');
    if (original) original.insertAdjacentElement('afterend', panel); else screen.appendChild(panel);
    refreshUI.panel = panel;
    function stop() { if (refreshUI.timer) clearTimeout(refreshUI.timer); refreshUI.timer = null; }
    function loadList() {
      var ticket = ++refreshUI.ticket; list.textContent = ''; status.textContent = tr('Loading knowledge…', 'در حال بارگذاری دانش‌ها…');
      api('/knowledge?limit=20&offset=' + refreshUI.offset).then(function (page) {
        if (ticket !== refreshUI.ticket) return;
        status.textContent = tr('Choose an item to manage its sources.', 'برای مدیریت منابع، یک دانش را انتخاب کنید.');
        table(list, [tr('Knowledge', 'دانش'), tr('Version', 'نسخه'), tr('Action', 'عملیات')], page.items || [],
          [function (x) { return x.canonical_name; }, function (x) { return 'v' + x.version; },
           function (x) { return button(tr('Sources and update', 'منابع و به‌روزرسانی'), function () { select(x); }); }]);
        var bar = el('div', 'remaining-pager');
        var prev = button(tr('Previous', 'قبلی'), function () { refreshUI.offset -= 20; loadList(); });
        prev.disabled = refreshUI.offset === 0;
        var next = button(tr('Next', 'بعدی'), function () { refreshUI.offset += 20; loadList(); });
        next.disabled = refreshUI.offset + 20 >= page.total;
        bar.appendChild(prev); bar.appendChild(el('span', null, ' ' + page.total + ' ')); bar.appendChild(next); list.appendChild(bar);
      }).catch(function (error) { status.textContent = error.message; });
    }
    function select(item) {
      stop(); refreshUI.selected = item; refreshUI.run = null; editor.textContent = '';
      editor.appendChild(el('h3', null, item.canonical_name));
      var sourceArea = el('div'), profileArea = el('div'), history = el('div'), progress = el('p', 'remaining-status');
      progress.setAttribute('role', 'status'); progress.setAttribute('aria-live', 'polite');
      editor.appendChild(sourceArea); editor.appendChild(profileArea); editor.appendChild(progress); editor.appendChild(history);
      function versions() {
        history.textContent = '';
        api('/knowledge/' + item.id + '/versions').then(function (rows) {
          var generated = (rows || []).filter(function (row) { return row.snapshot && row.snapshot.generation; }).reverse();
          history.appendChild(el('h4', null, tr('Generated draft versions', 'نسخه‌های پیش‌نویس تولیدشده')));
          if (!generated.length) history.appendChild(el('p', null, tr('No generated version yet.', 'هنوز نسخهٔ تولیدشده‌ای وجود ندارد.')));
          generated.forEach(function (row) {
            var detail = el('details'); detail.appendChild(el('summary', null,
              'v' + row.version + ' · ' + date(row.created_at) + ' · ' +
              (row.snapshot.generation.source_manifest || []).length + tr(' documents', ' سند')));
            var body = el('pre'); body.style.whiteSpace = 'pre-wrap'; body.style.overflowWrap = 'anywhere';
            body.textContent = row.snapshot.generation.content || '';
            detail.appendChild(body);
            detail.appendChild(el('p', null, tr('Draft: review the coverage and source ledger before publication.',
              'پیش‌نویس: پیش از انتشار، پوشش و دفتر شواهد را بررسی کنید.')));
            history.appendChild(detail);
          });
        }).catch(function (error) { history.textContent = error.message; });
      }
      function sources() {
        sourceArea.textContent = ''; var attached = el('div'); sourceArea.appendChild(el('h4', null, tr('Selected sources', 'منابع انتخاب‌شده')));
        sourceArea.appendChild(attached);
        api('/knowledge/' + item.id + '/source-list').then(function (rows) {
          attached.textContent = '';
          if (!rows.length) attached.appendChild(el('p', null, tr('No sources attached yet.', 'هنوز منبعی پیوند نشده است.')));
          rows.forEach(function (source) {
            var line = el('div', 'btn-group'); line.appendChild(el('bdi', null, source.title));
            var remove = button(tr('Remove', 'حذف پیوند'), function () {
              remove.disabled = true;
              api('/knowledge/' + item.id + '/source-list/' + source.id, 'DELETE').then(sources)
                .catch(function (error) { progress.textContent = error.message; remove.disabled = false; });
            }); line.appendChild(remove); attached.appendChild(line);
          });
        }).catch(function (error) { attached.textContent = error.message; });
        var form = el('form', 'live-toolbar'), search = el('input'), results = el('div');
        search.type = 'search'; search.maxLength = 500; search.placeholder = tr('Search your sources', 'جست‌وجو در منابع خود');
        search.setAttribute('aria-label', tr('Search your sources', 'جست‌وجو در منابع خود'));
        var find = el('button', 'btn', tr('Find sources', 'یافتن منابع')); find.type = 'submit';
        form.appendChild(search); form.appendChild(find); sourceArea.appendChild(form); sourceArea.appendChild(results);
        form.addEventListener('submit', function (event) {
          event.preventDefault(); results.textContent = tr('Searching…', 'در حال جست‌وجو…');
          api('/sources/overview?limit=20&search=' + encodeURIComponent(search.value.trim())).then(function (page) {
            results.textContent = '';
            if (!page.items.length) results.appendChild(el('p', null, tr('No matching sources.', 'منبعی پیدا نشد.')));
            page.items.forEach(function (source) {
              var line = el('div', 'btn-group'); line.appendChild(el('bdi', null, source.title));
              var add = button(tr('Attach', 'پیوند'), function () {
                add.disabled = true;
                api('/knowledge/' + item.id + '/source-list/' + source.id, 'PUT').then(function () {
                  progress.textContent = tr('Source attached. Update to incorporate it.', 'منبع پیوند شد. برای استفاده، به‌روزرسانی را اجرا کنید.');
                  sources();
                }).catch(function (error) { progress.textContent = error.message; add.disabled = false; });
              }); line.appendChild(add); results.appendChild(line);
            });
          }).catch(function (error) { results.textContent = error.message; });
        });
      }
      function renderRun(run) {
        refreshUI.run = run;
        var label = { preparing: tr('Preparing', 'در حال آماده‌سازی'), extracting: tr('Extracting evidence', 'در حال استخراج شواهد'),
          synthesizing: tr('Synthesizing', 'در حال سنتز'), blocked: tr('Needs review', 'نیازمند بررسی'),
          completed: tr('Draft version created', 'نسخهٔ پیش‌نویس ایجاد شد') }[run.status] || run.status;
        progress.textContent = label + ' · ' + run.extraction_jobs + '/' + run.new_document_count +
          tr(' new documents', ' سند تازه') + (run.version ? ' · v' + run.version : '') +
          (run.failure_reason ? ' · ' + run.failure_reason : '');
        stop();
        if (run.status === 'completed') { loadList(); versions(); return; }
        if (run.status === 'blocked') {
          var retry = button(tr('Retry after review', 'تلاش دوباره پس از بررسی'), function () { retry.remove(); advance(); });
          progress.appendChild(document.createTextNode(' ')); progress.appendChild(retry); return;
        }
        refreshUI.timer = setTimeout(advance, 3500);
      }
      function advance() {
        if (!refreshUI.run || refreshUI.selected?.id !== item.id) return;
        stop();
        api('/knowledge/' + item.id + '/refreshes/' + refreshUI.run.id + '/advance', 'POST', {})
          .then(renderRun).catch(function (error) {
            stop(); progress.textContent = error.message;
            progress.appendChild(button(tr('Resume', 'ادامه'), advance));
          });
      }
      sources();
      versions();
      api('/ai-center/me/config').then(function (config) {
        profileArea.textContent = '';
        var label = el('label', 'field'); label.appendChild(el('span', 'field__label', tr('AI profile for this run', 'پروفایل هوش مصنوعی این اجرا')));
        var picker = el('select'); picker.setAttribute('aria-label', tr('AI profile', 'پروفایل هوش مصنوعی'));
        var options = [].concat(config.personal_profiles || [], config.shared_sources || []);
        options.forEach(function (profile) {
          var option = el('option', null, profile.name + ' · ' + profile.funding_source);
          option.value = profile.id; picker.appendChild(option);
        });
        if (config.selection && config.selection.policy_id) picker.value = config.selection.policy_id;
        label.appendChild(picker); profileArea.appendChild(label);
        var start = button(tr('Create next knowledge version', 'ساخت نسخهٔ بعدی دانش'), function () {
          start.disabled = true; progress.textContent = tr('Starting…', 'در حال شروع…');
          api('/knowledge/' + item.id + '/refresh', 'POST', { policy_id: picker.value })
            .then(function (run) { renderRun(run); if (run.status !== 'completed' && run.status !== 'blocked') advance(); })
            .catch(function (error) { progress.textContent = error.message; })
            .finally(function () { start.disabled = false; });
        });
        start.disabled = !options.length;
        profileArea.appendChild(start);
        if (!options.length) profileArea.appendChild(el('p', null,
          tr('Choose or create an AI profile in AI Center first.', 'ابتدا در AI Center یک پروفایل هوش مصنوعی انتخاب یا ایجاد کنید.')));
      }).catch(function (error) { profileArea.textContent = error.message; });
      api('/knowledge/' + item.id + '/refreshes?limit=1').then(function (rows) {
        if (rows.length) {
          renderRun(rows[0]);
          if (rows[0].status === 'completed') progress.textContent = tr('Latest draft: v', 'آخرین پیش‌نویس: نسخهٔ ') + rows[0].version;
        }
      }).catch(function (error) { progress.textContent = error.message; });
    }
    loadList();
    window.addEventListener('hashchange', function () { if (location.hash !== '#screen-knowledge') stop(); });
  }
  /* The backend decides platform-admin access. The sidebar follows that decision,
     while the API remains the actual authorization boundary. */
  var platformAdmin = null;
  function applyAdminNavigation() {
    api('/auth/me').then(function (me) {
      platformAdmin = !!me.is_platform_admin;
      var canManageOrgAI = platformAdmin || ['owner', 'admin'].includes(me.user && me.user.role);
      var adminCenter = document.getElementById('aic-body');
      if (adminCenter) adminCenter.hidden = !canManageOrgAI;
      ['screen-admin-overview', 'screen-admin-users', 'screen-admin-billing'].forEach(function (id) {
        document.querySelectorAll('[data-nav-target="' + id + '"]').forEach(function (entry) {
          entry.style.display = platformAdmin ? 'flex' : 'none';
          entry.setAttribute('aria-hidden', platformAdmin ? 'false' : 'true');
          entry.tabIndex = platformAdmin ? 0 : -1;
        });
      });
      if (!platformAdmin && (['#screen-admin-overview', '#screen-admin-users', '#screen-admin-billing'].includes(location.hash) ||
          location.hash.startsWith('#screen-admin-user-'))) {
        location.hash = '#screen-dashboard';
      }
    }).catch(function () {
      platformAdmin = false;
      ['screen-admin-overview', 'screen-admin-users', 'screen-admin-billing'].forEach(function (id) {
        document.querySelectorAll('[data-nav-target="' + id + '"]').forEach(function (entry) { entry.style.display = 'none'; });
      });
    });
  }
  window.addEventListener('hashchange', function () {
    if (platformAdmin === false && (['#screen-admin-overview', '#screen-admin-users', '#screen-admin-billing'].includes(location.hash) ||
        location.hash.startsWith('#screen-admin-user-'))) {
      location.hash = '#screen-dashboard';
    }
  });

  /* User-owned provider accounts and one-click personal/free/credit selection. */
  var profilesPanel = null;
  function userProfilesPanel() {
    if (profilesPanel) return;
    var screen = document.getElementById('screen-ai-center');
    if (!screen) return;
    var panel = el('section', 'card live-panel'); panel.setAttribute('aria-label', tr('My AI sources', 'منابع هوش مصنوعی من'));
    panel.appendChild(el('h2', 'card__title', tr('My AI sources', 'منابع هوش مصنوعی من')));
    var notice = el('p', 'remaining-status'); notice.setAttribute('role', 'status'); notice.setAttribute('aria-live', 'polite');
    panel.appendChild(notice);
    var choices = el('div'), accounts = el('div'), profileList = el('div'), forms = el('div');
    panel.appendChild(choices); panel.appendChild(accounts); panel.appendChild(profileList); panel.appendChild(forms);
    var header = screen.querySelector(':scope > .page-header');
    if (header) header.insertAdjacentElement('afterend', panel); else screen.insertBefore(panel, screen.firstChild);
    profilesPanel = panel;
    function field(label, type, required) {
      var wrap = el('label', 'field'), name = el('span', 'field__label', label), input = el('input');
      input.type = type || 'text'; input.required = !!required; wrap.appendChild(name); wrap.appendChild(input);
      return { wrap: wrap, input: input };
    }
    function selectOptions(select, rows, label) {
      select.textContent = '';
      rows.forEach(function (row) { var option = el('option', null, label(row)); option.value = row.id; select.appendChild(option); });
    }
    function act(path, method, body, message) {
      notice.textContent = tr('Saving…', 'در حال ذخیره…');
      return api(path, method, body).then(function () { notice.textContent = message; return load(); })
        .catch(function (error) { notice.textContent = error.message; });
    }
    function load() {
      return api('/ai-center/me/config').then(function (config) {
        choices.textContent = ''; accounts.textContent = ''; profileList.textContent = ''; forms.textContent = '';
        choices.appendChild(el('h3', null, tr('Choose the source for your next AI job', 'منبع اجرای بعدی هوش مصنوعی را انتخاب کنید')));
        var selected = config.selection && config.selection.policy_id;
        var options = [].concat(config.personal_profiles || [], config.shared_sources || []);
        if (!options.length) choices.appendChild(el('p', null, tr('No selectable profile is configured yet.', 'هنوز پروفایل قابل انتخابی تنظیم نشده است.')));
        options.forEach(function (profile) {
          var row = el('div', 'btn-group'), kind = profile.funding_source === 'personal' ?
            tr('Personal', 'شخصی') : profile.funding_source === 'central_free' ?
            tr('Central free', 'مرکزی رایگان') : tr('Central credit', 'اعتبار مرکزی');
          row.appendChild(el('strong', null, profile.name + ' · ' + kind + ' · ' + profile.speed_mode));
          if (selected === profile.id) row.appendChild(el('span', 'badge badge--success', tr('Selected', 'انتخاب‌شده')));
          else row.appendChild(button(tr('Use this source', 'استفاده از این منبع'), function () {
            act('/ai-center/me/selection', 'PUT', { policy_id: profile.id }, tr('Source selected.', 'منبع انتخاب شد.'));
          }));
          choices.appendChild(row);
        });
        var wallet = config.wallet || {};
        choices.appendChild(el('p', null, tr('Available central credit: ', 'اعتبار مرکزی موجود: ') +
          (wallet.available_cents == null ? '—' : money(wallet.available_cents, wallet.currency || 'USD'))));
        choices.appendChild(link(tr('Wallet and payments', 'کیف پول و پرداخت'), 'screen-payment'));

        accounts.appendChild(el('h3', null, tr('My provider accounts', 'حساب‌های شخصی سرویس‌ها')));
        var personalAccounts = config.accounts || [];
        if (!personalAccounts.length) accounts.appendChild(el('p', null, tr('No personal account yet.', 'هنوز حساب شخصی ثبت نشده است.')));
        personalAccounts.forEach(function (account) {
          var row = el('div', 'btn-group');
          row.appendChild(el('bdi', null, (account.provider_name || account.provider_id) + ' · ' + account.label +
            ' · ' + (account.credential_set ? tr('key stored', 'کلید ثبت‌شده') : tr('no key', 'بدون کلید'))));
          row.appendChild(button(tr('Test', 'آزمون اتصال'), function () {
            notice.textContent = tr('Checking connection…', 'در حال بررسی اتصال…');
            api('/ai-center/me/accounts/' + account.id + '/test', 'POST', {}).then(function (result) {
              notice.textContent = result.message || result.result || JSON.stringify(result); load();
            }).catch(function (error) { notice.textContent = error.message; });
          }));
          row.appendChild(button(account.enabled ? tr('Disable', 'غیرفعال') : tr('Enable', 'فعال'), function () {
            act('/ai-center/me/accounts/' + account.id, 'PATCH', { enabled: !account.enabled },
              tr('Account updated.', 'حساب به‌روز شد.'));
          }));
          var spend = field(tr('Monthly spend limit (USD)', 'سقف هزینهٔ ماهانه (دلار)'), 'number');
          spend.input.min = '0'; spend.input.step = '0.01';
          spend.input.value = account.spend_limit == null ? '' : account.spend_limit;
          var limitForm = el('form', 'live-toolbar'); limitForm.appendChild(spend.wrap);
          var saveLimit = el('button', 'btn', tr('Save limit', 'ثبت سقف')); saveLimit.type = 'submit'; limitForm.appendChild(saveLimit);
          limitForm.addEventListener('submit', function (event) {
            event.preventDefault(); if (!limitForm.reportValidity()) return;
            act('/ai-center/me/accounts/' + account.id, 'PATCH', {
              spend_limit: spend.input.value === '' ? null : Number(spend.input.value),
              spend_limit_currency: spend.input.value === '' ? null : 'USD'
            }, tr('Spend limit saved.', 'سقف هزینه ثبت شد.'));
          }); row.appendChild(limitForm);
          row.appendChild(button(tr('Change key', 'تغییر کلید'), function () {
            var secret = field(tr('New API key', 'کلید جدید API'), 'password', true);
            secret.input.minLength = 8; var form = el('form', 'live-toolbar');
            var save = el('button', 'btn', tr('Save key', 'ثبت کلید')); save.type = 'submit';
            form.appendChild(secret.wrap); form.appendChild(save); row.appendChild(form); secret.input.focus();
            form.addEventListener('submit', function (event) {
              event.preventDefault(); if (!form.reportValidity()) return; save.disabled = true;
              act('/ai-center/me/accounts/' + account.id + '/credential', 'PUT', { secret: secret.input.value },
                tr('Key updated.', 'کلید به‌روز شد.'));
              secret.input.value = '';
            });
          }));
          row.appendChild(button(tr('Delete', 'حذف'), function () {
            if (window.confirm(tr('Delete this provider account?', 'این حساب سرویس حذف شود؟')))
              act('/ai-center/me/accounts/' + account.id, 'DELETE', null, tr('Account deleted.', 'حساب حذف شد.'));
          }));
          accounts.appendChild(row);
        });

        profileList.appendChild(el('h3', null, tr('My personal profiles', 'پروفایل‌های شخصی من')));
        (config.personal_profiles || []).forEach(function (profile) {
          var card = el('div', 'card'); card.appendChild(el('h4', null, profile.name));
          var line = el('p', null, profile.mode + ' · ' + profile.speed_mode + ' · ' + profile.steps.length +
            tr(' steps', ' مرحله')); card.appendChild(line);
          function patchProfile(changes) {
            return act('/ai-center/me/profiles/' + profile.id, 'PATCH', changes,
              tr('Profile updated.', 'پروفایل به‌روز شد.'));
          }
          var settings = el('div', 'btn-group'), mode = el('select'), speed = el('select');
          ['manual_single', 'manual_chain', 'stage_manual', 'auto_pool', 'priority_pool', 'hybrid'].forEach(function (v) {
            var option = el('option', null, v); option.value = v; mode.appendChild(option);
          });
          ['fast', 'balanced', 'quality'].forEach(function (v) { var option = el('option', null, v); option.value = v; speed.appendChild(option); });
          mode.value = profile.mode; speed.value = profile.speed_mode;
          mode.setAttribute('aria-label', tr('Routing mode', 'حالت مسیریابی'));
          speed.setAttribute('aria-label', tr('Speed', 'سرعت'));
          settings.appendChild(mode); settings.appendChild(speed);
          var ceiling = field(tr('Cost ceiling per job (USD)', 'سقف هزینهٔ هر اجرا (دلار)'), 'number');
          ceiling.input.min = '0'; ceiling.input.step = '0.01';
          ceiling.input.value = profile.max_cost_per_job == null ? '' : profile.max_cost_per_job;
          settings.appendChild(ceiling.wrap);
          settings.appendChild(button(tr('Save settings', 'ثبت تنظیمات'), function () {
            if (!ceiling.input.checkValidity()) return;
            patchProfile(Object.assign({ mode: mode.value, speed_mode: speed.value },
              ceiling.input.value === '' ? { clear_max_cost: true } :
              { max_cost_per_job: Number(ceiling.input.value), currency: 'USD' }));
          })); card.appendChild(settings);
          (profile.steps || []).forEach(function (step, index) {
            var row = el('div', 'btn-group'), account = personalAccounts.find(function (x) { return x.id === step.account_id; });
            row.appendChild(el('bdi', null, (index + 1) + '. ' + (account ? account.label : step.account_id) + ' · ' + step.model));
            function stepsWithoutPosition() { return profile.steps.map(function (s) {
              return { account_id: s.account_id, model: s.model, stage: s.stage, required_capability: s.required_capability };
            }); }
            var up = button(tr('Up', 'بالا'), function () {
              var steps = stepsWithoutPosition(), temp = steps[index - 1]; steps[index - 1] = steps[index]; steps[index] = temp;
              patchProfile({ steps: steps });
            }); up.disabled = index === 0; row.appendChild(up);
            var down = button(tr('Down', 'پایین'), function () {
              var steps = stepsWithoutPosition(), temp = steps[index + 1]; steps[index + 1] = steps[index]; steps[index] = temp;
              patchProfile({ steps: steps });
            }); down.disabled = index === profile.steps.length - 1; row.appendChild(down);
            var remove = button(tr('Remove', 'حذف مرحله'), function () {
              if (profile.steps.length < 2) { notice.textContent = tr('A profile needs one step.', 'پروفایل باید دست‌کم یک مرحله داشته باشد.'); return; }
              var steps = stepsWithoutPosition(); steps.splice(index, 1); patchProfile({ steps: steps });
            }); row.appendChild(remove); card.appendChild(row);
          });
          if (personalAccounts.length) {
            var add = el('form', 'live-toolbar'), accountSelect = el('select'), model = field(tr('Model', 'مدل'), 'text', true);
            selectOptions(accountSelect, personalAccounts, function (x) { return (x.provider_name || '') + ' · ' + x.label; });
            accountSelect.setAttribute('aria-label', tr('Account for next step', 'حساب مرحلهٔ بعد'));
            model.input.maxLength = 160;
            var submit = el('button', 'btn', tr('Add step', 'افزودن مرحله')); submit.type = 'submit';
            add.appendChild(accountSelect); add.appendChild(model.wrap); add.appendChild(submit); card.appendChild(add);
            add.addEventListener('submit', function (event) {
              event.preventDefault(); if (!add.reportValidity()) return;
              var steps = profile.steps.map(function (s) {
                return { account_id: s.account_id, model: s.model, stage: s.stage, required_capability: s.required_capability };
              });
              steps.push({ account_id: accountSelect.value, model: model.input.value.trim() }); patchProfile({ steps: steps });
            });
          }
          card.appendChild(button(tr('Delete profile', 'حذف پروفایل'), function () {
            if (window.confirm(tr('Delete this unused profile?', 'این پروفایل بدون سابقه حذف شود؟')))
              act('/ai-center/me/profiles/' + profile.id, 'DELETE', null, tr('Profile deleted.', 'پروفایل حذف شد.'));
          }));
          profileList.appendChild(card);
        });

        var accountForm = el('form', 'live-toolbar'); accountForm.appendChild(el('h4', null, tr('Connect personal account', 'اتصال حساب شخصی')));
        var provider = el('select'); provider.setAttribute('aria-label', tr('Provider', 'سرویس'));
        selectOptions(provider, (config.providers || []).filter(function (x) { return x.adapter_implemented; }), function (x) { return x.name; });
        var label = field(tr('Account name', 'نام حساب'), 'text', true), key = field(tr('API key', 'کلید API'), 'password', true);
        label.input.maxLength = 120; key.input.minLength = 8;
        var addAccount = el('button', 'btn', tr('Connect account', 'اتصال حساب')); addAccount.type = 'submit';
        addAccount.disabled = !provider.options.length;
        accountForm.appendChild(provider); accountForm.appendChild(label.wrap); accountForm.appendChild(key.wrap); accountForm.appendChild(addAccount);
        accountForm.addEventListener('submit', function (event) {
          event.preventDefault(); if (!accountForm.reportValidity()) return; addAccount.disabled = true;
          act('/ai-center/me/accounts', 'POST', { provider_id: provider.value, label: label.input.value.trim(), secret: key.input.value },
            tr('Account connected.', 'حساب متصل شد.')).finally(function () { key.input.value = ''; addAccount.disabled = false; });
        }); forms.appendChild(accountForm);
        if (personalAccounts.length) {
          var profileForm = el('form', 'live-toolbar'); profileForm.appendChild(el('h4', null, tr('Create personal profile', 'ایجاد پروفایل شخصی')));
          var name = field(tr('Profile name', 'نام پروفایل'), 'text', true), account = el('select'), modelName = field(tr('First model', 'مدل نخست'), 'text', true);
          name.input.maxLength = 120; modelName.input.maxLength = 160;
          selectOptions(account, personalAccounts, function (x) { return (x.provider_name || '') + ' · ' + x.label; });
          account.setAttribute('aria-label', tr('First account', 'حساب نخست'));
          var create = el('button', 'btn', tr('Create profile', 'ایجاد پروفایل')); create.type = 'submit';
          profileForm.appendChild(name.wrap); profileForm.appendChild(account); profileForm.appendChild(modelName.wrap); profileForm.appendChild(create);
          profileForm.addEventListener('submit', function (event) {
            event.preventDefault(); if (!profileForm.reportValidity()) return; create.disabled = true;
            act('/ai-center/me/profiles', 'POST', { name: name.input.value.trim(), mode: 'manual_chain', speed_mode: 'balanced',
              steps: [{ account_id: account.value, model: modelName.input.value.trim() }] },
              tr('Profile created.', 'پروفایل ایجاد شد.')).finally(function () { create.disabled = false; });
          }); forms.appendChild(profileForm);
        }
        notice.textContent = tr('Choose a profile to route new work.', 'برای کار جدید یک پروفایل انتخاب کنید.');
      }).catch(function (error) { notice.textContent = error.message; });
    }
    load();
    window.addEventListener('hashchange', function () { if (location.hash === '#screen-ai-center') load(); });
  }
  function render(id) {
    if (!views[id]) return;
    if (id === 'screen-admin-overview') overview();
    if (id === 'screen-admin-billing') billing();
    if (id === 'screen-transactions') transactions();
    if (id === 'screen-analytics') demand();
    if (id === 'screen-inbox') inbox();
    if (id === 'screen-detail') sourceDetail();
    if (id === 'screen-provenance') provenance();
  }
  function connected() {
    knowledgeRefreshPanel();
    applyAdminNavigation();
    userProfilesPanel();
    Object.keys(titles).forEach(setup);
    setup('screen-payment');
    var payment = views['screen-payment'];
    if (payment) { payment.panel.appendChild(el('p', 'callout', tr('The wallet below is live. Top-ups are sandbox-only until a real payment provider is configured.',
      'کیف پول زیر زنده است. شارژ تا اتصال درگاه واقعی فقط آزمایشی است.'))); }
    render(location.hash.slice(1));
  }
  document.addEventListener('aiol:live', connected);
  window.addEventListener('hashchange', function () { if (window.AIOL_LIVE_STATE && window.AIOL_LIVE_STATE()) render(location.hash.slice(1)); });
  document.getElementById('pick-lang')?.addEventListener('change', function () { if (window.AIOL_LIVE_STATE && window.AIOL_LIVE_STATE()) {
    Object.keys(views).forEach(function (id) { views[id].screen.setAttribute('aria-label', (titles[id] || [id, id])[fa() ? 1 : 0]); });
    render(location.hash.slice(1));
  } });
  var loginForm = document.querySelector('#screen-login form[data-auth-step="email"]');
  if (loginForm) {
    var recovery = button(tr('Forgot your password?', 'گذرواژه را فراموش کرده‌اید؟'), function () {
      var email = document.getElementById('login-email');
      if (!email || !email.value.trim() || !email.checkValidity()) {
        recoveryStatus.textContent = tr('Enter your email first.', 'ابتدا ایمیل خود را وارد کنید.'); return;
      }
      var site = window.AIOL_SITE || {}, local = ['localhost', '127.0.0.1'].includes(location.hostname);
      var base = String(site.api || document.documentElement.getAttribute('data-core-url') ||
        (local ? 'http://localhost:8000' : '')).replace(/\/+$/, '');
      if (!base) { recoveryStatus.textContent = tr('The sign-in service is not configured.', 'سرویس ورود پیکربندی نشده است.'); return; }
      recovery.disabled = true; recoveryStatus.textContent = tr('Requesting…', 'در حال درخواست…');
      fetch(base + '/api/v1/auth/password-reset/request', { method: 'POST', cache: 'no-store',
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ email: email.value.trim() }) })
        .then(function (response) { return response.json().catch(function () { return {}; }).then(function (body) {
          if (!response.ok) throw new Error(body.detail || 'HTTP ' + response.status);
          recoveryStatus.textContent = tr('If this email has an account, a recovery link is on its way.',
            'اگر این ایمیل حساب داشته باشد، لینک بازیابی ارسال می‌شود.');
        }); }).catch(function (error) { recoveryStatus.textContent = error.message; })
        .finally(function () { recovery.disabled = false; });
    });
    recovery.type = 'button';
    var recoveryStatus = el('p', 'remaining-status'); recoveryStatus.setAttribute('role', 'status');
    loginForm.appendChild(recovery); loginForm.appendChild(recoveryStatus);
  }
  if (window.AIOL_LIVE_STATE && window.AIOL_LIVE_STATE()) connected();
})();


