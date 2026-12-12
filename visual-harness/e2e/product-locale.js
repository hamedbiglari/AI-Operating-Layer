#!/usr/bin/env node
/* Browser regression for sample product labels and unchanged product identifiers. */
const path = require('path');
const { pathToFileURL } = require('url');
const { chromium } = require(process.env.PLAYWRIGHT_CORE || 'playwright-core');

const products = [
  ['screen-product-taranjebin-grade-a', 'TRJ-GA-100', '\u00b7 \u0641\u0639\u0627\u0644'],
  ['screen-product-saffron-negin-5g', 'SAF-NG-5', '\u00b7 \u0641\u0639\u0627\u0644'],
  ['screen-product-garlic-oil-30ml', 'GRL-OIL-30', '\u00b7 \u067e\u06cc\u0634\u200c\u0646\u0648\u06cc\u0633'],
];
let failures = 0;
function check(label, actual, expected) {
  const ok = JSON.stringify(actual) === JSON.stringify(expected);
  if (!ok) failures++;
  console.log((ok ? 'PASS ' : 'FAIL ') + label + (ok ? '' : '\n  got: ' + JSON.stringify(actual) + '\n  expected: ' + JSON.stringify(expected)));
}

(async () => {
  const browser = await chromium.launch(process.env.PW_EXE ? { executablePath: process.env.PW_EXE } : {});
  try {
    const page = await browser.newPage();
    await page.goto(pathToFileURL(path.join(__dirname, '..', 'index.html')).href);
    const snapshot = (id) => page.evaluate((screenId) => {
      const root = document.getElementById(screenId), intro = root.querySelector('.page-intro');
      return {
        sku: intro.querySelector('bdi').textContent,
        label: intro.querySelector('p span:first-child').textContent.trim(),
        state: intro.querySelector('p span:last-child').textContent.trim(),
        identity: root.querySelector('.card__title').textContent.trim(),
        price: root.querySelector('[data-label="Price"] bdi.identifier')?.textContent ?? null,
      };
    }, id);
    await page.selectOption('#pick-lang', 'fa');
    for (const [id, sku, state] of products) {
      await page.waitForFunction((screenId) =>
        document.getElementById(screenId).querySelector('.page-intro p span:first-child').textContent.trim() !== 'SKU', id);
      const actual = await snapshot(id);
      check(id + ' Persian labels and original SKU', [actual.label, actual.state, actual.identity, actual.sku],
        ['\u06a9\u062f \u06a9\u0627\u0644\u0627', state, '\u0645\u0634\u062e\u0635\u0627\u062a \u0645\u062d\u0635\u0648\u0644', sku]);
      if (id !== 'screen-product-garlic-oil-30ml')
        check(id + ' unknown price keeps IRR identifier', actual.price, '\u2014 IRR');
    }
    await page.selectOption('#pick-lang', 'en');
    for (const [id, sku, state] of products) {
      const actual = await snapshot(id);
      check(id + ' restores English', [actual.label, actual.state, actual.sku],
        ['SKU', state.includes('\u067e') ? '\u00b7 Draft' : '\u00b7 Active', sku]);
    }
  } finally { await browser.close(); }
  console.log(failures ? failures + ' FAILED' : 'ALL PASSED');
  process.exitCode = failures ? 1 : 0;
})().catch((error) => { console.error(error); process.exitCode = 2; });
