// AIOL client entry point (ADR-137). Same code on Windows, macOS, Android, iOS (inside the Tauri shell) and in a
// plain browser (development and end-to-end tests). The platform differences live in core/platform.js.
import { loadConfig } from './config.js';
import { Http } from './core/http.js';
import { Session } from './core/session.js';
import { Conversations } from './core/conversations.js';
import { DeviceIntelligence } from './core/device.js';
import { createI18n } from './core/i18n.js';
import { detectBridge } from './core/platform.js';
import { h, clear } from './ui/dom.js';
import { signInView } from './ui/signin.js';
import { createShell } from './ui/shell.js';
import { createChatView } from './ui/chat.js';
import { openApps, openSavedKnowledge, openSettings, openUpgrade, openUpload, openUsage } from './ui/panels.js';

const app = document.getElementById('app');


// The apps have one appearance: English interface, light theme, left-to-right chrome (owner decision,
// 2026-11-01). People can still write and read Persian in the chat: every message and the composer use
// dir="auto", so each paragraph takes the direction of its own text.
function applyAppearance() {
  const root = document.documentElement;
  root.lang = 'en';
  root.dir = 'ltr';
  root.dataset.theme = 'light';
}

function toast(text) {
  document.querySelector('.toast')?.remove();
  const el = h('div', { class: 'toast', role: 'status', text });
  document.body.append(el);
  setTimeout(() => el.remove(), 3500);
}

async function copy(text) {
  try { await navigator.clipboard.writeText(text); } catch { /* clipboard denied: nothing else is attempted */ }
}

async function boot() {
  const bridge = await detectBridge();
  let config;
  try {
    config = await loadConfig({ bridgeKind: bridge.kind });
  } catch (err) {
    app.textContent = `Configuration error: ${err.message}`;
    return;
  }
  const i18n = createI18n('en');
  applyAppearance();
  const t = i18n.t;

  let session;
  const http = new Http({
    baseUrl: config.apiBaseUrl,
    token: () => session.token(),
    refresh: () => session.refresh(),
    onSessionLost: () => { session.lost(); },
  });
  session = new Session({ bridge, http });
  const store = new Conversations({ http });
  const device = new DeviceIntelligence({ bridge, http });
  const appInfo = await bridge.appInfo();
  let clientConfig = { links: {}, upgrade: { state: 'not_configured' }, releases: [], device_intelligence: { enabled: false },
                       terms: null };
  try {
    clientConfig = await http.get(`/clients/config?platform=${encodeURIComponent(appInfo.platform)}`, { auth: false });
  } catch { /* offline at launch: links stay hidden until the next launch */ }

  const openLink = async (url) => {
    try { await bridge.openExternal(url); } catch { toast(t('link.unavailable')); }
  };

  let renewTimer = null;
  const online = () => navigator.onLine !== false;

  function showSignIn(message) {
    clearInterval(renewTimer);
    store.reset();
    clear(app).append(signInView({ t, session, links: clientConfig.links, openLink, onSignedIn: showApp,
                                   terms: clientConfig.terms }));
    if (message) toast(message);
  }

  async function showApp() {
    let notificationRecoveryInFlight = false;
    let lastNotificationRecoveryAt = 0;
    let volatileNotificationCursor = null;
    const notificationCursorKey = `aiol.provider-notification-cursor:${session.user?.id || 'unknown'}`;
    const readNotificationCursor = () => {
      try {
        const saved = JSON.parse(localStorage.getItem(notificationCursorKey) || 'null');
        if (saved?.at && saved?.id) return saved;
      } catch { /* storage may be disabled; the in-memory cursor still prevents same-session repeats */ }
      return volatileNotificationCursor;
    };
    const saveNotificationCursor = (event) => {
      if (!event?.notification_created_at || !event?.notification_id) return;
      const cursor = { at: event.notification_created_at, id: event.notification_id };
      volatileNotificationCursor = cursor;
      try { localStorage.setItem(notificationCursorKey, JSON.stringify(cursor)); } catch { /* best-effort local cursor */ }
    };
    const ctx = {
      t, i18n, http, store, session, device, appInfo, toast, copy, openLink, online, apiBase: config.apiBaseUrl, bridge,
      markNotificationSeen: saveNotificationCursor,
      get clientConfig() { return clientConfig; },
      preferences: { language: 'en', theme: 'light' },
      onConversationCreated: () => shell.renderHistory(),
      onAnswered: () => refreshLimit(),
    };
    ctx.onEmpty = (empty) => { shell.root.dataset.empty = String(empty); };
    ctx.openUpload = () => openUpload(ctx);
    ctx.openSavedKnowledge = () => openSavedKnowledge(ctx);
    ctx.openSettings = () => openSettings(ctx);
    ctx.openUsage = () => openUsage(ctx);
    ctx.openApps = () => openApps(ctx);
    ctx.openUpgrade = () => openUpgrade(ctx);
    ctx.signOut = async () => {
      manualSignOut = true;
      await session.signOut();     // emits signed_out -> showSignIn
    };

    const chat = createChatView(ctx);
    ctx.chat = chat;
    const shell = createShell(ctx);
    clear(app).append(shell.root);

    async function refreshLimit() {
      try {
        const cfg = await http.get('/chat/config');
        ctx.chatConfig = cfg;
        chat.setScopeNotice(cfg.response_scope_notice || cfg.response_scope_notice_fa || '');
        if (!cfg.enabled) { shell.setBanner(t('chat.disabled')); chat.setEnabled(false); return; }
        shell.setBanner(online() ? '' : t('common.offline'));
        chat.setEnabled(true);
        chat.setHint(cfg.messages_per_user_per_day != null
          ? t('chat.limit', { used: cfg.messages_used_today, limit: cfg.messages_per_user_per_day }) : '');
      } catch (err) { if (err.kind !== 'session_expired') shell.setBanner(err.message); }
    }
    ctx.refreshChatConfig = refreshLimit;

    async function recoverMissedNotifications() {
      if (!session.user?.id || !online() || notificationRecoveryInFlight || Date.now() - lastNotificationRecoveryAt < 2000) return;
      notificationRecoveryInFlight = true;
      lastNotificationRecoveryAt = Date.now();
      let more = false;
      try {
        let cursor = readNotificationCursor();
        const missed = [];
        for (let pageNumber = 0; pageNumber < 5; pageNumber++) {
          const query = new URLSearchParams({ limit: '100' });
          if (cursor?.at && cursor?.id) {
            query.set('after_at', cursor.at);
            query.set('after_id', cursor.id);
          }
          const page = await http.get(`/ai-center/me/notifications?${query}`);
          const items = page.items || [];
          missed.push(...items);
          if (page.next_after_at && page.next_after_id) {
            cursor = { at: page.next_after_at, id: page.next_after_id };
          }
          more = Boolean(page.has_more);
          if (!more || !items.length) break;
        }
        const current = readNotificationCursor();
        const isAfter = (item) => {
          if (!current) return true;
          const diff = Date.parse(item.created_at) - Date.parse(current.at);
          return diff > 0 || (diff === 0 && item.id > current.id);
        };
        const unseen = missed.filter(isAfter);
        if (unseen.length) {
          ctx.chat.notifyMissedProviderEvents(unseen.map((item) => ({
            ...(item.data || {}), notification_id: item.id, notification_created_at: item.created_at,
          })));
          const last = unseen[unseen.length - 1];
          saveNotificationCursor({ notification_id: last.id, notification_created_at: last.created_at });
        }
      } catch { /* preserve the cursor; the next reconnect or resume will retry */ }
      finally {
        notificationRecoveryInFlight = false;
        if (more && online()) setTimeout(() => recoverMissedNotifications().catch(() => {}), 1500);
      }
    }

    chat.open(null);
    await Promise.all([store.loadList().catch((e) => toast(e.message)), refreshLimit()]);
    recoverMissedNotifications().catch(() => {});
    // Optional, never blocking: runs after the app is usable and its outcome only appears in Settings.
    device.ensure({ serverEnabled: clientConfig.device_intelligence?.enabled }).catch(() => {});

    clearInterval(renewTimer);
    renewTimer = setInterval(() => { if (session.needsRenewal()) session.refresh(); }, 30000);
    window.onoffline = () => shell.setBanner(t('common.offline'));
    window.ononline = () => { refreshLimit(); store.loadList().catch(() => {}); recoverMissedNotifications().catch(() => {}); };
    document.onvisibilitychange = () => {
      if (document.visibilityState === 'visible') recoverMissedNotifications().catch(() => {});
    };
  }

  let manualSignOut = false;
  session.on((s) => {
    if (s.state !== 'signed_out') return;
    showSignIn(manualSignOut ? null : t('error.session_expired'));
    manualSignOut = false;
  });

  clear(app).append(h('p', { class: 'signin muted', role: 'status', text: t('signin.restoring') }));
  let restored = false;
  try { restored = await session.restore(); } catch { restored = false; }
  if (restored) await showApp(); else showSignIn();
}

boot();
