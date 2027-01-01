import { execFileSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { resolve } from 'node:path';
import instrument from 'istanbul-lib-instrument';

export const repo = fileURLToPath(new URL('../../', import.meta.url));
export const sourceInventory = execFileSync('git', ['ls-files', '-z', '--', '*.js', '*.mjs', '*.cjs', '*.ts', '*.tsx', '*.mts', '*.cts'], { cwd: repo, encoding: 'utf8' })
  .split('\0').filter(Boolean).map((path) => {
    if (path === 'docs/project-closure/e2e/dashboard_wiring_browser_check.js') {
      return { path, scope: 'test-or-coverage-tooling' };
    }
    if (/^apps\/(android|ios|macos|windows)\//.test(path)) {
      return { path, scope: 'generated-platform-export' };
    }
    if (/^(apps\/shared\/(app|scripts)\/|website\/|frontend\/|wordpress-plugin\/assets\/)/.test(path)) {
      return { path, scope: 'instrumented-source' };
    }
    if (/^(apps\/shared\/(test|e2e)\/|ui-test-harness\/|wordpress-plugin\/tests\/|scripts\/coverage-js\/)/.test(path)) {
      return { path, scope: 'test-or-coverage-tooling' };
    }
    return { path, scope: 'requires-classification' };
  });

export const sources = new Map(sourceInventory
  .filter(({ scope }) => scope === 'instrumented-source').map(({ path }) => [resolve(repo, path), path]));

export function instrumentFile(file) {
  const path = sources.get(file);
  if (!path) throw new Error('JavaScript source missing from the tracked instrumented inventory: ' + file);
  const instrumenter = instrument.createInstrumenter({ compact: false, preserveComments: true });
  const code = instrumenter.instrumentSync(readFileSync(file, 'utf8'), path);
  return { code, coverage: instrumenter.lastFileCoverage() };
}
