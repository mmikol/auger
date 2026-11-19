// Cast type keeps how a column's text is read when its type changes within the group (SPEC 31, locale-forms.js castSpec).
import test from 'node:test';
import assert from 'node:assert/strict';
import { castSpec } from '../../../app/static/js/views/data/locale-forms.js';

test('a date column moved to date and time keeps its month names, formats and zones', () => {
  const month = { to: 'date', formats: ['%d. %B %Y'], month_names: { 'märz': 3 }, day_first: true };
  assert.deepEqual(castSpec('datetime', month, { day_first: false }),
    { to: 'datetime', formats: ['%d. %B %Y'], day_first: true, month_names: { 'märz': 3 } });
  const zoned = { to: 'datetime', zones: { PST: -480 }, day_names: { montag: 1 } };
  assert.deepEqual(castSpec('date', zoned), { to: 'date', day_names: { montag: 1 }, zones: { PST: -480 } });
});

test('a number column moved to the other number type keeps its currencies and decimal comma', () => {
  const money = { to: 'int', clean: true, decimal_comma: true, currencies: ['PLN'] };
  assert.deepEqual(castSpec('decimal', money, { decimal_comma: false }), { to: 'decimal', clean: true, decimal_comma: true, currencies: ['PLN'] });
});

test('another group starts fresh, from the hints', () => {
  assert.deepEqual(castSpec('date', { to: 'int', clean: true, currencies: ['PLN'] }, { day_first: true }), { to: 'date', day_first: true });
  assert.deepEqual(castSpec('decimal', { to: 'date', month_names: { mars: 3 } }, { decimal_comma: true }), { to: 'decimal', clean: true, decimal_comma: true, scripts: true });
  assert.deepEqual(castSpec('text', { to: 'decimal', clean: true }), { to: 'text' });
  // a spec of the same group with nothing to keep: the hints, as before
  assert.deepEqual(castSpec('datetime', { to: 'date' }, { day_first: true }), { to: 'datetime', day_first: true });
});
