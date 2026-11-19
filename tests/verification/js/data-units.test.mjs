// The pure parts of the Standardize units form (views/data/unit-logic.js). The answers below have the shape of
// POST C/nodes/{id}/units (app/api/units.py), written by hand for a made-up column of lab weights.
import test from 'node:test';
import assert from 'node:assert/strict';
import { mapRows, menuEntry, unitOptions, unitsBody, withMapped } from '../../../app/static/js/views/data/unit-logic.js';

const FOUND = {
  looks: true, listed: 4, distinct: 4,
  families: [
    { family: 'mass', label: 'Mass', rows: 9, units: [
      { value: 'kg', label: 'kg', name: 'kilogram', rows: 5 }, { value: 'lb', label: 'lb', name: 'pound', rows: 3 },
      { value: 'short_ton', label: 'short ton', name: 'short ton' },
    ] },
    { family: 'length', label: 'Length', rows: 1, units: [{ value: 'm', label: 'm', name: 'metre', rows: 1 }] },
  ],
  spellings: [
    { token: 'kg', rows: 5, numbers: 5, families: ['mass'], unit: 'kg', label: 'kg', family: 'mass' },
    { token: 'lbs', rows: 3, numbers: 3, families: ['mass'], unit: 'lb', label: 'lb', family: 'mass' },
    { token: 'ton', rows: 1, numbers: 1, families: ['mass'], candidates: [{ value: 't', label: 't' }, { value: 'short_ton', label: 'short ton' }, { value: 'long_ton', label: 'long ton' }] },
    { token: 'Zentner', rows: 2, numbers: 2, families: [] },
    { token: '', rows: 4, numbers: 4, families: [] },
    { token: 'm', rows: 1, numbers: 1, families: ['length'], unit: 'm', label: 'm', family: 'length' },
  ],
};

test('the read is asked with the column, the unit column when there is one, the map and the step', () => {
  assert.deepEqual(unitsBody({ col: 'Gewicht', to: 'kg' }), { col: 'Gewicht' });
  assert.deepEqual(unitsBody({ col: 'w', units_from: 'column', unit_col: 'u', map: { ton: 't' } }, 's3'),
    { col: 'w', units_from: 'column', unit_col: 'u', map: { ton: 't' }, at: 's3' });
  assert.deepEqual(unitsBody({ col: 'w', units_from: 'column' }), { col: 'w' });   // no unit column picked yet
  assert.deepEqual(unitsBody({ col: 'w', map: {} }), { col: 'w' });
});

test('the target units come family by family, with the rows found', () => {
  const options = unitOptions(FOUND);
  assert.deepEqual(options.map((option) => option.value), ['kg', 'lb', 'short_ton', 'm']);
  assert.deepEqual(options[0], { value: 'kg', label: 'kg · kilogram', hint: 'Mass · 5 rows' });
  assert.deepEqual(options[2], { value: 'short_ton', label: 'short ton', hint: 'Mass' });
  assert.equal(options[3].hint, 'Length · 1 row');
  assert.deepEqual(unitOptions(FOUND, 'EUR').at(-1), { value: 'EUR', label: 'EUR' });   // a saved target the column no longer shows
  assert.deepEqual(unitOptions(null), []);
});

test('the map lists what is unknown or ambiguous, not what is known', () => {
  const rows = mapRows(FOUND, {});
  assert.deepEqual(rows.map((row) => row.token), ['ton', 'Zentner', '']);
  assert.deepEqual(rows[0], { token: 'ton', rows: 1, shown: 'ton', hint: 't / short ton / long ton', choices: ['t', 'short_ton', 'long_ton'] });
  assert.deepEqual(rows[2], { token: '', rows: 4, shown: '(none)', hint: 'unit or rate', choices: [] });
  const typed = mapRows(FOUND, { kg: 'lb', usd: '1.08' });   // a known spelling mapped by hand stays listed, so does one typed in
  assert.deepEqual(typed.map((row) => row.token), ['kg', 'ton', 'Zentner', '', 'usd']);
  assert.equal(typed.at(-1).rows, null);
});

test('typing into a row of the map', () => {
  assert.deepEqual(withMapped({}, 'ton', 'short_ton'), { ton: 'short_ton' });
  assert.deepEqual(withMapped({ ton: 'short_ton', eur: '1,08' }, 'ton', '  '), { eur: '1,08' });
  assert.deepEqual(withMapped(null, '', 'kg'), { '': 'kg' });
});

test('the column menu starts the step only when the values look like numbers with units', () => {
  assert.deepEqual(menuEntry(FOUND, 'Gewicht'), { id: 'op.units', op: 'units', params: { col: 'Gewicht', to: 'kg' } });
  assert.equal(menuEntry({ ...FOUND, looks: false }, 'Gewicht'), null);
  assert.equal(menuEntry(null, 'Gewicht'), null);
  assert.deepEqual(menuEntry({ looks: true, families: [] }, 'x'), { id: 'op.units', op: 'units', params: { col: 'x' } });
});
