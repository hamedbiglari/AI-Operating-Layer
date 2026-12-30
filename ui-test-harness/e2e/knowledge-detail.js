#!/usr/bin/env node
/*
 * Browser checks for the Knowledge detail screen (Step 8B-2).
 *   Sample: one sample page (Toranjebin) replaces the four; the AI visibility
 *           and Evidence by kind cards are hidden as debt; the old page ids are
 *           gone from the screen picker and from every link.
 *   Live:   GET /knowledge/overview?id= and GET /knowledge/{id}/claims, two
 *           calls: the name in the heading and the breadcrumb, the description,
 *           the status badge, Trace a statement -> #screen-provenance?id=, the
 *           four stat cards from the counts, the claims with status and
 *           strength, the count line; no claims; no id; 404, 422, 500 with
 *           Retry; Persian over live content.
 * Runs on file:// with AI Core mocked in the page and every request
 * recorded. Persian expectations are built from code points, so this file
 * stays ASCII and no rendering can reverse them.
 *
 * Usage: node ui-test-harness/e2e/knowledge-detail.js
 *   PLAYWRIGHT_CORE, PW_EXE as in knowledge-quickfix.js
 * Exit: 0 all pass, 1 a check failed, 2 the run itself failed.
 */
const path = require('path');
const url = require('url');
const { chromium } = require(process.env.PLAYWRIGHT_CORE || 'playwright-core');

const pageUrl = url.pathToFileURL(path.join(__dirname, '..', 'index.html')).href + '#screen-knowledge-detail';
const fa = (...codes) => String.fromCharCode(...codes);
const FSI = fa(0x2068), PDI = fa(0x2069), MD = fa(0xB7);
const iso = (s) => FSI + s + PDI;
const FA = {
  detail: fa(0x62C, 0x632, 0x626, 0x6CC, 0x627, 0x62A, 0x20, 0x62F, 0x627, 0x646, 0x634),
  trace: fa(0x631, 0x62F, 0x6CC, 0x627, 0x628, 0x6CC, 0x20, 0x6CC, 0x6A9, 0x20, 0x6AF, 0x632, 0x627, 0x631, 0x647),
  claims: fa(0x627, 0x62F, 0x639, 0x627, 0x647, 0x627),
  published: fa(0x645, 0x646, 0x62A, 0x634, 0x631, 0x634, 0x62F, 0x647),
  approved: fa(0x62A, 0x623, 0x6CC, 0x6CC, 0x62F, 0x634, 0x62F, 0x647),
  strong: fa(0x642, 0x648, 0x62A, 0x20, 0x6A9, 0x644, 0x6CC, 0x20, 0x634, 0x648, 0x627, 0x647, 0x62F, 0x3A, 0x20, 0x642, 0x648, 0x6CC),
  notFound: fa(0x627, 0x6CC, 0x646, 0x20, 0x67E, 0x631, 0x648, 0x646, 0x62F, 0x647, 0x20, 0x62F, 0x627, 0x646, 0x634, 0x20,
    0x67E, 0x6CC, 0x62F, 0x627, 0x20, 0x646, 0x634, 0x62F, 0x2E),
  knowledge: fa(0x62F, 0x627, 0x646, 0x634),
  sources: fa(0x645, 0x646, 0x627, 0x628, 0x639),
  pathTitle: fa(0x6cc, 0x627, 0x641, 0x62A, 0x646, 0x20, 0x645, 0x633, 0x6CC, 0x631, 0x20, 0x62F, 0x627, 0x646, 0x634),
};

let failures = 0;
function check(name, got, want) {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  if (!ok) failures++;
  console.log((ok ? 'PASS ' : 'FAIL ') + name + (ok ? '' : '\n     got  ' + JSON.stringify(got) + '\n     want ' + JSON.stringify(want)));
}

const counts = (o) => Object.assign({ sources: 0, claims: 0, claims_conflicting: 0, evidence: 0, evidence_verified: 0,
  evidence_pending_review: 0, gaps_open: 0 }, o);
const ko = (id, name, status, description, c) => ({ id, organization_id: 'org', canonical_name: name, slug: id, object_type: 'plant',
  category_id: null, description, status, language: 'en', confidence: null, public_visibility: true, ai_visibility: true, version: 1,
  created_at: '2026-10-01T10:00:00Z', updated_at: '2026-10-02T10:00:00Z', counts: counts(c), finished: false });
const claim = (id, predicate, value, status, strength) => ({ id, knowledge_object_id: 'k1', predicate, object_value: value, status,
  evidence_strength: strength });
const OBJECTS = {
  k1: [ko('k1', 'Taranjabin', 'published', 'Manna of Alhagi.', { sources: 4, claims: 3, claims_conflicting: 1, evidence: 6, evidence_verified: 2, gaps_open: 2 }),
    [claim('c1', 'contains', 'mannitol', 'approved', 'strong'), claim('c2', 'tastes', 'sweet', 'draft', 'conflicting'),
      claim('c3', 'grows_in', null, 'odd_status', 'moderate')], 5],
  k2: [ko('k2', 'Saffron', 'odd_state', null, {}), [], 0],
};

function installMock(objects) {
  window.__requests = []; window.__objects = objects;
  const reply = (body, status) => Promise.resolve(new Response(JSON.stringify(body), { status: status || 200 }));
  window.fetch = (u, opt) => {
    u = String(u); const p = u.slice(u.indexOf('/api/v1') + 7), method = (opt && opt.method) || 'GET';
    window.__requests.push(method + ' ' + p);
    let m = p.match(/^\/knowledge\/overview\?id=([^&]+)$/);
    if (p === '/auth/me') return reply({ user: { role: window.__testRole || 'owner' } });
    if (p === '/knowledge/k1/graph-versions?limit=200&offset=0') return reply({ items: [
      { id: 'gv-1', version: 1, change_summary: 'Entity created', created_at: '2026-11-30T12:00:00Z',
        changes: [{ kind: 'entity', operation: 'created', record_id: 'entity-1' }] }
    ], total: 1, limit: 200, offset: 0 });
    if (p === '/knowledge/k1/graph-versions/compare?from_version=0&to_version=1') return reply({
      knowledge_object_id: 'k1', from_version: 0, to_version: 1,
      changes: [{ kind: 'entity', operation: 'created', record_id: 'entity-1' }],
      relationship_status_transitions: []
    });
    if (p === '/relationships/edge-1/reviews?limit=25&offset=0' && method === 'GET') {
      const items = window.__relationshipReviews || [];
      return reply({ items, total: items.length, limit: 25, offset: 0 });
    }
    if (p === '/relationships/edge-1/reviews' && method === 'POST') {
      if (window.__relationshipReviewFail) return reply({ detail: 'review rejected for this check' }, 409);
      const payload = JSON.parse(opt.body);
      window.__relationshipReviewPosts = window.__relationshipReviewPosts || [];
      window.__relationshipReviewPosts.push(payload);
      const event = { id: 'review-1', relationship_id: 'edge-1',
        from_status: window.__relationshipValidationStatus || 'evidence_review_required',
        to_status: payload.to_status, notes: payload.notes, created_at: '2026-11-29T12:00:00Z' };
      window.__relationshipValidationStatus = payload.to_status;
      window.__relationshipReviews = [event].concat(window.__relationshipReviews || []);
      return reply(event, 201);
    }
    if (p === '/relationships/edge-1' && method === 'PATCH') {
      const payload = JSON.parse(opt.body);
      window.__relationshipStatusPatches = window.__relationshipStatusPatches || [];
      window.__relationshipStatusPatches.push(payload.status);
      return reply({ id: 'edge-1', status: payload.status });
    }
    if (p === '/relationships/edge-1/evidence/link-1' && method === 'PATCH') {
      if (window.__graphSaveFail) return reply({}, 500);
      return reply({ id: 'link-1', relation: JSON.parse(opt.body).relation });
    }
    if (p === '/relationships/edge-1/evidence/link-new' && method === 'DELETE') {
      if (window.__graphDetachFail) return reply({}, 500);
      window.__attachedEvidence = null;
      return Promise.resolve(new Response(null, { status: 204 }));
    }
    if (p.startsWith('/relationships/paths?')) {
      window.__pathRequests = (window.__pathRequests || []).concat(p);
      if (window.__pathFail) return reply({}, 500);
      if (window.__pathEmpty) return reply([]);
      return reply([{ nodes: [{ node_type: 'knowledge_object', node_id: 'k1' }, { node_type: 'entity', node_id: 'e1' }],
        steps: [{ relationship_id: 'edge-path', traversal_direction: 'reverse',
          source: { node_type: 'entity', node_id: 'e1' }, predicate: 'contains',
          target: { node_type: 'knowledge_object', node_id: 'k1' }, status: 'disputed', origin: 'inferred',
          validation_status: 'reconciliation_required', confidence: 0.65,
          evidence_count: 2, supporting_count: 1, opposing_count: 1 }], length: 1 }]);
    }
    if (p === '/relationships/edge-path/evidence?limit=25&offset=0') return reply({
      items: [{ id: 'path-link', evidence_id: 'path-ev', relation: 'supports' }], total: 1, limit: 25, offset: 0
    });
    if (p === '/evidence/path-ev') return reply({ id: 'path-ev', summary: 'Path source passage.', status: 'draft',
      page_number: 12, source_id: 'source-path' });
    if (p === '/relationships/edge-1/evidence' && method === 'POST') {
      const payload = JSON.parse(opt.body);
      window.__attachPayloads = window.__attachPayloads || [];
      window.__attachPayloads.push(payload);
      if (window.__graphAttachFail) return reply({}, 500);
      window.__attachedEvidence = { id: 'link-new', evidence_id: payload.evidence_id, relation: payload.relation };
      return reply(window.__attachedEvidence, 201);
    }
    if (p === '/evidence?limit=100&offset=2') {
      if (window.__candidatePageFail) return reply({}, 500);
      return reply({ items: [{ id: 'ev-4', summary: 'Later finding', status: 'draft' }], total: 3, limit: 100, offset: 2 });
    }
    if (p === '/evidence?limit=100&offset=0') return reply({ items: [
      { id: 'ev-1', summary: 'Already linked finding', status: 'draft' },
      { id: 'ev-3', summary: 'Candidate finding', status: 'draft' }
    ], total: window.__evidencePaged ? 3 : 2, limit: 100, offset: 0 });
    if (p === '/knowledge/k1/relations?limit=100&offset=1') {
      if (window.__graphPageFail) return reply({}, 500);
      return reply({ items: [{ id: 'edge-2', subject_type: 'entity', subject_id: 'e1', object_type: 'knowledge_object', object_id: 'k1',
        predicate: 'part_of', status: 'active', source_id: 's1' }], total: 2 });
    }
    if (p === '/knowledge/k1/relations?limit=100') {
      if (window.__graphFail) return reply({}, 500);
      return reply({ items: [{ id: 'edge-1', subject_type: 'knowledge_object', subject_id: 'k1',
        object_type: 'knowledge_object', object_id: 'k2', predicate: 'related_to', status: 'disputed',
        origin: 'extracted', validation_status: window.__relationshipValidationStatus || 'evidence_review_required',
        source_id: null, source_claim_id: 'claim-source-1' }],
        total: window.__graphPaged ? 2 : 1 });
    }
    if (p === '/knowledge/k1/entities?limit=200') return reply({ items: [
      { id: 'e1', canonical_name: 'Mannitol', entity_type: 'compound' }
    ], total: 1 });
    if (p === '/relationships/edge-1/evidence?limit=25&offset=0') {
      if (window.__graphEvidenceFail) return reply({}, 500);
      const items = [{ id: 'link-1', evidence_id: 'ev-1', relation: 'contradicts' },
        { id: 'link-2', evidence_id: 'ev-2', relation: 'supports' }];
      if (window.__attachedEvidence) items.push(window.__attachedEvidence);
      return reply({ items, total: items.length });
    }
    if (p === '/evidence/ev-1') return reply({ id: 'ev-1', summary: 'A disputed study.', status: 'draft',
      page_number: 7, source_id: 's1' });
    if (m) {
      const id = decodeURIComponent(m[1]), o = window.__objects[id];
      if (id === 'boom') return reply({}, 500);
      if (id === 'bad') return reply({ detail: 'invalid' }, 422);
      return o ? reply({ items: [o[0]], total: 1, limit: 50, offset: 0, finished_visible: false }) : reply({ detail: 'Not found' }, 404);
    }
    m = p.match(/^\/knowledge\/([^/]+)\/evidence-by-kind$/);
    if (m) {
      const id = decodeURIComponent(m[1]), o = window.__objects[id];
      if (!o || window.__kindsFail) return reply({}, o ? 500 : 404);
      return reply({ knowledge_object_id: id, total: 9, by_kind: Object.assign({ traditional_use: 4, compositional: 2, mechanistic: 0, animal: 0,
        human_clinical: 0, other: 1, unclassified: 2 }, o[3] || {}) });
    }
    m = p.match(/^\/knowledge\/([^/]+)\/claims\?limit=200$/);
    if (m) {
      const id = decodeURIComponent(m[1]), o = window.__objects[id];
      if (id === 'boom') return reply({}, 500);
      if (id === 'bad') return reply({ detail: 'invalid' }, 422);
      return o ? reply({ items: o[1], total: o[2], limit: 200, offset: 0 }) : reply({ detail: 'Not found' }, 404);
    }
    return reply({ items: [], total: 0 });
  };
}

(async () => {
  const browser = await chromium.launch(process.env.PW_EXE ? { executablePath: process.env.PW_EXE } : {});
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  await page.goto(pageUrl);
  const settle = () => page.waitForTimeout(150);
  const go = async (hash) => { await page.evaluate((h) => { location.hash = h; }, hash); await settle(); };
  const lang = async (l) => { await page.selectOption('#pick-lang', l); await settle(); };
  const connect = async () => { await page.evaluate(() => window.AIOL_LIVE_CONNECT('http://core.test', 'tok')); await settle(); };
  const requests = () => page.evaluate(() => (window.__requests || []).filter((r) => /\/knowledge\/(overview\?id=|[^/]+\/claims|[^/]+\/evidence-by-kind)/.test(r)));
  const sample = () => page.evaluate(() => {
    const s = document.getElementById('screen-knowledge-detail'), shown = (e) => getComputedStyle(e).display !== 'none';
    return {
      cards: Array.from(s.querySelectorAll(':scope > .card:not(.live-panel)')).map((c) => [c.querySelector('.card__title').textContent.trim(), shown(c), c.hasAttribute('data-debt-hidden')]),
      stats: Array.from(s.querySelectorAll(':scope > .stat-grid .stat__label')).map((l) => l.textContent),
      trace: s.querySelector(':scope > .page-header .page-actions .btn').textContent,
      oldIds: document.querySelectorAll('#screen-knowledge-taranjebin, #screen-knowledge-saffron, #screen-knowledge-garlic, #screen-knowledge-thyme').length,
      oldLinks: document.querySelectorAll('a[href^="#screen-knowledge-taranjebin"], a[href^="#screen-knowledge-saffron"], a[href^="#screen-knowledge-garlic"], a[href^="#screen-knowledge-thyme"]').length,
      oldOptions: Array.from(document.querySelectorAll('#pick-screen option')).filter((o) => /^screen-knowledge-(taranjebin|saffron|garlic|thyme)$/.test(o.value)).length,
      picker: Array.from(document.querySelectorAll('#pick-screen option')).filter((o) => o.value === 'screen-knowledge-detail').map((o) => o.textContent),
      links: document.querySelectorAll('a[href="#screen-knowledge-detail"]').length,
    };
  });
  const view = () => page.evaluate(() => {
    const s = document.getElementById('screen-knowledge-detail'), keep = s.querySelectorAll('[data-live-keep]');
    const top = keep[0], body = keep[1];
    if (!top) return null;
    const box = body.querySelector(':scope > .know-status'), act = box.querySelector('button'), card = body.querySelector(':scope > .card');
    const stats = body.querySelector(':scope > .stat-grid'), trace = top.querySelector('.page-actions a'), badge = top.querySelector('.page-actions .badge');
    const crumbs = top.querySelector('.breadcrumbs'), count = card.querySelector('.kd-count');
    return {
      crumb: [crumbs.querySelector('a').getAttribute('href'), crumbs.querySelector('a').textContent, crumbs.lastElementChild.textContent],
      title: top.querySelector('#h-know-detail-live').textContent,
      description: top.querySelector('.kd-description').textContent,
      badge: badge ? [badge.className, badge.textContent] : null,
      trace: trace ? [trace.getAttribute('href'), trace.textContent] : null,
      stats: stats.hidden ? null : Array.from(stats.children).map((x) => [x.querySelector('.stat__label').textContent, x.querySelector('.stat__value').textContent,
        x.querySelector('.stat__note') ? x.querySelector('.stat__note').textContent : null, x.classList.contains('stat--attention')]),
      cardTitle: card.hidden ? null : card.querySelector('.card__title').textContent,
      count: card.hidden || count.hidden ? null : count.textContent,
      claims: card.hidden ? null : Array.from(card.querySelectorAll('.kd-claims li')).map((li) => [li.querySelector('.kd-claim__text').textContent,
        li.querySelector('.kd-claim__meta').textContent]),
      state: box.dataset.state, message: box.querySelector('p').textContent, action: act && !act.hidden ? act.textContent : null,
      sampleShown: Array.from(s.children).some((c) => !c.hasAttribute('data-live-keep') && !c.classList.contains('live-panel')
        && getComputedStyle(c).display !== 'none'),
    };
  });

  // Sample mode (before any connection).
  const s0 = await sample();
  check('sample: AI visibility stays hidden as debt; Evidence by kind shows counts (no rating words)', [s0.cards, await page.evaluate(() =>
    Array.from(document.querySelectorAll('#kd-kinds-sample dt')).map((dt) => [dt.textContent, dt.nextElementSibling.textContent]))],
    [[['AI visibility for ' + fa(0x62A, 0x631, 0x646, 0x62C, 0x628, 0x6CC, 0x646), false, true], ['Evidence by kind', true, false]],
      [['Traditional use', '41'], ['Compositional', '12'], ['Mechanistic', '3'], ['Animal', '2'], ['Human clinical', '0'], ['Other', '1'], ['Not classified yet', '5']]]);
  check('sample: the stat cards and the Trace button stay', [s0.stats, s0.trace], [['Sources', 'Claims', 'Evidence', 'Conflicts'], 'Trace a statement']);
  check('the four old pages, their links and picker entries are gone; one new entry', [s0.oldIds, s0.oldLinks, s0.oldOptions, s0.picker],
    [0, 0, 0, ['Knowledge detail']]);
  check('sample links now point at the detail screen', s0.links > 0, true);
  await lang('fa');
  const s1 = await sample();
  check('fa sample: stat label and Trace', [s1.stats[0], s1.trace], [FA.sources, FA.trace]);
  await lang('en');

  // Live.
  await page.evaluate(installMock, OBJECTS);
  await go('#screen-knowledge-detail?id=k1');
  await connect();
  let v = await view();
  check('three requests: the overview row, the claims and the evidence per kind', await requests(),
    ['GET /knowledge/overview?id=k1', 'GET /knowledge/k1/claims?limit=200', 'GET /knowledge/k1/evidence-by-kind']);
  const kinds = () => page.evaluate(() => { const k = document.getElementById('kd-kinds');
    return k.hidden ? null : [k.querySelector('.card__title').textContent, Array.from(k.querySelectorAll('dt')).map((dt) => [dt.textContent, dt.nextElementSibling.textContent])]; });
  check('Evidence by kind: every kind with its count, not classified last', await kinds(), ['Evidence by kind', [['Traditional use', '4'], ['Compositional', '2'],
    ['Mechanistic', '0'], ['Animal', '0'], ['Human clinical', '0'], ['Other', '1'], ['Not classified yet', '2']]]);
  check('header: breadcrumb, name, description, status, Trace link', [v.crumb, v.title, v.description, v.badge, v.trace],
    [['#screen-knowledge', 'Knowledge', 'Taranjabin'], 'Taranjabin', 'Manna of Alhagi.', ['badge badge--success', 'Published'],
      ['#screen-provenance?id=k1', 'Trace a statement']]);
  check('stat cards from the counts', v.stats, [['Sources', '4', null, false], ['Claims', '3', null, false],
    ['Evidence', '6', 'of which 2 verified', false], ['Conflicts', '1', '2 gaps open', true]]);
  check('claims: text, status and strength; an unknown status shown as sent', [v.cardTitle, v.count, v.claims],
    ['Claims', 'Claims shown: 3 of 5', [['contains mannitol', 'Approved ' + MD + ' Aggregate strength: strong'],
      ['tastes sweet', 'Draft ' + MD + ' Aggregate strength: conflicting'], ['grows_in', 'odd_status ' + MD + ' Aggregate strength: moderate']]]);
  check('the sample content is hidden', v.sampleShown, false);
  check('graph stays lazy until requested', await page.evaluate(() => window.__requests.some((r) => /\/relations|\/entities/.test(r))), false);
  await page.click('#screen-knowledge-detail [data-live-keep] .kd-history button.btn'); await settle();
  check('graph history loads only on request and lists a version', await page.evaluate(() => [
    window.__requests.includes('GET /knowledge/k1/graph-versions?limit=200&offset=0'),
    document.querySelector('.kd-history-list').textContent.includes('Entity created'),
    document.querySelector('.kd-history-list').textContent.includes('Version 1'),
  ]), [true, true, true]);
  await page.locator('.kd-history-list button').click(); await settle();
  check('graph history compares a version to its predecessor', await page.evaluate(() => [
    window.__requests.includes('GET /knowledge/k1/graph-versions/compare?from_version=0&to_version=1'),
    document.querySelector('.kd-history-version__comparison').textContent.includes('entity · created'),
  ]), [true, true]);
  check('live knowledge graph is visible', await page.locator('#screen-knowledge-detail [data-live-keep] .kd-graph > button.btn:not(.kd-graph-more)').isVisible(), true);
  await page.click('#screen-knowledge-detail [data-live-keep] .kd-graph > button.btn:not(.kd-graph-more)'); await settle();
  check('graph reads scoped relations and shows a disputed unverified link',
    await page.evaluate(() => {
      const g = document.querySelector('#screen-knowledge-detail [data-live-keep] .kd-graph');
      const a = g.querySelector('.kd-graph-edge a');
      return [window.__requests.filter((r) => /^GET \/knowledge\/k1\/(relations|entities)/.test(r)).slice(-2), a && a.getAttribute('href'), g.querySelector('.kd-graph-edge').textContent.includes('Disputed'),
        g.querySelector('.kd-graph-edge').textContent.includes('No source attached')];
    }),
    [['GET /knowledge/k1/relations?limit=100', 'GET /knowledge/k1/entities?limit=200'],
      '#screen-knowledge-detail?id=k2', true, true]);
  const lifecycle = page.locator('#screen-knowledge-detail [data-live-keep] .kd-graph-edge .kd-relationship-review').first();
  await lifecycle.waitFor({ state: 'visible', timeout: 5000 });
  await lifecycle.locator('.kd-relationship-review-editor').waitFor({ state: 'visible', timeout: 5000 });
  check('relationship graph displays origin and the separate evidence review state',
    /Origin: Extracted.*Validation: Evidence review required.*Source Claim: claim-source-1/.test(
      await lifecycle.locator(':scope > .vis-note').textContent()), true);
  await lifecycle.locator('.kd-review-history-toggle').click(); await settle();
  check('review history is lazy, tenant-scoped and explicitly empty before a transition', await page.evaluate(() => [
    window.__requests.filter((r) => r === 'GET /relationships/edge-1/reviews?limit=25&offset=0').length,
    document.querySelector('.kd-relationship-review .kd-review-history .know-status').dataset.state,
  ]), [1, 'empty']);
  const reviewEditor = lifecycle.locator('.kd-relationship-review-editor');
  const reviewSave = reviewEditor.locator('button.btn--quiet');
  await reviewEditor.locator('select').selectOption('validated');
  check('a validation transition requires a review note', await reviewSave.isDisabled(), true);
  await reviewEditor.locator('textarea').fill('Checked the supporting source.');
  await page.evaluate(() => { window.__relationshipReviewFail = true; });
  await reviewSave.click(); await settle();
  check('failed review saves preserve the old lifecycle state and note', await page.evaluate(() => {
    const panel = document.querySelector('.kd-relationship-review');
    return [panel.querySelector(':scope > .vis-note').textContent.includes('Evidence review required'),
      panel.querySelector('textarea').value, panel.querySelector('.kd-relationship-review-editor .know-status').dataset.state];
  }), [true, 'Checked the supporting source.', 'error']);
  await page.evaluate(() => { window.__relationshipReviewFail = false; });
  await reviewSave.waitFor({ state: 'visible' });
  await page.waitForFunction(() => !document.querySelector('.kd-relationship-review-editor button.btn--quiet').disabled);
  await reviewSave.click(); await settle();
  await lifecycle.locator('.kd-relationship-review-event').waitFor({ state: 'visible', timeout: 5000 });
  check('successful review updates validation status and reloads the appended history', await page.evaluate(() => {
    const panel = document.querySelector('.kd-relationship-review');
    const event = panel.querySelector('.kd-relationship-review-event');
    return [panel.querySelector(':scope > .vis-note').textContent.includes('Validated'),
      panel.querySelector('.kd-relationship-review-editor .know-status').textContent.includes('Review transition saved.'),
      window.__relationshipReviewPosts, event && event.textContent.includes('Checked the supporting source.')];
  }), [true, true, [{ to_status: 'validated', notes: 'Checked the supporting source.' }], true]);
  const treeStatus = page.locator('#screen-knowledge-detail [data-live-keep] .kd-graph-edge .kd-relationship-status-editor').first();
  await treeStatus.waitFor({ state: 'visible', timeout: 5000 });
  await treeStatus.locator('select').selectOption('deprecated');
  await treeStatus.locator('button.btn--quiet').click(); await settle();
  check('knowledge tree status is editable by an authorized role and does not change evidence review', await page.evaluate(() => {
    const row = document.querySelector('#screen-knowledge-detail [data-live-keep] .kd-graph-edge');
    return [window.__relationshipStatusPatches, row.textContent.includes('Superseded'),
      row.querySelector('.kd-relationship-review > .vis-note').textContent.includes('Validated'),
      row.textContent.includes('Evidence review was not changed.')];
  }), [['deprecated'], true, true, true]);
  const pathExplorerSelector = '#screen-knowledge-detail [data-live-keep] .kd-path-explorer';
  const pathForm = pathExplorerSelector + ' form';
  check('path explorer offers a typed entity destination', await page.locator(pathForm + ' label:first-of-type select option').evaluateAll((os) =>
    os.map((o) => [o.value, o.textContent]).sort((a, b) => a[0].localeCompare(b[0]))),
    [['', 'Choose a destination'], ['entity|e1', 'Mannitol'], ['knowledge_object|k2', 'k2']]);
  await page.selectOption(pathForm + ' label:first-of-type select', 'entity|e1');
  await page.locator(pathForm + ' button[type="submit"]').click(); await settle();
  check('path request uses the typed root, selected entity and bounded depth', await page.evaluate(() => window.__pathRequests),
    ['/relationships/paths?source_type=knowledge_object&source_id=k1&target_type=entity&target_id=e1&max_depth=3&max_paths=5']);
  check('path result keeps reverse traversal distinct from the canonical relationship and exposes evidence counts', await page.evaluate(() => {
    const item = document.querySelector('#screen-knowledge-detail [data-live-keep] .kd-path-explorer .kd-graph-list li');
    return [item.textContent.includes('Taranjabin'), item.textContent.includes('Mannitol'), item.textContent.includes('contains'),
      item.textContent.includes('Disputed'), item.textContent.includes('Traversed in reverse'),
      item.textContent.includes('2 evidence links'), item.textContent.includes('1 support, 1 oppose')];
  }), [true, true, true, true, true, true, true]);
  check('path relationship evidence remains lazy until explicitly inspected', await page.evaluate(() =>
    window.__requests.some((r) => r.includes('/relationships/edge-path/evidence'))), false);
  await page.locator(pathExplorerSelector + ' .kd-evidence-toggle').click(); await settle();
  await page.locator(pathExplorerSelector + ' .kd-evidence-region > ul > li > button.btn').click(); await settle();
  check('path step opens its own source evidence and page reference', await page.evaluate(() => {
    const row = document.querySelector('#screen-knowledge-detail [data-live-keep] .kd-path-explorer .kd-evidence-region > ul > li');
    return [row.textContent.includes('Supports'), row.textContent.includes('Path source passage.'),
      row.textContent.includes('Page 12'), row.querySelector('a')?.getAttribute('href')];
  }), [true, true, true, '#screen-detail?id=source-path']);
  await page.evaluate(() => { window.__pathFail = true; });
  await page.locator(pathForm + ' button[type="submit"]').click();
  const pathRetry = page.locator(pathExplorerSelector).getByRole('button', { name: 'Retry', exact: true });
  await pathRetry.waitFor({ state: 'visible', timeout: 5000 });
  check('path failure keeps the destination and offers retry', await page.evaluate(() => [
    document.querySelector('#screen-knowledge-detail [data-live-keep] .kd-path-explorer select').value,
    document.querySelector('#screen-knowledge-detail [data-live-keep] .kd-path-explorer > .know-status').dataset.state,
    Array.from(document.querySelector('#screen-knowledge-detail [data-live-keep] .kd-path-explorer > .know-status').querySelectorAll('button'))
      .find((button) => !button.hidden)?.textContent,
  ]), ['entity|e1', 'error', 'Retry']);
  await page.evaluate(() => { window.__pathFail = false; });
  await pathRetry.click(); await settle();
  check('path retry repeats the same bounded request', await page.evaluate(() => window.__pathRequests.length), 3);
  await page.evaluate(() => { window.__pathEmpty = true; });
  await page.locator(pathForm + ' button[type="submit"]').click(); await settle();
  check('empty path result is explicit without fabricating a connection', await page.evaluate(() => [
    document.querySelector('#screen-knowledge-detail [data-live-keep] .kd-path-explorer > .know-status').dataset.state,
    document.querySelector('#screen-knowledge-detail [data-live-keep] .kd-path-explorer > .know-status').textContent.includes('No recorded path'),
    document.querySelectorAll('#screen-knowledge-detail [data-live-keep] .kd-path-explorer > .kd-graph-list li').length,
  ]), ['empty', true, 0]);
  await page.evaluate(() => { window.__pathEmpty = false; });
  check('relationship evidence stays lazy until selected', await page.evaluate(() => window.__requests.some((r) => r.includes('/relationships/edge-1/evidence'))), false);
  await page.evaluate(() => { window.__graphEvidenceFail = true; });
  await page.locator('#screen-knowledge-detail [data-live-keep] .kd-graph-edge .kd-evidence-toggle').first().click(); await settle();
  check('failed evidence load has a retry and keeps the relationship', await page.evaluate(() => {
    const li = document.querySelector('#screen-knowledge-detail [data-live-keep] .kd-graph-edge');
    return [li.querySelector('.kd-evidence-region > .know-status').dataset.state, li.textContent.includes('Disputed')];
  }), ['error', true]);
  await page.evaluate(() => { window.__graphEvidenceFail = false; });
  await page.locator('#screen-knowledge-detail [data-live-keep] .kd-evidence-region > .know-status button').click(); await settle();
  check('relationship evidence keeps opposing and supporting directions separate', await page.evaluate(() => {
    const li = document.querySelector('#screen-knowledge-detail [data-live-keep] .kd-graph-edge');
    return Array.from(li.querySelectorAll('.kd-evidence-region > ul > li')).map((r) => r.querySelector(':scope > span').textContent);
  }), ['Contradicts', 'Supports']);
  await page.locator('#screen-knowledge-detail [data-live-keep] .kd-evidence-region > ul > li > button.btn').first().click(); await settle();
  check('finding shows draft status, page and a source link without claiming verification', await page.evaluate(() => {
    const finding = document.querySelector('#screen-knowledge-detail [data-live-keep] .kd-evidence-region > ul > li .vis-note');
    return [finding.textContent.includes('A disputed study.'), finding.textContent.includes('Draft evidence'),
      finding.textContent.includes('Page 7'), finding.querySelector('a')?.getAttribute('href')];
  }), [true, true, true, '#screen-detail?id=s1']);
  const evidenceEdit = '#screen-knowledge-detail [data-live-keep] .kd-evidence-region > ul > li:first-child .kd-evidence-edit';
  const saveDirection = evidenceEdit + ' > button.btn:not(.kd-evidence-detach)';
  check('owner can correct a link direction; save starts disabled', await page.locator(saveDirection).isDisabled(), true);
  await page.selectOption(evidenceEdit + ' select', 'supports');
  await page.evaluate(() => { window.__graphSaveFail = true; });
  await page.click(saveDirection); await settle();
  check('failed correction keeps the previous direction', await page.evaluate(() => {
    const item = document.querySelector('.kd-evidence-region > ul > li');
    return [item.querySelector(':scope > span').textContent, item.querySelector('.kd-evidence-edit .know-status').dataset.state];
  }), ['Contradicts', 'error']);
  await page.evaluate(() => { window.__graphSaveFail = false; });
  await page.click(saveDirection); await settle();
  check('saved correction updates direction while finding stays draft', await page.evaluate(() => {
    const item = document.querySelector('.kd-evidence-region > ul > li');
    return [item.querySelector(':scope > span').textContent, item.querySelector('.vis-note').textContent.includes('Draft evidence'),
      window.__requests.filter((r) => r === 'PATCH /relationships/edge-1/evidence/link-1').length];
  }), ['Supports', true, 2]);

  await page.evaluate(() => { window.__evidencePaged = true; });
  await page.locator('#screen-knowledge-detail [data-live-keep] .kd-evidence-add').click(); await settle();
  const attachForm = '#screen-knowledge-detail [data-live-keep] .kd-evidence-add-form';
  check('attach form labels both controls and omits evidence already linked to this relationship', await page.evaluate(() => {
    const form = document.querySelector('#screen-knowledge-detail [data-live-keep] .kd-evidence-add-form');
    const labels = Array.from(form.querySelectorAll('label'));
    const select = form.querySelector('select');
    return [labels.length, labels.every((label) => !!label.control), Array.from(select.options).map((o) => [o.value, o.textContent])];
  }), [2, true, [['ev-3', 'Candidate finding · draft']]]);
  await page.evaluate(() => { window.__candidatePageFail = true; });
  await page.locator(attachForm + ' > button:not(.kd-evidence-save)').click(); await settle();
  check('failed candidate page keeps the first candidate and offers retry', await page.evaluate(() => {
    const form = document.querySelector('.kd-evidence-add-form');
    return [form.querySelector('select').options.length, form.querySelector('.know-status').dataset.state];
  }), [1, 'error']);
  await page.evaluate(() => { window.__candidatePageFail = false; });
  await page.locator(attachForm + ' > .know-status button').click(); await settle();
  check('candidate pagination appends a later record without repeating the first', await page.evaluate(() => {
    const form = document.querySelector('.kd-evidence-add-form');
    return [Array.from(form.querySelector('select').options).map((o) => o.value),
      form.querySelector(':scope > button:not(.kd-evidence-save)').hidden];
  }), [['ev-3', 'ev-4'], true]);
  await page.selectOption(attachForm + ' label:first-of-type select', 'ev-3');
  await page.selectOption(attachForm + ' label:nth-of-type(2) select', 'contradicts');
  await page.evaluate(() => { window.__graphAttachFail = true; });
  await page.locator(attachForm + ' > .kd-evidence-save').click(); await settle();
  check('failed evidence attachment leaves the selected candidate available for retry', await page.evaluate(() => {
    const form = document.querySelector('#screen-knowledge-detail [data-live-keep] .kd-evidence-add-form');
    return [form.querySelector('select').value, form.querySelector('select').disabled, form.querySelector('.kd-evidence-save').disabled,
      form.textContent.includes('Could not attach evidence')];
  }), ['ev-3', false, false, true]);
  await page.evaluate(() => { window.__graphAttachFail = false; });
  await page.locator(attachForm + ' > .kd-evidence-save').click(); await settle();
  check('successful attachment sends the selected relation and does not rewrite evidence review status', await page.evaluate(() => {
    const form = document.querySelector('#screen-knowledge-detail [data-live-keep] .kd-evidence-add-form');
    return [window.__attachPayloads, form.textContent.includes('Evidence attached; its review status was not changed.'),
      document.querySelectorAll('#screen-knowledge-detail [data-live-keep] .kd-evidence-region > ul > li').length];
  }), [[{ evidence_id: 'ev-3', relation: 'contradicts' }, { evidence_id: 'ev-3', relation: 'contradicts' }], true, 3]);

  const removeLink = '#screen-knowledge-detail [data-live-keep] .kd-evidence-region > ul > li:last-child .kd-evidence-detach';
  page.once('dialog', (dialog) => dialog.dismiss());
  await page.locator(removeLink).click(); await settle();
  check('cancelling evidence unlink sends no DELETE', await page.evaluate(() =>
    window.__requests.filter((r) => r === 'DELETE /relationships/edge-1/evidence/link-new').length), 0);
  await page.evaluate(() => { window.__graphDetachFail = true; });
  page.once('dialog', (dialog) => dialog.accept());
  await page.locator(removeLink).click(); await settle();
  check('failed unlink keeps the link and offers retry', await page.evaluate(() => {
    const item = document.querySelector('.kd-evidence-region > ul > li:last-child');
    return [item.querySelector('.kd-evidence-edit').dataset.linkId,
      item.querySelector('.kd-evidence-edit .know-status').dataset.state,
      item.querySelector('.kd-evidence-detach').disabled];
  }), ['link-new', 'error', false]);
  await page.evaluate(() => { window.__graphDetachFail = false; });
  page.once('dialog', (dialog) => dialog.accept());
  await page.locator(removeLink).click(); await settle();
  check('unlink removes only the relationship evidence link', await page.evaluate(() =>
    [window.__requests.filter((r) => r === 'DELETE /relationships/edge-1/evidence/link-new').length,
      document.querySelectorAll('.kd-evidence-region > ul > li').length]), [2, 2]);

  await page.evaluate(() => { window.__graphPaged = true; window.__graphPageFail = true; });
  await go('#screen-knowledge-detail?id=k2'); await go('#screen-knowledge-detail?id=k1');
  await page.click('#screen-knowledge-detail [data-live-keep] .kd-graph > button.btn:not(.kd-graph-more)'); await settle();
  check('more relationships offered only for a partial result', await page.locator('#screen-knowledge-detail [data-live-keep] .kd-graph-more').isVisible(), true);
  await page.locator('#screen-knowledge-detail [data-live-keep] .kd-graph-more').click(); await settle();
  check('failed next page preserves first relationship', await page.evaluate(() => {
    const g = document.querySelector('#screen-knowledge-detail [data-live-keep] .kd-graph');
    return [g.querySelectorAll('.kd-graph-edge').length, g.querySelector('.know-status').dataset.state];
  }), [1, 'error']);
  await page.evaluate(() => { window.__graphPageFail = false; });
  await page.click('#screen-knowledge-detail [data-live-keep] .kd-graph .know-status button'); await settle();
  check('retry appends the next relationship once and completes', await page.evaluate(() => {
    const g = document.querySelector('#screen-knowledge-detail [data-live-keep] .kd-graph');
    return [window.__requests.filter((r) => r === 'GET /knowledge/k1/relations?limit=100&offset=1').length,
      g.querySelectorAll('.kd-graph-edge').length, g.querySelectorAll('.kd-graph-edge')[1].textContent.includes('Incoming'),
      g.querySelectorAll('.kd-graph-edge')[1].querySelector('a[href="#screen-detail?id=s1"]')?.textContent,
      g.querySelector('.kd-graph-more').hidden];
  }), [2, 2, true, 's1', true]);
  await page.evaluate(() => { window.__graphPaged = false; });

  await go('#screen-knowledge-detail?id=k2');
  v = await view();
  check('no claims: said; an unknown status and no description', [v.state, v.message, v.claims, v.count, v.badge, v.description],
    ['empty', 'This knowledge object has no claims yet.', [], null, ['badge badge--unknown', 'odd_state'], '']);
  check('zero counts: no attention', v.stats.map((x) => x[3]), [false, false, false, false]);

  await go('#screen-knowledge-detail');
  v = await view();
  check('no id: the message, nothing else', [v.state, v.message, v.title, v.stats, v.claims, v.trace, v.crumb[2]],
    ['empty', 'No knowledge object selected. Open one from Knowledge.', 'Knowledge detail', null, null, null, '']);
  await go('#screen-knowledge-detail?id=missing');
  v = await view();
  check('404: not found', [v.state, v.message, v.stats], ['empty', 'This knowledge object was not found.', null]);
  await go('#screen-knowledge-detail?id=bad');
  check('422: not found', (await view()).message, 'This knowledge object was not found.');
  await go('#screen-knowledge-detail?id=boom');
  v = await view();
  check('500: the error with Retry', [v.state, v.message, v.action],
    ['error', 'Could not load the knowledge object (' + iso('HTTP 500') + ').', 'Retry']);
  let before = (await requests()).length;
  await page.click('#screen-knowledge-detail [data-live-keep] .know-status button'); await settle();
  check('Retry sends the three requests again', (await requests()).slice(before), ['GET /knowledge/overview?id=boom', 'GET /knowledge/boom/claims?limit=200',
    'GET /knowledge/boom/evidence-by-kind']);

  // Persian over live content (an identity entry would hang here).
  await go('#screen-knowledge-detail?id=k1');
  await lang('fa');
  await page.click('#screen-knowledge-detail [data-live-keep] .kd-graph > button.btn:not(.kd-graph-more)'); await settle();
  check('fa: knowledge path controls translate and keep the connected node', await page.evaluate(() => {
    const explorer = document.querySelector('#screen-knowledge-detail [data-live-keep] .kd-path-explorer');
    return [explorer.querySelector('h3').textContent, explorer.querySelector('label span').textContent,
      explorer.querySelector('select option[value="entity|e1"]').textContent];
  }), [FA.pathTitle, fa(0x645, 0x641, 0x647, 0x648, 0x645, 0x20, 0x645, 0x642, 0x635, 0x62F), 'Mannitol']);
  v = await view();
  check('fa: breadcrumb, badge, Trace, stat label, card title, a claim meta',
    [v.crumb[1], v.badge[1], v.trace[1], v.stats[0][0], v.cardTitle, v.claims[0][1], v.title],
    [FA.knowledge, FA.published, FA.trace, FA.sources, FA.claims, FA.approved + ' ' + MD + ' ' + FA.strong, 'Taranjabin']);
  await go('#screen-knowledge-detail?id=missing');
  check('fa: not found', (await view()).message, FA.notFound);
  await go('#screen-knowledge-detail');
  check('fa: no-id heading', (await view()).title, FA.detail);
  await lang('en');
  await go('#screen-knowledge-detail?id=k1');
  check('back to English', (await view()).count, 'Claims shown: 3 of 5');

  const viewerPage = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  await viewerPage.goto(pageUrl);
  await viewerPage.evaluate(installMock, OBJECTS);
  await viewerPage.evaluate(() => { window.__testRole = 'viewer'; location.hash = '#screen-knowledge-detail?id=k1'; });
  await viewerPage.evaluate(() => window.AIOL_LIVE_CONNECT('http://core.test', 'viewer-token'));
  await viewerPage.locator('#screen-knowledge-detail [data-live-keep] .kd-graph > button.btn:not(.kd-graph-more)').click();
  const viewerLifecycle = viewerPage.locator('#screen-knowledge-detail [data-live-keep] .kd-graph-edge .kd-relationship-review').first();
  await viewerLifecycle.waitFor({ state: 'visible', timeout: 5000 });
  check('viewer can read origin and history but receives no review transition editor', await viewerPage.evaluate(() =>
    [document.querySelector('.kd-relationship-review')?.textContent.includes('Extracted'),
      document.querySelectorAll('.kd-relationship-review-editor').length]), [true, 0]);
  await viewerLifecycle.locator('.kd-review-history-toggle').click();
  await viewerPage.locator('.kd-relationship-review .kd-review-history .know-status[data-state="empty"]').waitFor({ state: 'visible', timeout: 5000 });
  check('viewer review history remains lazy and read-only', await viewerPage.evaluate(() => [
    window.__requests.filter((r) => r === 'GET /relationships/edge-1/reviews?limit=25&offset=0').length,
    document.querySelector('.kd-relationship-review .kd-review-history .know-status').dataset.state,
  ]), [1, 'empty']);
  await viewerPage.locator('#screen-knowledge-detail [data-live-keep] .kd-evidence-toggle').click();
  await viewerPage.locator('#screen-knowledge-detail [data-live-keep] .kd-evidence-region > ul > li').first().waitFor();
  await viewerPage.waitForTimeout(100);
  check('viewer can inspect evidence without an edit control or a PATCH', await viewerPage.evaluate(() => {
    const item = document.querySelector('#screen-knowledge-detail [data-live-keep] .kd-evidence-region > ul > li');
    return [item.querySelector(':scope > span').textContent, !!item.querySelector('.kd-evidence-edit select, .kd-evidence-edit button'),
      window.__requests.some((r) => r.startsWith('PATCH '))];
  }), ['Contradicts', false, false]);
  check('viewer cannot attach evidence', await viewerPage.locator('#screen-knowledge-detail [data-live-keep] .kd-evidence-add').isVisible(), false);
  check('viewer cannot remove evidence links', await viewerPage.locator('#screen-knowledge-detail [data-live-keep] .kd-evidence-detach').count(), 0);
  await viewerPage.close();

  await browser.close();
  console.log(failures ? failures + ' FAILED' : 'ALL PASSED');
  process.exit(failures ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(2); });
