import assert from 'node:assert/strict';
import test from 'node:test';
import { detectBridge, isSafeExternalUrl, WebBridge } from '../app/src/core/platform.js';

test('native bridge forwards commands and preserves signed updater failures', async (t) => {
  const calls = [];
  const updateFailure = new Error('signature verification failed');
  const apiBase = 'https://api.example.test/api/v1';
  const invoke = async (command, args) => {
    calls.push([command, args]);
    switch (command) {
      case 'app_info':
        return { version: '1.2.3', platform: 'windows', os_family: 'Windows', os_version: '11' };
      case 'vault_get':
        return 'test-refresh-value';
      case 'device_key_public':
        return args.create ? { public_key: 'public-value', storage: 'native-vault' } : null;
      case 'device_key_sign':
        return 'test-signature';
      case 'update_check':
        return { state: 'available', version: '1.2.4' };
      case 'update_install':
        throw updateFailure;
      case 'platform_signals':
        return { machine_guid: 'test-installation' };
      default:
        return undefined;
    }
  };
  const previous = Object.getOwnPropertyDescriptor(globalThis, '__TAURI__');
  Object.defineProperty(globalThis, '__TAURI__', { configurable: true, value: { core: { invoke } } });
  t.after(() => {
    if (previous) Object.defineProperty(globalThis, '__TAURI__', previous);
    else delete globalThis.__TAURI__;
  });

  const bridge = await detectBridge();
  assert.equal(bridge.kind, 'windows');
  assert.deepEqual(await bridge.appInfo(), {
    version: '1.2.3', platform: 'windows', osFamily: 'Windows', osVersion: '11',
  });
  assert.equal(await bridge.vaultGet('refresh'), 'test-refresh-value');
  await bridge.vaultSet('refresh', 'rotated-value');
  await bridge.vaultDelete('refresh');
  await assert.rejects(bridge.openExternal('http://localhost:8080'), /unsafe link/);
  await bridge.openExternal('https://help.example.test');
  assert.equal(await bridge.deviceKey({ create: false }), null);
  assert.deepEqual(await bridge.deviceKey(), { publicKey: 'public-value', storage: 'native-vault' });
  assert.equal(await bridge.deviceSign('challenge'), 'test-signature');
  await bridge.deviceKeyDelete();
  assert.deepEqual(await bridge.updateCheck(apiBase), { state: 'available', version: '1.2.4' });
  await assert.rejects(bridge.updateInstall(apiBase), (error) => error === updateFailure);
  assert.deepEqual(await bridge.platformSignals(), { machine_guid: 'test-installation' });
  assert.deepEqual(calls, [
    ['app_info', undefined], ['vault_get', { key: 'refresh' }],
    ['vault_set', { key: 'refresh', value: 'rotated-value' }], ['vault_delete', { key: 'refresh' }],
    ['open_external', { url: 'https://help.example.test' }],
    ['device_key_public', { create: false }], ['device_key_public', { create: true }],
    ['device_key_sign', { message: 'challenge' }], ['device_key_delete', undefined],
    ['update_check', { apiBase }], ['update_install', { apiBase }], ['platform_signals', undefined],
  ]);
});

test('browser vault is private to the bridge and device operations report absent capabilities', async () => {
  const first = await detectBridge({ version: '1.2.3-web', idb: null, subtle: null });
  const other = new WebBridge({ idb: null, subtle: null });
  assert.deepEqual(await first.appInfo(), {
    version: '1.2.3-web', platform: 'web', osFamily: 'browser', osVersion: null,
  });
  await first.vaultSet('refresh', 'test-value');
  assert.equal(await first.vaultGet('refresh'), 'test-value');
  assert.equal(await other.vaultGet('refresh'), null);
  await first.vaultDelete('refresh');
  assert.equal(await first.vaultGet('refresh'), null);
  assert.equal(await first.deviceKey(), null);
  await assert.rejects(first.deviceSign('challenge'), /No device key/);
  await first.deviceKeyDelete();
  assert.deepEqual(await first.platformSignals(), {});
  assert.deepEqual(await first.updateCheck(), { state: 'unavailable' });
  await assert.rejects(first.updateInstall(), /unavailable/);
});

test('external link validation restricts cleartext navigation to explicit development loopback', () => {
  const dev = { allowHttpLoopback: true };
  assert.equal(isSafeExternalUrl('http://localhost:8080'), false);
  for (const host of ['localhost', '127.0.0.1', '[::1]']) {
    assert.equal(isSafeExternalUrl('http://' + host + ':8080/docs', dev), true);
  }
  assert.equal(isSafeExternalUrl('http://example.test', dev), false);
  assert.equal(isSafeExternalUrl('mailto:missing-address', dev), false);
});
