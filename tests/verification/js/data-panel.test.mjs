// The pure helpers of the Data view's right panel and step forms (app/static/js/views/data/panel-logic.js).
// Run: .venv/lib/python3.12/site-packages/playwright/driver/node --test tests/verification/js/data-panel.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  blankRow, briefField, columnPair, describeFilter, fromBuilder, missingField, moved, operatorsFor,
  parsePair, previewLines, rangeFilter, readSet, say, sendParams, shownFields, startParams, stepSentence, toBuilder, typeSpec, valuesFilter, writeSet,
} from '../../../app/static/js/views/data/panel-logic.js';

const COLUMNS = [
  { name: 'carrier', family: 'text' }, { name: 'units', family: 'int' }, { name: 'weight', family: 'decimal' },
  { name: 'delivered_date', family: 'date' }, { name: 'promised_date', family: 'date' }, { name: 'rush', family: 'bool' },
];

test('say and describeFilter use the server\'s formal operators', () => {
  assert.equal(say('lb'), '"lb"');
  assert.equal(say(40), '40');
  assert.equal(say(null), 'blank');
  assert.equal(say('2026-03-30'), '2026-03-30');
  assert.equal(say(true), 'yes');
  assert.equal(describeFilter(null), 'every row');
  assert.equal(describeFilter({ col: 'status', op: 'in', value: ['Cancelled'] }), 'status = "Cancelled"');
  assert.equal(describeFilter({ col: 'status', op: 'not_in', value: ['a', 'b'] }), 'status Not in ("a", "b")');
  assert.equal(describeFilter({ col: 'units', op: '>', value: 40 }), 'units > 40');
  assert.equal(describeFilter({ col: 'd', op: '>=', value: '2026-03-30' }), 'd ≥ 2026-03-30');
  assert.equal(describeFilter({ col: 'd', op: 'is_blank', value: null }), 'd Is null');
  assert.equal(describeFilter({ col: 'units', op: 'between', value: [1, 5] }), 'units Between 1 AND 5');
  assert.equal(describeFilter({ col: 'k', op: 'in', value: [1, 2, 3, 4, 5, 6, 7, null] }), 'k In (1, 2, 3, 4, 5 +3)');
  assert.equal(describeFilter({ col: 'units', op: 'between', value: [null, 5] }), 'units ≤ 5');
  assert.equal(describeFilter({ all: [{ col: 'a', op: '=', value: 1 }, { any: [{ col: 'b', op: '=', value: 2 }, { col: 'c', op: '=', value: 3 }] }] }),
    'a = 1 AND (b = 2 OR c = 3)');
  assert.equal(describeFilter({ not: { col: 'a', op: '=', value: 1 } }), 'NOT (a = 1)');
  assert.equal(describeFilter({ sql: 'units % 2 = 0' }), 'units % 2 = 0');
});

test('two columns compared travel as quoted SQL and read by their operator', () => {
  const late = columnPair('delivered_date', '>', 'promised_date');
  assert.deepEqual(late, { sql: '"delivered_date" > "promised_date"' });
  assert.deepEqual(parsePair(late), { col: 'delivered_date', op: '>', other: 'promised_date' });
  assert.equal(describeFilter(late, COLUMNS), 'delivered_date > promised_date');
  assert.equal(describeFilter(columnPair('units', '>', 'weight'), COLUMNS), 'units > weight');
  const odd = columnPair('say "hi"', '!=', 'b');
  assert.equal(odd.sql, '"say ""hi""" <> "b"');
  assert.deepEqual(parsePair(odd), { col: 'say "hi"', op: '!=', other: 'b' });
  assert.equal(parsePair({ sql: 'a > b' }), null);
});

test('stepSentence is the server\'s sentence, never one written here', () => {
  const step = { id: 's2', op: 'dedupe', params: { keys: ['id'] } };
  const table = { sentences: { s2: 'Removed duplicate rows (same id, kept the first)' } };
  assert.equal(stepSentence(step, table), 'Removed duplicate rows (same id, kept the first)');
  // The effect knows how many rows went, so its sentence wins.
  assert.equal(stepSentence(step, table, { sentence: 'Removed 36 duplicate rows (same id, kept the first)' }), 'Removed 36 duplicate rows (same id, kept the first)');
  assert.equal(stepSentence(step, table, { rows_before: 1, rows_after: 1 }), 'Removed duplicate rows (same id, kept the first)');
  // Until the state has caught up the step is named by its kind.
  const catalog = { steps: [{ op: 'dedupe', label: 'Remove duplicates' }] };
  assert.equal(stepSentence({ id: 's9', op: 'dedupe' }, table, null, catalog), 'Remove duplicates');
  assert.equal(stepSentence({ id: 's9', op: 'dedupe' }, null), 'A step');
});

test('previewLines lead with what matters most', () => {
  const columns = [{ name: 'a' }, { name: 'b' }];
  const base = { rows_before: 24070, rows_after: 24070, changed: 0, columns };
  assert.equal(previewLines({ ...base, changed: 418 }, columns).headline, '418 of 24,070 rows change');
  const removed = previewLines({ ...base, rows_after: 23758 }, columns);
  assert.equal(removed.headline, '312 of 24,070 rows removed');
  assert.deepEqual(removed.notes, []);   // the rows left are the node's own count: not said twice
  assert.equal(previewLines({ ...base, columns: [...columns, { name: 'late' }] }, columns).headline, 'Adds late');
  assert.equal(previewLines({ ...base, columns: [{ name: 'a' }] }, columns).headline, 'Removes the column b');
  assert.equal(previewLines(base, columns).headline, 'No rows change');
  assert.equal(previewLines(base, columns, 'sort').headline, 'Rows in this order');
  assert.equal(previewLines({ ...base, columns: [{ name: 'a' }, { name: 'c' }] }, columns, 'rename').headline, '1 column renamed');
  assert.equal(previewLines({ ...base, changed: 5 }, columns, 'set_types').headline, '5 of 24,070 rows change');
  assert.deepEqual(previewLines({ ...base, changed: 3, lost: { a: 3, b: 0 } }, columns).notes, ['3 cells in a become blank']);
});

test('operators depend on the kind of column', () => {
  const labels = (family) => operatorsFor(family).map((entry) => entry.label);
  // formal operators (SPEC 31): the same symbols for numbers and dates, SQL names for the rest
  assert.deepEqual(labels('date'), ['=', '≠', '>', '≥', '<', '≤', 'Between', 'Is null', 'Is not null']);
  assert.deepEqual(labels('int'), labels('date'));
  assert.deepEqual(labels('text'), ['=', '≠', 'In', 'Not in', 'Contains', 'Not contains', 'Starts with', 'Ends with', 'Regex', 'Is null', 'Is not null']);
  assert.deepEqual(labels('bool'), ['=', 'Is null', 'Is not null']);
});

test('the builder reads and writes the Filter model', () => {
  assert.deepEqual(toBuilder(null), { join: 'all', items: [blankRow()] });
  assert.equal(fromBuilder(toBuilder(null), COLUMNS), null);
  const filters = [
    { col: 'units', op: '>', value: 40 },
    { col: 'carrier', op: 'in', value: ['a', 'b'] },
    { col: 'carrier', op: 'is_blank', value: null },
    { col: 'units', op: 'between', value: [1, 5] },
    { all: [{ col: 'units', op: '>', value: 40 }, { col: 'carrier', op: 'contains', value: 'x' }] },
    { any: [{ col: 'units', op: '>', value: 40 }, { all: [{ col: 'carrier', op: '=', value: 'x' }, { col: 'weight', op: '<', value: 2.5 }] }] },
    { sql: '"delivered_date" > "promised_date"' },
    { all: [{ sql: '"delivered_date" > "promised_date"' }, { col: 'carrier', op: '!=', value: 'x' }] },
  ];
  for (const filter of filters) assert.deepEqual(fromBuilder(toBuilder(filter), COLUMNS), filter);
});

test('the builder refuses what it cannot show and skips what is not filled in', () => {
  assert.equal(toBuilder({ not: { col: 'a', op: '=', value: 1 } }), null);
  assert.equal(toBuilder({ sql: 'units % 2 = 0' }), null);
  assert.equal(toBuilder({ col: 'd', grain: 'week', op: '=', value: '2026-03-09' }), null);
  assert.equal(toBuilder({ all: [{ any: [{ all: [] }] }] }), null);
  const model = { join: 'any', items: [
    { col: 'units', op: '>', value: '1,200', other: null },
    { col: 'carrier', op: '=', value: '', other: null },
    { col: null, op: '=', value: 'x', other: null },
    { join: 'all', rows: [{ col: 'carrier', op: 'in', value: [], other: null }] },
    { col: 'units', op: 'between', value: ['', '9'], other: null },
    { col: 'rush', op: '=', value: false, other: null },
  ] };
  assert.deepEqual(fromBuilder(model, COLUMNS), { any: [
    { col: 'units', op: '>', value: 1200 }, { col: 'units', op: 'between', value: [null, 9] }, { col: 'rush', op: '=', value: false },
  ] });
  assert.deepEqual(fromBuilder({ join: 'all', items: [{ col: 'carrier', op: '=', value: '007', other: null }] }, COLUMNS), { col: 'carrier', op: '=', value: '007' });
  assert.equal(fromBuilder({ join: 'all', items: [{ col: 'carrier', op: 'contains', value: null, other: 'units' }] }, COLUMNS), null);
});

test('forms follow the catalog entry', () => {
  const fill = { fields: [
    { name: 'col', kind: 'col', label: 'Column' },
    { name: 'mode', kind: 'choice', label: 'Fill with', default: 'value' },
    { name: 'value', kind: 'text', label: 'Value', when: { mode: 'value' } },
  ] };
  const start = startParams(fill, { col: 'a' });
  assert.deepEqual(start, { col: 'a', mode: 'value' });
  assert.equal(missingField(fill, start).name, 'value');
  assert.equal(missingField(fill, { ...start, value: 'x' }), null);
  const down = { col: 'a', mode: 'down', value: 'x' };
  assert.deepEqual(shownFields(fill, down).map((field) => field.name), ['col', 'mode']);
  assert.deepEqual(sendParams(fill, down), { col: 'a', mode: 'down' });
  assert.equal(missingField(fill, down), null);

  const replace = { fields: [
    { name: 'cols', kind: 'cols', label: 'In', optional: true }, { name: 'find', kind: 'text', label: 'Find' },
    { name: 'with', kind: 'text', label: 'Replace with', optional: true },
  ] };
  assert.equal(missingField(replace, {}).name, 'find');
  assert.equal(missingField(replace, { find: ' ' }), null);
  const update = { fields: [{ name: 'set', kind: 'sets', label: 'Set' }, { name: 'where', kind: 'filter', label: 'Where', optional: true }] };
  assert.equal(missingField(update, { set: [{ col: 'a', expr: '' }] }).name, 'set');
  assert.equal(missingField(update, { set: [{ col: 'a', expr: 'NULL' }], where: null }), null);
  const filter = { fields: [{ name: 'where', kind: 'filter', label: 'Rows where' }] };
  assert.equal(missingField(filter, { where: null }).name, 'where');
});

test('a new value is written as a formula the server can run, and read back', () => {
  assert.equal(writeSet('value', 'kg'), "'kg'");
  assert.equal(writeSet('value', "it's"), "'it''s'");
  assert.equal(writeSet('value', '12.5', 'decimal'), '12.5');
  assert.equal(writeSet('value', '12.5', 'text'), "'12.5'");
  assert.equal(writeSet('value', 'yes', 'bool'), 'TRUE');
  assert.equal(writeSet('value', ''), '');
  assert.equal(writeSet('blank', 'x'), 'NULL');
  assert.equal(writeSet('formula', '"weight" * 2'), '"weight" * 2');
  assert.deepEqual(readSet("'kg'"), { mode: 'value', text: 'kg' });
  assert.deepEqual(readSet("'it''s'"), { mode: 'value', text: "it's" });
  assert.deepEqual(readSet('12.5'), { mode: 'value', text: '12.5' });
  assert.deepEqual(readSet('NULL'), { mode: 'blank', text: '' });
  assert.deepEqual(readSet('"weight" * 0.45'), { mode: 'formula', text: '"weight" * 0.45' });
  assert.deepEqual(readSet(undefined), { mode: 'value', text: '' });
  assert.deepEqual(typeSpec('decimal'), { to: 'decimal', clean: true, scripts: true });  // scripts: digits of any script (SPEC 48)
  assert.deepEqual(typeSpec('date', { to: 'date', day_first: true }), { to: 'date', day_first: true });
  assert.deepEqual(typeSpec('text', { to: 'date', day_first: true }), { to: 'text' });
});

test('clicks in the value list and drags across the histogram become view filters', () => {
  assert.deepEqual(valuesFilter('carrier', ['Kestrel Logistics']), {
    filter: { col: 'carrier', op: 'in', value: ['Kestrel Logistics'] }, label: 'carrier = "Kestrel Logistics"',
  });
  assert.deepEqual(valuesFilter('carrier', ['a', null], true), {
    filter: { col: 'carrier', op: 'not_in', value: ['a', null] }, label: 'carrier Not in ("a", Null)',
  });
  const bins = [{ lo: 0, hi: 10, n: 5 }, { lo: 10, hi: 20, n: 3 }, { lo: 20, hi: 5000, n: 1 }];
  assert.deepEqual(rangeFilter('units', bins, 1, 0, 'int'), {
    filter: { all: [{ col: 'units', op: '>=', value: 0 }, { col: 'units', op: '<', value: 20 }] }, label: 'units from 0 up to 20',
  });
  assert.deepEqual(rangeFilter('units', bins, 2, 2, 'int'), {
    filter: { all: [{ col: 'units', op: '>=', value: 20 }, { col: 'units', op: '<=', value: 5000 }] }, label: 'units from 20 to 5,000',
  });
  const days = [{ lo: '2026-02-02', hi: '2026-02-09', n: 1 }, { lo: '2026-02-09', hi: '2026-02-16', n: 1 }];
  assert.equal(rangeFilter('ship_date', days, 0, 0, 'date').label, 'ship_date from Feb 2, 2026 up to Feb 9, 2026');   // Intl en-US (locale.js)
});

test('moved puts one item somewhere else', () => {
  assert.deepEqual(moved(['a', 'b', 'c'], 0, 2), ['b', 'c', 'a']);
  assert.deepEqual(moved(['a', 'b', 'c'], 2, 0), ['c', 'a', 'b']);
  assert.deepEqual(moved(['a', 'b', 'c'], 1, 9), ['a', 'c', 'b']);
  assert.deepEqual(moved(['a', 'b', 'c'], 5, 0), ['a', 'b', 'c']);
});

test('the bracket of a field label leaves the label and becomes a note', () => {
  const field = { name: 'cols', kind: 'columns', label: 'In these columns (every text column when none is picked)' };
  assert.deepEqual(briefField(field), { ...field, label: 'In these columns', note: 'Every text column when none is picked' });
  assert.equal(briefField({ name: 'col', label: 'Column' }).note, undefined);
  assert.equal(briefField({ name: 'x', label: 'Split at (a comma) or (a space)' }).label, 'Split at (a comma) or (a space)');  // not one bracket at the end: left alone
});
