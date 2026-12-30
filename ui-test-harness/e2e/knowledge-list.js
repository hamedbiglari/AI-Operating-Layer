#!/usr/bin/env node
/*
 * Component-level browser checks for the live Knowledge list (Step 6).
 *   Part A: columns, sort headers and the Sort label, row and card content in
 *           English and Persian, the Research workspace button.
 *   Part B: search (debounce, Enter, Escape, stale replies dropped, busy
 *           cleared only by the newest), the filter panel and its chips, the
 *           sort panel, Show finished (state from the response, search kept),
 *           paging (no second request while one is out), page 1 after every
 *           control, reconnecting (wired once), and New knowledge object.
 *   Part C: a failed request leaves no rows and no pager, Retry repeats it, a
 *           slow failure that lost the race is ignored, 401/403 offer Reconnect,
 *           and the two empty states with their actions. Reloads dim the rows
 *           in place, move nothing above the list and keep focus on the
 *           control used (or its replacement); the first load says Loading
 *           where the rows go.
 *   C4:     sample counts, dates and button names come from templates and
 *           switch to Persian; the error state in Persian.
 *   C5:     the Cards toggle label, placeholder contrast in both themes, a
 *           heading scrolled to the top clears the sticky bar (1440 and 390
 *           px), and whole words in the sample name cells at 390 px.
 * Runs on file:// with GET /knowledge/overview mocked in the page and every
 * request recorded. Persian expectations are built from code points, so this
 * file stays ASCII and no rendering can reverse them.
 *
 * Usage: node ui-test-harness/e2e/knowledge-list.js
 *   PLAYWRIGHT_CORE, PW_EXE as in knowledge-quickfix.js
 * Exit: 0 all pass, 1 a check failed, 2 the run itself failed.
 */
const path = require('path');
const url = require('url');

const { chromium } = require(process.env.PLAYWRIGHT_CORE || 'playwright-core');
const pageUrl = url.pathToFileURL(path.join(__dirname, '..', 'index.html')).href + '#screen-knowledge';
const fa = (...codes) => String.fromCharCode(...codes);
const DOT = ' ' + String.fromCharCode(0xB7) + ' ', FSI = String.fromCharCode(0x2068), PDI = String.fromCharCode(0x2069);
const FA = {
  knowledgeObject: fa(0x67E, 0x631, 0x648, 0x646, 0x62F, 0x647, 0x20, 0x62F, 0x627, 0x646, 0x634),
  actionNeeded: fa(0x627, 0x642, 0x62F, 0x627, 0x645, 0x20, 0x644, 0x627, 0x632, 0x645),
  plant: fa(0x6AF, 0x6CC, 0x627, 0x647),
  sevenConflicts: fa(0x6F7, 0x20, 0x62A, 0x639, 0x627, 0x631, 0x636, 0x20, 0x628, 0x631, 0x627, 0x6CC, 0x20, 0x631, 0x641, 0x639),
  twoGapsOneEvidence: fa(0x6F2, 0x20, 0x634, 0x6A9, 0x627, 0x641, 0x20, 0xB7, 0x20, 0x6F1, 0x20, 0x634, 0x627, 0x647, 0x62F),
  none: fa(0x647, 0x6CC, 0x686),
  sortName: fa(0x645, 0x631, 0x62A, 0x628, 0x200C, 0x633, 0x627, 0x632, 0x6CC, 0x3A, 0x20, 0x646, 0x627, 0x645),
  jalaliDate: fa(0x6F1, 0x20, 0x622, 0x628, 0x627, 0x646, 0x20, 0x6F1, 0x6F4, 0x6F0, 0x6F5),
  thousands: fa(0x6F1, 0x66C, 0x6F2, 0x6F3, 0x6F4),
  all: fa(0x647, 0x645, 0x647),
  showFinished: fa(0x646, 0x645, 0x627, 0x6CC, 0x634, 0x20, 0x62A, 0x645, 0x627, 0x645, 0x200C, 0x634, 0x62F, 0x647, 0x200C, 0x647, 0x627),
  open21: fa(0x6F2, 0x6F1, 0x20, 0x628, 0x627, 0x632),
  sampleDate: fa(0x6F1, 0x6F3, 0x20, 0x634, 0x647, 0x631, 0x6CC, 0x648, 0x631, 0x20, 0x6F1, 0x6F4, 0x6F0, 0x6F5),
  researchAgainFor: fa(0x627, 0x62C, 0x631, 0x627, 0x6CC, 0x20, 0x645, 0x62C, 0x62F, 0x62F, 0x20, 0x67E, 0x698, 0x648, 0x647, 0x634, 0x20, 0x628, 0x631, 0x627, 0x6CC, 0x20),
  displayMode: fa(0x62D, 0x627, 0x644, 0x62A, 0x20, 0x646, 0x645, 0x627, 0x6CC, 0x634),
  retry: fa(0x62A, 0x644, 0x627, 0x634, 0x20, 0x645, 0x62C, 0x62F, 0x62F),
  loadFailed: (error) => fa(0x628, 0x627, 0x631, 0x6AF, 0x630, 0x627, 0x631, 0x6CC, 0x20, 0x67E, 0x631, 0x648, 0x646, 0x62F, 0x647, 0x200C, 0x647, 0x627, 0x6CC, 0x20, 0x62F, 0x627, 0x646, 0x634, 0x20, 0x646, 0x627, 0x645, 0x648, 0x641, 0x642, 0x20, 0x628, 0x648, 0x62F, 0x20, 0x28) + FSI + error + PDI + fa(0x29, 0x2E),
  reconnect: fa(0x627, 0x62A, 0x635, 0x627, 0x644, 0x20, 0x62F, 0x648, 0x628, 0x627, 0x631, 0x647),
  denied401: fa(0x41, 0x49, 0x20, 0x43, 0x6F, 0x72, 0x65, 0x20, 0x62A, 0x648, 0x6A9, 0x646, 0x20, 0x62F, 0x633, 0x62A, 0x631, 0x633, 0x6CC, 0x20, 0x631, 0x627, 0x20, 0x646, 0x67E, 0x630, 0x6CC, 0x631, 0x641, 0x62A, 0x20, 0x28) + FSI + 'HTTP 401' + PDI + fa(0x29, 0x2E, 0x20, 0x645, 0x645, 0x6A9, 0x646, 0x20, 0x627, 0x633, 0x62A, 0x20, 0x645, 0x646, 0x642, 0x636, 0x6CC, 0x20, 0x634, 0x62F, 0x647, 0x20, 0x628, 0x627, 0x634, 0x62F, 0x2E),
  pager: fa(0x646, 0x645, 0x627, 0x6CC, 0x634, 0x20, 0x6F1, 0x20, 0x62A, 0x627, 0x20, 0x6F2, 0x6F5, 0x20, 0x627, 0x632, 0x20, 0x6F1, 0x6F2, 0x6F0),
};

let failures = 0;
function check(name, got, want) {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  if (!ok) failures++;
  console.log((ok ? 'PASS ' : 'FAIL ') + name + (ok ? '' : '\n     got  ' + JSON.stringify(got) + '\n     want ' + JSON.stringify(want)));
}

const ITEMS = [
  { id: 'a', canonical_name: 'Toranjebin', object_type: 'plant', status: 'in_review', updated_at: '2026-10-23T10:00:00Z',
    counts: { sources: 1234, claims: 40, claims_conflicting: 7, evidence: 20, evidence_verified: 12, evidence_pending_review: 0, gaps_open: 0 } },
  { id: 'b', canonical_name: 'Khorasan', object_type: 'region', status: 'published', updated_at: '2026-10-22T10:00:00Z',
    counts: { sources: 3, claims: 5, claims_conflicting: 0, evidence: 4, evidence_verified: 3, evidence_pending_review: 1, gaps_open: 2 } },
  { id: 'c', canonical_name: 'Thyme', object_type: 'concept', status: 'draft', updated_at: '2026-10-21T10:00:00Z',
    counts: { sources: 0, claims: 0, claims_conflicting: 0, evidence: 0, evidence_verified: 0, evidence_pending_review: 0, gaps_open: 0 } },
];

// The mock: answers /knowledge/overview from the query (a search returns one
// "<search>-result" row; window.__total fakes a long list; search=slow answers
// late, window.__delay holds every other overview reply back), echoes
// include_finished as finished_visible unless window.__forceFinished is set, and
// records every overview query and every POST body. window.__fail answers every
// overview request with that HTTP status, search=boom fails late, and
// window.__empty returns no rows.
function installMock(items) {
  window.__requests = []; window.__posts = []; window.__total = 0; window.__forceFinished = null; window.__created = null; window.__delay = 0;
  window.__fail = 0; window.__empty = false;
  // The lifecycle controls read the signed-in role once per connection. Set
  // the owner before AIOL_LIVE_CONNECT; mutating this mock later would leave
  // the cached viewer role in place and correctly hide the editor.
  window.__graphRole = 'owner'; window.__relationshipPatches = [];
  window.__savedViews = []; window.__savedViewRequests = [];
  const respond = (body, status, delay) => new Promise((ok) => setTimeout(() => ok(new Response(JSON.stringify(body), { status: status || 200 })), delay || 0));
  window.fetch = (u, opts) => {
    u = String(u); opts = opts || {};
    if (u.endsWith('/api/v1/auth/me')) return respond({ user: { role: window.__graphRole } });
    if (u.includes('/api/v1/relationships/views')) {
      const method = opts.method || 'GET';
      window.__savedViewRequests.push(method);
      if (method === 'POST') {
        const view = { ...JSON.parse(opts.body), id: 'my-view' };
        window.__savedViews.push(view);
        return respond(view, 201);
      }
      if (method === 'DELETE') {
        window.__savedViews = [];
        return Promise.resolve(new Response(null, { status: 204 }));
      }
      if (u.includes('/my-view/nodes?')) return respond({
        items: [{ node_type: 'entity', node_id: 'entity-1', canonical_name: 'Saved mannitol' }], total: 1,
      });
      return respond({ items: window.__savedViews, total: window.__savedViews.length });
    }
    if (/\/api\/v1\/relationships\/edge-\d+$/.test(u) && opts.method === 'PATCH') {
      const payload = typeof opts.body === 'string' ? JSON.parse(opts.body) : opts.body;
      window.__relationshipPatches.push({ url: u, status: payload.status });
      return respond({ id: u.split('/').pop(), status: payload.status });
    }
    if (u.includes('/api/v1/relationships/nodes/search?')) {
      const q = new URLSearchParams(u.slice(u.indexOf('?') + 1));
      window.__graphNodeRequests = (window.__graphNodeRequests || []).concat(q.toString());
      const offset = Number(q.get('offset'));
      if (q.get('q') === 'origin') return respond({ items: [{ node_type: 'knowledge_object', node_id: 'a',
        canonical_name: 'Toranjebin', subtype: 'plant', parent_knowledge_object_id: null, language: 'en' }], total: 1, limit: 25, offset });
      const names = Array.from({ length: offset ? 1 : 25 }, (_, i) => ({ node_type: 'entity',
        node_id: offset ? 'entity-26' : 'entity-' + (i + 1), canonical_name: offset ? 'Mannitol' : 'Mannitol ' + (i + 1),
        subtype: 'compound', parent_knowledge_object_id: 'a', language: 'en' }));
      return respond({ items: names, total: 26, limit: 25, offset });
    }
    if (u.includes('/api/v1/relationships/paths?')) {
      const q = new URLSearchParams(u.slice(u.indexOf('?') + 1));
      window.__graphPathRequests = (window.__graphPathRequests || []).concat(q.toString());
      return respond([{ nodes: [{ node_type: 'knowledge_object', node_id: 'a' }, { node_type: 'entity', node_id: 'entity-1' }],
        steps: [{ relationship_id: 'edge-0', traversal_direction: 'reverse', source: { node_type: 'entity', node_id: 'entity-1' },
          predicate: 'related_to', target: { node_type: 'knowledge_object', node_id: 'a' }, status: 'disputed', confidence: null,
          evidence_count: 1, supporting_count: 1, opposing_count: 0 }], length: 1 }]);
    }
    if (u.endsWith('/api/v1/relationships/audit/summary')) {
      window.__auditRequests = (window.__auditRequests || 0) + 1;
      return respond({ total_relationships: 2, recorded_relationships: 1, disputed_relationships: 1,
        superseded_relationships: 0, without_source_reference: 1, relationships_with_evidence: 1,
        relationships_without_evidence: 1, supporting_evidence_links: 1, contradicting_evidence_links: 0,
        mixed_evidence_links: 0, neutral_evidence_links: 0 });
    }
    if (u.includes('/api/v1/relationships/nodes/') && u.includes('/neighborhood?')) {
      const q = new URLSearchParams(u.slice(u.indexOf('?') + 1));
      window.__neighborhoodRequests = (window.__neighborhoodRequests || []).concat(q.toString());
      const isRoot = u.includes('/nodes/knowledge_object/a/neighborhood?');
      const isSecondPage = isRoot && Number(q.get('offset')) > 0;
      if (isSecondPage && window.__failNeighborhoodPage) {
        window.__failNeighborhoodPage = false;
        return respond({ detail: 'temporary failure' }, 500);
      }
      const neighbor = isSecondPage
        ? { node_type: 'knowledge_object', node_id: 'b', canonical_name: 'Saffron', subtype: 'plant', parent_knowledge_object_id: null, language: 'en' }
        : { node_type: 'entity', node_id: 'entity-1', canonical_name: 'Mannitol', subtype: 'compound', parent_knowledge_object_id: 'a', language: 'en' };
      return respond({ root: isRoot
        ? { node_type: 'knowledge_object', node_id: 'a', canonical_name: 'Toranjebin', subtype: 'plant', parent_knowledge_object_id: null, language: 'en' }
        : { node_type: 'entity', node_id: 'entity-1', canonical_name: 'Mannitol', subtype: 'compound', parent_knowledge_object_id: 'a', language: 'en' },
        nodes: isRoot ? [neighbor] : [],
        relationships: isRoot ? [{ id: isSecondPage ? 'edge-n2' : 'edge-n1', organization_id: 'org-1', subject_type: 'knowledge_object', subject_id: 'a',
          predicate: isSecondPage ? 'related_to' : 'contains', object_type: neighbor.node_type, object_id: neighbor.node_id, confidence: null, source_id: 'source-1',
          status: 'disputed', created_at: '2026-11-29T00:00:00Z', updated_at: '2026-11-29T00:00:00Z' }] : [],
        total: isRoot ? 2 : 0, limit: 50, offset: Number(q.get('offset')) });
    }
    if (u.includes('/api/v1/relationships?')) {
      const q = new URLSearchParams(u.slice(u.indexOf('?') + 1));
      window.__graphRequests = (window.__graphRequests || []).concat(q.toString());
      if (window.__graphFail) return respond({}, 500);
      const offset = Number(q.get('offset'));
      return respond({ total: 51, items: Array.from({ length: offset ? 1 : 50 }, (_, i) => ({
        id: 'edge-' + (offset + i), subject_type: 'knowledge_object', subject_id: 'a',
        predicate: 'related_to', object_type: 'knowledge_object', object_id: 'b',
        status: 'disputed', source_id: offset + i === 0 ? 'source-1' : null })) });
    }
    if (u.includes('/api/v1/relationships/edge-0/evidence?')) {
      window.__evidenceRequests = (window.__evidenceRequests || []).concat('links');
      return respond({ items: [{ id: 'edge-link-1', relationship_id: 'edge-0', evidence_id: 'evidence-1', relation: 'supports' }], total: 1 });
    }
    if (u.endsWith('/api/v1/evidence/evidence-1')) {
      window.__evidenceRequests = (window.__evidenceRequests || []).concat('detail');
      return respond({ id: 'evidence-1', summary: 'A traceable finding', status: 'draft', page_number: 12, source_id: 'source-1' });
    }
    if (u.endsWith('/api/v1/knowledge') && opts.method === 'POST') {
      const body = JSON.parse(opts.body); window.__posts.push(body);
      window.__created = Object.assign({ id: 'new1', status: 'draft', updated_at: '2026-10-24T08:00:00Z' }, body);
      return respond(window.__created, 201);
    }
    if (u.includes('/knowledge/overview?')) {
      const q = new URLSearchParams(u.slice(u.indexOf('?') + 1)); window.__requests.push(q.toString());
      const limit = Number(q.get('limit')), offset = Number(q.get('offset')), search = q.get('search');
      if (search === 'boom') return respond({}, 500, 400);
      if (window.__fail) return respond({}, window.__fail, window.__delay);
      let list = items.slice();
      if (window.__created && window.__created.showOnPage !== false) {
        list = [Object.assign({ counts: items[2].counts }, window.__created)].concat(list);
      }
      if (search) list = [Object.assign({}, items[0], { id: 's-' + search, canonical_name: search + '-result' })];
      if (window.__empty) list = [];
      let total = list.length;
      if (window.__total) {
        total = window.__total;
        list = Array.from({ length: Math.max(0, Math.min(limit, total - offset)) }, (_, i) =>
          Object.assign({}, items[i % 3], { id: 'p' + (offset + i), canonical_name: 'Item ' + (offset + i) }));
      }
      const visible = window.__forceFinished === null ? q.get('include_finished') === 'true' : window.__forceFinished;
      const body = { items: list, total, limit, offset, finished_visible: visible };
      if (window.__heldOverview) {
        return new Promise((resolve) => window.__heldOverview.push(() => resolve(respond(body))));
      }
      return respond(body, 200, search === 'slow' ? 600 : window.__delay);
    }
    const one = items.find((i) => u.endsWith('/knowledge/' + i.id));
    if (one) return respond(one);
    return respond({ items: [], total: 0, limit: 20, offset: 0 }, u.includes('/users/me/preferences') ? 404 : 200);
  };
}

(async () => {
  const browser = await chromium.launch(process.env.PW_EXE ? { executablePath: process.env.PW_EXE } : {});
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  page.on('pageerror', (e) => { failures++; console.log('PAGE ERROR ' + e.message); });
  await page.goto(pageUrl);
  const settle = (ms) => page.waitForTimeout(ms || 150);
  const requests = () => page.evaluate(() => window.__requests);
  const last = async () => (await requests()).slice(-1)[0];
  const param = (q, k) => new URLSearchParams(q).get(k);

  // Before connecting: creating needs AI Core.
  check('sample mode: New knowledge object is disabled and says why', await page.$eval('#screen-knowledge .page-actions .btn--primary',
    (b) => [b.disabled, b.title]), [true, 'Connect AI Core to create']);
  const sampleRow = () => page.evaluate(() => {
    const r = document.querySelector('#know-view-table tbody tr[data-entity="taranjebin"]');
    return [r.querySelector('[data-sample-open]').textContent, r.querySelector('[data-label="Action needed"]').textContent,
      r.querySelector('.updated-cell').textContent, r.querySelector('[data-sample-name]').textContent, r.querySelector('bdi[dir="ltr"]').textContent,
      document.querySelector('#screen-knowledge .view-toggle').getAttribute('aria-label')];
  });
  const latin = 'Toranjebin' + DOT + 'Alhagi manna';
  check('sample row: counts, date and button name from templates, Latin subtitle in <bdi>', await sampleRow(),
    ['21 open', '7 conflicts to resolve', '4 Sept 2026', 'Research again for ' + FSI + latin + PDI, latin, 'Display mode']);
  await page.selectOption('#pick-lang', 'fa'); await settle();
  check('fa sample row: Persian counts, Jalali date, Latin name kept', await sampleRow(),
    [FA.open21, FA.sevenConflicts, FA.sampleDate, FA.researchAgainFor + FSI + latin + PDI, latin, FA.displayMode]);
  check('fa policy note: the semicolon follows the link with no space', await page.$eval('#screen-knowledge .callout a[href="#screen-sources"]',
    (a) => a.nextSibling.nodeValue.slice(0, 2)), fa(0x61B, 0x20));
  await page.selectOption('#pick-lang', 'en'); await settle();
  check('en sample row restored', (await sampleRow())[0], '21 open');

  await page.evaluate(installMock, ITEMS);
  await page.evaluate(() => { window.__delay = 300; window.AIOL_LIVE_CONNECT('http://core.test', 'tok'); });
  await settle(100);
  check('first load: no sample rows under live headers; Loading where the rows go, not in the panel', await page.evaluate(() => {
    const s = document.querySelector('#screen-knowledge .know-list-status');
    return [document.querySelectorAll('#know-view-table tbody tr').length, document.querySelectorAll('#know-view-grid > *').length,
      s.dataset.state, s.querySelector('p').textContent, document.querySelector('#live-screen-knowledge .live-state').hidden];
  }), [0, 0, 'loading', 'Loading' + String.fromCharCode(0x2026), true]);
  await page.evaluate(() => { window.__delay = 0; });
  await page.waitForSelector('#know-view-table tbody tr .know-name');
  check('first load: Loading clears with the reply', await page.$eval('#screen-knowledge .know-list-status', (s) => [s.dataset.state, s.querySelector('p').textContent]), ['', '']);

  // ---------- Part A ----------
  const head = () => page.$$eval('#know-view-table thead th', (ths) => ths.map((th) => [th.textContent.trim(), th.getAttribute('aria-sort'), !!th.querySelector('button')]));
  check('six columns; three sortable; Action needed is the active sort', await head(), [
    ['Knowledge object', 'none', true], ['Sources', null, false], ['Approval', null, false],
    ['Action needed', 'descending', true], ['Updated', 'none', true], ['Actions', null, false]]);
  check('first request: default order, 50 rows, page 1', await requests(), ['sort=action_needed&limit=50&offset=0']);
  const sortBtn = '#screen-knowledge .toolbar [aria-controls="know-sort-panel"]';
  const sortLabel = () => page.$eval(sortBtn, (b) => b.textContent.trim());
  check('Sort button matches the active order', await sortLabel(), 'Sort: Action needed');
  check('designed screen stays visible; generic table gone', await page.evaluate(() => [
    getComputedStyle(document.getElementById('know-view-table')).display !== 'none',
    getComputedStyle(document.querySelector('#screen-knowledge .toolbar')).display !== 'none',
    !!document.querySelector('#live-screen-knowledge .live-body table')]), [true, true, false]);
  const rows = () => page.$$eval('#know-view-table tbody tr', (trs) => trs.map((tr) => {
    const td = tr.children;
    return {
      name: td[0].querySelector('.know-name').textContent, type: td[0].querySelector('.know-type').textContent,
      typeIsBdi: !!td[0].querySelector('.know-type bdi'), sources: td[1].textContent,
      approval: [td[2].textContent, td[2].querySelector('.badge').className.split(' ').pop()],
      action: [td[3].textContent, td[3].querySelector('.badge--warning') ? 'amber' : 'plain'],
      updated: td[4].textContent, workspace: [td[5].querySelector('[aria-hidden]').textContent, td[5].querySelector('.visually-hidden').textContent],
    };
  }));
  const names = async () => (await rows()).map((r) => r.name);
  const en = await rows();
  check('row names in server order', en.map((r) => r.name), ['Toranjebin', 'Khorasan', 'Thyme']);
  check('type line: approved labels, unknown type as English in <bdi>', en.map((r) => [r.type, r.typeIsBdi]), [['Plant', false], ['region', true], ['Concept', false]]);
  check('sources as plain numbers', en.map((r) => r.sources), ['1,234', '3', '0']);
  check('approval: amber only for in review and draft', en.map((r) => r.approval), [['In review', 'badge--warning'], ['Published', 'badge--success'], ['Draft', 'badge--warning']]);
  check('action needed: one phrase, joined counts, or muted None', en.map((r) => r.action), [['7 conflicts to resolve', 'amber'], ['2 gaps' + DOT + '1 evidence', 'amber'], ['None', 'plain']]);
  check('updated as a date', en[0].updated, '23 Oct 2026');
  check('workspace button: visible label and a name per row', en[0].workspace, ['Research workspace', 'Research workspace for ' + FSI + 'Toranjebin' + PDI]);
  await page.click('#know-view-table thead th:first-child button'); await settle();
  check('Name header asks the server for sort=name, page 1', await last(), 'sort=name&limit=50&offset=0');
  check('markers and Sort label follow', [(await head()).map((h) => h[1]), await sortLabel()], [['ascending', null, null, 'none', 'none', null], 'Sort: Name']);
  let before = (await requests()).length;
  await page.click('#know-view-table thead th:first-child button'); await settle();
  check('clicking the active header sends nothing', (await requests()).length, before);
  await page.selectOption('#pick-lang', 'fa'); await settle();
  const faRows = await rows();
  check('fa: header and Sort label', [(await head())[0][0], (await head())[3][0], await sortLabel()], [FA.knowledgeObject, FA.actionNeeded, FA.sortName]);
  check('fa: type label translated, unknown type left in English', [faRows[0].type, faRows[1].type], [FA.plant, 'region']);
  check('fa: action phrases and None', faRows.map((r) => r.action[0]), [FA.sevenConflicts, FA.twoGapsOneEvidence, FA.none]);
  check('fa: Jalali date and Persian digits', [faRows[0].updated, faRows[0].sources], [FA.jalaliDate, FA.thousands]);
  await page.selectOption('#pick-lang', 'en'); await settle();
  check('en restored', (await rows())[0].action[0], '7 conflicts to resolve');
  await page.click('#screen-knowledge .view-toggle__btn[data-view="grid"]');
  check('windowed view: one card per row, same names', await page.$$eval('#know-view-grid .know-card .know-name', (a) => a.map((x) => x.textContent)), ['Toranjebin', 'Khorasan', 'Thyme']);
  await page.click('#screen-knowledge .view-toggle__btn:not([data-view="grid"])');
  await page.click('#know-view-table tbody tr:first-child .research-workspace-btn');
  await page.waitForSelector('#live-screen-knowledge .live-detail .kw-workspace', { timeout: 10000 });
  check('Research workspace opens the detail with one keyword workspace', await page.$$eval('#live-screen-knowledge .live-detail .kw-workspace', (w) => w.length), 1);
  // 8B-3: a name is a link to the object's own page, in the table and the cards.
  check('names link to Knowledge detail', [await page.$$eval('#know-view-table tbody .know-name', (a) => a.map((x) => x.getAttribute('href'))),
    await page.$$eval('#know-view-grid .know-card .know-name', (a) => a.map((x) => x.getAttribute('href')))],
    [ITEMS.map((i) => '#screen-knowledge-detail?id=' + i.id), ITEMS.map((i) => '#screen-knowledge-detail?id=' + i.id)]);

  // ---------- Part B ----------
  const search = '#screen-knowledge .toolbar input[type=search]';
  await page.evaluate(() => { window.__requests = []; });
  await page.type(search, 'saf', { delay: 60 }); await settle(500);
  check('search: one request 300 ms after the last keystroke, page 1', await requests(), ['sort=name&limit=50&offset=0&search=saf']);
  await page.fill(search, 'saff'); await page.press(search, 'Enter'); await settle(60);
  check('search: Enter sends at once', await last(), 'sort=name&limit=50&offset=0&search=saff');
  await settle(400);
  check('search: the debounced copy of the same text sends nothing more', (await requests()).filter((q) => q.includes('search=saff')).length, 1);
  await page.press(search, 'Escape'); await settle();
  check('search: Escape clears it', [await page.$eval(search, (i) => i.value), param(await last(), 'search')], ['', null]);
  await page.fill(search, 'slow'); await page.press(search, 'Enter'); await settle(50);
  await page.fill(search, 'fast'); await page.press(search, 'Enter'); await settle(900);
  check('stale reply dropped: the slower, older request does not overwrite the newer one', await names(), ['fast-result']);
  // The other way round: the older reply lands first and must not clear busy
  // while the newest request is still out.
  const busy = () => page.$eval('#know-view-table table', (t) => t.getAttribute('aria-busy'));
  await page.evaluate(() => { window.__delay = 200; });
  await page.fill(search, 'quick'); await page.press(search, 'Enter');
  await page.fill(search, 'slow'); await page.press(search, 'Enter'); await settle(350);
  check('busy: an older reply does not clear it while the newest is out', [await busy(), await names()], ['true', ['fast-result']]);
  await settle(600);
  check('busy: the newest reply clears it', [await busy(), await names()], [null, ['slow-result']]);
  await page.evaluate(() => { window.__delay = 0; });
  await page.fill(search, ''); await page.press(search, 'Enter'); await settle();

  // Filter panel and chips.
  const filterBtn = '#screen-knowledge .toolbar [aria-controls="know-filter-panel"]';
  await page.click(filterBtn);
  check('Filter opens its panel', await page.$eval(filterBtn, (b) => [b.getAttribute('aria-expanded'), document.getElementById('know-filter-panel').hidden]), ['true', false]);
  const typeSel = '#know-filter-panel select >> nth=0', statusSel = '#know-filter-panel select >> nth=1';
  await page.selectOption(typeSel, 'plant'); await settle();
  check('type filter sends object_type, page 1', [param(await last(), 'object_type'), param(await last(), 'offset')], ['plant', '0']);
  const chips = () => page.$$eval('#screen-knowledge .know-chip', (c) => c.map((x) => [x.querySelector('.visually-hidden').textContent, x.textContent.replace(x.querySelector('.visually-hidden').textContent, '')]));
  check('a chip shows the active type', await chips(), [['Remove filter', 'Type: Plant']]);
  before = (await requests()).length;
  await page.selectOption(typeSel, '__other'); await settle();
  check('Other type asks for a name and sends nothing yet', (await requests()).length, before);
  await page.fill('#know-filter-panel input[type=text]', 'region'); await settle(500);
  check('other type filters by the exact name', param(await last(), 'object_type'), 'region');
  check('its chip shows the raw type in <bdi>', await page.$$eval('#screen-knowledge .know-chip bdi', (b) => b.map((x) => x.textContent)), ['region']);
  await page.selectOption(statusSel, 'draft'); await settle();
  check('status filter sends status, both filters kept', [param(await last(), 'status'), param(await last(), 'object_type')], ['draft', 'region']);
  await page.click('#screen-knowledge .know-chip >> nth=0'); await settle();
  check('removing the type chip drops object_type and keeps status', [param(await last(), 'object_type'), param(await last(), 'status'),
    await page.$eval(typeSel.split(' >> ')[0], (s) => s.value)], [null, 'draft', '']);
  await page.click('#screen-knowledge .know-chip >> nth=0'); await settle();
  check('no filters left, no chips', [param(await last(), 'status'), (await chips()).length], [null, 0]);
  await page.keyboard.press('Escape');

  // Sort panel.
  await page.click(sortBtn);
  await page.click('#know-sort-panel .know-sort-opt >> nth=2'); await settle();
  check('sort panel: Recently updated', [param(await last(), 'sort'), await sortLabel(), (await head())[4][1]], ['updated', 'Sort: Recently updated', 'descending']);
  check('sort panel closes and its choice is pressed', await page.evaluate(() => [document.getElementById('know-sort-panel').hidden,
    [...document.querySelectorAll('#know-sort-panel .know-sort-opt')].map((b) => b.getAttribute('aria-pressed'))]), [true, ['false', 'false', 'true']]);

  // Show finished.
  const fin = '#screen-knowledge .know-finished';
  await page.fill(search, 'saf'); await page.press(search, 'Enter'); await settle();
  await page.click(fin); await settle();
  check('Show finished asks for finished rows and keeps the search', [param(await last(), 'include_finished'), param(await last(), 'search'),
    await page.$eval(fin, (b) => b.getAttribute('aria-pressed'))], ['true', 'saf', 'true']);
  await page.click(fin); await settle();
  check('turning it off drops the parameter', [param(await last(), 'include_finished'), await page.$eval(fin, (b) => b.getAttribute('aria-pressed'))], [null, 'false']);
  await page.evaluate(() => { window.__forceFinished = false; });
  await page.click(fin); await settle();
  check('its pressed state comes from finished_visible, not from the click', await page.$eval(fin, (b) => b.getAttribute('aria-pressed')), 'false');
  await page.evaluate(() => { window.__forceFinished = null; });
  await page.fill(search, ''); await page.press(search, 'Enter'); await settle();

  // Paging.
  await page.evaluate(() => { window.__total = 120; });
  await page.selectOption('#screen-knowledge .know-list-pager select', '25'); await settle();
  // A pager button is off when disabled (first/last page) or aria-disabled (request out, or failed).
  const pager = () => page.$eval('#screen-knowledge .know-list-pager', (p) => {
    const off = (b) => b.disabled || b.getAttribute('aria-disabled') === 'true';
    return [p.querySelector('.know-pager__text').textContent, off(p.querySelectorAll('.btn')[0]), off(p.querySelectorAll('.btn')[1])];
  });
  check('page size 25: limit=25, page 1', [param(await last(), 'limit'), param(await last(), 'offset')], ['25', '0']);
  check('pager text and buttons on page 1', await pager(), ['Showing 1 to 25 of 120', true, false]);
  await page.click('#screen-knowledge .know-list-pager .btn >> nth=1'); await settle();
  check('Next moves to offset 25', [param(await last(), 'offset'), (await pager())[0]], ['25', 'Showing 26 to 50 of 120']);
  await page.selectOption('#pick-lang', 'fa'); await settle();
  await page.click('#screen-knowledge .know-list-pager .btn >> nth=0'); await settle();
  check('fa: pager text with Persian digits', (await pager())[0], FA.pager);
  check('fa: control labels', await page.evaluate(() => [document.querySelector('#know-filter-panel select option').textContent,
    document.querySelector('#screen-knowledge .know-finished').textContent]), [FA.all, FA.showFinished]);
  await page.selectOption('#pick-lang', 'en'); await settle();
  // Two quick Next clicks while the first request is out: one request, no overrun.
  await page.evaluate(() => { window.__heldOverview = []; });
  before = (await requests()).length;
  const nextNow = () => page.$eval('#screen-knowledge .know-list-pager .btn >> nth=1', (b) => b.click());
  await nextNow(); await nextNow();
  check('paging: both buttons are off while a request is out', (await pager()).slice(1), [true, true]);
  await page.evaluate(() => {
    const pending = window.__heldOverview;
    window.__heldOverview = null;
    pending.forEach((release) => release());
  });
  await page.getByText('Showing 26 to 50 of 120', { exact: true }).waitFor();
  check('paging: two quick Next clicks send one request', (await requests()).slice(before).map((q) => param(q, 'offset')), ['25']);
  check('paging: buttons back on with the reply', await pager(), ['Showing 26 to 50 of 120', false, false]);

  // Every control goes back to page 1.
  // Clicking Next (outside the panel) closes the filter panel, as it should; reopen it when needed.
  const openFilter = async () => { if (await page.$eval('#know-filter-panel', (p) => p.hidden)) await page.click(filterBtn); };
  const controls = [
    ['search (Enter)', async () => { await page.fill(search, 'abc'); await page.press(search, 'Enter'); }],
    ['search cleared', async () => { await page.fill(search, ''); await page.press(search, 'Enter'); }],
    ['type filter', async () => { await openFilter(); await page.selectOption(typeSel, 'compound'); }],
    ['other type text', async () => { await openFilter(); await page.selectOption(typeSel, '__other'); await page.fill('#know-filter-panel input[type=text]', 'zone'); await settle(400); }],
    ['status filter', async () => { await openFilter(); await page.selectOption(statusSel, 'published'); await page.keyboard.press('Escape'); }],
    ['sort panel', async () => { await page.click(sortBtn); await page.click('#know-sort-panel .know-sort-opt >> nth=0'); }],
    ['sort header', async () => { await page.click('#know-view-table thead th:nth-child(4) button'); }],
    ['page size', async () => { await page.selectOption('#screen-knowledge .know-list-pager select', '50'); }],
    ['show finished', async () => { await page.click(fin); }],
  ];
  const resets = [];
  for (const [label, act] of controls) {
    await page.click('#screen-knowledge .know-list-pager .btn >> nth=1'); await settle();
    const moved = param(await last(), 'offset');
    await act(); await settle();
    resets.push([label, moved !== '0', param(await last(), 'offset')]);
  }
  check('every control goes back to page 1', resets, controls.map(([label]) => [label, true, '0']));
  await page.evaluate(() => { window.__total = 0; });

  // Reconnect (a different token): the controls are wired once, so nothing is
  // doubled. Search, filters, sort and page size carry over on purpose; the
  // reload asks for exactly what the screen was showing.
  before = (await requests()).length;
  const shownQuery = await last();
  await page.evaluate(() => window.AIOL_LIVE_CONNECT('http://core.test', 'tok2')); await settle();
  check('reconnect: one request, with the same search, filters and sort', (await requests()).slice(before), [shownQuery]);
  check('reconnect: one filter panel, sort panel, pager and Show finished', await page.evaluate(() => ['#know-filter-panel', '#know-sort-panel',
    '#screen-knowledge .know-list-pager', '#screen-knowledge .know-finished'].map((s) => document.querySelectorAll(s).length)), [1, 1, 1, 1]);
  await page.click(filterBtn);
  check('reconnect: one Filter click opens the panel', await page.$eval(filterBtn, (b) => [b.getAttribute('aria-expanded'),
    document.getElementById('know-filter-panel').hidden]), ['true', false]);
  before = (await requests()).length;
  await page.selectOption(statusSel, 'draft'); await settle();
  check('reconnect: one filter change sends one request', (await requests()).slice(before).map((q) => param(q, 'status')), ['draft']);
  await page.keyboard.press('Escape');

  // New knowledge object.
  const newBtn = '#screen-knowledge .page-actions .btn--primary';
  check('live: New knowledge object is enabled', await page.$eval(newBtn, (b) => [b.disabled, b.title]), [false, '']);
  await page.click(newBtn);
  check('it opens the form and focuses the name', await page.evaluate(() => [document.getElementById('know-new-form').hidden,
    document.activeElement === document.querySelector('#know-new-form input')]), [false, true]);
  await page.click('#know-new-form button[type=submit]'); await settle();
  check('an empty form explains what is missing and sends nothing', [await page.$eval('#know-new-form .know-new__msg', (m) => m.textContent),
    (await page.evaluate(() => window.__posts)).length], ['Enter a name and a type.', 0]);
  await page.fill('#know-new-form input[type=text] >> nth=0', 'Saffron');
  await page.selectOption('#know-new-form select', 'product');
  await page.click('#know-new-form button[type=submit]'); await settle(300);
  check('it posts the name and type', await page.evaluate(() => window.__posts), [{ canonical_name: 'Saffron', object_type: 'product' }]);
  check('the new row is shown and focused, with a confirmation', await page.evaluate(() => [
    document.activeElement && document.activeElement.closest('tr') && document.activeElement.closest('tr').dataset.knowledgeId,
    document.getElementById('know-created').textContent, document.getElementById('know-new-form').hidden]),
    ['new1', 'Created ' + FSI + 'Saffron' + PDI + '.', true]);
  await page.evaluate(() => { window.__created = null; window.__createdHidden = true; });
  await page.evaluate(() => {
    const original = window.fetch;
    window.fetch = (u, o) => (String(u).endsWith('/api/v1/knowledge') && o && o.method === 'POST'
      ? original(u, o).then((r) => { window.__created.showOnPage = false; return r; }) : original(u, o));
  });
  await page.click(newBtn);
  await page.fill('#know-new-form input[type=text] >> nth=0', 'Garlic');
  await page.selectOption('#know-new-form select', 'plant');
  await page.click('#know-new-form button[type=submit]'); await settle(300);
  check('when the new object is not on this page, it says so and offers Open', await page.evaluate(() => [
    document.getElementById('know-created').textContent.replace('Open', ''), !!document.querySelector('#know-created .btn')]),
    [FSI + 'Garlic' + PDI + ' was created; it is not on this page.', true]);

  // ---------- Part C ----------
  const statusOf = () => page.$eval('#screen-knowledge .know-list-status', (s) => [s.dataset.state, s.querySelector('p').textContent,
    s.querySelector('.btn').hidden ? null : s.querySelector('.btn').textContent]);
  const shown = () => page.evaluate(() => [document.querySelectorAll('#know-view-table tbody tr').length, document.querySelectorAll('#know-view-grid .know-card').length]);
  const statusBtn = '#screen-knowledge .know-list-status .btn';
  await page.evaluate(() => { window.__created = null; window.__total = 120; });
  while ((await chips()).length) { await page.click('#screen-knowledge .know-chip >> nth=0'); await settle(); }

  // A failed sort, page and filter: nothing left over, Retry repeats the request.
  await page.evaluate(() => { window.__fail = 500; });
  await page.click('#know-view-table thead th:first-child button'); await settle();
  check('failed sort: no rows or cards left under the new headers', await shown(), [0, 0]);
  check('failed sort: headers and Sort label show the request', [(await head())[0][1], await sortLabel()], ['ascending', 'Sort: Name']);
  check('failed sort: an error with Retry, and no second message in the panel', [await statusOf(),
    await page.$eval('#live-screen-knowledge .live-state', (s) => s.hidden)], [['error', 'Could not load knowledge objects (' + FSI + 'HTTP 500' + PDI + ').', 'Retry'], true]);
  await page.selectOption('#pick-lang', 'fa'); await settle();
  check('fa: the error and its action in Persian, the error text left as sent', await statusOf(), ['error', FA.loadFailed('HTTP 500'), FA.retry]);
  await page.selectOption('#pick-lang', 'en'); await settle();
  check('failed sort: pager blank and off', await pager(), ['', true, true]);
  const failedQuery = await last();
  await page.evaluate(() => { window.__fail = 0; });
  await page.click(statusBtn); await settle();
  check('Retry sends the same request again', await last(), failedQuery);
  check('Retry: rows, pager and status back', [(await shown())[0], await pager(), (await statusOf())[0]], [50, ['Showing 1 to 50 of 120', true, false], '']);
  await page.evaluate(() => { window.__fail = 500; });
  await page.click('#screen-knowledge .know-list-pager .btn >> nth=1'); await settle();
  check('failed Next: asked for offset 50, no rows, pager off', [param(await last(), 'offset'), await shown(), await pager()], ['50', [0, 0], ['', true, true]]);
  await page.evaluate(() => { window.__fail = 0; });
  await page.click(statusBtn); await settle();
  check('Retry after a failed Next stays on that page', [param(await last(), 'offset'), (await pager())[0]], ['50', 'Showing 51 to 100 of 120']);
  await page.evaluate(() => { window.__fail = 500; });
  await openFilter(); await page.selectOption(statusSel, 'published'); await page.keyboard.press('Escape'); await settle();
  check('failed filter: its chip stays, no rows', [await chips(), await shown()], [[['Remove filter', 'Status: Published']], [0, 0]]);
  await page.evaluate(() => { window.__fail = 0; });
  await page.click(statusBtn); await settle();
  check('Retry keeps the filter', [param(await last(), 'status'), (await shown())[0]], ['published', 50]);
  await page.click('#screen-knowledge .know-chip >> nth=0'); await settle();

  // A slow failure that lost to a newer request changes nothing.
  await page.evaluate(() => { window.__total = 0; });
  await page.fill(search, 'boom'); await page.press(search, 'Enter'); await settle(50);
  await page.fill(search, 'fast'); await page.press(search, 'Enter'); await settle(700);
  check('a slow failure that lost to a newer request is ignored', [await names(), (await statusOf())[0]], [['fast-result'], '']);

  // 401 and 403: Reconnect reopens this panel's connect form.
  await page.evaluate(() => { window.__fail = 401; });
  await page.fill(search, ''); await page.press(search, 'Enter'); await settle();
  check('401: the token was not accepted, Reconnect offered', await statusOf(),
    ['denied', 'AI Core did not accept the access token (HTTP 401). It may have expired.', 'Reconnect']);
  await page.selectOption('#pick-lang', 'fa'); await settle();
  check('fa 401: Persian message, HTTP 401 isolated', await statusOf(), ['denied', FA.denied401, FA.reconnect]);
  await page.selectOption('#pick-lang', 'en'); await settle();
  check('Reconnect controls the collapsed connect form', await page.$eval(statusBtn, (b) => [b.getAttribute('aria-controls'),
    b.getAttribute('aria-expanded'), document.getElementById(b.getAttribute('aria-controls')).hidden]), ['live-connect-screen-knowledge', 'false', true]);
  await page.evaluate(() => { document.querySelector('#live-connect-screen-knowledge .live-token').value = 'stale'; window.scrollTo(0, 0); });
  await page.$eval(statusBtn, (b) => b.click());
  check('Reconnect: form open, URL in use kept, token cleared and focused, no scroll', await page.evaluate(() => {
    const f = document.getElementById('live-connect-screen-knowledge');
    return [f.hidden, f.querySelector('.live-base').value, f.querySelector('.live-token').value,
      document.activeElement === f.querySelector('.live-token'), window.scrollY, document.querySelector('#screen-knowledge .know-list-status .btn').getAttribute('aria-expanded')];
  }), [false, 'http://core.test', '', true, 0, 'true']);
  await page.evaluate(() => { window.__fail = 0; });
  await page.fill('#live-connect-screen-knowledge .live-token', 'tok3');
  await page.press('#live-connect-screen-knowledge .live-token', 'Enter'); await settle();
  check('a new token hides the form and loads the list', [await page.$eval('#live-connect-screen-knowledge', (f) => f.hidden),
    (await shown())[0], (await statusOf())[0], await page.evaluate(() => window.AIOL_LIVE_STATE().token)], [true, 3, '', 'tok3']);
  await page.evaluate(() => { window.__fail = 403; });
  await page.selectOption('#screen-knowledge .know-list-pager select', '25'); await settle();
  check('403: the token may not read knowledge objects, Reconnect offered', await statusOf(),
    ['denied', 'This access token is not allowed to read knowledge objects (HTTP 403).', 'Reconnect']);
  await page.evaluate(() => { window.__fail = 0; });

  // Empty: nothing at all, or nothing matching; hidden finished objects are mentioned.
  const hiddenNote = ' Finished objects are hidden; turn on Show finished to include them.';
  await page.evaluate(() => { window.__empty = true; window.__forceFinished = false; });
  await page.selectOption('#screen-knowledge .know-list-pager select', '50'); await settle();
  check('empty, no filters: says so and offers New knowledge object', await statusOf(),
    ['empty', 'No knowledge objects yet.' + hiddenNote, 'New knowledge object']);
  await page.click(statusBtn);
  check('its action opens the new-object form', await page.evaluate(() => [document.getElementById('know-new-form').hidden,
    document.activeElement === document.querySelector('#know-new-form input')]), [false, true]);
  await page.click('#know-new-form .know-new__actions .btn:not(.btn--primary)');
  await page.fill(search, 'zzz'); await page.press(search, 'Enter'); await settle();
  check('empty with a search: nothing matches, Clear filters offered', await statusOf(),
    ['empty', 'No knowledge objects match this search and these filters.' + hiddenNote, 'Clear filters']);
  await openFilter(); await page.selectOption(statusSel, 'draft'); await page.keyboard.press('Escape'); await settle();
  await page.click(statusBtn); await settle();
  check('Clear filters drops search, type and status', [param(await last(), 'search'), param(await last(), 'status'),
    param(await last(), 'object_type'), await page.$eval(search, (i) => i.value), (await chips()).length], [null, null, null, '', 0]);
  await page.evaluate(() => { window.__forceFinished = true; });
  await page.click(fin); await settle();
  check('with finished objects shown, the empty state does not mention them', (await statusOf())[1], 'No knowledge objects yet.');
  await page.evaluate(() => { window.__empty = false; window.__forceFinished = null; });

  // ---------- Part C3: quiet reloads ----------
  // A reload dims the rows in place; nothing above the list moves and focus stays put.
  await page.evaluate(() => { window.__total = 120; window.__delay = 0; });
  await page.selectOption('#screen-knowledge .know-list-pager select', '25');
  await page.waitForFunction(() => document.querySelector('#screen-knowledge .know-list-pager .btn:nth-of-type(2)')?.getAttribute('aria-disabled') !== 'true');
  const nextSel = '#screen-knowledge .know-list-pager .btn >> nth=1';
  const tableTop = () => page.$eval('#know-view-table', (t) => Math.round(t.getBoundingClientRect().top));
  await page.focus(nextSel);                       // focusing scrolls the pager into view; measure after that
  const topBefore = await tableTop();
  await page.evaluate(() => { window.__heldOverview = []; });
  await page.keyboard.press('Enter');
  await page.waitForFunction(() => window.__heldOverview.length === 1);
  check('reload: the rows stay, dimmed and busy, while the request is out', await page.evaluate(() => {
    const t = document.querySelector('#know-view-table table');
    return [t.querySelectorAll('tbody tr').length, t.getAttribute('aria-busy'), getComputedStyle(t.tBodies[0]).opacity];
  }), [25, 'true', '0.55']);
  check('reload: no Loading message anywhere, the table does not move', [await page.$eval('#live-screen-knowledge .live-state', (s) => s.hidden),
    (await statusOf())[0], await tableTop()], [true, '', topBefore]);
  check('reload: focus stays on Next, which is off but still focusable', await page.evaluate(() => {
    const b = document.activeElement; return [b.textContent, b.getAttribute('aria-disabled'), b.disabled]; }), ['Next', 'true', false]);
  await page.evaluate(() => {
    const [reply] = window.__heldOverview;
    window.__heldOverview = null;
    reply();
  });
  await page.waitForFunction(() => document.querySelector('#know-view-table table')?.getAttribute('aria-busy') !== 'true');
  check('reply: rows at full strength, focus still on Next', [await page.$eval('#know-view-table tbody', (b) => getComputedStyle(b).opacity),
    await page.evaluate(() => document.activeElement.textContent), (await pager())[0]], ['1', 'Next', 'Showing 26 to 50 of 120']);
  for (let i = 0; i < 3; i++) { await page.keyboard.press('Enter'); await settle(450); }
  check('last page: Next turns off and focus moves to Previous', [(await pager())[0], await page.evaluate(() => document.activeElement.textContent)],
    ['Showing 101 to 120 of 120', 'Previous']);
  await page.focus('#know-view-table thead th:nth-child(5) button'); await page.keyboard.press('Enter'); await settle(450);
  check('a header sort keeps focus on that header after the rebuild', await page.evaluate(() => [document.activeElement.classList.contains('th-sort-btn'),
    document.activeElement.closest('th').getAttribute('aria-sort'), document.activeElement.textContent]), [true, 'descending', 'Updated']);
  await openFilter(); await page.selectOption(typeSel, 'plant'); await settle(450);
  await page.selectOption(statusSel, 'draft'); await settle(450); await page.keyboard.press('Escape');
  await page.focus('#screen-knowledge .know-chip >> nth=0'); await page.keyboard.press('Enter'); await settle(450);
  check('removing a chip moves focus to the next chip', await page.evaluate(() => [document.activeElement.classList.contains('know-chip'),
    document.querySelectorAll('#screen-knowledge .know-chip').length]), [true, 1]);
  await page.keyboard.press('Enter'); await settle(450);
  check('removing the last chip moves focus to Filter', await page.evaluate(() => document.activeElement.getAttribute('aria-controls')), 'know-filter-panel');
  await page.evaluate(() => { window.__fail = 500; window.__delay = 0; });
  await page.selectOption('#screen-knowledge .know-list-pager select', '50'); await settle();
  await page.evaluate(() => { window.__fail = 0; });
  await page.focus(statusBtn); await page.keyboard.press('Enter'); await settle();
  check('Retry succeeds: focus goes to the table, not the page', await page.evaluate(() => document.activeElement.classList.contains('table-wrap')), true);

  // ---------- Part C5: accessibility ----------
  // A fresh page in sample mode (the critique's findings were on the sample rows).
  const p5 = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  p5.on('pageerror', (e) => { failures++; console.log('PAGE ERROR ' + e.message); });
  await p5.goto(pageUrl);
  check('the view toggle reads "Cards", not "Windowed view"', await p5.$eval('#screen-knowledge .view-toggle__btn[data-view="grid"]',
    (b) => b.getAttribute('aria-label')), 'Cards');
  // WCAG contrast of the search placeholder against the input, in both themes.
  const placeholderContrast = () => p5.evaluate(() => {
    const rgb = (c) => c.match(/\d+(\.\d+)?/g).slice(0, 3).map(Number);
    const lum = (c) => { const [r, g, b] = rgb(c).map((v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); });
      return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
    const i = document.querySelector('#screen-knowledge .toolbar input[type=search]');
    const a = lum(getComputedStyle(i, '::placeholder').color), b = lum(getComputedStyle(i).backgroundColor);
    return Math.round(((Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05)) * 100) / 100 >= 4.5;
  });
  await p5.evaluate(() => document.documentElement.setAttribute('data-theme', 'dark'));
  check('dark: search placeholder contrast is at least 4.5:1', await placeholderContrast(), true);
  await p5.evaluate(() => document.documentElement.setAttribute('data-theme', 'light'));
  check('light: search placeholder contrast is at least 4.5:1', await placeholderContrast(), true);
  // The heading scrolled to the top stops below the sticky bar, which is 3 lines tall at 390px.
  // Both ways a heading reaches the top: scrollIntoView, and a focus() that has to scroll.
  const headingClear = () => p5.evaluate(() => {
    const h = document.querySelector('#screen-knowledge h1'), bar = () => document.querySelector('.harness-bar').getBoundingClientRect().bottom;
    window.scrollTo(0, 800); h.scrollIntoView();
    const viaScroll = h.getBoundingClientRect().top >= bar();
    window.scrollTo(0, 1600); h.setAttribute('tabindex', '-1'); h.blur(); h.focus();   // focus() on the focused element would not scroll
    return [viaScroll, h.getBoundingClientRect().top >= bar()];
  });
  check('1440px: a heading scrolled or focused to the top is not under the sticky bar', await headingClear(), [true, true]);
  await p5.setViewportSize({ width: 390, height: 900 }); await p5.waitForTimeout(150);
  check('390px: the same with the bar wrapped to several lines', await headingClear(), [true, true]);
  // No word in a sample name cell is split across lines at 390px, and nothing overflows the page.
  check('390px: sample names and version tags keep whole words, no sideways scroll', await p5.evaluate(() => {
    const split = [];
    document.querySelectorAll('#know-view-table tbody td:first-child').forEach((td) => {
      const walk = document.createTreeWalker(td, NodeFilter.SHOW_TEXT); let n;
      while ((n = walk.nextNode())) {
        let i = 0;
        for (const w of n.textContent.split(/(\s+)/)) {
          if (w.trim()) { const r = document.createRange(); r.setStart(n, i); r.setEnd(n, i + w.length);
            if (new Set([...r.getClientRects()].map((x) => Math.round(x.top))).size > 1) split.push(w); }
          i += w.length;
        }
      }
    });
    return [split, document.documentElement.scrollWidth > window.innerWidth];
  }), [[], false]);
  await p5.close();
  check('global graph requests nothing before opening', await page.evaluate(() => (window.__graphRequests || []).length), 0);
  await page.click('#screen-knowledge .kd-global-graph > button.btn'); await settle();
  check('global graph is tenant-scoped via the relationships API and offers linked objects',
    await page.evaluate(() => {
      const g = document.querySelector('#screen-knowledge .kd-global-graph');
      return [window.__graphRequests, g.querySelectorAll('.kd-graph-edge').length,
        g.querySelector('.kd-graph-edge a').getAttribute('href'),
        g.querySelector('.kd-graph-edge a[href="#screen-detail?id=source-1"]')?.textContent,
        g.querySelector('.kd-graph-edge').textContent.includes('Disputed')];
    }), [['limit=50&offset=0'], 50, '#screen-knowledge-detail?id=a', 'source-1', true]);
  check('graph inventory is fetched lazily and reports counts without a quality rating', await page.evaluate(() => {
    const card = document.querySelector('#screen-knowledge .kd-graph-audit');
    return [window.__auditRequests, card.querySelectorAll('dt').length,
      card.textContent.includes('Without source reference'), card.textContent.includes('Supporting evidence links'),
      card.textContent.includes('scientific quality'), card.textContent.includes('2')];
  }), [1, 11, true, true, true, true]);
  await page.selectOption('#pick-lang', 'fa'); await settle();
  check('graph inventory labels and counts localize in Persian', await page.evaluate(() => {
    const card = document.querySelector('#screen-knowledge .kd-graph-audit');
    return [card.querySelector('h3').textContent !== 'Graph inventory snapshot',
      /[\u06F0-\u06F9]/.test(card.querySelector('dd').textContent),
      card.textContent.includes('scientific quality') === false];
  }), [true, true, true]);
  await page.selectOption('#pick-lang', 'en'); await settle();
  const views = page.locator('#screen-knowledge .kd-saved-views');
  check('saved views remain lazy until their panel opens', await page.evaluate(() => window.__savedViewRequests), []);
  await views.getByRole('button', { name: 'Saved graph views' }).click();
  await views.getByText('No saved views.').waitFor();
  await views.getByLabel('View name').fill('Compound view');
  await views.getByLabel('Search nodes').fill('Mannitol');
  await views.getByLabel('Node type').selectOption('entity');
  await views.getByRole('button', { name: 'Save view', exact: true }).click();
  await views.getByText('Compound view', { exact: true }).waitFor();
  check('the graph saves typed search filters', await page.evaluate(() => window.__savedViews),
    [{ name: 'Compound view', query: 'Mannitol', node_type: 'entity', id: 'my-view' }]);
  await views.getByRole('button', { name: 'Open view' }).click();
  await views.getByText('Saved mannitol', { exact: true }).waitFor();
  await views.getByRole('button', { name: 'Delete view' }).click();
  await views.getByText('No saved views.').waitFor();
  check('open runs a live search and deleting removes its rendered results',
    await views.getByText('Saved mannitol', { exact: true }).count(), 0);
  check('global edge evidence remains lazy until requested', await page.evaluate(() =>
    (window.__evidenceRequests || []).length), 0);
  await page.locator('#screen-knowledge .kd-global-graph .kd-global-evidence-toggle').first().click(); await settle();
  await page.locator('#screen-knowledge .kd-global-graph .kd-global-evidence > ul > li button').click(); await settle();
  check('global graph exposes evidence direction, review state, location and source provenance', await page.evaluate(() => {
    const row = document.querySelector('#screen-knowledge .kd-global-graph .kd-graph-edge');
    const panel = row.querySelector('.kd-global-evidence');
    const detail = panel.querySelector('ul .vis-note');
    return [(window.__evidenceRequests || []).join(','),
      row.textContent.includes('Supports'), detail.textContent.includes('A traceable finding'),
      detail.textContent.includes('Draft evidence'), detail.textContent.includes('Page 12'),
      detail.querySelector('a')?.getAttribute('href')];
  }), ['links,detail', true, true, true, true, '#screen-detail?id=source-1']);
  const globalStatusEditor = page.locator('#screen-knowledge .kd-global-graph .kd-relationship-status-editor').first();
  await globalStatusEditor.waitFor({ state: 'visible', timeout: 5000 });
  await globalStatusEditor.locator('select').selectOption('deprecated');
  check('global graph status save enables only after a lifecycle choice', await globalStatusEditor.locator('button.btn--quiet').isEnabled(), true);
  await globalStatusEditor.locator('button.btn--quiet').click(); await settle();
  check('global graph status update uses the authorized endpoint and leaves evidence separate', await page.evaluate(() => {
    const row = document.querySelector('#screen-knowledge .kd-global-graph .kd-graph-edge');
    return [window.__relationshipPatches, row.textContent.includes('Superseded'), row.textContent.includes('Evidence review was not changed.')];
  }), [[{ url: 'http://core.test/api/v1/relationships/edge-0', status: 'deprecated' }], true, true]);
  const graphBeforePath = await page.evaluate(() => {
    const root = document.querySelector('#screen-knowledge .kd-global-graph');
    const toggle = root && root.querySelector(':scope > button.btn');
    const results = root && root.querySelector(':scope > div');
    const fields = root ? Array.from(root.querySelectorAll('.kd-path-field')) : [];
    return [!!root, toggle?.getAttribute('aria-expanded'), !!results && !results.hidden,
      fields.length, fields.filter((field) => field.getClientRects().length > 0).length];
  });
  check('global graph keeps both path fields visible after evidence inspection and locale round-trip', graphBeforePath,
    [true, 'true', true, 2, 2]);
  if (graphBeforePath[0] && (graphBeforePath[1] !== 'true' || !graphBeforePath[2] ||
      graphBeforePath[3] !== 2 || graphBeforePath[4] !== 2)) {
    const toggle = page.locator('#screen-knowledge .kd-global-graph > button.btn');
    if (graphBeforePath[1] === 'true' || graphBeforePath[2]) await toggle.click();
    await toggle.click(); await settle();
    await page.evaluate(() => { window.__graphRequests = ['limit=50&offset=0']; });
  }
  const globalPathFields = page.locator('#screen-knowledge .kd-global-graph .kd-path-field:visible');
  const visibleGlobalPathFields = await globalPathFields.count();
  check('global path fields are present before starting node search', visibleGlobalPathFields, 2);
  if (visibleGlobalPathFields !== 2) throw new Error('Global graph is open but its two path fields are not visible.');
  const pathInputState = await page.evaluate(() => Array.from(document.querySelectorAll(
    '#screen-knowledge .kd-global-graph .kd-path-field')).filter((field) => field.getClientRects().length > 0).map((field) => {
      const input = field.querySelector('input');
      const label = input && input.closest('label');
      const rect = input && input.getBoundingClientRect();
      const style = input && getComputedStyle(input);
      return [field.querySelectorAll('input').length, !!input && !input.hidden,
        !!style && style.display, !!style && style.visibility, !!style && style.opacity,
        !!rect && [Math.round(rect.width), Math.round(rect.height)], !!label && getComputedStyle(label).display];
    }));
  check('global graph node-search inputs are present and visible', pathInputState.map((state) =>
    [state[0] === 1 && state[1] && state[2] !== 'none' && state[3] === 'visible' && !!state[4] &&
      !!state[5][0] && !!state[5][1], state[6] === 'grid']), [[true, true], [true, true]]);
  if (pathInputState.length !== 2 || pathInputState.some((state) => !state[0] || !state[1] ||
      state[2] === 'none' || state[3] !== 'visible' || !state[4] || !state[5][0] || !state[5][1])) {
    throw new Error('Global graph path input DOM/visibility mismatch: ' + JSON.stringify(pathInputState));
  }
  check('global path depth selector survives locale round-trip', await page.evaluate(() => {
    const root = document.querySelector('#screen-knowledge .kd-global-graph');
    const label = root.querySelector('.kd-path-actions label');
    const select = label && label.querySelector('select');
    return [!!select, select && select.value, label && label.textContent.includes('Maximum path length')];
  }), [true, '3', true]);
  await globalPathFields.nth(0).locator('input').fill('origin');
  await globalPathFields.nth(0).locator(':scope > button.btn--quiet').click(); await settle();
  await globalPathFields.nth(0).locator('select').selectOption('0');
  await globalPathFields.nth(1).locator('input').fill('destination');
  await globalPathFields.nth(1).locator(':scope > button.btn--quiet').click(); await settle();
  await globalPathFields.nth(1).locator('.know-pager button.btn--quiet').click(); await settle();
  check('global node search appends the next bounded page without losing earlier choices', await page.evaluate(() => {
    const root = document.querySelector('#screen-knowledge .kd-global-graph');
    const field = root.querySelectorAll('.kd-path-field')[1];
    return [window.__graphNodeRequests.map((x) => new URLSearchParams(x).get('offset')),
      field.querySelectorAll('select option').length, field.querySelector('.know-pager span').textContent];
  }), [['0', '0', '25'], 27, 'Showing 26 of 26 matches.']);
  await globalPathFields.nth(1).locator('select').selectOption('0');
  await page.locator('#screen-knowledge .kd-neighborhood-explorer button').first().click(); await settle();
  check('global graph loads only the selected node neighborhood with typed labels and source link', await page.evaluate(() => {
    const region = document.querySelector('#screen-knowledge .kd-neighborhood-explorer');
    return [window.__neighborhoodRequests, region.querySelectorAll('.kd-graph-edge').length,
      region.textContent.includes('Exploring node · Knowledge object · Toranjebin'), region.textContent.includes('Mannitol'),
      region.textContent.includes('Disputed'), region.querySelector('a[href="#screen-detail?id=source-1"]') !== null,
      region.querySelectorAll('.kd-neighborhood-svg .kd-neighborhood-edge').length,
      region.querySelectorAll('.kd-neighborhood-svg .kd-neighborhood-node').length,
      region.querySelector('.kd-neighborhood-svg .kd-neighborhood-node[role="button"]')?.getAttribute('aria-label')];
  }), [['limit=50&offset=0'], 1, true, true, true, true, 1, 2, 'Explore node ' + FSI + 'Mannitol' + PDI]);
  await page.evaluate(() => { window.__failNeighborhoodPage = true; });
  await page.locator('#screen-knowledge .kd-neighborhood-explorer > .btn').click(); await settle();
  check('failed neighborhood page preserves the first page and offers retry', await page.evaluate(() => {
    const region = document.querySelector('#screen-knowledge .kd-neighborhood-explorer');
    return [region.querySelectorAll('.kd-neighborhood-svg .kd-neighborhood-edge').length,
      region.querySelectorAll('.kd-neighborhood-svg .kd-neighborhood-node').length,
      region.querySelector('.know-status').dataset.state, region.querySelector('.know-status button').hidden];
  }), [1, 2, 'error', false]);
  await page.locator('#screen-knowledge .kd-neighborhood-explorer > .know-status button').click(); await settle();
  check('global neighborhood pagination preserves earlier nodes and edges in the visual map', await page.evaluate(() => {
    const region = document.querySelector('#screen-knowledge .kd-neighborhood-explorer');
    return [window.__neighborhoodRequests, region.querySelectorAll('.kd-neighborhood-svg .kd-neighborhood-edge').length,
      region.querySelectorAll('.kd-neighborhood-svg .kd-neighborhood-node').length,
      region.querySelector('.kd-neighborhood-svg').textContent.includes('Saffron')];
  }), [['limit=50&offset=0', 'limit=50&offset=1', 'limit=50&offset=1'], 2, 3, true]);
  const neighborhoodNodeState = await page.evaluate(() => Array.from(document.querySelectorAll(
    '#screen-knowledge .kd-neighborhood-svg .kd-neighborhood-node')).map((node) =>
      [node.getAttribute('class'), node.getAttribute('role'), node.getAttribute('tabindex'),
        node.getAttribute('aria-label'), node.textContent.trim()]));
  check('merged neighborhood marks every non-root SVG node as keyboard/click actionable',
    neighborhoodNodeState.map((node) => [node[0].includes('is-root'), node[1], node[2], !!node[3]]),
    [[true, null, '-1', true], [false, 'button', '0', true], [false, 'button', '0', true]]);
  if (!neighborhoodNodeState.some((node) => node[1] === 'button')) {
    throw new Error('Merged SVG has no interactive neighbor: ' + JSON.stringify(neighborhoodNodeState));
  }
  await page.locator('#screen-knowledge .kd-neighborhood-svg .kd-neighborhood-node[role="button"] circle').first().click(); await settle();
  check('clicking a visual neighbor expands its own live neighborhood', await page.evaluate(() => {
    const region = document.querySelector('#screen-knowledge .kd-neighborhood-explorer');
    return [window.__neighborhoodRequests, region.textContent.includes('Mannitol'), region.querySelectorAll('.kd-neighborhood-svg .kd-neighborhood-node').length];
  }), [['limit=50&offset=0', 'limit=50&offset=1', 'limit=50&offset=1', 'limit=50&offset=0'], true, 1]);
  await page.locator('#screen-knowledge .kd-neighborhood-explorer button').first().click(); await settle();
  const keyboardNeighbor = page.locator('#screen-knowledge .kd-neighborhood-svg .kd-neighborhood-node[role="button"]').first();
  await keyboardNeighbor.focus(); await keyboardNeighbor.press('Enter'); await settle();
  check('visual graph neighbors are keyboard operable', await page.evaluate(() => [
    window.__neighborhoodRequests.length,
    document.querySelector('#screen-knowledge .kd-neighborhood-explorer').textContent.includes('Exploring node · Concept · Mannitol'),
  ]), [6, true]);
  await page.locator('#screen-knowledge .kd-global-graph .kd-path-form button[type="submit"]').click(); await settle();
  check('global path search resolves typed tenant nodes and renders named traversal', await page.evaluate(() => {
    const root = document.querySelector('#screen-knowledge .kd-global-graph');
    const pathResults = root.querySelector('.kd-path-explorer > ol.kd-graph-list');
    return [window.__graphNodeRequests.map((x) => [new URLSearchParams(x).get('q'), new URLSearchParams(x).get('offset')]),
      new URLSearchParams(window.__graphPathRequests[0]).get('source_type'),
      new URLSearchParams(window.__graphPathRequests[0]).get('target_type'),
      new URLSearchParams(window.__graphPathRequests[0]).get('max_depth'),
      pathResults.textContent.includes('Toranjebin'),
      pathResults.textContent.includes('Mannitol'),
      pathResults.textContent.includes('Traversed in reverse')];
  }), [[['origin', '0'], ['destination', '0'], ['destination', '25']], 'knowledge_object', 'entity', '3', true, true, true]);
  check('global path evidence stays lazy until explicitly inspected', await page.evaluate(() => (window.__evidenceRequests || []).join(',')), 'links,detail');
  const globalPathResult = page.locator('#screen-knowledge .kd-global-graph .kd-path-explorer > ol.kd-graph-list');
  await globalPathResult.getByRole('button', { name: 'Inspect relationship evidence', exact: true }).click();
  check('opening path evidence loads links without fetching the finding', await page.evaluate(() =>
    (window.__evidenceRequests || []).join(',')), 'links,detail,links');
  await globalPathResult.getByRole('button', { name: 'Read finding', exact: true }).click();
  await globalPathResult.getByText('A traceable finding', { exact: true }).waitFor({ state: 'visible' });
  check('global path evidence follows the selected relationship and exposes source-backed finding', await page.evaluate(() => {
    const box = document.querySelector('#screen-knowledge .kd-path-explorer .kd-global-evidence');
    return [(window.__evidenceRequests || []).join(','), box.textContent.includes('Supports'),
      box.textContent.includes('A traceable finding'), box.textContent.includes('Draft evidence'),
      box.querySelector('a')?.getAttribute('href')];
  }), ['links,detail,links,detail', true, true, true, '#screen-detail?id=source-1']);
  await page.click('#screen-knowledge .kd-global-relationship-pager button:last-child'); await settle();
  check('global graph pages without duplicating rows',
    await page.evaluate(() => [window.__graphRequests, document.querySelectorAll('#screen-knowledge .kd-global-relationship-list .kd-graph-edge').length]),
    [['limit=50&offset=0', 'limit=50&offset=50'], 1]);

  // Last, because it leaves the screen: a name opens the object's own page (8B-3).
  const firstId = await page.$eval('#know-view-table tbody tr:first-child', (tr) => tr.dataset.knowledgeId);
  await page.click('#know-view-table tbody tr:first-child .know-name'); await settle();
  check('clicking a name opens Knowledge detail', await page.evaluate(() => [location.hash, document.querySelector('.screen.is-active').id]),
    ['#screen-knowledge-detail?id=' + firstId, 'screen-knowledge-detail']);

  await browser.close();
  console.log(failures ? failures + ' FAILED' : 'ALL PASSED');
  process.exit(failures ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(2); });
