const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const source = fs.readFileSync(__dirname + '/release-links.js', 'utf8');

async function render(releases, {lang = 'en', origin = 'https://site.example'} = {}) {
  let replacement = null;
  let requested = null;
  const status = {textContent: '', setAttribute() {}};
  const action = {
    dataset: {releasePlatform: 'windows'}, className: 'download-button', childNodes: [],
    replaceWith(link) { replacement = link; },
  };
  const document = {
    documentElement: {lang},
    querySelector(selector) {
      return selector === '[data-release-platform]' ? action : status;
    },
    createElement(tag) {
      assert.equal(tag, 'a');
      const label = {textContent: ''};
      return {href: '', className: '', append() {}, querySelector() { return label; }, label};
    },
  };
  const context = {
    document, URL, AbortController, Set,
    window: {location: {origin}},
    fetch: async (url, options) => {
      requested = {url, options};
      return {ok: true, json: async () => ({releases})};
    },
    setTimeout: () => 1, clearTimeout() {},
  };
  vm.runInNewContext(source, context);
  await new Promise(setImmediate);
  return {replacement, requested, status: status.textContent};
}

test('only published HTTPS releases become clickable', async () => {
  const preview = await render([{platform: 'windows', status: 'PREVIEW', url: 'https://cdn.example/preview.exe'}]);
  assert.equal(preview.replacement, null);
  assert.match(preview.status, /preview/i);
  const unsafe = await render([{platform: 'windows', status: 'AVAILABLE', url: 'http://cdn.example/app.exe'}]);
  assert.equal(unsafe.replacement, null);
  const published = await render([{platform: 'windows', status: 'AVAILABLE', version: '1.2.3', url: 'https://cdn.example/app.exe'}]);
  assert.equal(published.replacement.href, 'https://cdn.example/app.exe');
  assert.equal(published.replacement.label.textContent, 'Download AIOL 1.2.3');
  assert.equal(published.requested.url, 'https://site.example/api/v1/clients/config');
  assert.equal(published.requested.options.credentials, 'omit');
});

test('Persian availability is localized and invalid origins fail closed', async () => {
  const published = await render([{platform: 'windows', status: 'AVAILABLE', url: 'https://cdn.example/app.exe'}], {lang: 'fa'});
  assert.equal(published.replacement.label.textContent, 'دریافت AIOL');
  const invalid = await render([{platform: 'windows', status: 'AVAILABLE', url: 'https://cdn.example/app.exe'}], {origin: 'http://public.example'});
  assert.equal(invalid.replacement, null);
  assert.match(invalid.status, /could not be checked/i);
});
