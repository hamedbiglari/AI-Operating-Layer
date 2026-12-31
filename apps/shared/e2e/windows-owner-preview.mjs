import assert from 'node:assert/strict';
import { mkdir, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';

const [port, evidenceDirectory, mode = 'acceptance'] = process.argv.slice(2);
assert(/^\d{4,5}$/.test(port) && evidenceDirectory);
async function wait(probe, message, attempts = 120) {
  for (let attempt = 0; attempt < attempts; attempt++) {
    const result = await probe();
    if (result) return result;
    await delay(250);
  }
  throw Error(message);
}
const endpoint = `http://127.0.0.1:${port}/json/list`;
const target = await wait(async () => {
  const pages = await fetch(endpoint).then(response => response.json()).catch(() => []);
  return pages.find(page => page.type === 'page' && new URL(page.url).origin === 'http://tauri.localhost');
}, 'The Windows WebView target did not appear');
const socket = new WebSocket(target.webSocketDebuggerUrl);
await new Promise((resolve, reject) => { socket.onopen = resolve; socket.onerror = reject; });
let sequence = 0;
const pending = new Map();
const blocks = new Set();
const responses = [];
socket.onmessage = ({ data }) => {
  const message = JSON.parse(data);
  if (message.id) pending.get(message.id)?.(message);
  if (message.method === 'Log.entryAdded' && /Content Security Policy/.test(message.params.entry.text)) {
    for (const route of ['/clients/config', '/auth/native/session']) {
      if (message.params.entry.text.includes(route)) blocks.add(route);
    }
  }
  if (message.method === 'Network.responseReceived' && message.params.type !== 'Preflight') {
    const { url, status } = message.params.response;
    responses.push({ path: new URL(url).pathname, status, requestId: message.params.requestId });
  }
};
function send(method, params = {}) {
  return new Promise((resolve, reject) => {
    const id = ++sequence;
    const timer = setTimeout(() => { pending.delete(id); reject(Error(`${method} timed out`)); }, 8000);
    pending.set(id, message => {
      clearTimeout(timer);
      pending.delete(id);
      if (message.error) reject(Error(`${method} failed`));
      else resolve(message.result);
    });
    socket.send(JSON.stringify({ id, method, params }));
  });
}
async function evaluate(expression) {
  const reply = await send('Runtime.evaluate', { expression, returnByValue: true });
  assert(!reply.exceptionDetails, 'WebView evaluation failed');
  return reply.result.value;
}
const element = selector => `document.querySelector(${JSON.stringify(selector)})`;
async function center(selector) {
  const point = await evaluate(`(() => {
    const node = ${element(selector)};
    if (!node?.getClientRects().length) return null;
    node.scrollIntoView({block:'nearest'});
    const box = node.getBoundingClientRect();
    return {x: box.x + box.width / 2, y: box.y + box.height / 2};
  })()`);
  assert(point, `Control unavailable: ${selector}`);
  return point;
}
async function click(selector) {
  const point = await center(selector);
  await send('Input.dispatchMouseEvent', { type: 'mousePressed', button: 'left', clickCount: 1, ...point });
  await send('Input.dispatchMouseEvent', { type: 'mouseReleased', button: 'left', clickCount: 1, ...point });
}
async function fill(selector, text) {
  await click(selector);
  await evaluate(`${element(selector)}.select()`);
  await send('Input.insertText', { text });
}
async function screenshot(name) {
  const capture = await send('Page.captureScreenshot', { format: 'png' });
  await writeFile(join(evidenceDirectory, `${name}.png`), Buffer.from(capture.data, 'base64'));
}
const form = '.signin__card';
const button = `${form} button[type=submit]`;
const passwordMode = `${form} > button.linkish`;
async function logout() {
  await click('#account-button');
  await click('#menu-logout');
  await wait(() => evaluate(`!!${element(form)}`), 'Logout did not restore sign-in');
}
async function verifyEmailCode(email) {
  const inbox = async () => (await fetch('http://127.0.0.1:8025/', { signal: AbortSignal.timeout(3000) })).text();
  const before = await inbox();
  await fill('#si-email', email);
  await click(button);
  await wait(() => evaluate("!!document.querySelector('#si-code').getClientRects().length"), 'Native email code field did not open');
  const code = await wait(async () => {
    const current = await inbox();
    if (current === before) return null;
    const message = current.match(/<pre>[\s\S]*?<\/pre>/)?.[0];
    return message?.match(/Your sign-in code is ([0-9]{6})\./)?.[1];
  }, 'Preview inbox did not deliver the native login code');
  await fill('#si-code', code);
  await click('#si-terms');
  await click(button);
  await wait(() => evaluate(`document.querySelector('#account-button')?.getAttribute('aria-label')?.endsWith(${JSON.stringify(email)})`),
    'Native email code login did not open the expected workspace');
  await logout();
  console.log(JSON.stringify({ email, result: 'native six-digit email code opened workspace and logout returned to sign-in' }));
}
try {
  await mkdir(evidenceDirectory, { recursive: true });
  await send('Log.enable');
  await send('Network.enable');
  if (mode === 'keyboard') {
    await wait(() => evaluate(`!!${element(form)}`), 'Sign-in form did not open');
    const controls = `Array.from(${element(form)}.querySelectorAll('input, button, a[href]'))`;
    const expected = await evaluate(`${controls}.flatMap((node, index) =>
      node.getClientRects().length && !node.disabled && node.tabIndex >= 0 ? [index] : [])`);
    assert(expected.length >= 5, 'Sign-in controls are missing');
    const tab = async (backward = false) => {
      const key = { key: 'Tab', code: 'Tab', windowsVirtualKeyCode: 9, modifiers: backward ? 8 : 0 };
      await send('Input.dispatchKeyEvent', { type: 'rawKeyDown', ...key });
      await send('Input.dispatchKeyEvent', { type: 'keyUp', ...key });
      return evaluate(`${controls}.indexOf(document.activeElement)`);
    };
    assert.equal(await tab(), expected[0]);
    for (const control of expected.slice(1)) assert.equal(await tab(), control);
    for (const control of expected.slice(0, -1).reverse()) assert.equal(await tab(true), control);
    await screenshot('windows-signin-keyboard');
    console.log(JSON.stringify({ result: 'native sign-in tab order verified in both directions', controls: expected.length }));
  } else if (mode === 'restore') {
    await wait(() => evaluate("document.querySelector('#account-button')?.getAttribute('aria-label')?.endsWith('user@aiol.test')"),
      'Standard-user session was not restored after restarting the application');
    await logout();
    console.log(JSON.stringify({ email: 'user@aiol.test', result: 'session restored after process restart and logout verified' }));
  } else if (mode === 'email-code') {
    try {
      await wait(() => evaluate(`!!${element(form)}`), 'Sign-in form did not open');
    } catch (error) {
      console.error(JSON.stringify(await evaluate(`({ ready: document.readyState,
        accountMenu: !!document.querySelector('#account-button'),
        screen: document.querySelector('main')?.id ?? null })`)));
      throw error;
    }
    await verifyEmailCode(process.argv[5] ?? 'user@aiol.test');
  } else {
    await wait(() => evaluate(`!!${element(form)}`), 'Sign-in form did not open');
    const redesigned = await evaluate("!!document.querySelector('.signin__layout')");
    if (redesigned) {
      await wait(() => evaluate("document.querySelector('.signin__brand img')?.naturalWidth > 0"), 'Official mark did not render');
      assert(await evaluate("!!document.querySelector('.signin__intro')?.textContent && !!document.querySelector('#si-password').closest('[hidden]')"));
      const desktop = await evaluate(`(() => {
        const layout = document.querySelector('.signin__layout');
        const brand = document.querySelector('.signin__brand').getBoundingClientRect();
        const card = document.querySelector('.signin__card').getBoundingClientRect();
        return { overflow: layout.scrollWidth - layout.clientWidth, gap: card.left - brand.right, viewport: innerWidth };
      })()`);
      assert(desktop.overflow <= 1 && (desktop.viewport <= 650 || desktop.gap >= -1),
        'The desktop authentication layout overflowed or did not place the brand beside the form: ' + JSON.stringify(desktop));
      await screenshot('windows-email-code-entry');
    }
    await click(passwordMode);
    if (mode === 'baseline') {
      await screenshot('windows-signin-before');
      await fill('#si-email', 'admin@aiol.test');
      await fill('#si-password', 'diagnostic-invalid');
      await click('#si-terms');
      await click(button);
      await wait(() => blocks.has('/auth/native/session'), 'Expected baseline CSP block was absent');
      console.log(JSON.stringify({ observed: 'WebView CSP blocked requests before HTTP', paths: [...blocks] }));
    } else {
      await screenshot('windows-signin-after');
      const alignment = await evaluate(`(() => {
        const b = ${element(button)};
        const outer = b.getBoundingClientRect(), text = b.firstElementChild.getBoundingClientRect();
        return {x: Math.abs(outer.left + outer.width / 2 - text.left - text.width / 2),
          y: Math.abs(outer.top + outer.height / 2 - text.top - text.height / 2), height: outer.height};
      })()`);
      assert(alignment.x <= 1 && alignment.y <= 1 && alignment.height >= 48);
      await send('Input.dispatchMouseEvent', { type: 'mouseMoved', ...(await center(button)) });
      await delay(220);
      assert(await evaluate(`${element(button)}.matches(':hover')`));
      await screenshot('windows-signin-hover');
      await send('Emulation.setDeviceMetricsOverride', { width: 360, height: 480, deviceScaleFactor: 1.25, mobile: false });
      assert(await evaluate(`(() => {
        const card = ${element(form)}, button = ${element(button)};
        return card.scrollWidth <= card.clientWidth && button.getBoundingClientRect().width <= card.clientWidth;
      })()`));
      if (redesigned) {
        assert(await evaluate(`(() => {
          const layout = document.querySelector('.signin__layout');
          const brand = document.querySelector('.signin__brand').getBoundingClientRect();
          const card = document.querySelector('.signin__card').getBoundingClientRect();
          return layout.getBoundingClientRect().width <= innerWidth && brand.bottom <= card.top;
        })()`), 'The narrow layout did not stack the brand above the form');
      }
      await screenshot('windows-signin-small');
      await send('Emulation.clearDeviceMetricsOverride');
      await click(button);
      assert(await evaluate("document.activeElement.id === 'si-email' && !!document.querySelector('[role=alert]').textContent"));
      await screenshot('windows-signin-validation-focus');
      await fill('#si-email', 'invalid-address');
      await click(button);
      assert(await evaluate("document.activeElement.id === 'si-email' && !!document.querySelector('[role=alert]').textContent"));
      await fill('#si-email', 'admin@aiol.test');
      await fill('#si-password', 'diagnostic-invalid');
      await click('.signin__password button');
      assert(await evaluate("document.querySelector('#si-password').type === 'text'"));
      await click('.signin__password button');
      assert(await evaluate("document.querySelector('#si-password').type === 'password'"));
      await click('#si-terms');
      await send('Network.emulateNetworkConditions', { offline: false, latency: 1200, downloadThroughput: -1, uploadThroughput: -1 });
      await send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-reduced-motion', value: 'reduce' }] });
      const idleSize = await evaluate(`(() => { const r = ${element(button)}.getBoundingClientRect(); return [r.width, r.height]; })()`);
      responses.length = 0;
      await click(button);
      await wait(() => evaluate(`${element(button)}.disabled && ${element(button)}.getAttribute('aria-busy') === 'true'`), 'Loading did not surface');
      assert.deepEqual(await evaluate(`(() => { const r = ${element(button)}.getBoundingClientRect(); return [r.width, r.height]; })()`), idleSize);
      await screenshot('windows-signin-loading');
      assert(await evaluate("getComputedStyle(document.querySelector('.signin__spinner')).animationName === 'none'"), 'Reduced motion did not stop the spinner animation');
      await click(button);
      await wait(() => evaluate("document.querySelector('[role=alert]').textContent === 'The email or password is incorrect.'"), 'Invalid-password error did not surface');
      await send('Emulation.setEmulatedMedia', { features: [] });
      assert.equal(responses.filter(({ path }) => path.endsWith('/auth/native/session')).length, 1);
      assert(await evaluate(`!${element(button)}.disabled`));
      await send('Network.emulateNetworkConditions', { offline: true, latency: 0, downloadThroughput: 0, uploadThroughput: 0 });
      await click(button);
      await wait(() => evaluate("document.querySelector('[role=alert]').textContent.startsWith('Cannot reach AIOL.')"), 'Offline error did not surface');
      await send('Network.emulateNetworkConditions', { offline: false, latency: 0, downloadThroughput: -1, uploadThroughput: -1 });
      await send('Fetch.enable', { patterns: [{ urlPattern: '*/auth/native/session', requestStage: 'Request' }] });
      try {
        await click(button);
        await wait(() => evaluate("document.querySelector('[role=alert]').textContent === 'AIOL did not respond in time. Try again.'"),
          'The native timeout did not surface', 160);
        assert(await evaluate(`!${element(button)}.disabled`));
      } finally {
        await send('Fetch.disable');
      }
      await click('#si-terms');
      if (mode === 'smoke') {
        console.log(JSON.stringify({ alignment, hover: true, smallWindow: true, invalidPassword: true, loading: true, offline: true }));
        process.exitCode = 0;
      } else {
        let input = '';
        for await (const chunk of process.stdin) input += chunk;
        const accounts = JSON.parse(input.replace(/^\uFEFF/, ''));
        input = '';
        for (const [email, password] of Object.entries(accounts)) {
          if (!await evaluate(`!${element('#si-password')}.closest('[hidden]')`)) await click(passwordMode);
          await fill('#si-email', email);
          await click('#si-terms');
          await fill('#si-password', password);
          responses.length = 0;
          if (email === 'admin@aiol.test') {
            await click(button);
          } else {
            assert(await evaluate("document.activeElement.id === 'si-password'"), 'Password field did not receive keyboard focus');
            await send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13, text: '\r' });
            await send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13 });
          }
          await wait(async () => {
            if (await evaluate("!!document.querySelector('[role=alert]')?.textContent")) {
              throw Error('Native authentication failed: ' + JSON.stringify(responses));
            }
            return evaluate(`document.querySelector('#account-button')?.getAttribute('aria-label')?.endsWith(${JSON.stringify(email)})`);
          }, 'Signed-in workspace did not appear');
          assert(responses.some(({ path, status }) => path.endsWith('/auth/native/session') && status === 200));
          const identity = responses.find(({ path, status }) => path.endsWith('/auth/me') && status === 200);
          assert(identity, 'Native workspace did not load identity');
          const receipt = await send('Network.getResponseBody', { requestId: identity.requestId });
          const payload = JSON.parse(receipt.base64Encoded ? Buffer.from(receipt.body, 'base64').toString('utf8') : receipt.body);
          assert(payload.user.email === email && payload.is_platform_admin === (email === 'admin@aiol.test'), 'Native identity or role differed');
          if (mode === 'restart-session' && email === 'user@aiol.test') {
            console.log(JSON.stringify({ email, result: 'native workspace opened with Enter; session retained for restart test' }));
          } else {
            await logout();
            console.log(JSON.stringify({ email, result: 'native workspace opened and logout returned to sign-in' }));
          }
        }
        console.log(JSON.stringify({ alignment, hover: true, smallWindow: true, emailValidation: true, passwordVisibility: true, invalidPassword: true, loading: true, duplicateSuppression: true, offlineRecovery: true }));
      }
    }
  }
} finally {
  socket.close();
}
