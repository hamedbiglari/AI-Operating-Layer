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
  const status = h('p', { class: 'subtle', role: 'status', id: 'device-intelligence-status' });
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
