// The currency a number column's type names (agent infer; G13): the import writes "currency" into the Cast type spec
// (app/infer.py), views/data/money-columns.js puts it on the columns the page shows, and grid.js displayText places
// the sign the locale's way. Expected texts written out by hand for each locale.
import test from 'node:test';
import assert from 'node:assert/strict';

import { setLocale } from '../../../app/static/js/locale.js';
import { withCurrency } from '../../../app/static/js/views/data/money-columns.js';
import { displayText } from '../../../app/static/js/grid.js';

const NBSP = ' ';
function inLocale(locale, body) {
  setLocale(locale);
  try { return body(); } finally { setLocale(null); }
}

const COLUMNS = [
  { name: 'Kosten', type: 'DOUBLE', family: 'decimal' },
  { name: 'Stück', type: 'BIGINT', family: 'int' },
  { name: 'Posten', type: 'VARCHAR', family: 'text' },
  { name: 'Yen', type: 'BIGINT', family: 'int' },
];
const STEPS = [
  { op: 'set_types', params: { columns: { Kosten: { to: 'decimal', clean: true, decimal_comma: true, currency: '€' }, Stück: 'int' } } },
  { op: 'filter', params: { col: 'Kosten', op: '>', value: 1 } },
  { op: 'set_types', params: { columns: { Yen: { to: 'int', clean: true, currency: 'JPY' }, Posten: { to: 'text', currency: '$' } } } },
];

test('number columns whose Cast type names a currency carry it; others stay as they were', () => {
  const out = withCurrency(COLUMNS, STEPS);
  assert.deepEqual(out.map((column) => column.currency), ['€', undefined, undefined, 'JPY']);  // a text column never
  assert.equal(out[1], COLUMNS[1]);  // untouched columns are the same objects
  assert.equal(withCurrency(COLUMNS, []), COLUMNS);
  assert.equal(withCurrency(COLUMNS, null), COLUMNS);
  assert.equal(withCurrency(undefined, STEPS), undefined);
  const later = [...STEPS, { op: 'set_types', params: { columns: { Kosten: { to: 'decimal', clean: true, currency: 'CHF' } } } }];
  assert.equal(withCurrency(COLUMNS, later)[0].currency, 'CHF');  // the latest Cast type wins
  const own = [{ ...COLUMNS[0], currency: 'kr' }];
  assert.equal(withCurrency(own, STEPS)[0].currency, 'kr');  // a column that names its own keeps it
});

test('the table shows the sign where the locale writes it, with two decimals for money', () => {
  assert.equal(inLocale('en-US', () => displayText(1234.5, 'decimal', false, null, '$')), '$1,234.50');
  assert.equal(inLocale('en-US', () => displayText(-12, 'decimal', false, null, '$')), '-$12.00');
  assert.equal(inLocale('de-DE', () => displayText(1234.5, 'decimal', false, null, '€')), `1.234,50${NBSP}€`);
  assert.equal(inLocale('en-US', () => displayText(1200, 'int', false, null, 'JPY')), '¥1,200');
  assert.equal(inLocale('fr-FR', () => displayText(99.125, 'decimal', false, null, 'CHF')), `99,125${NBSP}CHF`);
  // money is no year (plain is ignored); a sign that is no ISO code goes where the locale puts the euro's
  assert.equal(inLocale('sv-SE', () => displayText(2024, 'int', true, null, 'kr')), `2${NBSP}024${NBSP}kr`);
  assert.equal(inLocale('en-US', () => displayText(2024, 'int', true, null, 'kr')), 'kr2,024');
  assert.equal(inLocale('sv-SE', () => displayText(-3.5, 'decimal', false, null, 'SEK')), `-3,50${NBSP}kr`);
  assert.equal(inLocale('en-US', () => displayText(1234.5, 'decimal')), '1,234.5');  // no currency: as before
});
