// Browser storage keys after the rename (js/storage-names.js, SPEC 43): every crossdock.* key moves once to auger.*,
// a value already kept under the new name wins, keys of anything else are left alone, and a value that cannot be copied
// stays under its old key. A storage of our own, with made-up keys and values (a Basque and a Korean EDA name).
// Run: .venv/lib/python3.12/site-packages/playwright/driver/node --test tests/verification/js/storage-names.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { OLD_PREFIX, PREFIX, migrateKeys } from '../../../app/static/js/storage-names.js';

class Kept {
  constructor(entries = {}, refuse = []) { this.map = new Map(Object.entries(entries)); this.refuse = new Set(refuse); }
  get length() { return this.map.size; }
  key(i) { return [...this.map.keys()][i] ?? null; }
  getItem(key) { return this.map.has(key) ? this.map.get(key) : null; }
  setItem(key, value) {
    if (this.refuse.has(key)) throw new Error('QuotaExceededError');
    this.map.set(key, String(value));
  }
  removeItem(key) { this.map.delete(key); }
  plain() { return Object.fromEntries([...this.map.entries()].sort()); }
}

test('the two prefixes', () => {
  assert.equal(OLD_PREFIX, 'crossdock.');
  assert.equal(PREFIX, 'auger.');
});

test('every old key moves to its new name and the old one is gone', () => {
  const kept = new Kept({
    'crossdock.theme': 'dark',
    'crossdock.split.data.tables': '312',
    'crossdock.map.drafts.c_eus00001.sql': '{"n_1":{"base":{"code":"SELECT 1"}}}',
    'crossdock.data.layout.flow': 'vertical',
  });
  const removed = migrateKeys(kept);
  assert.deepEqual(removed.sort(), ['crossdock.data.layout.flow', 'crossdock.map.drafts.c_eus00001.sql', 'crossdock.split.data.tables', 'crossdock.theme']);
  assert.deepEqual(kept.plain(), {
    'auger.data.layout.flow': 'vertical',
    'auger.map.drafts.c_eus00001.sql': '{"n_1":{"base":{"code":"SELECT 1"}}}',
    'auger.split.data.tables': '312',
    'auger.theme': 'dark',
  });
});

test('a value kept under the new name wins; the old key is still removed', () => {
  const kept = new Kept({ 'crossdock.theme': 'dark', 'auger.theme': 'light', 'crossdock.data.dock': 'code' });
  migrateKeys(kept);
  assert.deepEqual(kept.plain(), { 'auger.data.dock': 'code', 'auger.theme': 'light' });
});

test('keys of anything else are left alone', () => {
  const others = {
    'auger.home.sort': '"name"', 'crossdocker.theme': 'dark', 'crossdock': '1', 'my.crossdock.theme': 'x', 'Crossdock.theme': 'y',
    '한국어 EDA': '데이터',
  };
  const kept = new Kept(others);
  assert.deepEqual(migrateKeys(kept), []);
  assert.deepEqual(kept.plain(), Object.fromEntries(Object.entries(others).sort()));
});

test('an empty value moves as well, and a second run finds nothing to move', () => {
  const kept = new Kept({ 'crossdock.data.recent': '' });
  assert.deepEqual(migrateKeys(kept), ['crossdock.data.recent']);
  assert.deepEqual(kept.plain(), { 'auger.data.recent': '' });
  assert.deepEqual(migrateKeys(kept), []);
});

test('a value that cannot be copied stays under its old key; the others move', () => {
  const kept = new Kept({ 'crossdock.sheet.size': '{"width":900}', 'crossdock.map.lang.c_kor00001': 'sql' }, ['auger.sheet.size']);
  assert.deepEqual(migrateKeys(kept), ['crossdock.map.lang.c_kor00001']);
  assert.deepEqual(kept.plain(), { 'auger.map.lang.c_kor00001': 'sql', 'crossdock.sheet.size': '{"width":900}' });
});

test('no storage at all (blocked) is no error', () => {
  assert.deepEqual(migrateKeys(null), []);
  assert.deepEqual(migrateKeys(undefined), []);
});

test('the page moves the keys of localStorage and sessionStorage as the module loads', async () => {
  const local = new Kept({ 'crossdock.theme': 'dark', 'crossdock.split.kit.left': '240' });
  const session = new Kept({ 'crossdock.preview.filters': '{"c_1/n_1":[]}' });
  globalThis.window = { localStorage: local, sessionStorage: session };
  try {
    await import('../../../app/static/js/storage-names.js?page-load');
  } finally {
    delete globalThis.window;
  }
  assert.deepEqual(local.plain(), { 'auger.split.kit.left': '240', 'auger.theme': 'dark' });
  assert.deepEqual(session.plain(), { 'auger.preview.filters': '{"c_1/n_1":[]}' });
});

test('main.js imports it before any module that reads a kept choice; the theme script reads both keys', () => {
  const main = readFileSync(new URL('../../../app/static/js/main.js', import.meta.url), 'utf8');
  const imports = main.split('\n').filter((line) => line.startsWith('import '));
  assert.equal(imports[0].split(';')[0], "import './storage-names.js'");
  const index = readFileSync(new URL('../../../app/static/index.html', import.meta.url), 'utf8');
  assert.match(index, /localStorage\.getItem\('auger\.theme'\) \|\| localStorage\.getItem\('crossdock\.theme'\)/);
});
