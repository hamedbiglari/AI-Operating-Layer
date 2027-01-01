import { registerHooks } from 'node:module';
import { fileURLToPath } from 'node:url';
import { writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { threadId } from 'node:worker_threads';
import { instrumentFile, sources } from './sources.mjs';

const output = process.env.AIOL_JS_COVERAGE_DIR;
if (!output) throw new Error('AIOL_JS_COVERAGE_DIR is required for the JavaScript coverage hook.');

registerHooks({
  load(url, context, nextLoad) {
    const loaded = nextLoad(url, context);
    if (!url.startsWith('file:') || !sources.has(fileURLToPath(url))) return loaded;
    return { ...loaded, source: instrumentFile(fileURLToPath(url)).code };
  },
});

process.on('exit', () => {
  if (!globalThis.__coverage__) return;
  writeFileSync(resolve(output, process.pid + '-' + threadId + '.json'), JSON.stringify(globalThis.__coverage__));
});
