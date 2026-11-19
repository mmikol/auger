// app/static/js/limits.js: the page's copy of the server's limits (GET /api/settings, docs/SETTINGS.md).
// Run: .venv/lib/python3.12/site-packages/playwright/driver/node --test tests/verification/js/limits.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { LIMITS, cutNote, limitSaid, loadLimits, setting } from '../../../app/static/js/limits.js';
import { miniBars } from '../../../app/static/js/grid.js';

test('the defaults hold until the server answers, then its values', async () => {
  assert.equal(LIMITS.PASTE_CELLS, 5000);
  assert.equal(limitSaid('PASTE_CELLS', 'cells'), '5,000 cells (AUGER_PASTE_CELLS)');
  const asked = [];
  const done = await loadLimits(() => { asked.push(1); return Promise.resolve({ values: { PASTE_CELLS: 12000, HEADER_TOP: 3, MEMORY: '2GB' } }); });
  assert.equal(done.PASTE_CELLS, 12000);
  assert.equal(LIMITS.HEADER_TOP, 3);
  assert.equal(LIMITS.MEMORY, undefined, 'only numbers are taken');
  await loadLimits(() => { asked.push(2); return Promise.resolve({ values: { PASTE_CELLS: 1 } }); });
  assert.deepEqual(asked, [1], 'asked once');
  assert.equal(limitSaid('PASTE_CELLS', 'cells'), '12,000 cells (AUGER_PASTE_CELLS)');
});

test('the header chart follows its limits', () => {
  const top = Array.from({ length: 9 }, (_, i) => ({ value: `v${i}`, n: 10 - i }));
  const bars = miniBars({ top, blank: 0 }, 100);
  assert.equal(bars.length, LIMITS.HEADER_TOP + 1, 'the most common values, then one bar for the rest');
  assert.equal(bars[bars.length - 1].rest, true);
  const hist = Array.from({ length: 48 }, () => ({ n: 1 }));
  assert.ok(miniBars({ hist }, 48).length <= LIMITS.HEADER_BARS);
});

test('a note says what was cut and by which setting, and nothing when nothing was', () => {
  assert.equal(setting('PICKER_OPTIONS'), 'AUGER_PICKER_OPTIONS');
  assert.equal(cutNote('PICKER_OPTIONS', 200, 1340, 'options'), 'First 200 of 1,340 options (AUGER_PICKER_OPTIONS)');
  assert.equal(cutNote('PICKER_OPTIONS', 200, 200, 'options'), '');
  assert.equal(cutNote('PAGE_ROWS', 200, 5), '');
});
