#!/usr/bin/env node
/*
 * Browser checks for Categories & matrix (Step 8C) and Coverage audit (Step 8D).
 *   Sample: both screens are data-live-wired; until connected they say so and
 *           keep their tools hidden; their static text in English and Persian.
 *   Live:   the matrix (GET /categories, /categories/{id}/matrix,
 *           /section-propagations): summary, topic headers, section rows, cells;
 *           the coverage audit for a topic (GET /knowledge/{id}/coverage and
 *           /coverage-audits): dimension cards, headline values, unknowns, history.
 *           Persian over live content: static labels translate, live data stays,
 *           and the page does not hang. Live text built by the scripts stays
 *           English (debt V5-matrix-coverage-runtime-fa).
 * Runs on file:// with AI Core mocked in the page and every request
 * recorded. Persian expectations are built from code points, so this file
 * stays ASCII and no rendering can reverse them.
 *
 * Usage: node ui-test-harness/e2e/matrix-coverage.js
 *   PLAYWRIGHT_CORE, PW_EXE as in knowledge-quickfix.js
 * Exit: 0 all pass, 1 a check failed, 2 the run itself failed.
 */
const path = require('path');
const url = require('url');
const { readFile } = require('node:fs/promises');
const { chromium } = require(process.env.PLAYWRIGHT_CORE || 'playwright-core');

const pageUrl = url.pathToFileURL(path.join(__dirname, '..', 'index.html')).href + '#screen-matrix';
const fa = (...codes) => String.fromCharCode(...codes);
const FA = {
  matrix: fa(0x62F, 0x633, 0x62A, 0x647, 0x200C, 0x647, 0x627, 0x20, 0x648, 0x20, 0x645, 0x627, 0x62A, 0x631, 0x6CC, 0x633, 0x20,
    0x627, 0x635, 0x644, 0x6CC, 0x20, 0x645, 0x648, 0x636, 0x648, 0x639, 0x627, 0x62A),
  category: fa(0x62F, 0x633, 0x62A, 0x647),
  refresh: fa(0x62A, 0x627, 0x632, 0x647, 0x200C, 0x633, 0x627, 0x632, 0x6CC),
  proposals: fa(0x67E, 0x6CC, 0x634, 0x646, 0x647, 0x627, 0x62F, 0x647, 0x627, 0x6CC, 0x20, 0x62F, 0x631, 0x20, 0x627, 0x646, 0x62A,
    0x638, 0x627, 0x631, 0x20, 0x62A, 0x635, 0x645, 0x6CC, 0x645),
  coverage: fa(0x645, 0x645, 0x6CC, 0x632, 0x6CC, 0x20, 0x67E, 0x648, 0x634, 0x634),
  scope: fa(0x62F, 0x627, 0x645, 0x646, 0x647),
  run: fa(0x627, 0x62C, 0x631, 0x627, 0x6CC, 0x20, 0x645, 0x645, 0x6CC, 0x632, 0x6CC),
  history: fa(0x62A, 0x627, 0x631, 0x6CC, 0x62E, 0x686, 0x647),
};

let failures = 0;
function check(name, got, want) {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  if (!ok) failures++;
  console.log((ok ? 'PASS ' : 'FAIL ') + name + (ok ? '' : '\n     got  ' + JSON.stringify(got) + '\n     want ' + JSON.stringify(want)));
}

const MATRIX = { topics: [{ id: 't1', name: 'Taranjabin' }, { id: 't2', name: 'Saffron' }], sections: 2, pending_cross_topic_evaluations: 1,
  rows: [
    { title: 'Composition', in_schema: true, origin: 'schema', cells: [
      { exists: true, status: 'documented', label: 'documented', claims: 3, evidence: 2, conflicts: 0, rationale: null, section_id: 's1' },
      { exists: true, status: 'conflicting', label: 'conflicting', claims: 2, evidence: 2, conflicts: 1, rationale: null, section_id: 's2' }] },
    { title: 'Dosage', in_schema: true, origin: 'discovered', cells: [{ exists: false }, { exists: false }] }] };
const AUDIT = { state: 'current', message: '',
  freshness: { last_data_update: '2026-10-29T10:00:00Z', last_verified_audit: '2026-10-30T10:00:00Z' },
  audit: { audit_version: 3, finished_at: '2026-10-30T10:00:00Z', duration_ms: 12, scope: 'topic',
    dimensions: { source: { percent_full_text: 50, total: 4, by_access: { full_text: 2, restricted: 1 }, by_type: { article: 4 }, languages: { en: 3, 'legacy invalid': 1 } },
      processing: { percent_extracted: null, by_extraction_status: { extracting: 2 },
        structure: { without_canonical_representation: 2, elements_by_type: { paragraph: 6 } } },
      knowledge: { percent_reviewed: 25, by_status: { pending_review: 1 } }, evidence: { percent_supported: 40 },
      section: { percent_documented: 50, by_status: { documented: 2 } }, publication: { citation_coverage: null } } } };

function installMock({ matrix, audit }) {
  window.__requests = [];
  window.__audit = audit;
  const reply = (body, status) => Promise.resolve(new Response(JSON.stringify(body), { status: status || 200 }));
  window.fetch = (u, opt) => {
    u = String(u); const p = u.slice(u.indexOf('/api/v1') + 7), method = (opt && opt.method) || 'GET';
    window.__requests.push(method + ' ' + p);
    if (p === '/knowledge?limit=100') return reply({ items: [{ id: 't1', canonical_name: 'Taranjabin' }, { id: 't2', canonical_name: 'Saffron' }], total: 2 });
    if (p === '/categories?limit=100') return window.__categoryError
      ? reply({ detail: 'Category service unavailable' }, 500)
      : reply({ items: [{ id: 'c1', name: 'Plants', schema_version: 2 }], total: 1 });
    if (p === '/categories/c1/matrix') return window.__matrixError
      ? reply({ detail: 'Matrix service unavailable' }, 500) : reply(matrix);
    if (p.startsWith('/section-propagations?') && window.__proposalError) return reply({ detail: 'Unavailable' }, 500);
    if (p.startsWith('/section-propagations?') && window.__showProposal)
      return reply({ items: [{ id: 'p1', knowledge_object_id: 't1', created_at: '2026-10-30T10:00:00Z' }] });
    if (p === '/section-propagations/p1' && method === 'PATCH') {
      window.__proposalBody = JSON.parse(opt.body);
      window.__showProposal = false;
      return reply({});
    }
    if (p === '/knowledge/t1/sections/apply-schema' && method === 'POST') return new Promise((resolve) => {
      window.__finishSchema = () => resolve(reply({ created: 1 }));
    });
    if (p === '/knowledge/t1/coverage') {
      if (window.__holdAudit) return new Promise((resolve) => {
        window.__releaseAudit = () => resolve(reply({ state: 'outdated', audit: audit.audit }));
      });
      return reply(window.__audit);
    }
    if (p === '/knowledge/t2/coverage') return reply({ state: 'never_run', audit: null });
    if (p === '/knowledge/t1/coverage/run' && method === 'POST') return new Promise((resolve) => {
      window.__finishRun = () => resolve(reply({ status: 'failed' }));
    });
    if (p === '/categories/c1/coverage') return reply(window.__categoryAudit || { state: 'never_run', audit: null });
    if (p === '/coverage-audits?limit=10&knowledge_object_id=t2') return reply({ detail: 'Unavailable' }, 500);
    if (p === '/coverage-audits?limit=10&category_id=c1') return reply({ items: [], total: 0 });
    if (p === '/coverage-audits?limit=10&knowledge_object_id=t1') return reply({ items: [
      { audit_version: 3, status: 'succeeded', trigger: 'manual', finished_at: '2026-10-30T10:00:00Z', failure_reason: null }], total: 1 });
    if (/^\/(claims|publications|section-propagations|knowledge-gaps)\?/.test(p)) return reply({ items: [], total: 0 });
    return reply({ detail: 'Not found' }, 404);
  };
}

(async () => {
  const browser = await chromium.launch(process.env.PW_EXE ? { executablePath: process.env.PW_EXE } : {});
  const width = Number(process.env.AIOL_E2E_WIDTH || 1440);
  const page = await browser.newPage({ viewport: { width, height: width < 600 ? 844 : 900 } });
  await page.goto(pageUrl);
  check('audit actions are disabled without a target',
    [await page.locator('#cv-load').isDisabled(), await page.locator('#cv-run').isDisabled()], [true, true]);
  const settle = () => page.waitForTimeout(200);
  const go = async (hash) => { await page.evaluate((h) => { location.hash = h; }, hash); await settle(); };
  const lang = async (l) => { await page.selectOption('#pick-lang', l); await settle(); };
  async function checkLayout(screen, language) {
    const layout = await page.locator(screen).evaluate((node) => {
      const panel = node.querySelector('.kx-body');
      return [document.documentElement.lang, getComputedStyle(panel).direction,
        panel.clientWidth > 0 && panel.scrollWidth <= panel.clientWidth + 1,
        document.documentElement.scrollWidth <= window.innerWidth + 1];
    });
    check(screen + ' layout at ' + width + 'px in ' + language, layout,
      [language, language === 'fa' ? 'rtl' : 'ltr', true, true]);
  }
  const connect = async () => { await page.evaluate(() => window.AIOL_LIVE_CONNECT('http://core.test', 'tok')); await settle(); };
  const requests = (re) => page.evaluate((r) => (window.__requests || []).filter((x) => new RegExp(r).test(x)), re);
  const shown = (sel) => page.evaluate((s) => { const e = document.querySelector(s); return !!e && !e.hidden && getComputedStyle(e).display !== 'none'; }, sel);
  const text = (sel) => page.evaluate((s) => { const e = document.querySelector(s); return e ? e.textContent.trim() : null; }, sel);
  const statics = () => page.evaluate(() => ({
    matrix: [document.getElementById('h-screen-matrix').textContent, document.querySelector('#mx-cat').closest('label').querySelector('.field__label').textContent,
      document.getElementById('mx-refresh').textContent, document.querySelector('#mx-props').previousElementSibling.previousElementSibling.textContent],
    coverage: [document.getElementById('h-screen-coverage').textContent, document.querySelector('#cv-scope').closest('label').querySelector('.field__label').textContent,
      document.getElementById('cv-run').textContent, document.querySelector('#cv-history').previousElementSibling.textContent],
  }));
  const matrix = () => page.evaluate(() => {
    const t = document.querySelector('#mx-grid table');
    return {
      summary: document.getElementById('mx-summary').textContent,
      topics: t ? Array.from(t.querySelectorAll('thead th bdi')).map((b) => b.textContent) : null,
      rows: t ? Array.from(t.querySelectorAll('tbody tr')).map((tr) => [tr.querySelector('th').textContent,
        Array.from(tr.querySelectorAll('.kx-cell')).map((c) => [c.dataset.s, c.textContent])]) : null,
    };
  });
  const coverage = () => page.evaluate(() => ({
    banner: document.querySelector('#cv-state .kx-banner') ? document.querySelector('#cv-state .kx-banner').dataset.s : null,
    dims: Array.from(document.querySelectorAll('#cv-dims .kx-dim')).map((d) => [d.querySelector('h4').textContent,
      (d.querySelector('.kx-big') || d.querySelector('.kx-unknown')).textContent]),
    history: Array.from(document.querySelectorAll('#cv-history tbody tr')).map((tr) => tr.children[0].textContent + ' ' + tr.children[1].textContent),
  }));

  // Sample mode (before any connection).
  check('both screens are data-live-wired', await page.evaluate(() => ['screen-matrix', 'screen-coverage']
    .map((id) => document.getElementById(id).hasAttribute('data-live-wired'))), [true, true]);
  check('not connected: the note shows, the tools stay hidden', [await shown('#screen-matrix .kx-note'), await shown('#screen-matrix .kx-body'),
    await shown('#screen-coverage .kx-note'), await shown('#screen-coverage .kx-body')], [true, false, true, false]);
  check('static text in English', await statics(), {
    matrix: ['Categories & Master Topic Matrix', 'Category', 'Refresh', 'Proposals waiting for a decision'],
    coverage: ['Coverage audit', 'Scope', 'Run the audit', 'History'] });
  await lang('fa');
  check('static text in Persian', await statics(), { matrix: [FA.matrix, FA.category, FA.refresh, FA.proposals],
    coverage: [FA.coverage, FA.scope, FA.run, FA.history] });
  await lang('en');

  // Live: the matrix.
  await page.evaluate(installMock, { matrix: MATRIX, audit: AUDIT });
  await connect();
  // The Command workspace also reads /categories on connect, so only the matrix call is counted exactly.
  check('matrix requests: the first category matrix, once', await requests('/matrix'), ['GET /categories/c1/matrix']);
  check('connected: note hidden, tools and panel shown', [await shown('#screen-matrix .kx-note'), await shown('#screen-matrix .kx-body'),
    await shown('#screen-matrix .live-panel')], [false, true, true]);
  let m = await matrix();
  check('matrix: summary, topics, rows and cells', m, {
    summary: '2 topic(s) ' + fa(0xD7) + ' 2 section(s) ' + fa(0xB7) + ' 1 proposal(s) waiting',
    topics: ['Taranjabin', 'Saffron'],
    rows: [[fa(0x2068) + 'Composition' + fa(0x2069), [['documented', 'Documented'], ['conflicting', 'Conflicting']]],
      [fa(0x2068) + 'Dosage' + fa(0x2069) + ' (discovered)', [['none', 'not yet'], ['none', 'not yet']]]] });
  await checkLayout('#screen-matrix', 'en');

  const editCell = page.locator('#mx-grid button.kx-cell[data-s="documented"]').first();
  await editCell.click();
  check('cell editor focuses its status field', await page.evaluate(() =>
    document.activeElement === document.querySelector('#mx-grid .kx-cell-panel select')), true);
  await page.keyboard.press('Escape');
  check('Escape closes the editor and restores focus', [
    await page.locator('#mx-grid .kx-cell-panel').count(),
    await editCell.evaluate((node) => document.activeElement === node)
  ], [0, true]);
  await page.evaluate(() => {
    document.getElementById('mx-name').value = '   ';
    document.getElementById('mx-new').dispatchEvent(new Event('submit', { cancelable: true }));
  });
  check('whitespace-only category name is rejected locally', await text('#mx-msg'),
    'Enter a category name with at least two characters.');

  // Live: the coverage audit for a topic.
  await go('#screen-coverage');
  await page.selectOption('#cv-target', 't1');
  await settle();
  check('coverage requests: the audit and its history', await requests('coverage'),
    ['GET /knowledge/t1/coverage', 'GET /coverage-audits?limit=10&knowledge_object_id=t1']);
  let c = await coverage();
  check('coverage: banner, six dimensions, unknowns not zero, history', c, { banner: 'current',
    dims: [['Sources', '50%'], ['Processing', 'Unknown'], ['Knowledge', '25%'], ['Evidence', '40%'], ['Sections', '50%'], ['Publication', 'Unknown']],
    history: ['v3 succeeded'] });
  check('freshness shows data and verified audit as distinct timestamps',
    await page.locator('#cv-state dl dt').allTextContents(), ['Last data update', 'Last verified audit']);
  check('topic audit shows all eight breakdown groups',
    await page.locator('#cv-dims summary').allTextContents(), ['Source access', 'Source types', 'Source languages',
      'Extraction status', 'Document structure', 'Document element types', 'Claim status', 'Section status']);
  await checkLayout('#screen-coverage', 'en');

  // Persian over live content (an identity entry would hang here).
  await lang('fa');
  const s = await statics();
  check('fa live: static labels translate', [s.matrix[1], s.coverage[1], s.coverage[2]], [FA.category, FA.scope, FA.run]);
  c = await coverage();
  check('fa live: the coverage data stays on screen', [c.banner, c.dims.length, c.dims[0][1], c.history.length],
    ['current', 6, fa(0x6F5, 0x6F0, 0x66A), 1]);
  await checkLayout('#screen-coverage', 'fa');
  const detail = (title) => page.locator('#cv-dims details[data-audit-detail="' + title + '"]');
  for (const [title, expected] of [
    ['Source access', ['متن کامل', 'دسترسی محدود']],
    ['Source types', ['مقاله']],
    ['Source languages', ['انگلیسی', 'legacy invalid']],
    ['Extraction status', ['در حال استخراج']],
    ['Document element types', ['بند']],
    ['Claim status', ['در انتظار بازبینی']]
  ]) check('fa: ' + title + ' labels', await detail(title).locator('dt').allTextContents(), expected);
  await detail('Source access').locator('summary').click();
  await page.click('#cv-load');
  await settle();
  check('audit reload preserves the open breakdown', await detail('Source access').getAttribute('open'), '');
  await go('#screen-matrix');
  m = await matrix();
  check('fa live: the matrix data stays on screen', [m.topics, m.rows.length], [['Taranjabin', 'Saffron'], 2]);
  await checkLayout('#screen-matrix', 'fa');
  check('fa live: matrix cell label translates', m.rows[0][1][0],
    ['documented', fa(0x645, 0x633, 0x62A, 0x646, 0x62F)]);
  await lang('en');
  check('back to English', (await statics()).matrix[0], 'Categories & Master Topic Matrix');

  await go('#screen-coverage');
  let outdatedColor;
  for (const [response, expected, includes] of [
    [{ state: 'outdated', audit: AUDIT.audit }, 6, 'Data changed'],
    [{ state: 'stale', audit: AUDIT.audit, failed_attempt: { reason: 'Sample error', audit_version: 4, at: '2026-10-31T10:00:00Z' } }, 6, 'Sample error'],
    [{ state: 'stale', audit: null }, 0, 'There are no figures'],
    [{ state: 'never_run', audit: null }, 0, 'No coverage audit has run']
  ]) {
    await page.evaluate((next) => { window.__audit = next; }, response);
    await page.click('#cv-load');
    await settle();
    const actual = await coverage();
    check('coverage state: ' + response.state + ' with ' + expected + ' cards',
      [actual.banner, actual.dims.length, (await text('#cv-state')).includes(includes)],
      [response.state, expected, true]);
    const color = await page.locator('#cv-state .kx-banner').evaluate((node) => getComputedStyle(node).borderTopColor);
    if (response.state === 'outdated') outdatedColor = color;
    if (response.failed_attempt) {
      check('failed attempt version and time are visible', await page.locator('#cv-state .aic-hint').count(), 2);
      check('outdated audit has the same warning styling as a stale audit', outdatedColor, color);
    }
  }
  await page.evaluate(() => { window.__holdAudit = true; });
  await page.click('#cv-load');
  await page.waitForFunction(() => typeof window.__releaseAudit === 'function');
  await page.waitForFunction(() => document.getElementById('cv-history').getAttribute('aria-busy') === 'false');
  check('audit keeps its own busy state after history completes', await page.locator('#cv-dims').getAttribute('aria-busy'), 'true');
  await page.selectOption('#cv-target', 't2');
  await settle();
  await page.evaluate(() => window.__releaseAudit());
  await settle();
  check('late results from the old topic are ignored', [(await coverage()).banner, (await coverage()).dims.length],
    ['never_run', 0]);
  check('history failure offers a retry', await text('#cv-history'), 'Could not load audit history. Use Show to retry.');
  await go('#screen-matrix');
  await page.click('#mx-refresh');
  await settle();
  check('refreshing categories preserves the selected audit topic', await page.inputValue('#cv-target'), 't2');
  await go('#screen-coverage');
  await page.selectOption('#cv-scope', 'category');
  await settle();
  check('changing scope loads the matching audit and history', [(await coverage()).banner, await text('#cv-history')],
    ['never_run', 'No runs yet.']);
  await page.evaluate(() => {
    const section = { title: 'Composition', topics_with_the_cell: 1, topics_in_category: 2,
      missing_entirely: 1, documented_or_verified: 0, percent_documented: 0 };
    window.__categoryAudit = { state: 'current', audit: { scope: 'category', audit_version: 4,
      dimensions: { topics: 2, sections_in_schema: 1, cells_present: 1, cells_expected: 2 },
      cross_topic: { weakest_sections: [section], per_section: { composition: section } } } };
  });
  await page.click('#cv-load');
  await page.locator('#cv-dims details summary').click();
  check('category audit shows schema count, missing topics and zero coverage',
    [(await text('#cv-dims')).includes('Sections in the schema: 1'), (await text('#cv-dims')).includes('Missing from 1 topic(s)'),
      await page.locator('#cv-dims details tbody td').allTextContents()], [true, true, ['Composition', '1', '1', '0', '0%']]);
  check('section coverage table has an accessible name',
    await page.getByRole('table', { name: 'Coverage by section', exact: true }).count(), 1);
  await checkLayout('#screen-coverage', 'en');
  await page.evaluate(() => {
    Object.assign(window.__categoryAudit.audit.cross_topic.per_section, {
      beta: { title: 'Beta', topics_with_the_cell: 4, missing_entirely: 0, documented_or_verified: 4, percent_documented: 100 },
      zeta: { title: 'Zeta', topics_with_the_cell: 2, missing_entirely: 2, documented_or_verified: 1, percent_documented: 25 }
    });
  });
  await page.click('#cv-load');
  const sections = page.locator('#cv-dims details[data-audit-detail="Coverage by section"]');
  await sections.locator('tbody tr').nth(2).waitFor();
  const names = () => sections.locator('tbody tr td:first-child').allTextContents();
  const query = sections.getByLabel('Search sections', { exact: true });
  const filter = sections.getByLabel('Filter sections', { exact: true });
  const sort = sections.getByLabel('Sort sections', { exact: true });
  await query.fill('  BETA  ');
  check('section search ignores case and surrounding spaces', await names(), ['Beta']);
  check('section count reports shown and total rows', await sections.getByRole('status').innerText(), '1 of 3 sections shown.');
  await filter.selectOption('missing');
  check('search and missing filter combine', await sections.getByText('No sections match these filters.', { exact: true }).count(), 1);
  await query.fill('');
  check('missing filter lists incomplete sections', await names(), ['Composition', 'Zeta']);
  await filter.selectOption('undocumented');
  check('undocumented filter keeps explicit zero', await names(), ['Composition']);
  await filter.selectOption('');
  for (const [order, expected] of [
    ['name', ['Beta', 'Composition', 'Zeta']],
    ['coverage', ['Composition', 'Zeta', 'Beta']],
    ['missing', ['Zeta', 'Composition', 'Beta']]
  ]) {
    await sort.selectOption(order);
    check('section sort: ' + order, await names(), expected);
  }
  await filter.selectOption('missing');
  await page.click('#cv-load');
  await settle();
  check('section controls survive refresh of the same audit', [await filter.inputValue(), await sort.inputValue(), await names()],
    ['missing', 'missing', ['Zeta', 'Composition']]);
  await sections.getByRole('button', { name: 'Reset section filters', exact: true }).click();
  check('reset restores default order and focuses search',
    [await names(), await query.evaluate((node) => document.activeElement === node)], [['Composition', 'Beta', 'Zeta'], true]);
  const pager = sections.locator('nav.pagination');
  check('one page hides pagination', await pager.isVisible(), false);
  await page.evaluate(() => {
    const rows = window.__categoryAudit.audit.cross_topic.per_section;
    for (let i = 1; i <= 51; i += 1) {
      const key = 'section-' + String(i).padStart(2, '0');
      rows[key] = { title: key, topics_with_the_cell: 1, missing_entirely: 0, documented_or_verified: 1, percent_documented: 100 };
    }
  });
  await page.click('#cv-load');
  await pager.waitFor();
  const previous = pager.getByRole('button', { name: 'Previous page', exact: true });
  const next = pager.getByRole('button', { name: 'Next page', exact: true });
  const range = () => pager.getByRole('status').innerText();
  check('first page has 25 rows and no previous page', [(await names()).length, await previous.isDisabled(), await range()],
    [25, true, 'Page 1 of 3 · Sections 1 to 25']);
  await next.click();
  check('next page shows the next 25 distinct rows', [(await names())[0], (await names()).at(-1), await range()],
    ['section-23', 'section-47', 'Page 2 of 3 · Sections 26 to 50']);
  await next.click();
  check('last page has four rows and no next page', [await names(), await next.isDisabled()],
    [['section-48', 'section-49', 'section-50', 'section-51'], true]);
  await previous.click();
  check('previous page returns to page two', await range(), 'Page 2 of 3 · Sections 26 to 50');
  await page.click('#cv-load');
  await settle();
  check('same audit refresh preserves current page', await range(), 'Page 2 of 3 · Sections 26 to 50');
  const size = sections.getByLabel('Sections per page', { exact: true });
  await size.selectOption('10');
  check('page size changes row count and returns to first page', [(await names()).length, await range()],
    [10, 'Page 1 of 6 · Sections 1 to 10']);
  await next.click();
  await sort.selectOption('name');
  check('changing sort returns to first page', await range(), 'Page 1 of 6 · Sections 1 to 10');
  await next.click();
  await query.fill('section-');
  check('changing search returns to first page of filtered results', await range(), 'Page 1 of 6 · Sections 1 to 10');
  await query.fill('');
  await sort.selectOption('');
  await next.click();
  await next.click();
  await page.evaluate(() => {
    const rows = window.__categoryAudit.audit.cross_topic.per_section;
    Object.keys(rows).slice(13).forEach((key) => { delete rows[key]; });
  });
  await page.click('#cv-load');
  await settle();
  check('refresh clamps page after rows are removed', [(await names()).length, await range()],
    [3, 'Page 2 of 2 · Sections 11 to 13']);
  const jump = pager.getByLabel('Page number', { exact: true });
  const jumpButton = pager.getByRole('button', { name: 'Go to page', exact: true });
  for (const value of ['3', '1.5', '']) {
    await jump.fill(value);
    await jumpButton.click();
    check('invalid page jump stays on the current page: ' + JSON.stringify(value),
      [await jump.getAttribute('aria-invalid'), await pager.getByRole('alert').innerText(), await range()],
      ['true', 'Enter a whole page number from 1 to 2.', 'Page 2 of 2 · Sections 11 to 13']);
  }
  await jump.fill('1');
  check('editing a page jump clears the validation message',
    [await jump.getAttribute('aria-invalid'), await pager.getByRole('alert').innerText()], [null, '']);
  await jump.press('Enter');
  check('Enter jumps to the requested page and updates the range', await range(), 'Page 1 of 2 · Sections 1 to 10');
  await next.click();
  await lang('fa');
  check('Persian pagination has translated labels and digits', [
    await pager.getAttribute('aria-label'), await range()
  ], ['صفحه‌بندی بخش‌ها', 'صفحهٔ ۲ از ۲ · بخش‌های ۱۱ تا ۱۳']);
  await checkLayout('#screen-coverage', 'fa');
  const exportCsv = () => sections.getByRole('button', {
    name: 'دریافت بخش‌های فیلترشده (CSV)', exact: true
  });
  await page.evaluate(() => {
    const rows = window.__categoryAudit.audit.cross_topic.per_section;
    rows['section-10'].title = '=1+1, "متن"\nنمونه';
    rows['section-10'].percent_documented = null;
  });
  await page.click('#cv-load');
  await settle();
  let pendingDownload = page.waitForEvent('download');
  await exportCsv().click();
  let download = await pendingDownload;
  const csv = await readFile(await download.path(), 'utf8');
  check('CSV filename, UTF-8 marker and localized header',
    [download.suggestedFilename(), csv.charCodeAt(0), csv.startsWith('\uFEFF"بخش",')],
    ['coverage-by-section.csv', 0xFEFF, true]);
  check('CSV includes first and last pages regardless of current page',
    [csv.includes('"Composition"'), csv.includes('"section-09"')],
    [true, true]);
  check('CSV quotes special characters, prefixes formula-like text and leaves unknown coverage empty',
    csv.includes('"\'=1+1, ""متن""\nنمونه","1","0","1",""'), true);
  const persianQuery = sections.getByLabel('جست‌وجوی بخش‌ها', { exact: true });
  await persianQuery.fill('Beta');
  pendingDownload = page.waitForEvent('download');
  await exportCsv().click();
  download = await pendingDownload;
  const filteredCsv = await readFile(await download.path(), 'utf8');
  check('CSV follows the active section filter', [
    filteredCsv.includes('"Beta"'), filteredCsv.includes('"Composition"')
  ], [true, false]);
  await persianQuery.fill('no matching section');
  check('empty section results disable CSV download', await exportCsv().isDisabled(), true);
  await lang('en');
  await page.selectOption('#cv-scope', 'topic');
  await page.click('#cv-run');
  await page.waitForFunction(() => typeof window.__finishRun === 'function');
  check('pending audit disables duplicate submissions', await page.locator('#cv-run').isDisabled(), true);
  await page.selectOption('#cv-target', 't2');
  check('another topic can still run an audit', await page.locator('#cv-run').isEnabled(), true);
  await page.selectOption('#cv-target', 't1');
  check('returning to the in-flight audit restores its status', await text('#cv-msg'), 'Running' + fa(0x2026));
  await page.evaluate(() => window.__finishRun());
  await settle();
  check('failed audit without a reason is readable and can be retried',
    [await text('#cv-msg'), await page.locator('#cv-run').isEnabled()], ['The audit failed.', true]);
  await page.evaluate(() => { window.__finishRun = null; });
  await page.click('#cv-run');
  await page.waitForFunction(() => typeof window.__finishRun === 'function');
  await page.selectOption('#cv-target', 't2');
  await page.evaluate(() => window.__finishRun());
  await settle();
  check('an audit that finishes on another topic leaves this topic untouched',
    [(await coverage()).banner, await text('#cv-msg')], ['never_run', '']);
  await go('#screen-matrix');
  await page.evaluate(() => { window.__showProposal = true; });
  await page.click('#mx-refresh');
  const apply = page.getByRole('button', { name: 'Apply schema', exact: true }).first();
  await apply.click();
  await page.waitForFunction(() => typeof window.__finishSchema === 'function');
  check('schema operation locks both actions for that topic',
    [await apply.isDisabled(), await page.getByRole('button', { name: 'Recalculate', exact: true }).first().isDisabled()], [true, true]);
  await page.evaluate(() => window.__finishSchema());
  await apply.waitFor();
  await page.evaluate(() => { window.prompt = () => '   '; });
  const skip = page.getByRole('button', { name: 'Does not apply', exact: true });
  await skip.click();
  check('blank proposal reason sends no update', await page.evaluate(() => !!window.__proposalBody), false);
  await page.evaluate(() => { window.prompt = () => '  Outside the subject  '; });
  await skip.click();
  check('proposal reason is trimmed before saving', await page.evaluate(() => window.__proposalBody.note), 'Outside the subject');
  await page.evaluate(() => { window.__proposalError = true; });
  await page.click('#mx-refresh');
  await settle();
  check('proposal failure leaves the matrix visible', [(await matrix()).rows.length, await text('#mx-props')],
    [2, 'Could not load matrix proposals.']);
  check('matrix busy state clears after proposal failure', await page.locator('#mx-grid').getAttribute('aria-busy'), 'false');
  await page.evaluate(() => { window.__matrixError = true; });
  await page.click('#mx-refresh');
  await settle();
  check('matrix failure replaces the previous summary',
    (await text('#mx-summary')).startsWith('Could not load the matrix:'), true);
  await page.evaluate(() => { window.__categoryError = true; });
  await page.click('#mx-refresh');
  await settle();
  check('category failure reports a readable error', (await text('#mx-msg')).startsWith('Could not load categories:'), true);

  await browser.close();
  console.log(failures ? failures + ' FAILED' : 'ALL PASSED');
  process.exit(failures ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(2); });
