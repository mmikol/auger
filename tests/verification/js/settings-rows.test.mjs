// The rows of the Settings view (js/settings-rows.js, SPEC 44): one row per entry of GET /api/settings "table", the
// value and the default as text written as auger.env holds them (no thousands marks: a port or a year is a number
// too; nothing as a dash), and whether the value came from anything but the default. Made-up rows, not the server's.
// Run: .venv/lib/python3.12/site-packages/playwright/driver/node --test tests/verification/js/settings-rows.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { NONE, settingRows, shownValue } from '../../../app/static/js/settings-rows.js';

const TABLE = [
  { setting: 'AUGER_DATA', value: '/srv/données', source: 'compose.yaml', default: '/opt/x/data' },
  { setting: 'AUGER_CROSS_JOIN_ROWS', value: 12500000, source: 'auger.env', default: 5000000 },
  { setting: 'AUGER_BUILD_WAIT_SECONDS', value: 0.4, source: 'default', default: 0.4 },
  { setting: 'AUGER_MEMORY', value: '2304MiB', source: 'derived', default: '2304MiB' },
  { setting: 'AUGER_WORDS', value: null, source: 'default', default: null },
  { setting: 'AUGER_CONTAINER_CPUS', value: '', source: 'default', default: undefined },
];

test('every row keeps its name and source, values become text, a set value is marked', () => {
  assert.deepEqual(settingRows(TABLE), [
    { name: 'AUGER_DATA', value: '/srv/données', source: 'compose.yaml', default: '/opt/x/data', set: true },
    { name: 'AUGER_CROSS_JOIN_ROWS', value: '12500000', source: 'auger.env', default: '5000000', set: true },
    { name: 'AUGER_BUILD_WAIT_SECONDS', value: '0.4', source: 'default', default: '0.4', set: false },
    { name: 'AUGER_MEMORY', value: '2304MiB', source: 'derived', default: '2304MiB', set: true },
    { name: 'AUGER_WORDS', value: NONE, source: 'default', default: NONE, set: false },
    { name: 'AUGER_CONTAINER_CPUS', value: NONE, source: 'default', default: NONE, set: false },
  ]);
});

test('numbers are written as the settings file holds them; text is left as it is', () => {
  assert.equal(shownValue(8321), '8321');
  assert.equal(shownValue(1990), '1990');
  assert.equal(shownValue(0.4), '0.4');
  assert.equal(shownValue(10000000000), '10000000000');
  assert.equal(shownValue('2,5GB'), '2,5GB');
  assert.equal(shownValue(0), '0');
});

test('no table gives no rows', () => {
  assert.deepEqual(settingRows(undefined), []);
  assert.deepEqual(settingRows([]), []);
});
