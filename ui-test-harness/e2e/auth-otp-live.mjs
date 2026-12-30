import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { createRequire } from 'node:module';
import { extname, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { startCatcher } from '../../apps/shared/e2e/smtp-catcher.mjs';

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_CORE || 'playwright-core');
const api = new URL(process.env.AIOL_API);
assert(['127.0.0.1', 'localhost'].includes(api.hostname), 'Use a disposable local API with local SMTP');
const site = fileURLToPath(new URL('../../website/', import.meta.url));
const origin = 'http://127.0.0.1:48240';
const smtp = await startCatcher(Number(process.env.E2E_SMTP_PORT));
const types = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript', '.css': 'text/css',
  '.svg': 'image/svg+xml', '.mp3': 'audio/mpeg' };
const server = createServer(async (request, response) => {
  const pathname = new URL(request.url, origin).pathname;
  const file = resolve(site, '.' + (pathname.endsWith('/') ? pathname + 'index.html' : pathname));
  if (!file.startsWith(resolve(site) + sep)) return response.writeHead(404).end();
  try {
    const body = await readFile(file);
    response.writeHead(200, { 'Content-Type': types[extname(file)] || 'application/octet-stream' }).end(body);
  } catch {
    response.writeHead(404).end();
  }
});
let browser;

const post = (path, body) => fetch(api.href + path, { method: 'POST', headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body) });
const verify = (email, challenge, code) => post('/auth/session', { email, challenge, code });
const pass = label => console.log('PASS ' + label);
async function account(label) {
  const email = 'otp-' + randomUUID() + '@example.dev';
  const response = await post('/auth/register-organization', {
    organization_name: 'OTP acceptance ' + label, owner_email: email,
    owner_name: 'OTP test owner', owner_password: randomUUID()
  });
  assert.equal(response.status, 201);
  return { email, id: (await response.json()).organization.id };
}
async function received(email, count) {
  for (let attempt = 0; attempt < 120; attempt++) {
    const mail = smtp.messages.filter(message => message.to.some(value => value.includes(email)));
    if (mail.length >= count) {
      const code = /Your sign-in code is ([0-9]{6})\./.exec(mail[count - 1].raw);
      assert(Boolean(code), 'SMTP message contains a six-digit code');
      return code[1];
    }
    await new Promise(resolve => setTimeout(resolve, 125));
  }
  assert.fail('Timed out waiting for the local SMTP fixture');
}
async function startFromBrowser(page, who) {
  await page.goto(origin + '/dashboard/#screen-login');
  await page.fill('#login-email', who.email);
  const requested = page.waitForResponse(response => response.url().endsWith('/auth/login-code/request'));
  await page.locator('#screen-login button[type=submit]').click();
  const response = await requested;
  assert.equal(response.status(), 202);
  await page.locator('#screen-login-code.is-active').waitFor();
  const receipt = await response.json();
  assert(!('code' in receipt));
  return receipt.challenge;
}
async function paste(page, code) {
  await page.locator('.otp-box').first().evaluate((field, value) => {
    const clipboardData = new DataTransfer();
    clipboardData.setData('text/plain', value);
    field.dispatchEvent(new ClipboardEvent('paste', { bubbles: true, cancelable: true, clipboardData }));
  }, code);
  assert(await page.locator('.otp-box').evaluateAll((fields, value) =>
    fields.map(field => field.value).join('') === value, code), 'Paste populates all six cells');
}
async function screenshot(page, name) {
  const folder = process.env.AIOL_EVIDENCE_DIR;
  if (folder) await page.screenshot({ path: resolve(folder, name + '.png') });
}
async function confirmAccount(response, who) {
  const payload = await response.json();
  const me = await fetch(api.href + '/auth/me', { headers: { Authorization: 'Bearer ' + payload.access_token } });
  assert.equal(me.status, 200);
  const profile = await me.json();
  assert.equal(profile.organization.id, who.id);
  assert.equal(profile.user.email, who.email);
}
async function complete(page, who, code, name) {
  await paste(page, code);
  const submitted = page.waitForResponse(response => response.url().endsWith('/auth/session') && response.status() === 200);
  await page.locator('.otp-box').last().press('Enter');
  await confirmAccount(await submitted, who);
  await page.locator('.otp30-status').getByText('Login successful').waitFor({ timeout: 5000 });
  await screenshot(page, name + '-success');
  await page.locator('#screen-dashboard.is-active').waitFor({ timeout: 18000 });
  assert.equal(await page.locator('body').getAttribute('data-live'), 'on');
  assert((await page.context().cookies()).some(cookie => cookie.httpOnly && cookie.path.endsWith('/auth/session')));
}

try {
  await new Promise((ok, fail) => server.once('error', fail).listen(48240, '127.0.0.1', ok));
  browser = await chromium.launch({ executablePath: process.env.PW_EXE });
  const desktop = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const mobile = await browser.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });
  const errors = [];
  for (const context of [desktop, mobile]) {
    await context.addInitScript(base => { window.AIOL_SITE = { api: base }; }, api.origin);
    await context.route('**/*', route => {
      const url = new URL(route.request().url());
      return url.origin === origin || url.origin === api.origin ? route.continue() : route.abort();
    });
    context.on('page', page => page.on('pageerror', () => errors.push('pageerror')));
  }
  const alice = await account('desktop');
  const bob = await account('mobile');
  const page = await desktop.newPage();
  const phone = await mobile.newPage();
  for (const hash of ['', '#screen-dashboard', '#screen-admin-users']) {
    await phone.goto(origin + '/dashboard/' + hash);
    await phone.locator('#screen-login.is-active').waitFor();
    assert.equal(await phone.locator('#screen-dashboard').isVisible(), false);
    assert.equal(await phone.locator('#screen-admin-users').isVisible(), false);
    assert.equal(await phone.locator('.harness-bar').isVisible(), false);
  }
  pass('anonymous dashboard and admin links route to sign-in');
  const challenge = await startFromBrowser(page, alice);
  const code = await received(alice.email, 1);
  assert.equal(await page.locator('.otp-box').count(), 6);
  await screenshot(page, 'otp-desktop');
  const first = page.locator('.otp-box').first();
  const second = page.locator('.otp-box').nth(1);
  await first.press('7');
  assert(await second.evaluate(field => field === document.activeElement));
  await second.press('Backspace');
  assert(await first.evaluate(field => field === document.activeElement));
  const wrong = code === '000000' ? '111111' : '000000';
  await paste(page, wrong);
  await page.locator('#otp-verify-btn').click();
  await page.locator('canvas[style*="99999"]').waitFor({ timeout: 5000 });
  await screenshot(page, 'otp-desktop-failure');
  await page.locator('#otp-message.otp-message--error').waitFor();
  pass('desktop keyboard, paste, SMTP, and server-rejected V8 animation');
  assert.equal((await verify(bob.email, challenge, code)).status, 401);
  await complete(page, alice, code, 'otp-desktop');
  await page.reload();
  await page.locator('#screen-dashboard.is-active').waitFor();
  assert.equal(await page.locator('body').getAttribute('data-live'), 'on');
  assert.equal((await verify(alice.email, challenge, code)).status, 401);
  assert.equal((await mobile.cookies()).length, 0);
  pass('cookie session, dashboard, replay rejection, and account and browser isolation');

  const mobileChallenge = await startFromBrowser(phone, bob);
  const mobileCode = await received(bob.email, 1);
  const bounds = await phone.locator('.otp-boxes').boundingBox();
  const button = await phone.locator('#otp-verify-btn').boundingBox();
  assert(Math.abs(bounds.width - button.width) < 1 && bounds.x >= 0 && bounds.x + bounds.width <= 390);
  await screenshot(phone, 'otp-mobile');
  for (let attempt = 0; attempt < 3; attempt++) {
    await paste(phone, mobileCode === '000000' ? '111111' : '000000');
    await phone.locator('#otp-verify-btn').click();
    await phone.locator('#otp-message.otp-message--error').waitFor();
  }
  assert.equal((await verify(bob.email, mobileChallenge, mobileCode)).status, 401);
  const renewed = phone.waitForResponse(response => response.url().endsWith('/auth/login-code/request'));
  await phone.locator('#otp-resend-btn').click();
  const replacement = await renewed;
  assert.equal(replacement.status(), 202);
  assert.equal(replacement.request().postDataJSON().replace_challenge, mobileChallenge);
  await complete(phone, bob, await received(bob.email, 2), 'otp-mobile');
  pass('mobile layout, exhausted attempts, scoped resend, and real mobile session');

  const expired = await post('/auth/login-code/request', { email: alice.email });
  const expiredChallenge = (await expired.json()).challenge;
  const expiredCode = await received(alice.email, 2);
  assert.match(expiredChallenge, /^[0-9a-f-]{36}$/);
  const pg = process.env.AIOL_E2E_PG;
  assert.match(pg, /^aiol-release-otp-[0-9a-f]{8}-pg$/);
  execFileSync('docker', ['exec', pg, 'psql', '-U', 'accept', '-d', 'acceptance', '-v', 'ON_ERROR_STOP=1', '-c',
    "UPDATE login_codes SET expires_at = now() - interval '1 second' WHERE id = '" + expiredChallenge + "'"]);
  assert.equal((await verify(alice.email, expiredChallenge, expiredCode)).status, 401);
  const concurrent = await post('/auth/login-code/request', { email: alice.email });
  const concurrentChallenge = (await concurrent.json()).challenge;
  const concurrentCode = await received(alice.email, 3);
  const results = await Promise.all([verify(alice.email, concurrentChallenge, concurrentCode),
    verify(alice.email, concurrentChallenge, concurrentCode)]);
  assert.deepEqual(results.map(result => result.status).sort(), [200, 401]);
  // Start one burst within the rate window regardless of how long the browser flows took.
  // These addresses belong to no test account, so the limiter check sends no email.
  const burst = await Promise.all(Array.from({ length: 6 }, (_, index) =>
    post('/auth/login-code/request', { email: `unregistered-otp-${index}@example.dev` })));
  assert(burst.every(response => response.status === 202 || response.status === 429));
  assert(burst.some(response => response.status === 429 && Number(response.headers.get('retry-after')) > 0));
  assert.equal(errors.length, 0, 'No page errors');
  pass('server expiration, atomic concurrent redemption, and Redis request rate limit');
} finally {
  await browser?.close();
  smtp.close();
  server.close();
}
