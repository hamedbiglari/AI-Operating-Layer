// Serve tracked files through Chromium's request router. No live accounts,
// real deliveries or external services are involved in the rejection cases.
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { existsSync, writeFileSync } from 'node:fs';
import { resolve, sep } from 'node:path';
import { documents, instrumentDocument } from './inline.mjs';
import { repo, sources, instrumentFile } from './sources.mjs';

const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_CORE);
const origin = 'http://localhost:8000';
const root = resolve(repo, 'website');
const preview = 'frontend/download-center/AIOL-download-preview.html';
const reports = {};
const errors = [];
const calls = [];
const browser = await chromium.launch();
const context = await browser.newContext({ reducedMotion: 'reduce', serviceWorkers: 'block' });
context.setDefaultTimeout(10000);
const scripts = new Map();
let challenge = 0;

await context.route('**/*', async route => {
  const request = route.request();
  const url = new URL(request.url());
  if (url.origin !== origin) return route.abort();
  const path = decodeURIComponent(url.pathname);
  if (path.startsWith('/api/')) {
    if (path === '/api/v1/auth/login-code/request') {
      calls.push({ path, method: request.method(), body: request.postDataJSON() });
      challenge++;
      if (challenge === 1) return route.fulfill({ status: 503, json: { error: { message: 'Delivery unavailable' } } });
      return route.fulfill({ json: { challenge: 'login-' + challenge, expires_in_seconds: 120, max_attempts: 1 } });
    }
    if (path === '/api/v1/auth/session' && request.method() === 'POST' && request.postDataJSON()?.challenge) {
      calls.push({ path, method: request.method(), body: request.postDataJSON() });
      return route.fulfill({ status: 401, json: { error: { message: 'Code rejected' } } });
    }
    return route.fulfill({ status: 401, json: { error: { message: 'No active session' } } });
  }
  const name = path === '/preview.html' ? preview : 'website' + path + (path.endsWith('/') ? 'index.html' : '');
  const file = resolve(repo, name);
  if (name !== preview && !file.startsWith(root + sep)) return route.abort();
  if (documents.some(entry => entry.path === name)) {
    return route.fulfill({ contentType: 'text/html; charset=utf-8', body: instrumentDocument(name) });
  }
  if (sources.has(file)) {
    if (!scripts.has(file)) scripts.set(file, instrumentFile(file).code);
    return route.fulfill({ contentType: 'text/javascript; charset=utf-8', body: scripts.get(file) });
  }
  if (!existsSync(file)) return route.fulfill({ status: 404, body: 'Missing resource' });
  return route.fulfill({ path: file });
});

async function open(path) {
  const page = await context.newPage();
  page.on('pageerror', error => errors.push(path + ': ' + error.stack));
  await page.goto(origin + path, { waitUntil: 'domcontentloaded' });
  return page;
}

async function capture(frame, label) {
  const counters = await frame.evaluate(() => globalThis.__coverage__);
  assert.ok(counters && Object.keys(counters).length, 'No counters from ' + label);
  reports[label] = counters;
}

try {
  const menu = await open('/preview.html');
  const details = menu.locator('.aiol-download-menu');
  await details.locator('summary').click();
  assert.equal(await details.evaluate(node => node.open), true);
  await details.locator('a[href="#platform-windows"]').click();
  assert.equal(new URL(menu.url()).hash, '#platform-windows');
  assert.equal(await details.evaluate(node => node.open), false);
  await capture(menu, 'download-preview');
  await menu.close();

  const home = await open('/index.html');
  const second = await open('/about.html');
  const theme = home.locator('.appearance-switch');
  await theme.click();
  assert.equal(await theme.getAttribute('aria-pressed'), 'true');
  await second.waitForFunction(() => document.documentElement.dataset.theme === 'light');
  await theme.click();
  await second.waitForFunction(() => document.documentElement.dataset.theme === 'dark');
  await home.locator('#announceClose').click();
  await home.waitForFunction(() => localStorage.getItem('aiol-announce:v1') === 'dismissed');
  const launcher = home.locator('[aria-controls="website-ai-chat"]');
  await launcher.click();
  const chat = home.frameLocator('#website-ai-chat iframe');
  await chat.locator('body').waitFor();
  assert.equal(await launcher.getAttribute('aria-expanded'), 'true');
  await launcher.click();
  assert.ok(await home.locator('#website-ai-chat').isHidden());
  await launcher.click();
  assert.equal(await home.locator('#website-ai-chat iframe').count(), 1);
  await capture(home.frames().find(frame => frame.url().endsWith('/chat.html')), 'embedded-chat');
  await capture(home, 'home');
  await capture(second, 'second-tab');
  await second.close();
  await home.close();

  for (const { path, entries } of documents) {
    if (!entries.length || !path.startsWith('website/') || path.startsWith('website/web-app/')) continue;
    const page = await open(path.slice('website'.length));
    await page.waitForFunction(() => window.__aiol === 1);
    assert.ok(await page.locator('html.js.announce-off').count(), 'Dismissal lost on ' + path);
    assert.ok(await page.title(), 'Missing page title on ' + path);
    assert.equal(await page.locator('#announceBar').isVisible(), false, path);
    await capture(page, path);
    await page.close();
  }

  const login = await open('/web-app/index.html#screen-login');
  const email = 'owner@example.test';
  const input = login.locator('#login-email');
  const send = login.locator('#screen-login button[type=submit]');
  assert.equal(await login.locator('#login-password-recovery').getAttribute('href'), origin + '/api/v1/auth/password-reset');
  await input.fill('invalid');
  await send.click();
  assert.equal(calls.length, 0);
  await input.fill(email);
  await send.click();
  await login.getByText('Delivery unavailable', { exact: true }).waitFor();
  assert.ok(await send.isEnabled());
  await send.click();
  await login.waitForURL(url => url.hash === '#screen-login-code');
  const boxes = login.locator('#screen-login-code .otp-box');
  assert.equal(await boxes.count(), 6);
  assert.equal(await login.locator('#login-code-email').textContent(), email);
  await login.locator('#otp-verify-btn').click();
  await login.getByText('Enter all digits of the code.', { exact: true }).waitFor();
  assert.equal(calls.length, 2);
  for (const [n, digit] of [...'123456'].entries()) await boxes.nth(n).fill(digit);
  await login.getByText('Code rejected', { exact: true }).waitFor();
  assert.ok(await boxes.first().isDisabled());
  assert.deepEqual(await boxes.evaluateAll(nodes => nodes.map(node => node.value)), Array(6).fill(''));
  await login.locator('#otp-resend-btn').click();
  await login.locator('#screen-login-code .otp-box:enabled').first().waitFor();
  const request = { method: 'POST', path: '/api/v1/auth/login-code/request', body: { email } };
  assert.deepEqual(calls, [request, request, {
    method: 'POST', path: '/api/v1/auth/session', body: { email, challenge: 'login-2', code: '123456' },
  }, { ...request, body: { email, replace_challenge: 'login-2' } }]);
  assert.equal(new URL(login.url()).hash, '#screen-login-code');
  assert.ok(!login.url().includes(email) && !login.url().includes('123456'));
  await capture(login, 'login-recovery');
  assert.deepEqual(errors, []);
  writeFileSync(process.argv[2], JSON.stringify(reports));
  console.log('Verified download navigation, site preferences, chat, and sign-in recovery across', Object.keys(reports).length, 'documents');
} finally {
  await browser.close();
}
