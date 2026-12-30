import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { verifyBrandIcons } from '../scripts/generate-brand-icons.mjs';

const apps = resolve(fileURLToPath(new URL('../..', import.meta.url)));

test('all generated app icons come from the owner-approved canonical AIOL SVG', () => {
  assert.deepEqual(verifyBrandIcons(), []);
});

test('all generated platform folders include the canonical SVG and branded native resources', () => {
  for (const platform of ['windows', 'macos', 'android', 'ios']) {
    const root = resolve(apps, platform);
    const logo = readFileSync(resolve(root, 'app/brand/aiol-logo.svg'));
    assert.ok(logo.length > 1000, `${platform} includes the official logo`);
    const conf = JSON.parse(readFileSync(resolve(root, 'src-tauri/tauri.conf.json'), 'utf8'));
    for (const icon of conf.bundle.icon) assert.ok(readFileSync(resolve(root, 'src-tauri', icon)).length > 1000, `${platform}: ${icon}`);
  }
});
