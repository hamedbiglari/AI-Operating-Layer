#!/usr/bin/env node
/*
 * Browser checks for the Command workspace screen (Step 9F).
 *   Not connected: data-live-wired, the note shown, the body hidden.
 *   Live:   ONE list request (GET /workspace/commands?limit=50) and one
 *           resumable request; list items with state labels (an untitled one
 *           named so); the resume banner; opening a command (one request plus
 *           its versions): title, state chip, frozen-version line, save line,
 *           plan basics (what it will do, what it acts on), result header and
 *           an empty result list, the versions list with Compare; Run sends one
 *           POST and says so; a missing-scope refusal names the fields; a
 *           failed list shows the server message; Persian over live content.
 * Runs on file:// with AI Core mocked in the page and every request
 * recorded. Persian expectations are built from code points, so this file
 * stays ASCII and no rendering can reverse them.
 *
 * Usage: node ui-test-harness/e2e/command-workspace.js
 *   PLAYWRIGHT_CORE, PW_EXE as in knowledge-quickfix.js
 * Exit: 0 all pass, 1 a check failed, 2 the run itself failed.
 */
const path = require('path');
const url = require('url');
const { chromium } = require(process.env.PLAYWRIGHT_CORE || 'playwright-core');

const pageUrl = url.pathToFileURL(path.join(__dirname, '..', 'index.html')).href + '#screen-chat';
const fa = (...codes) => String.fromCharCode(...codes);
const FSI = fa(0x2068), PDI = fa(0x2069), MD = fa(0xB7), EM = fa(0x2014), LQ = fa(0x201C), RQ = fa(0x201D);
const iso = (s) => FSI + s + PDI;
const digits = (s) => s.replace(/[0-9]/g, (d) => String.fromCharCode(0x6F0 + Number(d)));
const FA = {
  completed: fa(0x62A, 0x6A9, 0x645, 0x6CC, 0x644, 0x200C, 0x634, 0x62F, 0x647),
  running: fa(0x62F, 0x631, 0x20, 0x62D, 0x627, 0x644, 0x20, 0x627, 0x62C, 0x631, 0x627),
  untitled: fa(0x628, 0x6CC, 0x200C, 0x639, 0x646, 0x648, 0x627, 0x646),
  frozen: (n, next) => fa(0x646, 0x633, 0x62E, 0x647, 0x654, 0x20) + digits(n) + fa(0x20, 0xB7, 0x20, 0x627, 0x62C, 0x631, 0x627, 0x20, 0x634, 0x62F, 0x647,
    0x20, 0x648, 0x20, 0x641, 0x642, 0x637, 0x200C, 0x62E, 0x648, 0x627, 0x646, 0x62F, 0x646, 0x6CC, 0x20, 0x627, 0x633, 0x62A, 0x20, 0x2014, 0x20, 0x648, 0x6CC,
    0x631, 0x627, 0x6CC, 0x634, 0x60C, 0x20, 0x646, 0x633, 0x62E, 0x647, 0x654, 0x20) + digits(next) + fa(0x20, 0x631, 0x627, 0x20, 0x622, 0x63A, 0x627, 0x632,
    0x20, 0x645, 0x6CC, 0x200C, 0x6A9, 0x646, 0x62F),
  saved: (rev) => fa(0x62F, 0x631) + ' AI Core ' + fa(0x630, 0x62E, 0x6CC, 0x631, 0x647, 0x20, 0x634, 0x62F, 0x20, 0xB7, 0x20, 0x628, 0x627, 0x632, 0x628,
    0x6CC, 0x646, 0x6CC, 0x20) + digits(rev) + '.',
  runningMsg: fa(0x631, 0x648, 0x6CC, 0x20, 0x633, 0x631, 0x648, 0x631, 0x20, 0x62F, 0x631, 0x20, 0x62D, 0x627, 0x644, 0x20, 0x627, 0x62C, 0x631, 0x627, 0x633,
    0x62A, 0x2E, 0x20, 0x645, 0x6CC, 0x200C, 0x62A, 0x648, 0x627, 0x646, 0x6CC, 0x62F, 0x20, 0x627, 0x6CC, 0x646, 0x20, 0x635, 0x641, 0x62D, 0x647, 0x20, 0x631,
    0x627, 0x20, 0x628, 0x628, 0x646, 0x62F, 0x6CC, 0x62F, 0x61B, 0x20, 0x6A9, 0x627, 0x631, 0x20, 0x627, 0x62F, 0x627, 0x645, 0x647, 0x20, 0x645, 0x6CC, 0x200C,
    0x6CC, 0x627, 0x628, 0x62F, 0x2E),
  continueQ: fa(0x6A9, 0x627, 0x631, 0x20, 0x642, 0x628, 0x644, 0x6CC, 0x20, 0x62E, 0x648, 0x62F, 0x20, 0x631, 0x627, 0x20, 0x627, 0x62F, 0x627, 0x645, 0x647,
    0x20, 0x645, 0x6CC, 0x200C, 0x62F, 0x647, 0x6CC, 0x62F, 0x61F),
  waiting: fa(0x62F, 0x631, 0x20, 0x627, 0x646, 0x62A, 0x638, 0x627, 0x631, 0x20, 0x627, 0x62F, 0x627, 0x645, 0x647),
  archive: fa(0x628, 0x627, 0x6CC, 0x6AF, 0x627, 0x646, 0x6CC),
};

let failures = 0;
function check(name, got, want) {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  if (!ok) failures++;
  console.log((ok ? 'PASS ' : 'FAIL ') + name + (ok ? '' : '\n     got  ' + JSON.stringify(got) + '\n     want ' + JSON.stringify(want)));
}

const C1 = { id: 'c1', title: 'Safety review', state: 'completed', archived: false, resumable: false, last_executed_version: 2,
  knowledge_object_id: null, category_id: null,
  current: { version: 2, draft_revision: 5, frozen: true, text: 'Analyze safety studies', intent: 'evidence_research',
    plan: { intent: 'evidence_research', proposed_intent: 'synthesis', description: 'Research the evidence', missing_scope: [], scope: { knowledge_object_id: 'k1' },
      synthesis_plan: { units: 12, packs: 2, calls: 3, estimated_cost: null,
        max_calls: 2, blocked_by: ['reasoning_budget', 'financial_budget_unknown_price'],
        notes: ['3 calls needed, 2 allowed', 'Unknown model price'],
        scope_applied: { claims_excluded_by_filters: { by_terms: 4, by_directness: 5 } } } },
    scope: {}, budget: {}, model_config: {}, execution_state: 'completed', executed_at: '2026-10-30T10:00:00Z', finished_at: '2026-10-30T10:05:00Z',
    result: { claims: [], evidence: [], topics: [], job_status: 'succeeded' } } };
const LIST = [{ id: 'c1', title: 'Safety review', state: 'completed', current_version: 2, current: { text: 'Analyze safety studies' } },
  { id: 'c2', title: null, state: 'running', current_version: 1, current: { text: '' } }];
const VERSIONS = [{ version: 1, execution_state: 'draft', text: 'first try' }, { version: 2, execution_state: 'completed', text: 'Analyze safety studies' }];

function installMock(d) {
  window.__commandFixture = d.c1;
  window.__requests = []; window.__listStatus = 200; window.__planStatus = 200;
  const reply = (body, status) => Promise.resolve(new Response(JSON.stringify(body), { status: status || 200 }));
  window.fetch = (u, opt) => {
    u = String(u); const p = u.slice(u.indexOf('/api/v1') + 7), method = (opt && opt.method) || 'GET';
    window.__requests.push(method + ' ' + p);
    if (p.indexOf('/workspace/commands?') === 0) return window.__listStatus === 200 ? reply({ items: d.list, total: d.list.length }) : reply({ detail: 'workspace offline' }, window.__listStatus);
    if (p === '/workspace/commands/resumable') return reply([{ id: 'c2', title: null, state: 'blocked', offer: ['continue'], error: 'budget reached' }]);
    if (p === '/workspace/commands/c1' && method === 'GET') return reply(window.__commandFixture);
    if (p === '/workspace/commands/c1/versions') return window.__versionsStatus === 500
      ? reply({ detail: 'Unavailable' }, 500) : reply(window.__emptyVersions ? [] : d.versions);
    if (p === '/workspace/commands/c1/versions/2' && window.__emptyVersions)
      return reply({ detail: 'Unavailable' }, 500);
    if (p === '/workspace/commands/c1/compare?a=1&b=2') return reply({ text_diff: [] });
    if (p === '/workspace/commands/c1/versions/1/restore' && method === 'POST')
      return new Promise((resolve) => { window.__finishRestore = () => resolve(reply({})); });
    if (p === '/workspace/commands/c1/draft' && method === 'PUT') {
      const body = JSON.parse(opt.body);
      (window.__draftRequests ||= []).push(body);
      if (window.__draftStatus === 409) return reply({ detail: { server_text: 'Server draft', server_revision: 8 } }, 409);
      const saved = () => reply({ version: {
        ...window.__commandFixture.current, text: body.text, draft_revision: body.base_revision + 1
      } });
      if (window.__holdDraft) {
        window.__holdDraft = false;
        return new Promise((resolve) => { window.__releaseDraft = () => resolve(saved()); });
      }
      return saved();
    }
    if (p === '/workspace/commands/c1/run' && method === 'POST') return reply({});
    if (p === '/workspace/commands/c1/plan' && method === 'POST') return window.__planStatus === 200 ? reply({}) : reply({ detail: { missing_scope: ['knowledge_object_id'] } }, 422);
    return reply({ items: [], total: 0 });
  };
}

(async () => {
  const browser = await chromium.launch(process.env.PW_EXE ? { executablePath: process.env.PW_EXE } : {});
  const width = Number(process.env.AIOL_E2E_WIDTH || 1440);
  const page = await browser.newPage({ viewport: { width, height: width < 600 ? 844 : 900 } });
  await page.goto(pageUrl);
  const settle = () => page.waitForTimeout(250);
  const lang = async (l) => { await page.selectOption('#pick-lang', l); await settle(); };
  async function checkLayout(language) {
    const layout = await page.locator('#ws-editor').evaluate((panel) => [
      document.documentElement.lang, getComputedStyle(panel).direction,
      panel.clientWidth > 0 && panel.scrollWidth <= panel.clientWidth + 1,
      document.documentElement.scrollWidth <= window.innerWidth + 1
    ]);
    check('workspace layout at ' + width + 'px in ' + language, layout,
      [language, language === 'fa' ? 'rtl' : 'ltr', true, true]);
  }
  const connect = async () => { await page.evaluate(() => window.AIOL_LIVE_CONNECT('http://core.test', 'tok')); await settle(); };
  const requests = () => page.evaluate(() => (window.__requests || []).filter((r) => r.indexOf('/workspace/') !== -1));
  const view = () => page.evaluate(() => {
    const $ = (id) => document.getElementById(id), t = (id) => $(id).textContent;
    return {
      items: Array.from(document.querySelectorAll('#ws-items .ws-item')).map((b) => [b.querySelector('.ws-item-title').textContent, b.querySelector('.ws-item-meta').textContent]),
      empty: document.querySelector('#ws-items .aic-empty') ? document.querySelector('#ws-items .aic-empty').textContent : null,
      resume: $('ws-resume').hidden ? null : t('ws-resume-text'),
      editor: !$('ws-editor').hidden,
      head: [t('ws-title'), t('ws-state'), t('ws-ver')], save: t('ws-save'), archive: t('ws-archive'),
      plan: Array.from(document.querySelectorAll('#ws-plan-out p')).map((p) => p.textContent),
      result: Array.from(document.querySelectorAll('#ws-result > *')).map((n) => n.textContent),
      versions: Array.from(document.querySelectorAll('#ws-versions li')).map((li) => li.textContent),
      msg: t('ws-msg'),
    };
  });

  // Not connected.
  check('data-live-wired; note shown, body hidden', await page.evaluate(() => [
    document.getElementById('screen-chat').hasAttribute('data-live-wired'), !document.querySelector('#screen-chat .kx-note').hidden,
    document.querySelector('#screen-chat .kx-body').hidden]), [true, true, true]);

  // Live.
  await page.evaluate(installMock, { list: LIST, c1: C1, versions: VERSIONS });
  await connect();
  check('ONE list request and one resumable request', await requests(), ['GET /workspace/commands?limit=50', 'GET /workspace/commands/resumable']);
  let v = await view();
  check('list items: titles (untitled named), state labels', v.items, [['Safety review', 'Completed ' + MD + ' v2'], ['Untitled', 'Running ' + MD + ' v1']]);
  check('the body is visible in live mode', await page.evaluate(() => getComputedStyle(document.querySelector('#screen-chat .kx-body')).display !== 'none'), true);
  check('resume banner', v.resume, 'Continue your previous task? Untitled ' + EM + ' Waiting to continue ' + EM + ' budget reached');

  // Open a command.
  let before = (await requests()).length;
  await page.click('#ws-items .ws-item'); await settle();
  v = await view();
  check('open: the command, then its versions (and the list again)', (await requests()).slice(before),
    ['GET /workspace/commands/c1', 'GET /workspace/commands/c1/versions', 'GET /workspace/commands?limit=50']);
  check('editor header and save line', [v.editor, v.head, v.save, v.archive], [true,
    ['Safety review', 'Completed', 'Version 2 ' + MD + ' has run, read-only ' + EM + ' editing starts version 3'], 'Saved to AI Core ' + MD + ' revision 5.', 'Archive']);
  check('plan basics', v.plan.slice(0, 2), ['It will: ' + iso('Research the evidence') + ' (you chose this; the text suggested ' + LQ + iso('synthesis') + RQ + ')',
    'Acts on: ' + iso('knowledge object id = k1')]);
  await checkLayout('en');
  check('result header and the empty claim list', [v.result[0].indexOf('Version 2 ' + MD + ' Completed ' + MD + ' started ') === 0, v.result[1]],
    [true, 'No claims recorded on this page.']);
  check('versions list with Compare on v2', v.versions, ['v1 ' + MD + ' Draft ' + MD + ' first try View Restore as a new draft',
    'v2 ' + MD + ' Completed ' + MD + ' Analyze safety studies View Restore as a new draft Compare with v1']);

  // Run: one POST, then the message.
  before = (await requests()).length;
  await page.evaluate(() => { document.getElementById('ws-run').disabled = false; });
  await page.click('#ws-run'); await settle();
  check('Run: one POST, the message', [(await requests()).slice(before)[0], (await view()).msg],
    ['POST /workspace/commands/c1/run', 'Running on the server. You can close this page; it will keep going.']);

  // A missing-scope refusal names the fields.
  await page.evaluate(() => { window.__planStatus = 422; });
  await page.click('#ws-plan'); await settle();
  check('missing scope: the fields named', (await view()).msg, 'Set ' + iso('knowledge object id') + ' first (open ' + LQ + 'Scope, model and budget' + RQ + ').');
  await page.evaluate(() => { window.__planStatus = 200; });

  // Persian over live content (an identity entry would hang here).
  await page.click('#ws-items .ws-item'); await settle();
  await page.evaluate(() => { document.getElementById('ws-run').disabled = false; });
  await page.click('#ws-run'); await settle();
  await lang('fa');
  v = await view();
  await checkLayout('fa');
  check('fa: list state and untitled', [v.items[0][1], v.items[1][0]], [FA.completed + ' ' + MD + ' v2', FA.untitled]);
  check('fa: state chip, frozen line, save line, Archive', [v.head[1], v.head[2], v.save, v.archive], [FA.completed, FA.frozen('2', '3'), FA.saved('5'), FA.archive]);
  check('fa: the Run message', v.msg, FA.runningMsg);
  check('fa: synthesis counts, unknown cost, budget reason and filters', [
    v.plan[2].includes('\u06f1\u06f2'),
    await page.locator('#ws-plan-out').getByText('هزینهٔ برآوردی نامشخص است.', { exact: false }).count(),
    await page.locator('#ws-plan-out').getByText('مدلی با قیمت مشخص انتخاب کنید', { exact: false }).count(),
    await page.locator('#ws-plan-out li').first().textContent(),
    await page.locator('#ws-plan-out li').last().textContent(),
    /\u06f4.*\u06f5/.test(v.plan[v.plan.length - 1])
  ], [true, 1, 1, '۳ فراخوانی مدل لازم است و سقف مجاز ۲ فراخوانی است.',
    'سقف هزینه تعیین شده، اما قیمت مدل نامشخص است.', true]);
  check('fa: scope label translates and the topic ID is preserved',
    v.plan.some((line) => line.includes('\u0634\u0646\u0627\u0633\u0647\u0654 \u0645\u0648\u0636\u0648\u0639 = k1')), true);
  check('fa: the plan description and suggested intent translate',
    [v.plan[0].includes('\u0634\u0648\u0627\u0647\u062f \u0631\u0627 \u0628\u0631\u0631\u0633\u06cc \u0645\u06cc\u200c\u06a9\u0646\u062f'),
      v.plan[0].includes('\u0633\u0646\u062a\u0632')], [true, true]);
  check('fa: result empty states and job status', v.result.slice(2), [
    '\u0634\u0648\u0627\u0647\u062f\u06cc \u062b\u0628\u062a \u0646\u0634\u062f\u0647 \u0627\u0633\u062a.',
    '\u0645\u0648\u0636\u0648\u0639\u06cc \u06cc\u0627\u0641\u062a \u0646\u0634\u062f.',
    '\u0648\u0636\u0639\u06cc\u062a \u06a9\u0627\u0631 \u00b7 \u0645\u0648\u0641\u0642'
  ]);
  check('fa: version number and actions translate', await page.locator('#ws-versions li').first().evaluate((row) => [
    row.querySelector('strong').textContent,
    ...Array.from(row.querySelectorAll('button'), (button) => button.textContent)
  ]), ['\u0646\u0633\u062e\u0647\u0654 \u06f1', '\u062f\u06cc\u062f\u0646',
    '\u0628\u0627\u0632\u06af\u0631\u062f\u0627\u0646\u062f\u0646 \u0628\u0647\u200c\u0639\u0646\u0648\u0627\u0646 \u067e\u06cc\u0634\u200c\u0646\u0648\u06cc\u0633 \u062c\u062f\u06cc\u062f']);
  check('fa: resume banner', v.resume, FA.continueQ + ' ' + FA.untitled + ' ' + EM + ' ' + FA.waiting + ' ' + EM + ' budget reached');
  await page.evaluate(() => {
    Object.assign(window.__commandFixture.current.plan.synthesis_plan, {
      estimated_cost: 12.5, max_cost: 10, blocked_by: ['financial_budget']
    });
  });
  await page.locator('#ws-items .ws-item').first().click();
  await settle();
  check('fa: spending-limit warning keeps both amounts', await page.locator('#ws-plan-out li').textContent(),
    'هزینهٔ برآوردی ۱۲٫۵ از سقف ۱۰ بیشتر است.');
  check('fa: known-price warning suggests reviewing the partial-run option',
    await page.locator('#ws-plan-out').getByText('گزینهٔ اجرای جزئی را بررسی کنید', { exact: false }).count(), 1);
  await lang('en');

  const compare = page.locator('#ws-versions').getByRole('button', { name: 'Compare with v1', exact: true });
  await compare.click();
  await page.locator('#ws-versions .ws-diff').waitFor();
  await compare.click();
  await settle();
  check('comparison replaces the previous output', await page.locator('#ws-versions .ws-diff').count(), 1);
  await page.evaluate(() => { window.__draftStatus = 409; document.getElementById('ws-run').disabled = false; });
  const runCount = (await requests()).filter((r) => r === 'POST /workspace/commands/c1/run').length;
  await page.locator('#ws-text').fill('Unsaved conflict');
  check('editing invalidates the displayed plan immediately', await page.locator('#ws-plan-out p').count(), 0);
  await page.click('#ws-run');
  await page.getByRole('button', { name: 'Keep mine', exact: true }).waitFor();
  check('save conflict prevents running the stale draft',
    (await requests()).filter((r) => r === 'POST /workspace/commands/c1/run').length, runCount);
  await lang('fa');
  check('conflict recovery buttons translate', await page.locator('#ws-save button').last().innerText(), 'نسخهٔ خودم را نگه دار');
  await lang('en');
  await page.evaluate(() => { window.__draftStatus = 200; window.__holdDraft = true; });
  await page.getByRole('button', { name: 'Keep mine', exact: true }).click();
  await page.waitForFunction(() => typeof window.__releaseDraft === 'function');
  await page.locator('#ws-text').fill('Newest draft');
  await page.evaluate(() => window.__releaseDraft());
  await page.waitForFunction(() => window.__draftRequests.at(-1).text === 'Newest draft');
  check('queued autosave uses the revision of the earlier save', await page.evaluate(() =>
    window.__draftRequests.slice(-2).map((r) => [r.text, r.base_revision])), [['Unsaved conflict', 8], ['Newest draft', 9]]);
  const restore = page.locator('#ws-versions').getByRole('button', { name: 'Restore as a new draft', exact: true }).first();
  await restore.click();
  await page.waitForFunction(() => typeof window.__finishRestore === 'function');
  check('restore stays disabled while pending', await restore.isDisabled(), true);
  await page.evaluate(() => window.__finishRestore());
  await page.waitForFunction(() => document.querySelector('#ws-versions button:nth-of-type(2)')?.disabled === false);
  check('back to English', (await view()).head[1], 'Completed');

  await page.evaluate(() => {
    window.__commandFixture.last_executed_version = null;
    window.__commandFixture.current.frozen = false;
  });
  await page.locator('#ws-items .ws-item').first().click();
  await settle();
  check('empty result before first execution', await page.locator('#ws-result').innerText(), 'Nothing has run yet.');
  await lang('fa');
  check('empty result translates in place', await page.locator('#ws-result').innerText(), 'هنوز چیزی اجرا نشده است.');
  await lang('en');
  await page.evaluate(() => { window.__emptyVersions = true; window.__commandFixture.last_executed_version = 2; });
  await page.locator('#ws-items .ws-item').first().click();
  await settle();
  check('empty history and missing last result are explained',
    [await page.locator('#ws-versions').innerText(), await page.locator('#ws-result').innerText()],
    ['No command versions yet.', 'Could not load the last result.']);
  await page.evaluate(() => { window.__versionsStatus = 500; });
  await page.locator('#ws-items .ws-item').first().click();
  await settle();
  check('history failure is visible', await page.locator('#ws-versions').innerText(), 'Could not load command versions.');

  await page.evaluate(() => {
    window.__commandFixture.title = null;
    window.__commandFixture.current.frozen = true;
    localStorage.setItem('aiol-ws-c1', '');
  });
  await page.locator('#ws-items .ws-item').first().click();
  await settle();
  check('a cleared local draft can be recovered from a frozen version',
    await page.locator('#ws-save').getByRole('button', { name: 'Use it', exact: true }).count(), 1);
  await page.evaluate(() => { window.__commandFixture.title = 'Safety review'; });
  await page.locator('#ws-items .ws-item').first().click();
  await settle();
  await lang('fa');
  check('language switch preserves the loaded command title', await page.locator('#ws-title').innerText(), 'Safety review');
  await lang('en');

  check('command page field has a unique ID',
    (await page.locator('#ws-page').evaluateAll((nodes) => nodes.map((node) => node.tagName))), ['INPUT']);
  const draftCount = await page.evaluate(() => window.__draftRequests.length);
  for (const [id, value, reset] of [
    ['ws-page', '1.5', ''], ['ws-ctx', '2000001', '24000'], ['ws-out', '64001', '2000'],
    ['ws-calls', '0', ''], ['ws-cost', '-1', '']
  ]) {
    await page.evaluate(([field, invalid]) => {
      const node = document.getElementById(field);
      node.value = invalid;
      node.dispatchEvent(new Event('change'));
    }, [id, value]);
    await page.click('#ws-plan');
    check('invalid draft field is marked and focused: ' + id, [
      await page.locator('#' + id).getAttribute('aria-invalid'),
      await page.evaluate(() => document.activeElement.id)
    ], ['true', id]);
    await page.evaluate(([field, valid]) => { document.getElementById(field).value = valid; }, [id, reset]);
  }
  check('invalid values never reach draft endpoint', await page.evaluate(() => window.__draftRequests.length), draftCount);
  await page.evaluate(() => {
    document.getElementById('ws-page').value = '7';
    document.getElementById('ws-cost').value = '0.004';
    document.getElementById('ws-cost').dispatchEvent(new Event('change'));
  });
  await page.waitForFunction((before) => window.__draftRequests.length > before, draftCount);
  check('page number and fractional spending limit are preserved', await page.evaluate(() => {
    const body = window.__draftRequests.at(-1);
    return [body.scope.page, body.budget.max_cost];
  }), [7, 0.004]);

  // A failed list shows the server message.
  await page.evaluate(() => { window.__listStatus = 500; });
  await page.selectOption('#ws-filter', 'draft'); await settle();
  check('500: the server message', (await view()).msg, iso('workspace offline'));

  await browser.close();
  console.log(failures ? failures + ' FAILED' : 'ALL PASSED');
  process.exit(failures ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(2); });
