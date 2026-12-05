/* Live replacements for the remaining finance, platform and demand design fixtures.
   Every number below comes from Cloud Core. No sample values survive a live connection. */
(function () {
  'use strict';
  var titles = {
    'screen-admin-overview': ['Platform overview', 'نمای کلی مدیر اصلی'],
    'screen-admin-billing': ['Wallets across organizations', 'کیف پول حساب‌ها'],
    'screen-transactions': ['Transactions', 'تراکنش‌ها'],
    'screen-analytics': ['Demand intelligence', 'تحلیل تقاضا'],
    'screen-inbox': ['Inbox unavailable', 'صندوق پیام در دسترس نیست'],
    'screen-payment': ['Wallet', 'کیف پول']
  };
  var views = {}, offsets = { ledger: 0, payments: 0, billing: 0, demand: 0, activity: 0 };
  var search = '', serial = 0, billingNotice = '';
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
          ((body.error && body.error.message) || body.detail || 'HTTP ' + response.status));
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
      table(box, [tr('Date', 'تاریخ'), tr('Entry', 'نوع'), tr('Amount (cents)', 'مبلغ (سنت)'), tr('Reference', 'ارجاع')],
        data.items, [function (x) { return date(x.created_at); }, function (x) { return x.entry_type; },
          function (x) { return x.amount_cents; }, function (x) { return x.reference; }]);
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
    Promise.all([api('/demand/signals?limit=20&offset=' + offsets.demand), api('/demand/connections')]).then(function (r) {
      if (ticket !== serial) return;
      note(id, tr('Recorded demand signals only; unknown traffic is not estimated.', 'فقط سیگنال‌های ثبت‌شده نمایش داده می‌شوند؛ ترافیک نامعلوم تخمین زده نمی‌شود.'));
      panel.appendChild(el('h2', null, tr('Connections', 'اتصال‌ها')));
      table(panel, [tr('Source', 'منبع'), tr('Status', 'وضعیت')], r[1],
        [function (x) { return x.source_type || x.source || x.name; }, function (x) { return x.status; }]);
      panel.appendChild(el('h2', null, tr('Search demand', 'تقاضای جست‌وجو')));
      table(panel, [tr('Query', 'عبارت'), tr('Source', 'منبع'), tr('Impressions', 'نمایش'), tr('Clicks', 'کلیک'), tr('Searches', 'جست‌وجو'), tr('Status', 'وضعیت')], r[0].items,
        [function (x) { return x.query_text; }, function (x) { return x.source_type; }, function (x) { return x.impressions; },
          function (x) { return x.clicks; }, function (x) { return x.searches; }, function (x) { return x.status; }]);
      pager(panel, r[0].total, 'demand', demand);
    }).catch(function (error) { fail(id, error); });
  }
  document.addEventListener('aiol:admin-user-selected', function (event) {
    var selected = document.querySelector('#admin-owner-workspace .admin-owner__selected');
    var userId = event.detail && event.detail.id;
    if (!selected || !userId) return;
    offsets.activity = 0;
    var section = el('section', 'admin-owner__section');
    section.appendChild(el('h3', null, tr('Account and sign-in activity', 'فعالیت حساب و ورودها')));
    selected.appendChild(section);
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
        }).catch(function (error) {
          message.textContent = error.message;
          section.appendChild(button(tr('Retry', 'تلاش دوباره'), load));
        });
    }
    load();
  });
  function render(id) {
    if (!views[id]) return;
    if (id === 'screen-admin-overview') overview();
    if (id === 'screen-admin-billing') billing();
    if (id === 'screen-transactions') transactions();
    if (id === 'screen-analytics') demand();
  }
  function connected() {
    Object.keys(titles).forEach(setup);
    setup('screen-payment');
    var payment = views['screen-payment'];
    if (payment) { payment.panel.appendChild(el('p', 'callout', tr('The wallet below is live. Top-ups are sandbox-only until a real payment provider is configured.',
      'کیف پول زیر زنده است. شارژ تا اتصال درگاه واقعی فقط آزمایشی است.'))); }
    var inbox = views['screen-inbox'];
    if (inbox) inbox.status.textContent = tr('Support messaging is not available in Cloud Core. No sample messages are shown.',
      'سامانهٔ پیام پشتیبانی در Cloud Core وجود ندارد؛ پیام نمونه نمایش داده نمی‌شود.');
    render(location.hash.slice(1));
  }
  document.addEventListener('aiol:live', connected);
  window.addEventListener('hashchange', function () { if (window.AIOL_LIVE_STATE && window.AIOL_LIVE_STATE()) render(location.hash.slice(1)); });
  document.getElementById('pick-lang')?.addEventListener('change', function () { if (window.AIOL_LIVE_STATE && window.AIOL_LIVE_STATE()) {
    Object.keys(views).forEach(function (id) { views[id].screen.setAttribute('aria-label', (titles[id] || [id, id])[fa() ? 1 : 0]); });
    render(location.hash.slice(1));
  } });
  if (window.AIOL_LIVE_STATE && window.AIOL_LIVE_STATE()) connected();
})();

