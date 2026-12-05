// The chat surface: thread + composer. Renders exactly what the server returned — the answer state, the
// limitation, the citations — and nothing it did not. No HTML is ever parsed from an answer.
import { h, clear } from './dom.js';
import { icon } from './icons.js';

const TONE = {
  ANSWERED_FROM_KNOWLEDGE: 'success', PARTIAL_ANSWER: 'warning', CONFLICTED: 'warning',
  NEEDS_WEB_RESEARCH: 'processing', NEEDS_USER_SOURCE: 'warning', UNKNOWN: 'unknown',
  PROVIDER_UNAVAILABLE: 'danger', PROCESSING: 'processing',
};
const STATE_ICON = {
  ANSWERED_FROM_KNOWLEDGE: 'status-completed', PARTIAL_ANSWER: 'status-warning', CONFLICTED: 'conflict',
  NEEDS_WEB_RESEARCH: 'research', NEEDS_USER_SOURCE: 'gap', UNKNOWN: 'status-unknown',
  PROVIDER_UNAVAILABLE: 'status-failed', PROCESSING: 'status-processing',
};

export function createChatView(ctx) {
  const { t, store, toast, copy } = ctx;
  let conversationId = null;
  let inflight = null;            // AbortController of the question being answered
  let research = new Map();       // message_id -> research request
  let stickToBottom = true;
  const savedKnowledge = new Set();

  const inner = h('div', { class: 'thread__inner' });
  const thread = h('div', { class: 'thread', id: 'thread', tabindex: '-1', role: 'log', 'aria-live': 'polite',
                            'aria-relevant': 'additions' }, inner);
  thread.addEventListener('scroll', () => {
    stickToBottom = thread.scrollHeight - thread.scrollTop - thread.clientHeight < 80;
  }, { passive: true });

  const input = h('textarea', { id: 'composer-input', rows: 1, placeholder: t('chat.placeholder'),
                                'aria-label': t('chat.placeholder'), enterkeyhint: 'send', dir: 'auto' });
  // Composer, conversational-assistant style: one rounded card, the text grows upward, a round send button sits
  // inside it and turns into a square stop button while an answer is being written.
  const send = h('button', { class: 'composer__send', type: 'submit', id: 'composer-send', 'aria-label': t('chat.send'),
                             title: t('chat.send'), disabled: true }, icon('action-send'));
  const stop = h('button', { class: 'composer__send composer__send--stop', type: 'button', id: 'composer-stop', hidden: true,
                             'aria-label': t('chat.stop'), title: t('chat.stop'), onclick: () => inflight?.abort() },
                 icon('action-stop'));
  const hint = h('p', { class: 'composer__hint subtle', id: 'composer-hint' });
  const scopeNotice = h('p', { class: 'composer__hint subtle', id: 'composer-scope-notice', role: 'status',
                                'aria-live': 'polite', dir: 'auto' });
  // "+": add a document to the knowledge base. Shown only to roles the upload API accepts; the composer never
  // pretends a file is "attached to this question" — AI Core answers from knowledge, so a document becomes
  // answerable once processing has turned it into evidence, and the dialog says exactly that.
  const attach = h('button', { class: 'composer__tool', type: 'button', id: 'composer-attach',
    'aria-label': t('composer.add_document'), title: t('composer.add_document'),
    onclick: () => ctx.openUpload?.() }, icon('action-add'));

  // Dictation: the platform's own speech recognition, where the WebView provides it (capability-gated, never
  // emulated). Words go into the composer; nothing is sent until the person presses send.
  const Recognition = globalThis.SpeechRecognition || globalThis.webkitSpeechRecognition;
  let recognizer = null;
  const mic = Recognition ? h('button', { class: 'composer__tool composer__tool--bare', type: 'button', id: 'composer-mic',
    'aria-pressed': 'false', 'aria-label': t('composer.dictate'), title: t('composer.dictate'), onclick: () => {
      if (recognizer) { recognizer.stop(); return; }
      try {
        recognizer = new Recognition();
        recognizer.lang = navigator.language || 'en-US';   // the system language: Persian dictation on a Persian system
        recognizer.interimResults = true;
        const base = input.value ? input.value.replace(/\s*$/, ' ') : '';
        recognizer.onresult = (ev) => {
          let text = '';
          for (let i = 0; i < ev.results.length; i++) text += ev.results[i][0].transcript;
          input.value = base + text; autosize(); syncSend(); store.setDraft(conversationId, input.value);
        };
        recognizer.onerror = () => toast(t('composer.dictate_failed'));
        recognizer.onend = () => { recognizer = null; mic.setAttribute('aria-pressed', 'false'); input.focus(); };
        recognizer.start();
        mic.setAttribute('aria-pressed', 'true');
      } catch { recognizer = null; toast(t('composer.dictate_failed')); }
    } }, icon('action-mic')) : null;

  const form = h('form', { class: 'composer' },
    h('div', { class: 'composer__card' }, input,
      h('div', { class: 'composer__bar' }, attach, h('span', { class: 'composer__spacer' }), mic, send, stop)),
    hint, scopeNotice);
  const syncSend = () => { send.disabled = !input.value.trim() || input.disabled; };

  const autosize = () => { input.style.height = 'auto'; input.style.height = `${Math.min(input.scrollHeight, window.innerHeight * 0.4)}px`; };
  input.addEventListener('input', () => { store.setDraft(conversationId, input.value); autosize(); syncSend(); });
  input.addEventListener('keydown', (ev) => {
    // Enter sends on desktop; Shift+Enter is a new line. On touch keyboards Enter is a new line (the Send button sends).
    if (ev.key === 'Enter' && !ev.shiftKey && !ev.isComposing && !matchMedia('(hover: none)').matches) {
      ev.preventDefault();
      form.requestSubmit();
    }
  });
  form.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const text = input.value.trim();
    if (!text || inflight || !ctx.online()) return;
    store.setDraft(conversationId, '');   // the draft is now a sent question, whichever thread it lands in
    input.value = '';
    autosize();
    syncSend();
    await ask(text);
  });

  async function ensureConversation() {
    if (conversationId) return conversationId;
    const c = await store.create();
    conversationId = c.id;
    ctx.onConversationCreated(c);
    return c.id;
  }

  function providerSwitchReason(reason) {
    const reasonKey = ({ RATE_LIMIT: 'ai.switch_reason.rate_limit', QUOTA_EXHAUSTED: 'ai.switch_reason.quota',
      AUTHENTICATION_FAILED: 'ai.switch_reason.auth', PROVIDER_UNAVAILABLE: 'ai.switch_reason.unavailable',
      PROVIDER_TIMEOUT: 'ai.switch_reason.timeout', PROVIDER_INTERNAL_ERROR: 'ai.switch_reason.provider_error',
      SPEND_LIMIT: 'ai.switch_reason.spend_limit', CREDIT_PRICE_UNKNOWN: 'ai.switch_reason.price_unknown',
      CREDIT_CURRENCY_MISMATCH: 'ai.switch_reason.currency', INSUFFICIENT_CREDIT: 'ai.switch_reason.credit',
      SPEND_PRICE_UNKNOWN: 'ai.switch_reason.spend_price_unknown',
      SPEND_CURRENCY_MISMATCH: 'ai.switch_reason.spend_currency_mismatch',
      CONTEXT_OVERFLOW: 'ai.switch_reason.context_overflow',
      OUTPUT_EXCEEDS_MODEL_LIMIT: 'ai.switch_reason.output_limit' })[reason];
    return reasonKey ? t(reasonKey) : (reason || t('ai.switch_reason.fallback'));
  }

  function onProviderEvent(name, data) {
    if (name !== 'ai_provider_switched') return;
    ctx.markNotificationSeen?.(data);
    toast(t('ai.source_switched', {
      provider: data?.provider || t('ai.source_unknown_provider'), model: data?.model || '',
      reason: providerSwitchReason(data?.reason),
    }));
  }

  function notifyMissedProviderEvents(events) {
    if (!events?.length) return;
    if (events.length === 1) {
      onProviderEvent('ai_provider_switched', events[0]);
      return;
    }
    const latest = events[events.length - 1] || {};
    toast(t('ai.notifications.missed_switches', {
      count: i18n.number(events.length), provider: latest.provider || t('ai.source_unknown_provider'),
      model: latest.model || '', reason: providerSwitchReason(latest.reason),
    }));
  }

  async function ask(text, retryOf) {
    const ac = new AbortController();
    inflight = ac;
    setBusy(true);
    try {
      const id = await ensureConversation();
      stickToBottom = true;
      const onEvent = onProviderEvent;
      const answer = retryOf ? await store.retry(id, retryOf, { signal: ac.signal, onEvent })
        : await store.ask(id, text, { signal: ac.signal, onEvent });
      if (answer?.id) fresh_ids.add(answer.id);
      await refreshResearch();
      ctx.onAnswered?.();
    } catch (err) {
      if (err.kind === 'session_expired') return;
      if (!['aborted', 'timeout', 'in_progress'].includes(err.kind)) toast(err.message);
      if (!conversationId) input.value = text; // nothing was created: give the text back
    } finally {
      inflight = null;
      setBusy(false);
      render();
    }
  }

  function setBusy(busy) {
    send.hidden = busy;
    stop.hidden = !busy;
    syncSend();
    input.setAttribute('aria-busy', String(busy));
  }

  async function refreshResearch() {
    try {
      const page = await ctx.http.get('/chat/research-requests?limit=50&state=pending_approval');
      research = new Map(page.items.filter((r) => r.conversation_id === conversationId).map((r) => [r.message_id, r]));
    } catch { research = new Map(); }
  }

  function statePill(state) {
    return h('span', { class: 'pill', dataset: { tone: TONE[state] ?? 'unknown' } },
             icon(STATE_ICON[state] ?? 'status-unknown'), t(`state.${state}`));
  }

  function citations(m) {
    if (!m.citations?.length) return null;
    return h('details', {},
      h('summary', {}, `${t('chat.sources')} (${m.citations.length})`),
      h('ol', { class: 'cites' }, m.citations.map((c) => h('li', {},
        h('span', { class: 'cite__n', text: `[${c.ordinal}]` }),
        h('span', { class: 'cite__text' }, c.claim_text || '',
          c.page_number != null ? h('span', { class: 'subtle' }, ' · ', t('chat.page', { n: c.page_number })) : null,
          c.contested ? h('span', { class: 'pill', dataset: { tone: 'warning' } }, ' ', t('chat.contested')) : null)))));
  }

  function researchCard(m) {
    const req = research.get(m.id);
    if (!req) return null;
    const box = h('div', { class: 'notice' }, h('p', { style: 'margin:0', text: t('research.pending') }),
      req.proposed_scope ? h('p', { class: 'subtle', text: typeof req.proposed_scope === 'string'
        ? req.proposed_scope : JSON.stringify(req.proposed_scope) }) : null);
    const decide = async (verb) => {
      try {
        const r = await ctx.http.post(`/chat/research-requests/${req.id}/${verb}`, {}, { retries: 0 });
        research.delete(m.id);
        toast(t('research.done', { state: r.state }));
        render();
      } catch (err) { toast(err.message); }
    };
    box.append(h('div', { class: 'msg__actions' },
      h('button', { class: 'btn btn--primary', type: 'button', onclick: () => decide('approve') }, t('research.approve')),
      h('button', { class: 'btn', type: 'button', onclick: () => decide('reject') }, t('research.reject'))));
    return box;
  }

  // Helpful / not helpful, saved through POST /chat/messages/{id}/feedback. Only when the organisation collects it.
  const rated = new Map();
  function feedbackButtons(m) {
    if (!m.id || ctx.chatConfig?.collect_feedback === false) return [];
    const make = (rating, ic, label) => {
      const b = h('button', { class: 'btn btn--ghost icon-btn', type: 'button', 'aria-label': t(label), title: t(label),
        'aria-pressed': String(rated.get(m.id) === rating), onclick: async () => {
          try { await store.feedback(m.id, rating); rated.set(m.id, rating); toast(t('feedback.thanks')); render(); }
          catch (err) { toast(err.message); }
        } }, icon(ic));
      return b;
    };
    return [make('helpful', 'feedback-up', 'feedback.helpful'), make('not_helpful', 'feedback-down', 'feedback.not_helpful')];
  }

  function messageView(m) {
    if (m.role === 'user') {
      const delivery = m.delivery && m.delivery !== 'confirmed'
        ? h('div', { class: 'delivery', dataset: { state: m.delivery }, role: m.delivery === 'failed' ? 'alert' : null },
            m.delivery === 'pending' ? [h('span', { class: 'spinner', 'aria-hidden': 'true' }), progressText(m.progress)]
              : [t(`delivery.${m.delivery}`), m.error && m.delivery === 'failed' ? ` ${m.error.message}` : '',
                 h('button', { class: 'btn btn--ghost', type: 'button', onclick: () => ask(m.text, m) },
                   icon('action-reprocess'), t('chat.retry'))])
        : null;
      return h('article', { class: 'msg msg--user', dataset: { id: m.id ?? m.localId } },
               h('div', { class: 'msg__body', dir: 'auto', text: m.text }), delivery);
    }
    const copyBtn = h('button', { class: 'btn btn--ghost icon-btn', type: 'button', 'aria-label': t('chat.copy'),
                                  onclick: async () => { await copy(m.text); toast(t('chat.copied')); } },
                      icon('action-copy'));
    const body = m.text ? h('div', { class: 'msg__body', dir: 'auto' }) : null;
    if (body) reveal(body, m);
    const canSave = m.id && m.text?.trim()
      && ['ANSWERED_FROM_KNOWLEDGE', 'PARTIAL_ANSWER', 'CONFLICTED'].includes(m.answer_state);
    const saveBtn = canSave ? h('button', {
      class: 'btn btn--ghost', type: 'button', disabled: savedKnowledge.has(m.id),
      onclick: async (event) => {
        const button = event.currentTarget;
        button.disabled = true;
        try {
          await store.saveKnowledge(m.id);
          savedKnowledge.add(m.id);
          render();
          toast(t('knowledge.saved'));
        } catch (error) {
          button.disabled = false;
          toast(error.message);
        }
      },
    }, t(savedKnowledge.has(m.id) ? 'knowledge.saved' : 'knowledge.save')) : null;
    return h('article', { class: 'msg msg--assistant', dataset: { id: m.id, state: m.answer_state } },
      h('div', { class: 'msg__meta' }, statePill(m.answer_state)),
      body,
      m.limitation ? h('p', { class: 'limitation', dir: 'auto', text: m.limitation }) : null,
      citations(m), researchCard(m),
      h('div', { class: 'msg__actions' }, m.text ? copyBtn : null, saveBtn, ...feedbackButtons(m),
        m.answers_message_id ? h('button', { class: 'btn btn--ghost', type: 'button', onclick: async () => {
          try { await store.regenerate(conversationId, m.answers_message_id, { onEvent: onProviderEvent }); render(); }
          catch (err) { toast(err.message); }
        } }, icon('action-reprocess'), t('chat.regenerate')) : null));
  }

  // What the server is doing right now, from its own stream events — never guessed.
  function progressText(p) {
    if (!p) return t('chat.thinking');
    if (p.name === 'accepted') return t('progress.accepted');
    if (p.name === 'retrieved') return t('progress.retrieved', { n: p.data.units });
    if (p.name === 'generating') return t('progress.generating', { n: p.data.units_consulted });
    return t('chat.thinking');
  }

  // A freshly arrived answer is revealed progressively. The text is already the stored, validated answer; this is
  // presentation only, skipped for reduced motion and for answers loaded from history.
  const revealed = new Set();
  function reveal(node, m) {
    const fresh = m.id && fresh_ids.has(m.id) && !revealed.has(m.id);
    if (!fresh || matchMedia('(prefers-reduced-motion: reduce)').matches) { node.textContent = m.text; return; }
    revealed.add(m.id);
    const words = m.text.split(/(\s+)/);
    let i = 0;
    const step = () => {
      if (!node.isConnected) return;
      i = Math.min(words.length, i + 6);
      node.textContent = words.slice(0, i).join('');
      if (stickToBottom) thread.scrollTop = thread.scrollHeight;
      if (i < words.length) requestAnimationFrame(step);
    };
    step();
  }
  const fresh_ids = new Set();

  function render() {
    clear(inner);
    if (!conversationId || !store.thread(conversationId).messages.length) {
      inner.append(h('div', { class: 'empty' }, h('h2', { text: t('chat.empty_title') }),
                     h('p', { class: 'muted', text: t('chat.empty_body') })));
      ctx.onEmpty?.(true);
    } else {
      ctx.onEmpty?.(false);
      const th = store.thread(conversationId);
      if (!th.loadedAll) {
        inner.append(h('button', { class: 'btn btn--ghost', type: 'button', onclick: async () => {
          const before = thread.scrollHeight;
          await store.loadThread(conversationId, { older: true }).catch((e) => toast(e.message));
          render();
          thread.scrollTop = thread.scrollHeight - before;
        } }, t('chat.load_older')));
      }
      for (const m of th.messages) inner.append(messageView(m));
    }
    if (stickToBottom) thread.scrollTop = thread.scrollHeight;
  }

  async function open(id) {
    inflight?.abort();
    if (conversationId !== null || id !== null) store.setDraft(conversationId, input.value);
    conversationId = id;
    input.value = store.draft(id);
    autosize();
    stickToBottom = true;
    render();
    if (!id) return;
    try {
      await store.loadThread(id);
      await refreshResearch();
    } catch (err) { toast(err.message); }
    if (conversationId === id) render();
  }

  function setHint(text) { hint.textContent = text || ''; }
  function setScopeNotice(text) { scopeNotice.textContent = text || ''; }

  return { thread, form, open, render, setHint, setScopeNotice, ensureConversation, get conversationId() { return conversationId; },
           focus: () => input.focus(), setEnabled: (on) => { input.disabled = !on; syncSend(); },
           notifyMissedProviderEvents };
}
