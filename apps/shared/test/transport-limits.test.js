import { test } from 'node:test';
import assert from 'node:assert/strict';
import { Http } from '../app/src/core/http.js';
import { ErrorKind } from '../app/src/core/errors.js';

function client(fetch) {
  return new Http({ baseUrl: 'https://example.org', token: () => 'test', fetch });
}

test('pre-cancelled calls do not dispatch', async () => {
  let sent = 0;
  const http = client(async () => { sent++; return new Response('{}'); });
  await assert.rejects(http.request('POST', '/', { signal: AbortSignal.abort() }), { kind: ErrorKind.ABORTED });
  assert.equal(sent, 0);
});

test('timeout covers body read after headers', async () => {
  const http = client(async (_, { signal }) => ({
    headers: new Headers(), status: 200, ok: true,
    text: () => new Promise((resolve, reject) => {
      const timer = setTimeout(() => resolve('{}'), 200);
      signal.addEventListener('abort', () => { clearTimeout(timer); reject(signal.reason); });
    })
  }));
  await assert.rejects(http.request('GET', '/', { timeoutMs: 10, retries: 0 }), { kind: ErrorKind.TIMEOUT });
});

test('response limit uses UTF-8 bytes without a size header', async () => {
  const http = client(async () => new Response(JSON.stringify('\u0633'.repeat(3 * 1024 * 1024))));
  await assert.rejects(http.request('POST', '/'), { kind: ErrorKind.SERVER });
});
