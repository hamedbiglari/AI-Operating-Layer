(function () {
  'use strict';
  var screen = document.getElementById('screen-admin-billing');
  if (!screen) return;
  var oldPanel = document.getElementById('admin-platform-wallet-directory');
  if (oldPanel) oldPanel.hidden = true;

  function fa() { return (document.documentElement.lang || 'en').slice(0, 2) === 'fa'; }
  function tr(en, faText) { return fa() ? faText : en; }
  function el(tag, cls, value) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (value !== undefined) node.textContent = value;
    return node;
  }
  function live() { return window.AIOL_LIVE_STATE && window.AIOL_LIVE_STATE(); }
  function api(path, method, payload) {
    var session = live();
    if (!session) return Promise.reject(new Error(tr('Connect to Cloud Core as a platform administrator first.',
      'ابتدا به هستهٔ ابری با حساب مدیر اصلی متصل شوید.')));
    var options = { method: method || 'GET', headers: { Authorization: 'Bearer ' + session.token } };
    if (payload !== undefined) {
      options.headers['Content-Type'] = 'application/json';
      options.body = JSON.stringify(payload);
    }
    return fetch(String(session.base).replace(/\/+$/, '') + '/api/v1' + path, options).then(function (response) {
      return response.text().then(function (body) {
        var data = null;
        try { data = body ? JSON.parse(body) : null; } catch (_) { data = null; }
        if (!response.ok) {
          var detail = data && (data.detail || data.message);
          throw new Error(typeof detail === 'string' ? detail : 'HTTP ' + response.status);
        }
        return data;
      });
    });
  }
  function money(cents, currency) {
    var code = currency || 'USD';
    try { return new Intl.NumberFormat(undefined, { style: 'currency', currency: code }).format(Number(cents || 0) / 100); }
    catch (_) { return (Number(cents || 0) / 100).toFixed(2) + ' ' + code; }
  }
  function state(node, message, error) {
    node.textContent = message || '';
    node.classList.toggle('is-error', !!error);
    node.setAttribute('role', error ? 'alert' : 'status');
  }
  function button(label, cls) {
    var b = el('button', cls || 'btn btn--quiet', label);
    b.type = 'button';
    return b;
  }
  function field(labelText, type, placeholder) {
    var wrap = el('label', 'field');
    wrap.appendChild(el('span', 'field__label', labelText));
    var input = el(type === 'textarea' ? 'textarea' : 'input');
    if (type !== 'textarea') input.type = type || 'text';
    if (placeholder) input.placeholder = placeholder;
    wrap.appendChild(input);
    return { wrap: wrap, input: input };
  }
  function section(titleText, description) {
    var block = el('section', 'card live-panel');
    block.appendChild(el('h2', 'card__title', titleText));
    if (description) block.appendChild(el('p', 'live-note', description));
    return block;
  }

  var panel = section(
    tr('Per-user wallet accounts', 'کیف پول جداگانهٔ هر کاربر'),
    tr('Each user has an independent balance. Historical organization balances stay unallocated until an administrator assigns them.',
       'موجودی هر کاربر مستقل است. مانده‌های قدیمی سازمان تا زمان تخصیص مدیر، جدا نگهداری می‌شوند.')
  );
  panel.id = 'admin-per-user-wallets';
  var search = field(tr('Search users, organizations, email, or ID', 'جست‌وجوی کاربر، سازمان، ایمیل یا شناسه'), 'search');
  var loadWalletsButton = button(tr('Load wallet accounts', 'بارگذاری کیف پول‌ها'), 'btn btn--primary');
  var toolbar = el('div', 'live-toolbar');
  toolbar.appendChild(search.wrap);
  toolbar.appendChild(loadWalletsButton);
  panel.appendChild(toolbar);
  var walletStatus = el('p', 'live-state callout', tr('Load the directory when needed.', 'در صورت نیاز فهرست را بارگذاری کنید.'));
  var walletBody = el('div', 'live-body');
  panel.appendChild(walletStatus);
  panel.appendChild(walletBody);

  var ledgerPanel = section(tr('Selected wallet ledger', 'دفترکل کیف پول انتخاب‌شده'), '');
  ledgerPanel.id = 'admin-selected-wallet-ledger';
  ledgerPanel.hidden = true;
  var ledgerStatus = el('p', 'live-state callout');
  var ledgerBody = el('div', 'live-body');
  ledgerPanel.appendChild(ledgerStatus);
  ledgerPanel.appendChild(ledgerBody);

  var requestPanel = section(
    tr('Cross-organization finance requests', 'درخواست‌های مالی بین سازمان‌ها'),
    tr('Complete top-ups only after the external payment is verified. Payout references are recorded in the append-only ledger.',
       'شارژ را فقط پس از تأیید پرداخت بیرونی تکمیل کنید. شناسهٔ پرداخت/برداشت در دفترکل ثبت می‌شود.')
  );
  requestPanel.id = 'admin-platform-finance-requests';
  var requestControls = el('div', 'live-toolbar');
  var filterWrap = el('label', 'field');
  filterWrap.appendChild(el('span', 'field__label', tr('Status', 'وضعیت')));
  var statusFilter = el('select');
  [
    ['', tr('All statuses', 'همهٔ وضعیت‌ها')],
    ['pending', tr('Pending', 'در انتظار بررسی')],
    ['completed', tr('Completed', 'تکمیل‌شده')],
    ['rejected', tr('Rejected', 'ردشده')],
    ['cancelled', tr('Cancelled', 'لغوشده')]
  ].forEach(function (pair) {
    var option = el('option', null, pair[1]); option.value = pair[0];
    statusFilter.appendChild(option);
  });
  filterWrap.appendChild(statusFilter);
  requestControls.appendChild(filterWrap);
  var typeWrap = el('label', 'field');
  typeWrap.appendChild(el('span', 'field__label', tr('Request type', 'نوع درخواست')));
  var requestTypeFilter = el('select');
  [
    ['', tr('All request types', 'همهٔ انواع درخواست')],
    ['top_up', tr('Top-up', 'شارژ')],
    ['withdrawal', tr('Withdrawal', 'برداشت')],
    ['renewal', tr('Monthly renewal', 'تمدید ماهانه')]
  ].forEach(function (pair) {
    var option = el('option', null, pair[1]); option.value = pair[0];
    requestTypeFilter.appendChild(option);
  });
  typeWrap.appendChild(requestTypeFilter);
  requestControls.appendChild(typeWrap);
  var requestSearch = field(tr('Search request, organization, or user', 'جست‌وجوی درخواست، سازمان یا کاربر'), 'search');
  requestControls.appendChild(requestSearch.wrap);
  var loadRequestsButton = button(tr('Load finance requests', 'بارگذاری درخواست‌های مالی'), 'btn btn--primary');
  requestControls.appendChild(loadRequestsButton);
  requestPanel.appendChild(requestControls);
  var requestStatus = el('p', 'live-state callout', tr('Load requests when needed.', 'در صورت نیاز درخواست‌ها را بارگذاری کنید.'));
  var requestBody = el('div', 'live-body');
  requestPanel.appendChild(requestStatus);
  requestPanel.appendChild(requestBody);

  screen.appendChild(panel);
  screen.appendChild(ledgerPanel);
  screen.appendChild(requestPanel);

  function pager(container, page, loadFn, label) {
    if (!page || !page.total) return;
    var start = page.total ? page.offset + 1 : 0;
    var end = Math.min(page.offset + page.items.length, page.total);
    var nav = el('div', 'live-pager');
    nav.appendChild(el('span', null, start + '–' + end + ' / ' + page.total + ' ' + label));
    var prev = button(tr('Previous', 'قبلی'));
    var next = button(tr('Next', 'بعدی'));
    prev.disabled = page.offset <= 0;
    next.disabled = end >= page.total;
    prev.addEventListener('click', function () { loadFn(Math.max(0, page.offset - page.limit)); });
    next.addEventListener('click', function () { loadFn(page.offset + page.limit); });
    nav.appendChild(prev); nav.appendChild(next); container.appendChild(nav);
  }
  function table(headers) {
    var wrap = el('div', 'table-wrap'), tbl = el('table', 'table'), head = el('thead'), row = el('tr');
    headers.forEach(function (label) { var th = el('th', null, label); th.scope = 'col'; row.appendChild(th); });
    head.appendChild(row); tbl.appendChild(head);
    var body = el('tbody'); tbl.appendChild(body); wrap.appendChild(tbl);
    return { wrap: wrap, body: body };
  }
  function cell(row, label, value) {
    var td = el('td');
    td.setAttribute('data-label', label);
    td.appendChild(el('bdi', null, value === null || value === undefined ? '—' : String(value)));
    row.appendChild(td);
    return td;
  }
  var walletOffset = 0;
  var legacyOffset = 0;
  function requestWallets(offset, legacyPageOffset) {
    walletOffset = Math.max(0, Number(offset) || 0);
    if (legacyPageOffset !== undefined) legacyOffset = Math.max(0, Number(legacyPageOffset) || 0);
    var query = search.input.value.trim();
    var path = '/admin/billing/wallets?limit=20&offset=' + walletOffset + '&legacy_offset=' + legacyOffset;
    if (query) path += '&q=' + encodeURIComponent(query);
    state(walletStatus, tr('Loading user wallets…', 'در حال بارگذاری کیف پول کاربران…'));
    walletBody.textContent = '';
    api(path).then(function (page) {
      if (!page) throw new Error('Empty response');
      walletBody.textContent = '';
      if (!page.items || !page.items.length) {
        state(walletStatus, tr('No user accounts found.', 'حساب کاربری پیدا نشد.'));
      } else {
        state(walletStatus, tr('Loaded ' + page.items.length + ' user wallets.', 'کیف پول‌ها بارگذاری شدند.'));
        var t = table([
          tr('User', 'کاربر'), tr('Email', 'ایمیل'), tr('User ID', 'شناسه کاربر'),
          tr('Organization', 'سازمان'), tr('Available', 'قابل‌استفاده'),
          tr('Reserved', 'رزروشده'), tr('AI usage', 'مصرف هوش مصنوعی'),
          tr('Balance', 'موجودی'), tr('Ledger', 'دفترکل')
        ]);
        page.items.forEach(function (wallet) {
          var row = el('tr');
          cell(row, tr('User', 'کاربر'), wallet.user_name || wallet.user_id);
          cell(row, tr('Email', 'ایمیل'), wallet.email || '—');
          cell(row, tr('User ID', 'شناسه کاربر'), wallet.user_id);
          cell(row, tr('Organization', 'سازمان'), (wallet.organization_name || '') + ' · ' + (wallet.slug || ''));
          cell(row, tr('Available', 'قابل‌استفاده'), money(wallet.available_cents, wallet.currency));
          cell(row, tr('Reserved', 'رزروشده'), money(wallet.reserved_cents, wallet.currency));
          cell(row, tr('AI usage', 'مصرف هوش مصنوعی'), money(wallet.consumed_cents, wallet.currency));
          cell(row, tr('Balance', 'موجودی'), money(wallet.balance_cents, wallet.currency));
          var action = el('td'); action.setAttribute('data-label', tr('Ledger', 'دفترکل'));
          var view = button(tr('View', 'مشاهده'));
          view.disabled = !wallet.wallet_id;
          view.addEventListener('click', function () { requestLedger(wallet); });
          action.appendChild(view); row.appendChild(action);
          t.body.appendChild(row);
        });
        walletBody.appendChild(t.wrap);
        pager(walletBody, page, function (nextOffset) {
          requestWallets(nextOffset, legacyOffset);
        }, tr('users', 'کاربر'));
      }
      renderLegacy(page);
    }).catch(function (error) {
      state(walletStatus, tr('Could not load wallets: ', 'بارگذاری کیف پول‌ها ناموفق بود: ') + error.message, true);
    });
  }
  function renderLegacy(page) {
    var old = walletBody.querySelector('[data-legacy-wallets]');
    if (old) old.remove();
    var records = page.legacy_wallets || [];
    if (!records.length) return;
    var block = el('section', 'live-subpanel'); block.dataset.legacyWallets = 'true';
    block.appendChild(el('h3', 'card__title', tr('Unallocated legacy balances', 'مانده‌های قدیمیِ تخصیص‌نیافته')));
    block.appendChild(el('p', 'live-note', tr('These balances were not assigned automatically. Select one active user in the same organization for each transfer.',
      'این مانده‌ها خودکار به کسی منتقل نشده‌اند. برای انتقال، یک کاربر فعال از همان سازمان انتخاب کنید.')));
    records.forEach(function (legacy) {
      var card = el('article', 'card');
      card.appendChild(el('h4', 'card__title', (legacy.organization_name || '') + ' · ' + legacy.organization_id));
      card.appendChild(el('p', 'live-note', tr('Available legacy balance: ', 'ماندهٔ قدیمی قابل‌تخصیص: ') + money(legacy.available_cents, legacy.currency)));
      var userQuery = field(tr('Find target user by email or ID', 'کاربر مقصد را با ایمیل یا شناسه پیدا کنید'), 'search');
      var find = button(tr('Find user', 'جست‌وجوی کاربر'));
      var results = el('div', 'live-user-results');
      var selected = el('p', 'live-note', tr('No user selected.', 'کاربری انتخاب نشده است.'));
      var targetUserId = null;
      find.addEventListener('click', function () {
        var q = userQuery.input.value.trim();
        if (!q) { selected.textContent = tr('Enter a user email or ID.', 'ایمیل یا شناسهٔ کاربر را وارد کنید.'); return; }
        results.textContent = '';
        api('/admin/users?q=' + encodeURIComponent(q) + '&organization_id=' + encodeURIComponent(legacy.organization_id) + '&status=active&limit=10&offset=0').then(function (users) {
          var matches = (users.items || []).filter(function (u) { return u.organization_id === legacy.organization_id; });
          if (!matches.length) { selected.textContent = tr('No active user in this organization matched.', 'کاربر فعالی در این سازمان پیدا نشد.'); return; }
          matches.forEach(function (u) {
            var choose = button((u.name || '') + ' · ' + (u.email || '') + ' · ' + u.id);
            choose.addEventListener('click', function () {
              targetUserId = u.id;
              selected.textContent = tr('Selected: ', 'انتخاب شد: ') + (u.name || '') + ' · ' + (u.email || '') + ' · ' + u.id;
            });
            results.appendChild(choose);
          });
        }).catch(function (error) { selected.textContent = error.message; });
      });
      var amount = field(tr('Amount (' + legacy.currency + ')', 'مبلغ (' + legacy.currency + ')'), 'number');
      amount.input.min = '0.01'; amount.input.step = '0.01'; amount.input.inputMode = 'decimal';
      var note = field(tr('Reason for allocation', 'دلیل تخصیص'), 'textarea');
      note.input.value = tr('Verified ownership of the historical balance.', 'مالکیت ماندهٔ قدیمی بررسی و تأیید شد.');
      var allocate = button(tr('Allocate to selected user', 'تخصیص به کاربر انتخاب‌شده'), 'btn btn--primary');
      var statusLine = el('p', 'live-state callout');
      var allocationKey = '';
      allocate.addEventListener('click', function () {
        var cents = Math.round(Number(amount.input.value) * 100);
        if (!targetUserId || !Number.isSafeInteger(cents) || cents <= 0 || note.input.value.trim().length < 8) {
          state(statusLine, tr('Select a user, enter a valid amount, and provide a reason.', 'کاربر، مبلغ معتبر و دلیل تخصیص را وارد کنید.'), true);
          return;
        }
        if (!window.confirm(tr('Transfer this amount from the legacy balance to the selected user wallet?', 'این مبلغ از ماندهٔ قدیمی به کیف پول کاربر انتخاب‌شده منتقل شود؟'))) return;
        if (!allocationKey) allocationKey = 'legacy-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2);
        allocate.disabled = true;
        api('/admin/billing/legacy-wallets/' + encodeURIComponent(legacy.wallet_id) + '/allocations', 'POST', {
          user_id: targetUserId, amount_cents: cents, idempotency_key: allocationKey, note: note.input.value.trim()
        }).then(function () {
          allocationKey = '';
          state(statusLine, tr('Balance allocated and recorded in both ledgers.', 'مانده تخصیص یافت و در هر دو دفترکل ثبت شد.'));
          amount.input.value = '';
          requestWallets(0, 0);
        }).catch(function (error) {
          state(statusLine, tr('Allocation failed: ', 'تخصیص ناموفق بود: ') + error.message, true);
        }).then(function () { allocate.disabled = false; });
      });
      card.appendChild(userQuery.wrap);
      card.appendChild(find);
      card.appendChild(results);
      card.appendChild(selected);
      card.appendChild(amount.wrap);
      card.appendChild(note.wrap);
      card.appendChild(allocate);
      card.appendChild(statusLine);
      block.appendChild(card);
    });
    var legacyPage = {
      items: records, total: Number(page.legacy_total || 0),
      limit: Number(page.legacy_limit || page.limit || 20),
      offset: Number(page.legacy_offset || 0)
    };
    pager(block, legacyPage, function (nextOffset) {
      requestWallets(walletOffset, nextOffset);
    }, tr('legacy wallets', 'کیف پول‌های قدیمی'));
    walletBody.appendChild(block);
  }
  function requestLedger(wallet) {
    ledgerPanel.hidden = false;
    ledgerBody.textContent = '';
    state(ledgerStatus, tr('Loading ledger…', 'در حال بارگذاری دفترکل…'));
    api('/admin/billing/organizations/' + encodeURIComponent(wallet.organization_id) + '/ledger?wallet_id=' +
        encodeURIComponent(wallet.wallet_id) + '&limit=50&offset=0')
      .then(function (page) {
        if (!page.items || !page.items.length) { state(ledgerStatus, tr('No ledger entries.', 'تراکنشی در دفترکل نیست.')); return; }
        state(ledgerStatus, (wallet.user_name || wallet.email || wallet.user_id) + ' · ' + wallet.organization_name);
        var t = table([tr('Date', 'تاریخ'), tr('Type', 'نوع'), tr('Amount', 'مبلغ'),
          tr('Reference', 'شناسهٔ مرجع'), tr('Note', 'یادداشت')]);
        page.items.forEach(function (entry) {
          var row = el('tr');
          cell(row, tr('Date', 'تاریخ'), new Date(entry.created_at).toLocaleString());
          cell(row, tr('Type', 'نوع'), entry.entry_type);
          cell(row, tr('Amount', 'مبلغ'), money(entry.amount_cents, wallet.currency));
          cell(row, tr('Reference', 'شناسهٔ مرجع'), entry.reference || entry.id);
          cell(row, tr('Note', 'یادداشت'), entry.note || '—');
          t.body.appendChild(row);
        });
        ledgerBody.appendChild(t.wrap);
      }).catch(function (error) { state(ledgerStatus, tr('Could not load ledger: ', 'بارگذاری دفترکل ناموفق بود: ') + error.message, true); });
  }
  function requestFinance(offset) {
    var filter = statusFilter.value;
    var requestType = requestTypeFilter.value;
    var query = requestSearch.input.value.trim();
    var path = '/admin/billing/finance-requests?limit=20&offset=' + (offset || 0);
    if (filter) path += '&status=' + encodeURIComponent(filter);
    if (requestType) path += '&request_type=' + encodeURIComponent(requestType);
    if (query) path += '&q=' + encodeURIComponent(query);
    requestBody.textContent = '';
    state(requestStatus, tr('Loading finance requests…', 'در حال بارگذاری درخواست‌های مالی…'));
    api(path).then(function (page) {
      requestBody.textContent = '';
      if (!page.items || !page.items.length) {
        state(requestStatus, tr('No matching finance requests.', 'درخواستی مطابق جست‌وجو پیدا نشد.'));
        return;
      }
      state(requestStatus, tr('Loaded ' + page.items.length + ' requests.', page.items.length + ' درخواست بارگذاری شد.'));
      page.items.forEach(function (request) {
        var card = el('article', 'card');
        var kind = request.request_type === 'top_up' ? tr('Top-up', 'شارژ') :
          request.request_type === 'withdrawal' ? tr('Withdrawal', 'برداشت') : tr('Monthly renewal', 'تمدید ماهانه');
        var statusText = ({pending:tr('Pending','در انتظار بررسی'),completed:tr('Completed','تکمیل‌شده'),
          rejected:tr('Rejected','ردشده'),cancelled:tr('Cancelled','لغوشده')})[request.status] || request.status;
        card.appendChild(el('h3', 'card__title', kind + ' · ' + request.public_reference + ' · ' + statusText));
        card.appendChild(el('p', 'live-note', (request.organization_name || '') + ' · ' + request.organization_id));
        card.appendChild(el('p', null, (request.requester_email || '—') + ' · ' +
          money(request.amount_cents, request.currency) + (request.billing_period ? ' · ' + request.billing_period : '')));
        if (request.customer_note) card.appendChild(el('p', 'live-note', request.customer_note));
        if (request.processing_note) card.appendChild(el('p', 'live-note', request.processing_note));
        if (request.status === 'pending') {
          var external = field(tr('Verified external reference (required to complete)', 'شناسهٔ پرداخت تأییدشده (برای تکمیل لازم است)'), 'text');
          var reviewNote = field(tr('Review note', 'یادداشت بررسی'), 'textarea');
          var complete = button(tr('Complete and reconcile', 'تکمیل و ثبت مالی'), 'btn btn--primary');
          var reject = button(tr('Reject request', 'رد درخواست'), 'btn btn--quiet');
          var feedback = el('p', 'live-state callout');
          function review(action) {
            if (action === 'complete' && !external.input.value.trim()) {
              state(feedback, tr('Enter the verified payment or payout reference first.', 'ابتدا شناسهٔ پرداخت یا برداشت تأییدشده را وارد کنید.'), true);
              return;
            }
            if (!window.confirm(action === 'complete'
              ? tr('Record this verified finance outcome in the wallet ledger?', 'نتیجهٔ مالی تأییدشده در دفترکل ثبت شود؟')
              : tr('Reject this request and release any held withdrawal balance?', 'درخواست رد شود و مبلغ رزروشدهٔ برداشت آزاد شود؟'))) return;
            complete.disabled = reject.disabled = true;
            api('/admin/billing/finance-requests/' + encodeURIComponent(request.id) + '/review', 'POST', {
              action: action, external_reference: external.input.value.trim() || null,
              note: reviewNote.input.value.trim() || null
            }).then(function () {
              state(feedback, tr('Request reviewed and ledger updated.', 'درخواست بررسی و دفترکل به‌روزرسانی شد.'));
              requestFinance(0);
              requestWallets(0, 0);
            }).catch(function (error) {
              state(feedback, tr('Review failed: ', 'بررسی ناموفق بود: ') + error.message, true);
            }).then(function () { complete.disabled = reject.disabled = false; });
          }
          complete.addEventListener('click', function () { review('complete'); });
          reject.addEventListener('click', function () { review('reject'); });
          card.appendChild(external.wrap);
          card.appendChild(reviewNote.wrap);
          card.appendChild(complete);
          card.appendChild(reject);
          card.appendChild(feedback);
        }
        requestBody.appendChild(card);
      });
      pager(requestBody, page, requestFinance, tr('requests', 'درخواست'));
    }).catch(function (error) {
      state(requestStatus, tr('Could not load finance requests: ', 'بارگذاری درخواست‌های مالی ناموفق بود: ') + error.message, true);
    });
  }

  loadWalletsButton.addEventListener('click', function () { requestWallets(0, 0); });
  search.input.addEventListener('keydown', function (event) {
    if (event.key === 'Enter') { event.preventDefault(); requestWallets(0, 0); }
  });
  loadRequestsButton.addEventListener('click', function () { requestFinance(0); });
  statusFilter.addEventListener('change', function () { requestFinance(0); });
  requestTypeFilter.addEventListener('change', function () { requestFinance(0); });
  requestSearch.input.addEventListener('keydown', function (event) {
    if (event.key === 'Enter') { event.preventDefault(); requestFinance(0); }
  });
  document.addEventListener('aiol:live', function () {
    state(walletStatus, tr('Connected. Load wallet accounts when needed.', 'متصل شد. در صورت نیاز کیف پول‌ها را بارگذاری کنید.'));
    state(requestStatus, tr('Connected. Load finance requests when needed.', 'متصل شد. در صورت نیاز درخواست‌ها را بارگذاری کنید.'));
  });
})();
