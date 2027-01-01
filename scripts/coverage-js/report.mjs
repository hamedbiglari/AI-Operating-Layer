import { inline, documents } from './inline.mjs';
import { resolve } from 'node:path';
import { readFileSync, readdirSync, writeFileSync } from 'node:fs';
import library from 'istanbul-lib-coverage';
import { instrumentFile, sourceInventory, sources } from './sources.mjs';

const output = process.env.AIOL_JS_COVERAGE_DIR;
if (!output) throw new Error('AIOL_JS_COVERAGE_DIR is required to collect JavaScript coverage.');

const map = library.createCoverageMap({});
for (const file of sources.keys()) map.addFileCoverage(instrumentFile(file).coverage);
for (const value of inline.values()) map.addFileCoverage(value.coverage);
const measured = readdirSync(output).filter((path) => /^\d+-\d+\.json$/.test(path));
if (!measured.length) throw new Error('No JavaScript coverage counters were collected.');
const observedFiles = new Set();
const expectedFiles = new Set(map.files());
function merge(report) {
  for (const file of Object.keys(report)) {
    if (!expectedFiles.has(file)) throw new Error('Unexpected covered file: ' + file);
    observedFiles.add(file);
  }
  map.merge(report);
}
for (const name of measured) merge(JSON.parse(readFileSync(resolve(output, name), 'utf8')));
for (const reportPath of process.argv.slice(2)) {
  const browserReports = JSON.parse(readFileSync(reportPath, 'utf8'));
  if (!Object.values(browserReports).some((report) => Object.keys(report).length > 0)) {
    throw new Error('The browser coverage report contains no counters.');
  }
  for (const report of Object.values(browserReports)) merge(report);
}
const summary = map.getCoverageSummary().toJSON();
for (const file of documents) {
  for (const entry of file.entries) entry.observed = observedFiles.has(entry.path);
  file.unmeasured_entries = file.entries.filter((entry) => !entry.observed);
}
writeFileSync(resolve(output, 'inline-inventory.json'), JSON.stringify({ files: documents }, null, 2) + '\n');
writeFileSync(resolve(output, 'coverage-final.json'), JSON.stringify(map));
writeFileSync(resolve(output, 'inventory.json'), JSON.stringify({
  summary,
  files: [...sourceInventory, ...Array.from(inline.keys(), (path) => ({ path, scope: 'inline-script' }))].map((entry) => ({ ...entry, observed: observedFiles.has(entry.path) })),
}, null, 2) + '\n');
for (const [metric, count] of Object.entries(summary)) {
  console.log(metric + ': ' + count.covered + '/' + count.total + ' covered; ' + (count.total - count.covered) + ' uncovered');
}
console.log('Files: ' + observedFiles.size + '/' + map.files().length + ' executed');
