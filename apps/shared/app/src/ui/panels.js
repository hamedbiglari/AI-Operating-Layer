// Settings, Usage, Language, Get apps and Upgrade, as native <dialog>s (focus trap, Esc to close, inert page).
// Every value shown is read from AI Core when the dialog opens; nothing is computed or assumed locally.
import { h, clear } from './dom.js';
import { icon } from './icons.js';
import { DeviceStatus } from '../core/device.js';

function dialogShell(title, t) {
  const body = h('div', { class: 'dlg__body' });
  const dlg = h('dialog', { 'aria-labelledby': 'dlg-title' },
    h('div', { class: 'dlg__head' }, h('h2', { id: 'dlg-title', text: title }),
      h('button', { class: 'btn btn--ghost icon-btn', type: 'button', 'aria-label': t('common.close'),
                    onclick: () => dlg.close() }, icon('action-close'))),
    body);
  dlg.addEventListener('close', () => dlg.remove());
  document.body.append(dlg);
  dlg.showModal();
  return { dlg, body };
}

function loading(t) { return h('p', { class: 'muted', role: 'status', text: t('common.loading') }); }

export function openSavedKnowledge({ t, store }) {
  const { dlg, body } = dialogShell(t('knowledge.title'), t);
  const list = h('div', {});
  const notice = h('p', { class: 'muted', role: 'status' });
  const more = h('button', { class: 'btn btn--ghost', type: 'button', onclick: load }, t('knowledge.more'));
  body.append(list, notice, more);
  const limit = 20;
  let offset = 0;

  async function load() {
    more.disabled = true;
    notice.textContent = t('common.loading');
    try {
      const page = await store.listSavedKnowledge(offset, limit);
      if (!dlg.open) return;
      for (const item of page.items) {
        const citations = item.citations.map((citation) => {
          const { title, doi, pmid, isbn } = citation.bibliographic;
          const details = [title, doi && `DOI ${doi}`, pmid && `PMID ${pmid}`, isbn && `ISBN ${isbn}`]
            .filter(Boolean).join(' · ');
          return h('li', { dir: 'auto', text: [`[${citation.ordinal}]`, details,
            citation.source_state === 'unavailable' ? t('knowledge.source_unavailable') : '',
          ].filter(Boolean).join(' ') });
        });
        list.append(h('article', { class: 'section' },
          h('div', { class: 'msg__body', dir: 'auto', text: item.text }),
          item.limitation ? h('p', { class: 'limitation', dir: 'auto', text: item.limitation }) : null,
          citations.length ? h('ul', { class: 'cites' }, citations) : null));
      }
      offset += page.items.length;
      more.textContent = t('knowledge.more');
      more.hidden = !page.items.length || offset >= page.total;
      notice.textContent = offset ? '' : t('knowledge.empty');
    } catch (error) {
      if (!dlg.open) return;
      notice.textContent = error.message;
      more.textContent = t('chat.retry');
    } finally {
      more.disabled = false;
    }
  }

  load();
}

export function openKnowledgeSharing(ctx) {
  const { t, http } = ctx;
  const { dlg, body } = dialogShell(t('sharing.title'), t);
  const topic = h('select', { 'aria-label': t('sharing.topic'), disabled: true });
  const email = h('input', { type: 'email', autocomplete: 'email', required: true,
    placeholder: t('sharing.email'), 'aria-label': t('sharing.email') });
  const grant = h('button', { class: 'btn btn--primary', type: 'button', disabled: true }, t('sharing.grant'));
  const status = h('p', { class: 'subtle', role: 'status', 'aria-live': 'polite' });
  const shares = h('div', {});
  const incoming = h('div', {});
  body.append(
    h('p', { class: 'subtle', text: t('sharing.explain') }),
    h('label', {}, t('sharing.topic'), topic),
    h('label', {}, t('sharing.email'), email),
    h('div', { class: 'row' }, grant), status,
    h('section', { class: 'section' }, h('h3', { text: t('sharing.active') }), shares),
    h('section', { class: 'section' }, h('h3', { text: t('sharing.incoming') }), incoming),
  );

  async function loadShares() {
    clear(shares);
    if (!topic.value) return;
    try {
      const rows = await http.get(`/knowledge/${encodeURIComponent(topic.value)}/shares`);
      if (!dlg.open) return;
      if (!rows.length) shares.append(h('p', { class: 'muted', text: t('sharing.none') }));
      for (const row of rows) {
        const revoke = h('button', { class: 'btn btn--ghost btn--danger', type: 'button',
          disabled: !row.active, onclick: async () => {
            revoke.disabled = true;
            try {
              await http.del(`/knowledge/${encodeURIComponent(topic.value)}/shares/${encodeURIComponent(row.id)}`);
              status.textContent = t('sharing.revoked');
              await loadShares();
            } catch (error) { revoke.disabled = false; status.textContent = error.message; }
          } }, row.active ? t('sharing.revoke') : t('sharing.revoked'));
        shares.append(h('div', { class: 'row section' },
          h('span', { dir: 'auto', text: `${row.recipient_name} · ${row.recipient_email}` }), revoke));
      }
    } catch (error) { if (dlg.open) status.textContent = error.message; }
  }

  topic.addEventListener('change', loadShares);
  grant.addEventListener('click', async () => {
    if (!topic.value || !email.value.trim()) return;
    grant.disabled = true;
    status.textContent = t('sharing.saving');
    try {
      await http.post(`/knowledge/${encodeURIComponent(topic.value)}/shares`,
        { recipient_email: email.value.trim() });
      email.value = '';
      status.textContent = t('sharing.granted');
      await loadShares();
    } catch (error) { status.textContent = error.message; }
    finally { grant.disabled = !topic.value; }
  });

  async function loadTopics(offset = 0) {
    try {
      const page = await http.get(`/knowledge?limit=100&offset=${offset}`);
      if (!dlg.open) return;
      for (const item of page.items) {
        const option = h('option', { value: item.id, text: item.canonical_name });
        topic.append(option);
      }
      topic.disabled = !page.items.length;
      grant.disabled = !page.items.length;
      if (!page.items.length) status.textContent = t('sharing.no_topics');
      else if (!topic.value) { topic.selectedIndex = 0; await loadShares(); }
      if (offset + page.items.length < page.total) {
        const more = h('button', { class: 'btn btn--ghost', type: 'button', text: t('sharing.more'),
          onclick: async () => { more.disabled = true; more.remove(); await loadTopics(offset + page.items.length); } });
        topic.after(more);
      }
    } catch (error) { status.textContent = error.message; }
  }

  http.get('/knowledge/shared-with-me').then((rows) => {
    if (!dlg.open) return;
    clear(incoming);
    if (!rows.length) incoming.append(h('p', { class: 'muted', text: t('sharing.none_incoming') }));
    for (const row of rows) incoming.append(h('p', { class: 'subtle', dir: 'auto',
      text: `${row.canonical_name} · ${t('sharing.shared_by', { name: row.owner_name })}` }));
  }).catch((error) => { if (dlg.open) incoming.append(h('p', { class: 'error-text', text: error.message })); });
  loadTopics();
}

export async function openUsage(ctx) {
  const { t, http, i18n } = ctx;
  const { body } = dialogShell(t('usage.title'), t);
  body.append(loading(t));
  try {
    const [usage, cfg] = await Promise.all([http.get('/billing/usage'), http.get('/chat/config')]);
    clear(body);
    body.append(h('p', { class: 'subtle', text: t('usage.as_of', { time: i18n.dateTime(usage.as_of) }) }));
    const chat = h('section', { class: 'section' }, h('h3', { text: t('usage.chat_today') }));
    if (cfg.messages_per_user_per_day == null) chat.append(h('p', { class: 'muted', text: t('usage.unlimited') }));
    else {
      const pct = Math.min(1, cfg.messages_used_today / Math.max(1, cfg.messages_per_user_per_day));
      chat.append(h('p', { text: t('chat.limit', { used: cfg.messages_used_today, limit: cfg.messages_per_user_per_day }) }),
        h('div', { class: 'meter', role: 'meter', 'aria-valuemin': 0, 'aria-valuemax': cfg.messages_per_user_per_day,
                   'aria-valuenow': cfg.messages_used_today, dataset: { state: pct >= 1 ? 'exceeded' : 'ok' } },
          h('span', { style: `inline-size:${Math.round(pct * 100)}%` })));
    }
    body.append(chat);
    const financials = usage.financials || {};
    const finance = h('section', { class: 'section', dataset: { quota: 'financials' } },
      h('h3', { text: t('usage.costs') }),
      h('p', { class: 'subtle', text: t('ai_profile.central_credit_note') }));
    const costRows = financials.provider_costs_by_currency || [];
    if (costRows.length) {
      for (const row of costRows) finance.append(h('p', { class: 'muted', dir: 'auto', text: t('usage.provider_cost', {
        amount: i18n.number(row.amount), currency: row.currency || '',
      }) }));
    } else {
      finance.append(h('p', { class: 'muted', text: t('usage.cost_unavailable') }));
    }
    finance.append(
      h('p', { class: 'muted', text: t('usage.credit_charged', { amount:
        `${i18n.number(Number(financials.central_credit_charged_cents || 0) / 100)} ${financials.currency || ''}`.trim() }) }),
      h('p', { class: 'muted', text: t('usage.credit_held', { amount:
        `${i18n.number(Number(financials.central_credit_held_cents || 0) / 100)} ${financials.currency || ''}`.trim() }) }),
      h('p', { class: 'subtle', text: t('usage.requests_without_cost', {
        n: i18n.number(financials.requests_without_provider_cost || 0),
      }) }));
    if (financials.payment_provider?.status === 'BLOCKED_EXTERNAL_DEPENDENCY') {
      finance.append(h('p', { class: 'muted', text: t('ai_profile.wallet_unavailable') }));
    }
    body.append(finance);
    for (const q of usage.quotas) {
      const s = h('section', { class: 'section', dataset: { quota: q.key } },
        h('div', { class: 'row' }, h('h3', { text: q.label }),
          h('span', { class: 'pill', dataset: { tone: q.state === 'exceeded' ? 'danger' : q.state === 'warning' ? 'warning'
                                                       : q.state === 'ok' ? 'success' : 'unknown' } },
            t(`usage.state.${q.state}`))));
      if (q.percent != null) {
        s.append(h('div', { class: 'meter', dataset: { state: q.state }, role: 'meter', 'aria-valuemin': 0,
                            'aria-valuemax': 100, 'aria-valuenow': Math.round(Math.min(q.percent, 1) * 100) },
          h('span', { style: `inline-size:${Math.round(Math.min(q.percent, 1) * 100)}%` })));
      }
      if (q.used != null && q.limit != null) s.append(h('p', { class: 'muted', text: `${i18n.number(q.used)} / ${i18n.number(q.limit)} ${q.unit}` }));
      if (q.detail) s.append(h('p', { class: 'subtle', dir: 'auto', text: q.detail }));
      if (q.resets_at) s.append(h('p', { class: 'subtle', text: t('usage.resets', { time: i18n.dateTime(q.resets_at) }) }));
      body.append(s);
    }
    body.append(h('p', { class: 'subtle', text: t('usage.tokens', { n: usage.tokens.requests }) }),
                h('p', { class: 'subtle', text: t('usage.no_plan') }));
  } catch (err) {
    clear(body);
    body.append(h('p', { class: 'error-text', role: 'alert', text: err.message }));
  }
}

async function appendAiProfiles(ctx, body) {
  const { t, http, i18n, toast } = ctx;
  const section = h('section', { class: 'section', id: 'ai-profiles-section' });
  body.append(section);

  const modeOptions = ['manual_single', 'manual_chain', 'priority_pool', 'auto_pool'];
  const speedOptions = ['balanced', 'fast', 'quality'];
  const optionSelect = (values, key) => h('select', { 'aria-label': t(key) },
    ...values.map((value) => h('option', { value, text: t(`${key}.${value}`) })));
  const formatMoney = (cents, currency) => `${i18n.number(Number(cents || 0) / 100)} ${currency || ''}`.trim();
  const reasonText = (reason) => {
    const key = ({
      RATE_LIMIT: 'ai.switch_reason.rate_limit', QUOTA_EXHAUSTED: 'ai.switch_reason.quota',
      AUTHENTICATION_FAILED: 'ai.switch_reason.auth', PROVIDER_UNAVAILABLE: 'ai.switch_reason.unavailable',
      PROVIDER_TIMEOUT: 'ai.switch_reason.timeout', PROVIDER_INTERNAL_ERROR: 'ai.switch_reason.provider_error',
      SPEND_LIMIT: 'ai.switch_reason.spend_limit', SPEND_PRICE_UNKNOWN: 'ai.switch_reason.spend_price_unknown',
      SPEND_CURRENCY_MISMATCH: 'ai.switch_reason.spend_currency_mismatch',
      CREDIT_PRICE_UNKNOWN: 'ai.switch_reason.price_unknown', CREDIT_CURRENCY_MISMATCH: 'ai.switch_reason.currency',
      INSUFFICIENT_CREDIT: 'ai.switch_reason.credit',
      CONTEXT_OVERFLOW: 'ai.switch_reason.context_overflow',
      OUTPUT_EXCEEDS_MODEL_LIMIT: 'ai.switch_reason.output_limit',
    })[reason];
    return key ? t(key) : reason;
  };
  const sourceKind = (source) => ['personal', 'central_free', 'central_credit'].includes(source) ? source : 'workspace';

  async function load({ historyRefresh = false } = {}) {
    clear(section);
    section.append(h('h3', { text: t('ai_profile.title') }),
      h('p', { class: 'subtle', text: t('ai_profile.explain') }),
      h('p', { class: 'subtle', role: 'status', 'aria-live': 'polite', id: 'ai-profile-status' }));
    const status = section.querySelector('#ai-profile-status');
    let config;
    let executions;
    try {
      const executionsRequest = historyRefresh
        ? http.post('/ai-center/me/executions/refresh', {}, { retries: 0 })
          .then(() => http.get('/ai-center/me/executions?limit=20'))
        : http.get('/ai-center/me/executions?limit=20');
      [config, executions] = await Promise.all([
        http.get('/ai-center/me/config'), executionsRequest,
      ]);
    } catch (error) {
      status.textContent = error.message;
      status.className = 'error-text';
      return;
    }

    const sourceSelect = h('select', { id: 'ai-source-selection', 'aria-label': t('ai_profile.active_source') },
      h('option', { value: '', text: t('ai_profile.workspace_default') }));
    const allSources = [
      ...(config.personal_profiles || []).map((p) => ({ ...p, label: t('ai_profile.source.personal', { name: p.name }) })),
      ...(config.shared_sources || []).map((p) => ({ ...p, label: t(`ai_profile.source.${p.funding_source}`, { name: p.name }) })),
    ];
    for (const source of allSources) sourceSelect.append(h('option', { value: source.id, text: source.label }));
    sourceSelect.value = config.selection?.policy_id || '';
    let selectedPolicyId = sourceSelect.value;
    sourceSelect.addEventListener('change', async () => {
      const requestedPolicyId = sourceSelect.value;
      sourceSelect.disabled = true;
      try {
        await http.put('/ai-center/me/selection', { policy_id: requestedPolicyId || null });
        selectedPolicyId = requestedPolicyId;
        status.className = 'subtle'; status.textContent = t('settings.saved');
        await ctx.refreshChatConfig?.();
        await load();
      } catch (error) {
        sourceSelect.value = selectedPolicyId;
        status.className = 'error-text'; status.textContent = error.message;
        sourceSelect.disabled = false;
      }
    });
    section.append(h('div', { class: 'row' },
      h('label', { for: 'ai-source-selection', text: t('ai_profile.active_source') }), sourceSelect));
    const activeSource = allSources.find((source) => source.id === selectedPolicyId);
    if (activeSource?.resources?.length) {
      section.append(h('div', { class: 'section' },
        h('h4', { text: t('ai_profile.source_resources') }),
        ...activeSource.resources.map((resource) => {
          const limits = [
            resource.remaining_tokens != null
              ? t('ai_profile.remaining_tokens') + ': ' + i18n.number(resource.remaining_tokens) : null,
            resource.remaining_requests != null
              ? t('ai_profile.remaining_requests') + ': ' + i18n.number(resource.remaining_requests) : null,
            resource.quota_reset_at
              ? t('ai_profile.quota_reset') + ': ' + i18n.dateTime(resource.quota_reset_at) : null,
          ].filter(Boolean);
          return h('p', { class: 'subtle', dir: 'auto', text:
            `${resource.provider} · ${resource.label} · ${t(`ai_profile.health.${resource.health_status || 'unknown'}`)}`
            + (limits.length ? ` · ${limits.join(' · ')}` : ` · ${t('ai_profile.quota_unknown')}`)
            + (!resource.enabled ? ` · ${t('ai_profile.disabled')}` : '') });
        })))
    }
    section.append(h('p', { class: 'subtle', text: t('ai_profile.personal_billing') }),
      h('p', { class: 'subtle', text: t('ai_profile.central_free_note') }),
      h('p', { class: 'subtle', text: t('ai_profile.central_credit_note') }),
      h('p', { class: 'subtle', text: t('ai_profile.cost_limit_note') }));
    const wallet = config.wallet || {};
    section.append(h('p', { class: 'subtle', text: t('ai_profile.wallet_balance', {
      amount: formatMoney(wallet.available_cents, wallet.currency),
    }) }), h('p', { class: 'subtle', text: t('ai_profile.wallet_reserved', {
      amount: formatMoney(wallet.reserved_cents, wallet.currency),
    }) }));
    if (wallet.payment_provider?.status === 'BLOCKED_EXTERNAL_DEPENDENCY') {
      section.append(h('p', { class: 'muted', text: t('ai_profile.wallet_unavailable') }));
    }

    section.append(h('h3', { text: t('ai_profile.accounts') }));
    const providers = (config.providers || []).filter((provider) => provider.adapter_implemented);
    const providerSelect = h('select', { 'aria-label': t('ai_profile.provider') },
      ...providers.map((provider) => h('option', { value: provider.id, text: provider.name })));
    const accountLabel = h('input', { type: 'text', maxlength: 120, placeholder: t('ai_profile.label'), 'aria-label': t('ai_profile.label') });
    const accountPlan = h('input', { type: 'text', maxlength: 120, placeholder: t('ai_profile.plan'), 'aria-label': t('ai_profile.plan') });
    const accountSecret = h('input', { type: 'password', autocomplete: 'new-password', placeholder: t('ai_profile.api_key'), 'aria-label': t('ai_profile.api_key') });
    const accountSpendLimit = h('input', { type: 'number', min: 0, step: '0.01', placeholder: t('ai_profile.monthly_limit'),
      'aria-label': t('ai_profile.monthly_limit') });
    const accountSpendCurrency = h('input', { type: 'text', maxlength: 3, value: wallet.currency || 'USD',
      'aria-label': t('ai_profile.currency') });
    const connect = h('button', { class: 'btn', type: 'button', disabled: !providers.length, onclick: async () => {
      if (!providerSelect.value || !accountLabel.value.trim() || !accountSecret.value) return;
      const spendLimit = accountSpendLimit.value === '' ? null : Number(accountSpendLimit.value);
      if (spendLimit != null && (!Number.isFinite(spendLimit) || spendLimit < 0 || !accountSpendCurrency.value.trim())) {
        status.className = 'error-text'; status.textContent = t('ai_profile.limit_invalid'); return;
      }
      connect.disabled = true;
      try {
        await http.post('/ai-center/me/accounts', {
          provider_id: providerSelect.value, label: accountLabel.value.trim(),
          plan_name: accountPlan.value.trim() || null, secret: accountSecret.value,
          spend_limit: spendLimit,
          spend_limit_currency: spendLimit == null ? null : accountSpendCurrency.value.trim().toUpperCase(),
        });
        accountLabel.value = ''; accountPlan.value = ''; accountSecret.value = ''; accountSpendLimit.value = '';
        toast(t('ai_profile.accounts_connected'));
        await load();
      } catch (error) { status.className = 'error-text'; status.textContent = error.message; }
      finally { connect.disabled = false; }
    } }, t('ai_profile.connect'));
    section.append(h('p', { class: 'muted', text: t('ai_profile.key_note') }),
      h('div', { class: 'row' }, providerSelect, accountLabel, accountPlan, accountSpendLimit,
        accountSpendCurrency, accountSecret, connect));

    const accounts = config.accounts || [];
    const accountById = new Map(accounts.map((account) => [account.id, account]));
    const accountRows = h('div', {});
    if (!accounts.length) accountRows.append(h('p', { class: 'muted', text: t('ai_profile.accounts_empty') }));
    for (const account of accounts) {
      const editLabel = h('input', { type: 'text', maxlength: 120, value: account.label,
        'aria-label': t('ai_profile.label') });
      const limitInput = h('input', { type: 'number', min: 0, step: '0.01',
        value: account.spend_limit == null ? '' : account.spend_limit, placeholder: t('ai_profile.monthly_limit'),
        'aria-label': t('ai_profile.monthly_limit') });
      const limitCurrency = h('input', { type: 'text', maxlength: 3,
        value: account.spend_limit_currency || wallet.currency || 'USD', 'aria-label': t('ai_profile.currency') });
      const newSecret = h('input', { type: 'password', autocomplete: 'new-password', placeholder: t('ai_profile.api_key'),
        'aria-label': t('ai_profile.api_key') });
      const healthBadge = h('span', { class: 'pill', dataset: { tone: account.health_status === 'healthy' ? 'success' : 'warning' },
        text: t(`ai_profile.health.${account.health_status || 'unknown'}`) });
      const connectionCheck = h('div', { class: 'muted', role: 'status', 'aria-live': 'polite' });
      const rotate = h('button', { class: 'btn btn--ghost', type: 'button', onclick: async () => {
        if (!newSecret.value) return;
        try {
          await http.put(`/ai-center/me/accounts/${account.id}/credential`, { secret: newSecret.value });
          newSecret.value = ''; status.className = 'subtle'; status.textContent = t('settings.saved'); await load();
        } catch (error) { status.className = 'error-text'; status.textContent = error.message; }
      } }, t('ai_profile.rotate_key'));
      const toggle = h('button', { class: 'btn btn--ghost', type: 'button', onclick: async () => {
        try {
          await http.patch(`/ai-center/me/accounts/${account.id}`, { enabled: !account.enabled });
          status.className = 'subtle'; status.textContent = t('ai_profile.account_updated'); await load();
        } catch (error) { status.className = 'error-text'; status.textContent = error.message; }
      } }, t(account.enabled ? 'ai_profile.disable_account' : 'ai_profile.enable_account'));
      const test = h('button', { class: 'btn btn--ghost', type: 'button', onclick: async () => {
        test.disabled = true;
        try {
          const result = await http.post(`/ai-center/me/accounts/${account.id}/test`, {}, { retries: 0 });
          const connectionKey = ({
            PASS: 'ai_profile.connection.pass',
            PARTIAL: 'ai_profile.connection.partial',
            FAIL: 'ai_profile.connection.fail',
            BLOCKED_EXTERNAL_DEPENDENCY: 'ai_profile.connection.blocked',
          })[result.result] || 'ai_profile.connection.fail';
          const modelKey = ({
            verified: 'ai_profile.model_check.verified',
            mismatch: 'ai_profile.model_check.mismatch',
            partial: 'ai_profile.model_check.partial',
            unverified: 'ai_profile.model_check.unverified',
            no_models_selected: 'ai_profile.model_check.none',
          })[result.model_compatibility] || 'ai_profile.model_check.unverified';
          connectionCheck.replaceChildren(
            h('p', { class: 'subtle', text: t(connectionKey) }),
            h('p', { class: 'subtle', text: t(modelKey) }));
          if (result.http_status != null) {
            connectionCheck.append(h('p', { class: 'muted', text: t('ai_profile.connection.http_status', {
              status: i18n.number(result.http_status),
            }) }));
          }
          const modelStateKeys = {
            listed: 'ai_profile.model_state.listed',
            not_listed: 'ai_profile.model_state.not_listed',
            unverified: 'ai_profile.model_state.unverified',
          };
          for (const item of result.selected_models || []) {
            const stateKey = modelStateKeys[item.status] || modelStateKeys.unverified;
            connectionCheck.append(h('p', { class: 'muted', dir: 'auto',
              text: t('ai_profile.model_check.item', { model: item.model, status: t(stateKey) }) }));
          }
          if (result.model_checks_truncated) {
            connectionCheck.append(h('p', { class: 'muted', text: t('ai_profile.model_check.truncated', { limit: i18n.number(50) }) }));
          }
          if (result.health_status) {
            healthBadge.dataset.tone = result.health_status === 'healthy' ? 'success' : 'warning';
            healthBadge.textContent = t(`ai_profile.health.${result.health_status}`);
          }
          toast(t(connectionKey));
        } catch (error) { status.className = 'error-text'; status.textContent = error.message; }
        finally { test.disabled = false; }
      } }, t('ai_profile.test'));
      const remove = h('button', { class: 'btn btn--ghost btn--danger', type: 'button', onclick: async () => {
        if (!window.confirm(t('ai_profile.delete_account_confirm'))) return;
        remove.disabled = true;
        try { await http.del(`/ai-center/me/accounts/${account.id}`); await load(); }
        catch (error) { status.className = 'error-text'; status.textContent = error.message; remove.disabled = false; }
      } }, t('ai_profile.delete'));
      const saveAccount = h('button', { class: 'btn btn--ghost', type: 'button', onclick: async () => {
        const spendLimit = limitInput.value === '' ? null : Number(limitInput.value);
        if (!editLabel.value.trim() || (spendLimit != null &&
            (!Number.isFinite(spendLimit) || spendLimit < 0 || !limitCurrency.value.trim()))) {
          status.className = 'error-text'; status.textContent = t('ai_profile.limit_invalid'); return;
        }
        saveAccount.disabled = true;
        try {
          await http.patch(`/ai-center/me/accounts/${account.id}`, {
            label: editLabel.value.trim(), spend_limit: spendLimit,
            spend_limit_currency: spendLimit == null ? null : limitCurrency.value.trim().toUpperCase(),
          });
          status.className = 'subtle'; status.textContent = t('ai_profile.account_updated'); await load();
        } catch (error) { status.className = 'error-text'; status.textContent = error.message; }
        finally { saveAccount.disabled = false; }
      } }, t('ai_profile.save_account'));
      const quotaBits = [
        account.remaining_tokens != null ? t('ai_profile.remaining_tokens') + ': ' + i18n.number(account.remaining_tokens) : null,
        account.remaining_requests != null ? t('ai_profile.remaining_requests') + ': ' + i18n.number(account.remaining_requests) : null,
        account.quota_reset_at ? t('ai_profile.quota_reset') + ': ' + i18n.dateTime(account.quota_reset_at) : null,
        account.monthly_usage?.requests != null
          ? t('ai_profile.month_requests', { n: i18n.number(account.monthly_usage.requests) }) : null,
        account.monthly_usage?.input_tokens != null || account.monthly_usage?.output_tokens != null
          ? t('ai_profile.month_tokens', {
            input: i18n.number(account.monthly_usage.input_tokens ?? 0),
            output: i18n.number(account.monthly_usage.output_tokens ?? 0),
          }) : null,
        ...(account.monthly_usage?.costs_by_currency || []).map((item) =>
          t('ai_profile.month_cost', { amount: i18n.number(item.estimated_cost), currency: item.currency || '' })),
        ...(account.monthly_usage?.reserved_costs_by_currency || []).map((item) =>
          t('ai_profile.month_reserved', { amount: i18n.number(item.amount), currency: item.currency || '' })),
      ].filter(Boolean);
      accountRows.append(h('article', { class: 'section' },
        h('div', { class: 'row' }, h('strong', { text: `${account.provider_name || account.provider_id}` }),
          h('span', { class: 'pill', dataset: { tone: account.enabled ? 'success' : 'warning' },
            text: t(account.enabled ? 'ai_profile.enabled' : 'ai_profile.disabled') }),
          healthBadge),
        h('p', { class: 'muted', text: t('ai_profile.key_suffix', { last4: account.credential_last4 || '----' }) }),
        quotaBits.length ? h('p', { class: 'subtle', text: quotaBits.join(' · ') }) : null,
        h('div', { class: 'row' }, editLabel, limitInput, limitCurrency, saveAccount),
        h('div', { class: 'row' }, newSecret, rotate, toggle, test, remove), connectionCheck));
    }
    section.append(accountRows);

    section.append(h('h3', { text: t('ai_profile.profiles') }));
    const profileName = h('input', { type: 'text', maxlength: 120, placeholder: t('ai_profile.profile_name'),
      'aria-label': t('ai_profile.profile_name') });
    const routeMode = optionSelect(modeOptions, 'ai_profile.mode');
    const speedMode = optionSelect(speedOptions, 'ai_profile.speed');
    const profileLimit = h('input', { type: 'number', min: 0, step: '0.01', placeholder: t('ai_profile.job_limit'),
      'aria-label': t('ai_profile.job_limit') });
    const profileCurrency = h('input', { type: 'text', maxlength: 3, value: wallet.currency || 'USD',
      'aria-label': t('ai_profile.currency') });
    const stepRows = new Map();
    const stepsHost = h('div', {});
    if (!accounts.length) stepsHost.append(h('p', { class: 'muted', text: t('ai_profile.no_accounts') }));
    accounts.forEach((account, position) => {
      const enabled = h('input', { type: 'checkbox', id: `ai-step-${account.id}` });
      const modelId = `ai-create-model-${account.id}`;
      const priorityId = `ai-create-priority-${account.id}`;
      const model = h('input', { id: modelId, type: 'text', maxlength: 160, placeholder: t('ai_profile.model'),
        'aria-label': t('ai_profile.model') });
      const priority = h('input', { id: priorityId, type: 'number', min: 1, max: 50, value: position + 1,
        'aria-label': t('ai_profile.priority') });
      stepRows.set(account.id, { account, enabled, model, priority });
      stepsHost.append(h('div', { class: 'row' },
        h('label', { for: `ai-step-${account.id}`, text: `${account.provider_name || account.provider_id} · ${account.label}` }),
        enabled, h('label', { for: modelId, text: t('ai_profile.model') }), model,
        h('label', { for: priorityId, text: t('ai_profile.priority') }), priority));
    });
    const createProfile = h('button', { class: 'btn btn--primary', type: 'button', disabled: !accounts.length,
      onclick: async () => {
        const steps = [...stepRows.values()].filter((row) => row.enabled.checked)
          .sort((a, b) => Number(a.priority.value) - Number(b.priority.value))
          .map((row) => ({ account_id: row.account.id, model: row.model.value.trim() }));
        const priorities = [...stepRows.values()].filter((row) => row.enabled.checked)
          .map((row) => Number(row.priority.value));
        const maxCost = profileLimit.value === '' ? null : Number(profileLimit.value);
        if (!profileName.value.trim() || !steps.length || steps.some((step) => !step.model)) {
          status.className = 'error-text'; status.textContent = t('ai_profile.profile_required'); return;
        }
        if (routeMode.value === 'manual_single' && steps.length !== 1) {
          status.className = 'error-text'; status.textContent = t('ai_profile.single_account_required'); return;
        }
        if (priorities.some((priority) => !Number.isInteger(priority) || priority < 1 || priority > 50)
            || new Set(priorities).size !== priorities.length) {
          status.className = 'error-text'; status.textContent = t('ai_profile.priority_invalid'); return;
        }
        if (maxCost != null && (!Number.isFinite(maxCost) || maxCost < 0 || !profileCurrency.value.trim())) {
          status.className = 'error-text'; status.textContent = t('ai_profile.limit_invalid'); return;
        }
        createProfile.disabled = true;
        try {
          await http.post('/ai-center/me/profiles', {
            name: profileName.value.trim(), mode: routeMode.value, speed_mode: speedMode.value, steps,
            max_cost_per_job: maxCost,
            currency: maxCost == null ? null : profileCurrency.value.trim().toUpperCase(),
          });
          toast(t('ai_profile.profile_saved')); await load();
        } catch (error) { status.className = 'error-text'; status.textContent = error.message; }
        finally { createProfile.disabled = false; }
      } }, t('ai_profile.create_profile'));
    section.append(h('div', { class: 'row' }, profileName, routeMode, speedMode, profileLimit, profileCurrency),
      h('p', { class: 'subtle', text: t('ai_profile.steps') }), stepsHost, createProfile);

    const profiles = config.personal_profiles || [];
    if (!profiles.length) section.append(h('p', { class: 'muted', text: t('ai_profile.no_profiles') }));
    for (const profile of profiles) {
      const editName = h('input', { type: 'text', maxlength: 120, value: profile.name, 'aria-label': t('ai_profile.profile_name') });
      const editMode = optionSelect(modeOptions, 'ai_profile.mode'); editMode.value = profile.mode;
      const editSpeed = optionSelect(speedOptions, 'ai_profile.speed'); editSpeed.value = profile.speed_mode || 'balanced';
      const editLimit = h('input', { type: 'number', min: 0, step: '0.01',
        value: profile.max_cost_per_job ?? '', placeholder: t('ai_profile.job_limit'), 'aria-label': t('ai_profile.job_limit') });
      const editCurrency = h('input', { type: 'text', maxlength: 3,
        value: profile.currency || wallet.currency || 'USD', 'aria-label': t('ai_profile.currency') });
      const currentSteps = new Map((profile.steps || []).map((step) => [step.account_id, step]));
      const editStepRows = new Map();
      const editStepsHost = h('div', {});
      accounts.forEach((account, position) => {
        const existing = currentSteps.get(account.id);
        const checkboxId = `ai-edit-step-${profile.id}-${account.id}`;
        const modelId = `ai-edit-model-${profile.id}-${account.id}`;
        const priorityId = `ai-edit-priority-${profile.id}-${account.id}`;
        const enabled = h('input', { type: 'checkbox', id: checkboxId, checked: Boolean(existing) });
        const model = h('input', { id: modelId, type: 'text', maxlength: 160,
          value: existing?.model || '', placeholder: t('ai_profile.model'), 'aria-label': t('ai_profile.model') });
        const priority = h('input', { id: priorityId, type: 'number', min: 1, max: 50,
          value: existing ? existing.position + 1 : position + 1, 'aria-label': t('ai_profile.priority') });
        editStepRows.set(account.id, { account, enabled, model, priority });
        editStepsHost.append(h('div', { class: 'row' },
          h('label', { for: checkboxId, text: `${account.provider_name || account.provider_id} · ${account.label}` }), enabled,
          h('label', { for: modelId, text: t('ai_profile.model') }), model,
          h('label', { for: priorityId, text: t('ai_profile.priority') }), priority));
      });
      const activate = h('button', { class: 'btn', type: 'button', onclick: async () => {
        try {
          await http.put('/ai-center/me/selection', { policy_id: profile.id });
          await ctx.refreshChatConfig?.();
          toast(t('ai_profile.source_saved')); await load();
        }
        catch (error) { status.className = 'error-text'; status.textContent = error.message; }
      } }, t('ai_profile.save_source'));
      const update = h('button', { class: 'btn btn--ghost', type: 'button', onclick: async () => {
        const steps = [...editStepRows.values()].filter((row) => row.enabled.checked)
          .sort((a, b) => Number(a.priority.value) - Number(b.priority.value))
          .map((row) => ({ account_id: row.account.id, model: row.model.value.trim() }));
        const priorities = [...editStepRows.values()].filter((row) => row.enabled.checked)
          .map((row) => Number(row.priority.value));
        const maxCost = editLimit.value === '' ? null : Number(editLimit.value);
        if (!editName.value.trim() || !steps.length || steps.some((step) => !step.model)) {
          status.className = 'error-text'; status.textContent = t('ai_profile.profile_required'); return;
        }
        if (editMode.value === 'manual_single' && steps.length !== 1) {
          status.className = 'error-text'; status.textContent = t('ai_profile.single_account_required'); return;
        }
        if (priorities.some((priority) => !Number.isInteger(priority) || priority < 1 || priority > 50)
            || new Set(priorities).size !== priorities.length) {
          status.className = 'error-text'; status.textContent = t('ai_profile.priority_invalid'); return;
        }
        if (maxCost != null && (!Number.isFinite(maxCost) || maxCost < 0 || !editCurrency.value.trim())) {
          status.className = 'error-text'; status.textContent = t('ai_profile.limit_invalid'); return;
        }
        try {
          await http.patch(`/ai-center/me/profiles/${profile.id}`, {
            name: editName.value.trim(), mode: editMode.value, speed_mode: editSpeed.value, steps,
            max_cost_per_job: maxCost, currency: editCurrency.value.trim().toUpperCase(), clear_max_cost: maxCost == null,
          });
          toast(t('ai_profile.profile_saved')); await load();
        } catch (error) { status.className = 'error-text'; status.textContent = error.message; }
      } }, t('ai_profile.update_profile'));
      const remove = h('button', { class: 'btn btn--ghost btn--danger', type: 'button', onclick: async () => {
        if (!window.confirm(t('ai_profile.delete_profile_confirm'))) return;
        remove.disabled = true;
        try { await http.del(`/ai-center/me/profiles/${profile.id}`); await load(); }
        catch (error) { status.className = 'error-text'; status.textContent = error.message; remove.disabled = false; }
      } }, t('ai_profile.delete'));
      const stepText = (profile.steps || []).map((step) => {
        const account = accountById.get(step.account_id);
        return `${account?.provider_name || t('ai_profile.provider')} · ${account?.label || ''} · ${step.model}`;
      }).join(' → ');
      const isSelected = config.selection?.policy_id === profile.id;
      section.append(h('article', { class: 'section' },
        h('div', { class: 'row' }, editName, editMode, editSpeed, editLimit, editCurrency,
          isSelected ? h('span', { class: 'pill', dataset: { tone: 'success' }, text: t('ai_profile.selected') }) : null),
        h('p', { class: 'subtle', text: t('ai_profile.steps') }), editStepsHost,
        h('p', { class: 'muted', dir: 'auto', text: stepText }),
        h('div', { class: 'row' }, activate, update, remove)));
    }

    const logHeader = h('div', { class: 'row' }, h('h3', { text: t('ai_profile.execution_log') }),
      h('button', { class: 'btn btn--ghost', type: 'button', onclick: () => load({ historyRefresh: true }) },
        t('ai_profile.refresh')));
    section.append(logHeader);
    const historyHost = h('div', {});
    const appendExecutions = (entries) => {
      for (const entry of entries) {
      const source = t(`ai_profile.funding.${sourceKind(entry.funding_source)}`);
      const details = [
        entry.input_tokens != null || entry.output_tokens != null
          ? t('ai_profile.tokens', { input: entry.input_tokens ?? '—', output: entry.output_tokens ?? '—' }) : null,
        entry.actual_provider_cost != null
          ? t('ai_profile.actual_cost', { amount: i18n.number(Number(entry.actual_provider_cost)), currency: entry.currency || '' })
          : entry.estimated_provider_cost != null
            ? t('ai_profile.cost', { amount: i18n.number(Number(entry.estimated_provider_cost)), currency: entry.currency || '' }) : null,
        entry.wallet_charge_cents != null
          ? t('ai_profile.central_charge', { amount: formatMoney(entry.wallet_charge_cents, wallet.currency) }) : null,
        entry.wallet_hold_cents > 0
          ? t('ai_profile.credit_hold', { amount: formatMoney(entry.wallet_hold_cents, wallet.currency) }) : null,
        entry.attempt_reason || entry.stop_reason
          ? t('ai_profile.reason', { reason: reasonText(entry.stop_reason || entry.attempt_reason) }) : null,
      ].filter(Boolean);
      historyHost.append(h('article', { class: 'section' },
        h('div', { class: 'row' }, h('strong', { text: `${entry.provider} · ${entry.model}` }),
          h('span', { class: 'pill', dataset: { tone: entry.status === 'succeeded' ? 'success' : 'warning' },
            text: entry.status })),
        h('p', { class: 'subtle', text: `${source} · ${i18n.dateTime(entry.started_at)} · ${entry.duration_ms ?? '—'} ms` }),
        ...details.map((detail) => h('p', { class: 'muted', dir: 'auto', text: detail }))));
      }
    };
    const history = executions.items || [];
    appendExecutions(history);
    if (!executions.total) historyHost.append(h('p', { class: 'muted', text: t('ai_profile.no_logs') }));
    section.append(historyHost);
    let historyOffset = history.length;
    if (historyOffset < (executions.total || 0)) {
      const more = h('button', { class: 'btn btn--ghost', type: 'button', onclick: async () => {
        more.disabled = true;
        try {
          const next = await http.get(`/ai-center/me/executions?limit=20&offset=${historyOffset}`);
          appendExecutions(next.items || []);
          historyOffset += (next.items || []).length;
          if (historyOffset >= next.total) more.remove();
          else more.disabled = false;
        } catch (error) {
          status.className = 'error-text'; status.textContent = error.message; more.disabled = false;
        }
      } }, t('ai_profile.logs_more'));
      section.append(more);
    }
  }

  await load();
}

export async function openSettings(ctx) {
  const { t, http, device, appInfo, clientConfig, i18n } = ctx;
  const { body } = dialogShell(t('settings.title'), t);

  const onlineStatus = h('p', { class: 'subtle', role: 'status', 'aria-live': 'polite' });
  const onlineToggle = h('input', { type: 'checkbox', id: 'online-search-toggle', disabled: true,
    onchange: async (ev) => {
      const input = ev.target;
      const wanted = input.checked;
      input.disabled = true;
      try {
        await http.put('/users/me/preferences', { online_search_enabled: wanted });
        onlineStatus.textContent = t('settings.saved');
        await ctx.refreshChatConfig?.();
      } catch (err) {
        input.checked = !wanted;
        onlineStatus.textContent = err.message;
      } finally { input.disabled = false; }
    } });
  try {
    const [preferences, chatConfig] = await Promise.all([
      http.get('/users/me/preferences'), http.get('/chat/config'),
    ]);
    onlineToggle.checked = Boolean(preferences.online_search_enabled);
    onlineToggle.disabled = chatConfig.online_research === 'disabled';
    if (onlineToggle.disabled) onlineStatus.textContent = t('settings.online_search_workspace_off');
  } catch (err) { onlineStatus.textContent = err.message; }
  body.append(h('section', { class: 'section' }, h('h3', { text: t('settings.answer_sources') }),
    h('label', { class: 'switch', for: 'online-search-toggle' }, onlineToggle, t('settings.online_search')),
    h('p', { class: 'subtle', text: t('settings.online_search_help') }), onlineStatus));
  await appendAiProfiles(ctx, body);
  body.append(h('section', { class: 'section' }, h('h3', { text: t('sharing.title') }),
    h('p', { class: 'subtle', text: t('sharing.explain') }),
    h('button', { class: 'btn', type: 'button', onclick: () => openKnowledgeSharing(ctx) }, t('sharing.open'))));

  const supportStatus = h('p', { class: 'subtle', role: 'status', 'aria-live': 'polite' });
  const supportDuration = h('select', { id: 'support-access-duration', disabled: true,
    'aria-label': t('support_access.duration') },
    ...[1, 2, 4].map((hours) => h('option', { value: String(hours), text: t('support_access.hours', { hours }) })));
  const supportToggle = h('input', { type: 'checkbox', id: 'support-access-toggle', disabled: true,
    onchange: async (ev) => {
      const enabled = ev.target.checked;
      ev.target.disabled = true;
      supportDuration.disabled = true;
      try {
        const grant = await http.put('/users/me/support-access', {
          enabled, duration_hours: Number(supportDuration.value || 2),
        });
        ev.target.checked = Boolean(grant.active);
        supportStatus.textContent = grant.active
          ? t('support_access.active_until', { time: i18n.dateTime(grant.expires_at) })
          : t('support_access.revoked');
      } catch (error) {
        ev.target.checked = !enabled;
        supportStatus.textContent = error.message;
      } finally {
        ev.target.disabled = false;
        supportDuration.disabled = false;
      }
    } });
  supportDuration.disabled = true;
  body.append(h('section', { class: 'section' },
    h('h3', { text: t('support_access.title') }),
    h('p', { class: 'subtle', text: t('support_access.explain') }),
    h('div', { class: 'row' },
      h('label', { class: 'switch', for: 'support-access-toggle' }, supportToggle, t('support_access.enable')),
      supportDuration),
    supportStatus));
  try {
    const grant = await http.get('/users/me/support-access');
    supportToggle.checked = Boolean(grant.active);
    supportToggle.disabled = false;
    supportDuration.disabled = false;
    supportStatus.textContent = grant.active
      ? t('support_access.active_until', { time: i18n.dateTime(grant.expires_at) })
      : t('support_access.inactive');
  } catch (error) {
    supportStatus.textContent = error.message;
  }

  const di = clientConfig.device_intelligence ?? { enabled: false, observation_retention_days: null };
  const status = h('p', { class: 'subtle', role: 'status' });
  const listEl = h('ul', { class: 'list' });
  const showStatus = () => { status.textContent = t('settings.device_status', { status: t(`device.${device.status}`) }); };
  const loadMine = async () => {
    clear(listEl);
    try {
      const { items } = await http.get('/devices/credentials');
      if (!items.length) listEl.append(h('li', { class: 'muted', text: t('settings.devices_none') }));
      for (const c of items) {
        listEl.append(h('li', { class: 'row' },
          h('span', {}, t(`platform.${platformOf(c.provenance)}`), ' · ', c.app_version ?? '', ' · ',
            h('span', { class: 'subtle', text: i18n.dateTime(c.last_seen_at) })),
          h('button', { class: 'btn btn--ghost btn--danger', type: 'button', onclick: async () => {
            try { await http.del(`/devices/credentials/${c.id}`); await loadMine(); } catch (err) { ctx.toast(err.message); }
          } }, t('settings.remove'))));
      }
    } catch (err) { listEl.append(h('li', { class: 'error-text', text: err.message })); }
  };
  const toggle = h('input', { type: 'checkbox', id: 'device-toggle', checked: device.enabled, disabled: !di.enabled,
    onchange: async (ev) => {
      ev.target.disabled = true;
      if (ev.target.checked) await device.enable({ serverEnabled: di.enabled }); else await device.disable();
      ev.target.disabled = false;
      showStatus();
      await loadMine();
    } });
  showStatus();
  body.append(h('section', { class: 'section' }, h('h3', { text: t('settings.privacy') }),
    h('label', { class: 'switch', for: 'device-toggle' }, toggle, t('settings.device')),
    h('p', { class: 'subtle', text: t('settings.device_help', { days: di.observation_retention_days ?? '—' }) }),
    h('p', { class: 'subtle', text: t('settings.this_device') }), status,
    h('h3', { text: t('settings.devices_list') }), listEl,
    clientConfig.links.privacy ? h('button', { class: 'linkish', type: 'button',
      onclick: () => ctx.openLink(clientConfig.links.privacy) }, t('settings.legal')) : null));
  if (device.status === DeviceStatus.UNAVAILABLE && !di.enabled) toggle.checked = false;
  await loadMine();

  // Signed desktop updates (ADR-140). Shown only where the shell has an updater; the check is explicit.
  if (appInfo.platform === 'windows' || appInfo.platform === 'macos') {
    const upd = h('p', { class: 'subtle', role: 'status', id: 'update-status' });
    const install = h('button', { class: 'btn btn--primary', type: 'button', hidden: true, id: 'update-install' },
                      t('settings.update_install'));
    const check = h('button', { class: 'btn', type: 'button', id: 'update-check', onclick: async () => {
      check.disabled = true;
      try {
        const r = await ctx.bridge.updateCheck(ctx.apiBase);
        upd.textContent = r.state === 'available' ? t('settings.update_available', { version: r.version })
          : r.state === 'none' ? t('settings.update_none') : t('settings.update_unavailable');
        install.hidden = r.state !== 'available';
      } catch { upd.textContent = t('settings.update_failed'); } finally { check.disabled = false; }
    } }, t('settings.check_updates'));
    install.addEventListener('click', async () => {
      install.disabled = true;
      try { await ctx.bridge.updateInstall(ctx.apiBase); } catch { upd.textContent = t('settings.update_failed'); install.disabled = false; }
    });
    body.append(h('section', { class: 'section' }, h('h3', { text: t('settings.updates') }),
      h('div', { class: 'row' }, check, install), upd));
  }

  body.append(h('section', { class: 'section' }, h('h3', { text: t('settings.about') }),
    h('p', { text: t('settings.version', { version: appInfo.version, platform: t(`platform.${appInfo.platform}`) }) }),
    h('p', { class: 'subtle', text: t('settings.server', { url: ctx.apiBase }) }),
    clientConfig.links.terms ? h('button', { class: 'linkish', type: 'button',
      onclick: () => ctx.openLink(clientConfig.links.terms) }, t('settings.terms')) : null));
}

export function platformOf(provenance) {
  return { WEB_BROWSER: 'web', WINDOWS_CLIENT: 'windows', MACOS_CLIENT: 'macos', ANDROID_CLIENT: 'android',
           IOS_CLIENT: 'ios' }[provenance] ?? 'web';
}

export function openApps(ctx) {
  const { t, clientConfig } = ctx;
  const { body } = dialogShell(t('apps.title'), t);
  const rel = clientConfig.releases ?? [];
  if (!rel.length) { body.append(h('p', { class: 'muted', text: t('apps.none') })); return; }
  body.append(h('ul', { class: 'list' }, rel.map((r) => h('li', { class: 'row' },
    h('span', {}, t(`platform.${r.platform}`), r.version ? ` · ${r.version}` : ''),
    h('span', { class: 'pill', text: t(`apps.status.${r.status}`) }),
    r.url && r.status !== 'NOT_SUPPORTED' ? h('button', { class: 'btn', type: 'button', onclick: () => ctx.openLink(r.url) },
      icon('action-download'), t('apps.download')) : null))));
}

export function openUpgrade(ctx) {
  const { t, clientConfig } = ctx;
  const { body } = dialogShell(t('upgrade.title'), t);
  const up = clientConfig.upgrade ?? { state: 'not_configured' };
  if (up.state === 'available' && up.url) {
    body.append(h('p', { class: 'muted', text: t('usage.no_plan') }),
      h('button', { class: 'btn btn--primary', type: 'button', onclick: () => ctx.openLink(up.url) },
        icon('action-external'), t('upgrade.open')));
  } else {
    body.append(h('p', { class: 'muted', text: t(up.state === 'not_offered_on_platform' ? 'upgrade.not_on_platform'
                                                                                         : 'upgrade.not_configured') }));
  }
}

/**
 * "+" in the composer: add a document to the knowledge base (POST /documents/upload). The person picks the source
 * it belongs to; AI Core accepts it (202) and processes it in the background. The dialog says what is true:
 * the document is not read by the next answer — it becomes answerable once processing has produced evidence.
 */
function openPrivateUploads({ t, http, chat }) {
  const { dlg, body } = dialogShell(t('upload.private_title'), t);
  const file = h('input', { type: 'file', id: 'private-upload-file' });
  const list = h('ul', { class: 'cites' });
  const status = h('p', { role: 'status', class: 'subtle' });
  const uploadPath = (id) => `/chat/conversations/${id}/uploads`;
  const go = h('button', { class: 'btn btn--primary', type: 'button', onclick: async () => {
    if (!file.files?.length) { status.textContent = t('upload.pick_file'); return; }
    const selected = file.files[0];
    if (selected.size > 5 * 1024 * 1024) { status.textContent = t('upload.private_size'); return; }
    go.disabled = true;
    status.textContent = t('common.loading');
    try {
      const conversationId = await chat.ensureConversation();
      const form = new FormData();
      form.append('file', selected);
      const uploaded = await http.upload(uploadPath(conversationId), form);
      if (!dlg.open) return;
      list.prepend(h('li', { dir: 'auto', text: uploaded.filename }));
      status.textContent = t('upload.private_saved');
      file.value = '';
    } catch (error) {
      status.textContent = error.message;
    } finally {
      go.disabled = false;
    }
  } }, t('upload.go'));
  body.append(h('p', { class: 'muted', text: t('upload.private_explain') }),
              h('label', { for: 'private-upload-file', text: t('upload.file') }), file,
              h('div', { class: 'row' }, go), status, list);
  if (chat.conversationId) {
    go.disabled = true;
    http.get(uploadPath(chat.conversationId)).then((uploads) => {
      if (dlg.open) list.append(...uploads.map((upload) => h('li', { dir: 'auto', text: upload.filename })));
    }).catch((error) => { status.textContent = error.message; })
      .finally(() => { go.disabled = false; });
  }
}

export async function openUpload(ctx) {
  const { t, http } = ctx;
  const { dlg, body: content } = dialogShell(t('upload.title'), t);
  const body = h('div', {});
  content.append(h('button', { class: 'btn btn--ghost', type: 'button', onclick: () => {
    dlg.close();
    openPrivateUploads(ctx);
  } }, t('upload.private_title')), body);
  if (!['owner', 'admin', 'researcher', 'editor'].includes(ctx.session?.user?.role)) {
    body.append(h('p', { class: 'muted', text: t('upload.no_permission') }));
    return dlg;
  }
  body.append(h('p', { class: 'muted', text: t('upload.explain') }), loading(t));
  let sources = [];
  try {
    sources = (await http.get('/sources/overview?limit=100')).items ?? [];
  } catch (err) { clear(body); body.append(h('p', { class: 'error-text', role: 'alert', text: err.message })); return; }
  clear(body);
  body.append(h('p', { class: 'muted', text: t('upload.explain') }));
  if (!sources.length) { body.append(h('p', { class: 'muted', text: t('upload.no_sources') })); return; }
  const select = h('select', { id: 'upload-source' }, sources.map((src) => h('option', { value: src.id, text: src.title })));
  const file = h('input', { type: 'file', id: 'upload-file', accept: '.pdf,.docx,.doc,.txt,.md,.html,.htm,.csv,.xlsx,.png,.jpg,.jpeg,.webp,.tif,.tiff,image/*' });
  const status = h('p', { class: 'subtle', role: 'status' });
  const go = h('button', { class: 'btn btn--primary', type: 'button', id: 'upload-go' }, icon('action-upload'), t('upload.go'));
  go.addEventListener('click', async () => {
    if (!file.files?.length) { status.textContent = t('upload.pick_file'); return; }
    go.disabled = true;
    status.textContent = t('common.loading');
    try {
      const form = new FormData();
      form.append('source_id', select.value);
      form.append('file', file.files[0]);
      // Text in photos and scans may be English or Persian; OCR reads both.
      form.append('ocr_languages', 'eng+fas');
      await http.upload('/documents/upload', form);
      status.textContent = t('upload.accepted');
      file.value = '';
    } catch (err) { status.textContent = err.message; } finally { go.disabled = false; }
  });
  body.append(h('label', { for: 'upload-source', text: t('upload.source') }), select,
              h('label', { for: 'upload-file', text: t('upload.file') }), file, h('div', { class: 'row' }, go), status);
  return dlg;
}
