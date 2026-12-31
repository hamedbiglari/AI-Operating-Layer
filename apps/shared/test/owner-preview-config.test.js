import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

const read = path => readFileSync(new URL(path, import.meta.url), 'utf8');

test('Windows Owner Preview permits only its configured loopback API beyond the standard CSP', () => {
  const normal = JSON.parse(read('../src-tauri/tauri.conf.json'));
  const preview = JSON.parse(read('../../../tools/owner-preview/tauri.windows.preview.json'));
  const app = JSON.parse(read('../../windows/app/app-config.json'));
  const origin = new URL(app.apiBaseUrl).origin;
  assert.equal(app.environment, 'development');
  assert.equal(origin, 'http://127.0.0.1:8010');
  assert.notEqual(normal.identifier, preview.identifier);
  const original = normal.app.security.csp;
  assert(!original.includes(origin));
  assert.equal(preview.app.security.csp, original.replace(/(connect-src [^;]+)/, `$1 ${origin}`));
  assert.match(read('../../../tools/owner-preview/compose.yml'),
    /^\s+CORS_ALLOWED_ORIGINS: http:\/\/tauri\.localhost\s*$/m);
});
