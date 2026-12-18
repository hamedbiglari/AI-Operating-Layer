#!/usr/bin/env node
/* Verify publication and research labels switch languages without changing source names. */
const path = require('path');
const { pathToFileURL } = require('url');
const { chromium } = require(process.env.PLAYWRIGHT_CORE || 'playwright-core');
let failures = 0;
function check(name, got, expected) {
  const ok = got === expected;
  if (!ok) failures++;
  console.log((ok ? 'PASS ' : 'FAIL ') + name + (ok ? '' : '\n  got: ' + JSON.stringify(got) + '\n  expected: ' + JSON.stringify(expected)));
}
(async () => {
  const browser = await chromium.launch(process.env.PW_EXE ? { executablePath: process.env.PW_EXE } : {});
  try {
    const page = await browser.newPage();
    await page.goto(pathToFileURL(path.join(__dirname, '..', 'index.html')).href);
    const read = () => page.evaluate(() => ({
      publication: document.querySelector('#screen-publications .page-intro p').textContent,
      references: document.querySelector('#screen-publications .kx-body h3').textContent,
      research: document.querySelector('#h-research').textContent,
      button: document.querySelector('#research-run').textContent,
      options: Array.from(document.querySelectorAll('#research-entity option')).map(x => x.textContent),
      sample: document.querySelector('#screen-operations [role="status"]').textContent,
      clearDisabled: document.querySelector('#screen-operations .btn--danger').disabled,
    }));
    const initial = await read();
    await page.selectOption('#pick-lang', 'fa');
    await page.waitForFunction(() => document.querySelector('#h-research').textContent !== 'Research — regenerate knowledge');
    const persian = await read();
    check('publication provenance explanation translated', persian.publication.includes('\u0648\u0646\u06a9\u0648\u0648\u0631'), true);
    check('references heading translated', persian.references, '\u0645\u0646\u0627\u0628\u0639');
    check('research heading translated', persian.research, '\u067e\u0698\u0648\u0647\u0634 \u2014 \u0628\u0627\u0632\u0633\u0627\u0632\u06cc \u062f\u0627\u0646\u0634');
    check('research action translated', persian.button, '\u0628\u0627\u0632\u0633\u0627\u0632\u06cc \u062f\u0627\u0646\u0634');
    check('source names preserved', JSON.stringify(persian.options), JSON.stringify(initial.options));
    check('operations sample clearly marked', persian.sample.includes('\u062f\u0627\u062f\u0647\u200c\u0647\u0627\u06cc \u0646\u0645\u0648\u0646\u0647'), true);
    check('sample log deletion cannot run', persian.clearDisabled, true);
    await page.selectOption('#pick-lang', 'en');
    await page.waitForFunction(() => document.querySelector('#h-research').textContent === 'Research — regenerate knowledge');
    const restored = await read();
    check('English restored', restored.research, initial.research);
    check('English references restored', restored.references, initial.references);
  } finally { await browser.close(); }
  console.log(failures ? failures + ' FAILED' : 'ALL PASSED');
  process.exitCode = failures ? 1 : 0;
})().catch(e => { console.error(e); process.exitCode = 2; });
