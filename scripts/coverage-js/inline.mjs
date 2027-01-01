import { execFileSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import instrument from 'istanbul-lib-instrument';
import { repo } from './sources.mjs';

const python = process.platform === 'win32' ? 'python' : 'python3';
export const { files: documents } = JSON.parse(execFileSync(python, ['scripts/coverage-js/inline_inventory.py', '-'], {
  cwd: repo, encoding: 'utf8',
}));
export const inline = new Map();
for (const { path, entries } of documents) {
  if (!entries.length) continue;
  const html = readFileSync(resolve(repo, path), 'utf8');
  for (const entry of entries) {
    if (entry.kind !== 'script' || entry.end < entry.start || !Number.isInteger(entry.end)) {
      throw new Error('Unsupported inline entry in ' + path + ' at ' + entry.line);
    }
    entry.path = path + '#script-' + entry.line + '-' + entry.column;
    if (inline.has(entry.path)) throw new Error('Duplicate inline script ' + entry.path);
    // Istanbul locations refer directly to the original HTML line and column.
    const before = html.slice(0, entry.start);
    const padding = '\n'.repeat(before.split('\n').length - 1) + ' '.repeat(entry.start - before.lastIndexOf('\n') - 1);
    const instrumenter = instrument.createInstrumenter({ esModules: entry.module, preserveComments: false });
    const code = instrumenter.instrumentSync(padding + html.slice(entry.start, entry.end), entry.path);
    if (/<\/script[\s/>]/i.test(code)) throw new Error('Unsafe script terminator in ' + entry.path);
    inline.set(entry.path, { code, coverage: instrumenter.lastFileCoverage() });
  }
}

export function instrumentDocument(path) {
  const document = documents.find((candidate) => candidate.path === path);
  if (!document) throw new Error('Missing HTML inventory entry for ' + path);
  let html = readFileSync(resolve(repo, path), 'utf8');
  for (const { path: key, start, end } of [...document.entries].reverse()) {
    html = html.slice(0, start) + inline.get(key).code + html.slice(end);
  }
  return html;
}
