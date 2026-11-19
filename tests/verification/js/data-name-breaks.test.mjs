// Where a long table name may go on to the next line (name-breaks.js, agent page): after the marks that join its
// words and between a small letter and a capital, never inside a word. Names of other scripts and shapes.
import test from 'node:test';
import assert from 'node:assert/strict';

import { nameParts } from '../../../app/static/js/views/data/name-breaks.js';

test('a name is cut after each mark that joins two words, and the pieces make the name again', () => {
  const cases = {
    'ordini_clienti_by_zona': ['ordini_', 'clienti_', 'by_', 'zona'],
    'sales-2026.q1': ['sales-', '2026.', 'q1'],
    'données/régions': ['données/', 'régions'],
    'Kundenaufträge:Nord+Süd': ['Kundenaufträge:', 'Nord+', 'Süd'],
    'заказы_по_регионам': ['заказы_', 'по_', 'регионам'],
    'طلبات_العملاء': ['طلبات_', 'العملاء'],
  };
  for (const [name, parts] of Object.entries(cases)) {
    assert.deepEqual(nameParts(name), parts, name);
    assert.equal(nameParts(name).join(''), name);
  }
});

test('camelCase breaks before the capital; a run of marks stays together; words are never cut', () => {
  assert.deepEqual(nameParts('orderLinesByRegion'), ['order', 'Lines', 'By', 'Region']);
  assert.deepEqual(nameParts('ÉtatDesStocks'), ['État', 'Des', 'Stocks']);
  assert.deepEqual(nameParts('a__b'), ['a__', 'b']);
  assert.deepEqual(nameParts('x_-_y'), ['x_-_', 'y']);
  assert.deepEqual(nameParts('Schifffahrtsgesellschaft'), ['Schifffahrtsgesellschaft']);
  assert.deepEqual(nameParts('USDRate'), ['USDRate']);   // capitals in a row: no break between them
  assert.deepEqual(nameParts('東京_売上'), ['東京_', '売上']);
});

test('edge cases: empty, a mark at the end or the start, spaces', () => {
  assert.deepEqual(nameParts(''), ['']);
  assert.deepEqual(nameParts(null), ['']);
  assert.deepEqual(nameParts('total_'), ['total_']);
  assert.deepEqual(nameParts('_hidden'), ['_', 'hidden']);
  assert.deepEqual(nameParts('a - b'), ['a - b']);   // a space already lets the line break there
});
