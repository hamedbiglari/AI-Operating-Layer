// Run from the repository root: node ui-test-harness/e2e/wallet-ledger-review.js
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const playwright = process.env.PLAYWRIGHT_CORE && require(process.env.PLAYWRIGHT_CORE);

async function main() {
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), 'aiol-ledger-'));
  let browser;
  try {
    const invalid = path.join(dir, 'invalid.json');
    const valid = path.join(dir, 'ledger.json');
    await fs.writeFile(invalid, '{}');
    await fs.writeFile(valid, JSON.stringify({
      schema_version: 1, total: 1, entries: [{
        created_at: '2026-11-19T12:00:00Z', entry_type: 'release',
        amount_cents: 27, reference: 'Sample reference', note: 'Sample note',
      }],
    }));
    browser = playwright
      ? await playwright.chromium.launch(process.env.PW_EXE ? { executablePath: process.env.PW_EXE } : {})
      : await require('puppeteer').launch({pipe: true, args: ['--no-sandbox', '--disable-dev-shm-usage']});
    const page = await browser.newPage();
    await page.goto(pathToFileURL(path.join(__dirname, '../index.html')).href + '#screen-payment');
    await page.evaluate(() => {
      const session = {base: 'https://ledger.test', token: 'test-token'};
      window.AIOL_LIVE_STATE = () => session;
      window.ledgerPreviewCalls = 0;
      const fetch = window.fetch.bind(window);
      window.fetch = (url, init) => {
        if (url !== session.base + '/api/v1/billing/wallet/ledger/export/preview') return fetch(url, init);
        if (init.method !== 'POST' || init.headers.Authorization !== 'Bearer test-token') {
          throw new Error('Wrong ledger preview request');
        }
        window.ledgerPreviewCalls += 1;
        return Promise.resolve(new Response(init.body, {headers: {'Content-Type': 'application/json'}}));
      };
    });
    const picker = await page.waitForSelector('#wallet-ledger-file', playwright ? { state: 'attached' } : {});
    const upload = file => playwright ? picker.setInputFiles(file) : picker.uploadFile(file);
    await upload(invalid);
    await page.waitForFunction(() => document.querySelector('#wallet-ledger-review-status')
      .textContent.includes('Could not open'));
    assert.equal(await page.evaluate(() => window.ledgerPreviewCalls), 0);
    await upload(valid);
    await page.waitForFunction(() => document.querySelector('#wallet-ledger-review')
      .textContent.includes('Sample note'));
    assert.equal(await page.evaluate(() => window.ledgerPreviewCalls), 1);
    console.log('Ledger file review passed in Chrome.');
  } finally {
    try {
      if (browser) await browser.close();
    } finally {
      await fs.unlink(path.join(dir, 'invalid.json')).catch(() => {});
      await fs.unlink(path.join(dir, 'ledger.json')).catch(() => {});
      await fs.rmdir(dir);
    }
  }
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
