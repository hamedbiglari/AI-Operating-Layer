#!/usr/bin/env node
/* Controlled browser regression for the knowledge search/refresh dashboard module. */
const fs = require('fs');
const http = require('http');
const path = require('path');
const { chromium } = require(process.env.PLAYWRIGHT_CORE || 'playwright-core');

const website = path.resolve(__dirname, '..', '..', 'website');
const pageHtml = '<!doctype html><html lang="fa" dir="rtl" data-theme="dark"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><body><script src="/web-app/knowledge-web-search.js"></script></body></html>';
const mime = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8' };
const server = http.createServer((request, response) => {
  const pathname = decodeURIComponent(new URL(request.url, 'http://127.0.0.1').pathname);
  if (pathname === '/test.html') {
    response.writeHead(200, { 'Content-Type': mime['.html'] }); response.end(pageHtml); return;
  }
  const file = path.resolve(website, '.' + pathname);
  if (!file.startsWith(website + path.sep) || !fs.existsSync(file) || !fs.statSync(file).isFile()) {
    response.writeHead(404); response.end('Not found'); return;
  }
  response.writeHead(200, { 'Content-Type': mime[path.extname(file)] || 'application/octet-stream' });
  fs.createReadStream(file).pipe(response);
});

let failures = 0;
const observed = { search: null, selection: null, schedule: null, scheduleAction: null, browserErrors: [] };
let resolveSelection;
const selectionReceived = new Promise((resolve) => { resolveSelection = resolve; });
function check(label, actual, expected) {
  const ok = JSON.stringify(actual) === JSON.stringify(expected);
  if (!ok) failures++;
  console.log((ok ? 'PASS ' : 'FAIL ') + label + (ok ? '' : ` | got ${JSON.stringify(actual)} | expected ${JSON.stringify(expected)}`));
}

(async () => {
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const address = server.address();
  const browser = await chromium.launch(process.env.PW_EXE ? { executablePath: process.env.PW_EXE } : {});
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  page.on('pageerror', (error) => observed.browserErrors.push(String(error)));
  await page.addInitScript(() => { window.AIOL_LIVE_STATE = () => ({ base: 'http://core.test', token: 'controlled-test-token' }); });
  await page.route('http://core.test/api/v1/**', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const pathName = url.pathname.replace('/api/v1', '');
    const cors = {
      'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Headers': 'Authorization,Content-Type',
      'Access-Control-Allow-Methods': 'GET,POST,PATCH,PUT,OPTIONS',
    };
    if (request.method() === 'OPTIONS') { await route.fulfill({ status: 204, headers: cors }); return; }
    if (request.method() === 'GET' && pathName === '/knowledge') {
      await route.fulfill({ status: 200, headers: cors, json: { items: [{ id: 'knowledge-1', canonical_name: 'گندم', version: 3 }], total: 1 } }); return;
    }
    if (request.method() === 'GET' && pathName.endsWith('/gaps')) {
      await route.fulfill({ status: 200, headers: cors, json: { items: [], total: 0 } }); return;
    }
    if (request.method() === 'GET' && pathName === '/knowledge-web-search/provider') {
      await route.fulfill({ status: 200, headers: cors, json: { configured: true, credential_last4: '1234', can_configure: false } }); return;
    }
    if (request.method() === 'GET' && pathName === '/knowledge-web-search/schedules/knowledge-1') {
      await route.fulfill({ status: 200, headers: cors, json: observed.schedule }); return;
    }
    if (request.method() === 'PUT' && pathName === '/knowledge-web-search/schedules/knowledge-1') {
      observed.schedule = { id: 'schedule-1', knowledge_object_id: 'knowledge-1', ...request.postDataJSON(), next_run_at: '2027-01-01T03:00:00Z' };
      await route.fulfill({ status: 200, headers: cors, json: observed.schedule }); return;
    }
    if (request.method() === 'POST' && pathName.startsWith('/knowledge-web-search/schedules/knowledge-1/')) {
      observed.scheduleAction = pathName.split('/').pop();
      observed.schedule.status = observed.scheduleAction === 'pause' ? 'paused' : observed.scheduleAction === 'cancel' ? 'cancelled' : 'active';
      observed.schedule.next_run_at = observed.schedule.status === 'active' ? '2027-01-01T03:00:00Z' : null;
      await route.fulfill({ status: 200, headers: cors, json: observed.schedule }); return;
    }
    if (request.method() === 'POST' && pathName === '/knowledge-web-search/runs') {
      observed.search = request.postDataJSON();
      await route.fulfill({ status: 202, headers: cors, json: {
        id: 'run-1', knowledge_object_id: 'knowledge-1', provider: 'brave', mode: 'manual_update',
        status: 'queued', queries: observed.search.queries, depth: observed.search.depth,
        result_count: 0, new_result_count: 0, requested_depth_per_query: observed.search.depth,
      } }); return;
    }
    if (request.method() === 'GET' && pathName === '/knowledge-web-search/runs/run-1') {
      await route.fulfill({ status: 200, headers: cors, json: {
        id: 'run-1', knowledge_object_id: 'knowledge-1', provider: 'brave', mode: 'manual_update',
        status: 'completed', queries: ['تغییر مقدار'], depth: 2020, result_count: 50051,
        new_result_count: 50051, previously_seen_count: 0, changed_result_count: 0, already_saved_count: 0,
        discovery_metadata: { discovery_complete: true, complete_within_provider_limits: true, unique_results: 50051,
          queries: [{ query: 'تغییر مقدار', pages_retrieved: 101, results_retrieved: 2020, search_language: 'fa' }], limitations: [] },
      } }); return;
    }
    if (request.method() === 'PATCH' && pathName === '/knowledge-web-search/runs/run-1/selection') {
      observed.selection = request.postDataJSON();
      resolveSelection();
      await route.fulfill({ status: 200, headers: cors, json: { selected_count: 50051, total: 50051 } }); return;
    }
    if (request.method() === 'GET' && pathName === '/knowledge-web-search/runs/run-1/results') {
      await route.fulfill({ status: 200, headers: cors, json: {
        total: 50051, selected_count: observed.selection && observed.selection.select_all ? 50051 : 0,
        limit: 20, offset: 0, refresh_counts: { discovered: 50051, unique: 50051, selected: observed.selection && observed.selection.select_all ? 50051 : 0,
          retrieved: 1, changed: 1, unchanged: 0, new: 50051, fully_analyzed: 0, partially_analyzed: 0,
          inaccessible: 0, failed: 0, used: 0, pending: 0, review: 0 },
        items: [{ id: 'result-1', selected: !!(observed.selection && observed.selection.select_all),
          title: 'Verified source', url: 'https://example.org/item', domain: 'example.org', snippet: 'Search snippet only',
          comparison_state: 'new', import_status: 'succeeded', content_check: 'text_changed',
          content_comparison: { semantic_review_required: true, text_components: {
            paragraph: { added_count: 0, removed_count: 0, added: [], removed: [], modified: [{
              before: { text: 'The dose is 10 mg, not 12 mg.', critical_tokens: ['10 mg', 'not'] },
              after: { text: 'The dose is 12 mg, not 10 mg.', critical_tokens: ['12 mg', 'not'] },
            }] }, sentence: { added_count: 0, removed_count: 0, added: [], removed: [], modified: [] },
          }, artifact_components: {} },
        }],
      } }); return;
    }
    await route.fulfill({ status: 200, headers: cors, json: { items: [], total: 0, selected_count: 0 } });
  });

  try {
    await page.goto(`http://127.0.0.1:${address.port}/test.html`);
    await page.waitForFunction(() => !!window.AIOL_KNOWLEDGE_WEB_SEARCH);
    await page.evaluate(() => window.AIOL_KNOWLEDGE_WEB_SEARCH.open({ knowledgeObjectId: 'knowledge-1', mode: 'manual_update' }));
    await page.locator('.aiol-ws__notice').first().waitFor({ state: 'visible', timeout: 5000 });
    check('schedule controls are integrated in Persian dashboard', await page.locator('#aiol-ws-schedule-frequency').count(), 1);
    await page.locator('#aiol-ws-schedule-frequency').selectOption('weekly');
    await page.locator('#aiol-ws-schedule-mode').selectOption('both');
    await page.locator('#aiol-ws-schedule-source-budget').fill('25');
    await page.locator('#aiol-ws-schedule-provider-budget').fill('8');
    await page.locator('#aiol-ws-schedule-auto-process').check();
    await page.locator('#aiol-ws-schedule-auth-expiry').fill('2027-02-01T09:00');
    await page.locator('#aiol-ws-schedule-save').click();
    await page.waitForFunction(() => document.querySelector('#aiol-ws-schedule-pause') && document.querySelector('.aiol-ws__notice').textContent.includes('زمان‌بندی ذخیره شد'));
    check('schedule API receives timezone, mode, expiring consent and source budget',
      [observed.schedule.frequency, observed.schedule.run_mode, observed.schedule.max_sources_per_run,
        observed.schedule.max_provider_requests_per_run, observed.schedule.auto_process_authorized,
        /^2027-02-01T/.test(observed.schedule.authorization_expires_at)],
      ['weekly', 'both', 25, 8, true, true]);
    await page.locator('#aiol-ws-schedule-pause').click();
    await page.waitForFunction(() => Array.from(document.querySelectorAll('.aiol-ws__notice')).some((el) => el.textContent.includes('paused')));
    check('schedule pause is persisted through the backend action', [observed.scheduleAction, observed.schedule.status], ['pause', 'paused']);
    await page.locator('#aiol-ws-queries').fill('تغییر مقدار');
    await page.locator('#aiol-ws-depth').fill('2020');
    check('depth control accepts more than 200 and is bounded by the resource guard',
      await page.locator('#aiol-ws-depth').evaluate((input) => [input.max, input.value]), ['50000', '2020']);
    const federation = page.locator('#aiol-ws-scholarly');
    check('catalog federation starts unchecked', await federation.isChecked(), false);
    const expansion = page.locator('#aiol-ws-query-expansion');
    check('related query expansion starts disabled by value', await expansion.inputValue(), '0');
    await expansion.fill('3');
    await federation.check();
    check('scholarly search disables Brave suggestions', await expansion.isDisabled(), true);
    await page.locator('#aiol-ws-search-go').click();
    await page.locator('.aiol-ws__result').waitFor({ state: 'visible', timeout: 5000 });
    check('explicit catalog consent is sent on the search run', observed.search.scholarly_federation, true);
    check('search submits the chosen depth and Persian query', [observed.search && observed.search.depth, observed.search && observed.search.queries], [2020, ['تغییر مقدار']]);
    await page.locator('.aiol-ws__result details summary').click();
    const diffText = await page.locator('.aiol-ws__result details').innerText();
    check('exact changed middle content and negation/numeric tokens render',
      /10 mg[\s\S]*12 mg[\s\S]*not/.test(diffText), true);
    check('Persian RTL remains active', await page.locator('html').evaluate((el) => [el.lang, el.dir]), ['fa', 'rtl']);
    await page.locator('.aiol-ws__select-all input').first().check();
    await Promise.race([selectionReceived, new Promise((_, reject) => setTimeout(() => reject(new Error('Selection request timed out')), 5000))]);
    check('select all sends a server-side whole-result-set request', observed.selection, { select_all: true });
    check('the UI reports all 50,051 selected results', /50,051|50051/.test(await page.locator('.aiol-ws__stats').innerText()), true);
    await page.setViewportSize({ width: 390, height: 844 });
    check('mobile page has no horizontal overflow', await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), true);
    check('no uncaught browser exceptions', observed.browserErrors, []);
  } catch (error) {
    const screenshot = process.env.AIOL_VISUAL_FAIL_DIR && path.join(process.env.AIOL_VISUAL_FAIL_DIR, 'knowledge-refresh-failure.png');
    if (screenshot) await page.screenshot({ path: screenshot, fullPage: true }).catch(() => {});
    throw error;
  } finally {
    await browser.close();
    await new Promise((resolve) => server.close(resolve));
  }
  console.log(failures ? `${failures} FAILED` : 'ALL PASSED');
  process.exitCode = failures ? 1 : 0;
})().catch((error) => { console.error(error); process.exitCode = 2; });
