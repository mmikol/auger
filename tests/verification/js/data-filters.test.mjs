// Filtering from the data, the pure part (app/static/js/views/data/filter-logic.js): every selection becomes the
// params of one Filter node, and a node's where reads back into the selection a column filter shows. Made-up columns of
// several domains and languages; every expected Filter is written out by hand.
// Run: .venv/lib/python3.12/site-packages/playwright/driver/node --test tests/verification/js/data-filters.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  allState, barsIn, barsPiece, candidates, cellsPiece, columnsOf, filterTarget, filteredColumns, groupOf, histRanges, inputAt,
  isEverything, isNothing, nextPeriod, partsOf, pieceOf, rangeOfPick, rangePiece, readPiece, runs, ticked, tidy, toggled,
  valuesPiece, whereWith, withAll,
} from '../../../app/static/js/views/data/filter-logic.js';

test('families: numbers, dates, yes / no, and everything else as text', () => {
  assert.equal(groupOf('int'), 'number');
  assert.equal(groupOf('decimal'), 'number');
  assert.equal(groupOf('date'), 'date');
  assert.equal(groupOf('datetime'), 'date');
  assert.equal(groupOf('bool'), 'bool');
  assert.equal(groupOf('text'), 'text');
  assert.equal(groupOf('other'), 'text');
});

test('text: ticked values are an In list, the rest a Not in list; a null is the blank cells', () => {
  assert.deepEqual(valuesPiece('Stadt', { how: 'values', op: 'in', values: ['Köln', 'Zürich'] }), { col: 'Stadt', op: 'in', value: ['Köln', 'Zürich'] });
  assert.deepEqual(valuesPiece('Stadt', { how: 'values', op: 'not_in', values: ['Köln', null] }), { col: 'Stadt', op: 'not_in', value: ['Köln', null] });
  // blanks in any spelling are one null; a value picked twice is listed once
  assert.deepEqual(valuesPiece('Stadt', { how: 'values', op: 'in', values: ['', null, '  ', 'Köln', 'Köln'] }), { col: 'Stadt', op: 'in', value: [null, 'Köln'] });
  assert.equal(valuesPiece('Stadt', { how: 'values', op: 'in', values: [] }), null);
  assert.equal(valuesPiece('Stadt', { how: 'values', op: 'not_in', values: [] }), null);
  assert.ok(isNothing({ how: 'values', op: 'in', values: [] }));
  assert.ok(isEverything({ how: 'values', op: 'not_in', values: [] }));
  assert.ok(!isNothing({ how: 'values', op: 'not_in', values: [] }));
});

test('values with commas, quotes and other scripts stay as they are, one list item each', () => {
  const odd = ['Malmö, centrum', 'Say "hi"', "O'Brien; Ltd", '東京都', 'a\tb', '1,234'];
  assert.deepEqual(valuesPiece('name', { how: 'values', op: 'in', values: odd }), { col: 'name', op: 'in', value: odd });
  assert.deepEqual(readPiece({ col: 'name', op: 'in', value: odd }, 'name', 'text'), { how: 'values', op: 'in', values: odd });
  assert.deepEqual(cellsPiece(odd.map((value) => ({ col: 'name', value }))), { col: 'name', op: 'in', value: odd });
});

test('numbers: Between with either end open, the bars of a histogram as >= and <, and Null / Not null', () => {
  const col = 'Gewicht';
  assert.deepEqual(rangePiece(col, { how: 'range', ranges: [{ lo: 2.5, hi: 10, hiOpen: false }], nulls: null }), { col, op: 'between', value: [2.5, 10] });
  assert.deepEqual(rangePiece(col, { how: 'range', ranges: [{ lo: null, hi: 10, hiOpen: false }], nulls: null }), { col, op: 'between', value: [null, 10] });
  assert.deepEqual(rangePiece(col, { how: 'range', ranges: [{ lo: 5, hi: null, hiOpen: false }], nulls: null }), { col, op: 'between', value: [5, null] });
  assert.deepEqual(rangePiece(col, { how: 'range', ranges: [{ lo: 0, hi: 20, hiOpen: true }], nulls: null }),
    { all: [{ col, op: '>=', value: 0 }, { col, op: '<', value: 20 }] });
  assert.deepEqual(rangePiece(col, { how: 'range', ranges: [{ lo: null, hi: 20, hiOpen: true }], nulls: null }), { col, op: '<', value: 20 });
  // two runs of bars, and the blank cells with them
  assert.deepEqual(rangePiece(col, { how: 'range', ranges: [{ lo: 0, hi: 10, hiOpen: true }, { lo: 30, hi: 40, hiOpen: true }], nulls: 'null' }), {
    any: [{ all: [{ col, op: '>=', value: 0 }, { col, op: '<', value: 10 }] }, { all: [{ col, op: '>=', value: 30 }, { col, op: '<', value: 40 }] }, { col, op: 'is_blank' }],
  });
  assert.deepEqual(rangePiece(col, { how: 'range', ranges: [], nulls: 'null' }), { col, op: 'is_blank' });
  assert.deepEqual(rangePiece(col, { how: 'range', ranges: [{ lo: 1, hi: 2, hiOpen: false }], nulls: 'not_null' }), { col, op: 'not_blank' });
  assert.equal(rangePiece(col, { how: 'range', ranges: [{ lo: null, hi: null, hiOpen: false }], nulls: null }), null);
  assert.ok(isNothing({ how: 'range', ranges: [], nulls: null }));
});

test('dates and date-times keep their ISO text; a date bar of a week ends the next Monday', () => {
  assert.deepEqual(rangePiece('fecha', { how: 'range', ranges: [{ lo: '2026-03-01', hi: '2026-03-31', hiOpen: false }], nulls: null }),
    { col: 'fecha', op: 'between', value: ['2026-03-01', '2026-03-31'] });
  assert.deepEqual(rangePiece('horodatage', { how: 'range', ranges: [{ lo: '2026-03-09 08:00:00', hi: '2026-03-09 17:30:15', hiOpen: false }], nulls: null }),
    { col: 'horodatage', op: 'between', value: ['2026-03-09 08:00:00', '2026-03-09 17:30:15'] });
  // weeks start on Monday 2026-03-09; months and quarters roll over the year
  assert.equal(nextPeriod('2026-03-09', 'week'), '2026-03-16');
  assert.equal(nextPeriod('2026-12-28', 'week'), '2027-01-04');
  assert.equal(nextPeriod('2026-02-28', 'day'), '2026-03-01');
  assert.equal(nextPeriod('2024-02-28', 'day'), '2024-02-29');
  assert.equal(nextPeriod('2026-12-01', 'month'), '2027-01-01');
  assert.equal(nextPeriod('2026-10-01', 'quarter'), '2027-01-01');
  assert.equal(nextPeriod('2026-01-01', 'year'), '2027-01-01');
  assert.equal(nextPeriod('2026-03-09 00:00:00', 'day'), '2026-03-10');
  assert.equal(nextPeriod('0099-01-01', 'year'), '0100-01-01');
  // a bar of a Histogram view by month reads as its month
  assert.deepEqual(readPiece({ col: 'fecha', grain: 'month', op: '=', value: '2026-02-01' }, 'fecha', 'date'),
    { how: 'range', ranges: [{ lo: '2026-02-01', hi: '2026-03-01', hiOpen: true }], nulls: null });
});

test('yes / no: the two values and Null as an In list of booleans', () => {
  assert.deepEqual(valuesPiece('aktiv', { how: 'values', op: 'in', values: [true, null] }), { col: 'aktiv', op: 'in', value: [true, null] });
  assert.deepEqual(readPiece({ col: 'aktiv', op: 'in', value: [false] }, 'aktiv', 'bool'), { how: 'values', op: 'in', values: [false] });
  const model = { how: 'values', op: 'in', values: [true] };
  assert.ok(ticked(model, true));
  assert.ok(!ticked(model, false));
  assert.ok(!ticked(model, null));
});

test('a where reads back into the selection it came from', () => {
  const cases = [
    ['Stadt', 'text', { how: 'values', op: 'in', values: ['Köln', null] }],
    ['Stadt', 'text', { how: 'values', op: 'not_in', values: ['Bonn'] }],
    ['kg', 'decimal', { how: 'range', ranges: [{ lo: 1.5, hi: 9, hiOpen: false }], nulls: null }],
    ['kg', 'decimal', { how: 'range', ranges: [{ lo: 0, hi: 10, hiOpen: true }, { lo: 20, hi: 30, hiOpen: true }], nulls: 'null' }],
    ['kg', 'int', { how: 'range', ranges: [], nulls: 'not_null' }],
    ['día', 'date', { how: 'range', ranges: [{ lo: '2026-01-01', hi: null, hiOpen: false }], nulls: null }],
    ['aktiv', 'bool', { how: 'values', op: 'in', values: [true, false] }],
  ];
  for (const [col, family, model] of cases) assert.deepEqual(readPiece(pieceOf(col, model), col, family), model, `${col} ${JSON.stringify(model)}`);
  // other spellings of the same rows
  assert.deepEqual(readPiece({ col: 'Stadt', op: '=', value: 'Köln' }, 'Stadt', 'text'), { how: 'values', op: 'in', values: ['Köln'] });
  assert.deepEqual(readPiece({ col: 'Stadt', op: 'is_blank' }, 'Stadt', 'text'), { how: 'values', op: 'in', values: [null] });
  assert.deepEqual(readPiece({ col: 'Stadt', op: 'not_blank' }, 'Stadt', 'text'), { how: 'values', op: 'not_in', values: [null] });
  assert.deepEqual(readPiece({ all: [{ col: 'Stadt', op: 'not_in', value: ['a', 'b'] }, { col: 'Stadt', op: 'not_blank' }] }, 'Stadt', 'text'),
    { how: 'values', op: 'not_in', values: ['a', 'b', null] });
  assert.deepEqual(readPiece({ col: 'kg', op: 'in', value: [3, 4] }, 'kg', 'int'), { how: 'values', op: 'in', values: [3, 4] });
  assert.deepEqual(readPiece({ col: 'kg', op: '<=', value: 7 }, 'kg', 'int'), { how: 'range', ranges: [{ lo: null, hi: 7, hiOpen: false }], nulls: null });
  // what a column filter cannot show
  assert.equal(readPiece({ col: 'Stadt', op: 'contains', value: 'öl' }, 'Stadt', 'text'), null);
  assert.equal(readPiece({ col: 'kg', op: '>', value: 3 }, 'kg', 'int'), null);
  assert.equal(readPiece({ any: [{ col: 'kg', op: '>=', value: 1 }, { col: 'other', op: 'is_blank' }] }, 'kg', 'int'), null);
  assert.equal(readPiece({ col: 'kg', op: '>', value_col: 'max_kg' }, 'kg', 'int'), null);
});

test('ticks: one value, all, none, and All over the values a search found', () => {
  let model = { how: 'values', op: 'in', values: [] };
  model = toggled(model, 'Oslo');
  model = toggled(model, null);
  assert.deepEqual(model.values, ['Oslo', null]);
  model = toggled(model, 'Oslo');
  assert.deepEqual(model.values, [null]);
  assert.equal(allState(model, [], false), 'some');
  const all = withAll(model, true);
  assert.deepEqual(all, { how: 'values', op: 'not_in', values: [] });
  assert.equal(allState(all, [], false), true);
  const one = toggled(all, 'Bergen');   // every value but Bergen
  assert.ok(!ticked(one, 'Bergen') && ticked(one, 'Oslo') && ticked(one, null));
  assert.deepEqual(pieceOf('by', one), { col: 'by', op: 'not_in', value: ['Bergen'] });
  assert.equal(allState(withAll(one, false), [], false), false);
  // a search found three values: All ticks those three, and again unticks them
  const found = ['Bergen', 'Berlin', 'Bern'];
  const some = withAll({ how: 'values', op: 'in', values: ['Oslo'] }, true, found);
  assert.deepEqual(some.values, ['Oslo', 'Bergen', 'Berlin', 'Bern']);
  assert.equal(allState(some, found, true), true);
  assert.deepEqual(withAll(some, false, found).values, ['Oslo']);
  const most = withAll({ how: 'values', op: 'not_in', values: [] }, false, found);
  assert.deepEqual(most.values, found);
  assert.equal(allState(most, found, true), false);
  assert.equal(allState(toggled(most, 'Bern'), found, true), 'some');
});

test('cells: one In list per column, ANDed across columns; blanks are null', () => {
  const cells = [
    { col: 'región', value: 'Norte' }, { col: 'región', value: 'Sur' }, { col: 'región', value: 'Norte' },
    { col: 'año', value: 2024 }, { col: 'año', value: null }, { col: 'año', value: '' },
  ];
  assert.deepEqual(cellsPiece(cells), { all: [{ col: 'región', op: 'in', value: ['Norte', 'Sur'] }, { col: 'año', op: 'in', value: [2024, null] }] });
  assert.deepEqual(cellsPiece([{ col: 'when', value: '2026-03-15 14:05:33' }]), { col: 'when', op: 'in', value: ['2026-03-15 14:05:33'] });
  assert.deepEqual(cellsPiece([{ col: 'ok', value: false }, { col: 'ok', value: true }]), { col: 'ok', op: 'in', value: [false, true] });
  assert.equal(cellsPiece([]), null);
});

test('a where splits into one piece per column, and a column\'s piece is put in or taken out', () => {
  const where = { all: [{ col: 'a', op: 'in', value: ['x'] }, { col: 'b', op: '>=', value: 1 }, { col: 'b', op: '<', value: 5 }] };
  const parts = partsOf(where);
  assert.deepEqual([...parts.keys()], ['a', 'b']);
  assert.deepEqual(parts.get('b'), { all: [{ col: 'b', op: '>=', value: 1 }, { col: 'b', op: '<', value: 5 }] });
  assert.deepEqual(partsOf({ col: 'a', op: 'is_blank' }).get('a'), { col: 'a', op: 'is_blank' });
  assert.equal(partsOf({ any: [{ col: 'a', op: '=', value: 1 }, { col: 'b', op: '=', value: 2 }] }), null);
  assert.equal(partsOf({ sql: '"a" > 1' }), null);
  assert.equal(columnsOf({ sql: 'x' }), null);
  assert.deepEqual([...columnsOf({ col: 'a', op: '>', value_col: 'b' })], ['a', 'b']);
  assert.deepEqual(whereWith(where, 'a', { col: 'a', op: 'in', value: ['y', 'z'] }),
    { all: [{ col: 'a', op: 'in', value: ['y', 'z'] }, { all: [{ col: 'b', op: '>=', value: 1 }, { col: 'b', op: '<', value: 5 }] }] });
  assert.deepEqual(whereWith(where, 'b', null), { col: 'a', op: 'in', value: ['x'] });
  assert.deepEqual(whereWith({ col: 'a', op: 'in', value: ['x'] }, 'c', { col: 'c', op: 'is_blank' }),
    { all: [{ col: 'a', op: 'in', value: ['x'] }, { col: 'c', op: 'is_blank' }] });
  assert.equal(whereWith({ col: 'a', op: 'in', value: ['x'] }, 'a', null), null);
});

const STEPS = [
  { id: 's1', op: 'rename', params: { map: { x: 'y' } } },
  { id: 's2', op: 'filter', params: { where: { col: 'Stadt', op: 'in', value: ['Köln'] }, mode: 'keep' } },
  { id: 's3', op: 'view', params: { type: 'chart', spec: {} } },
  { id: 's4', op: 'filter', params: { where: { all: [{ col: 'kg', op: 'between', value: [1, 2] }, { col: 'Stadt', op: 'not_in', value: ['Bonn'] }] }, mode: 'remove' } },
  { id: 's5', op: 'filter', enabled: false, params: { where: { col: 'kg', op: 'is_blank' }, mode: 'keep' } },
];
const COLUMNS = [{ name: 'Stadt', family: 'text' }, { name: 'kg', family: 'decimal' }, { name: 'Tag', family: 'date' }];

test('which node a column filter edits: the one whose rows are shown, else the one right after it', () => {
  assert.deepEqual(candidates(STEPS, 's1'), [0, 1]);
  assert.deepEqual(candidates(STEPS, null), [4], 'End: the last step');
  assert.deepEqual(candidates(STEPS, 'start'), [0]);
  assert.deepEqual(candidates([], null), []);
  assert.equal(inputAt(STEPS, 0), 'start');
  assert.equal(inputAt(STEPS, 3), 's3');

  const after = filterTarget(STEPS, 's1', 'Stadt', 'text');   // the node right after the selected one
  assert.equal(after.step.id, 's2');
  assert.equal(after.at, 's1');
  assert.deepEqual(after.model, { how: 'values', op: 'in', values: ['Köln'] });
  assert.equal(filterTarget(STEPS, 's2', 'Stadt', 'text').step.id, 's2', 'the selected node itself');
  assert.equal(filterTarget(STEPS, 's1', 'kg', 'decimal'), null);
  const both = filterTarget(STEPS, 's3', 'kg', 'decimal');   // a node of two columns: its kg part
  assert.equal(both.step.id, 's4');
  assert.deepEqual(both.model, { how: 'range', ranges: [{ lo: 1, hi: 2, hiOpen: false }], nulls: null });
  assert.equal(filterTarget(STEPS, 's4', 'kg', 'decimal').step.id, 's4', 'the selected node before the one after it');
  assert.equal(filterTarget(STEPS, null, 'kg', 'decimal'), null, 'a node that is off (s5, the last) is not edited');

  assert.deepEqual(filteredColumns(STEPS, 's1', COLUMNS), ['Stadt']);
  assert.deepEqual(filteredColumns(STEPS, 's3', COLUMNS), ['Stadt', 'kg']);
  assert.deepEqual(filteredColumns(STEPS, null, COLUMNS), []);
});

test('the bars of a header chart: neighbouring bars make one range; the rest bar is every other filled value', () => {
  const hist = [{ lo: 0, hi: 10, n: 4 }, { lo: 10, hi: 20, n: 6 }, { lo: 20, hi: 30, n: 1 }, { lo: 30, hi: 40, n: 2 }];
  assert.deepEqual(barsPiece('kg', 'decimal', hist, [1, 0]), { all: [{ col: 'kg', op: '>=', value: 0 }, { col: 'kg', op: '<', value: 20 }] });
  assert.deepEqual(barsPiece('kg', 'decimal', hist, [0, 3]), {
    any: [{ all: [{ col: 'kg', op: '>=', value: 0 }, { col: 'kg', op: '<', value: 10 }] }, { all: [{ col: 'kg', op: '>=', value: 30 }, { col: 'kg', op: '<', value: 40 }] }],
  });
  const days = [{ lo: '2026-03-02', hi: '2026-03-09', n: 3 }, { lo: '2026-03-09', hi: '2026-03-16', n: 5 }];
  assert.deepEqual(barsPiece('Tag', 'datetime', days, [1]), { all: [{ col: 'Tag', op: '>=', value: '2026-03-09' }, { col: 'Tag', op: '<', value: '2026-03-16' }] });
  const top = [{ value: 'Lyon', n: 9 }, { value: 'Nice', n: 5 }, { value: 'Brest', n: 2 }, { rest: true, n: 7 }];
  assert.deepEqual(barsPiece('ville', 'text', top, [0, 2]), { col: 'ville', op: 'in', value: ['Lyon', 'Brest'] });
  assert.deepEqual(barsPiece('ville', 'text', top, [3]), { col: 'ville', op: 'not_in', value: ['Lyon', 'Nice', 'Brest', null] });
  assert.deepEqual(barsPiece('ville', 'text', top, [1, 3]), { col: 'ville', op: 'not_in', value: ['Lyon', 'Brest', null] });
  assert.deepEqual(barsPiece('ok', 'bool', [{ value: true, n: 3 }, { value: false, n: 1 }], [1]), { col: 'ok', op: 'in', value: [false] });
  assert.equal(barsPiece('kg', 'decimal', hist, []), null);
});

test('picking bars: one, Cmd adds or takes out, Shift spans from the last one', () => {
  assert.deepEqual(rangeOfPick([2], 2, 5, 'one'), [5]);
  assert.deepEqual(rangeOfPick([2], 2, 5, 'toggle'), [2, 5]);
  assert.deepEqual(rangeOfPick([2, 5], 2, 5, 'toggle'), [2]);
  assert.deepEqual(rangeOfPick([2], 2, 5, 'span'), [2, 3, 4, 5]);
  assert.deepEqual(rangeOfPick([6], 6, 3, 'span'), [3, 4, 5, 6]);
  assert.deepEqual(rangeOfPick([], null, 3, 'span'), [3]);
  assert.deepEqual(runs([5, 1, 2, 3, 7, 8]), [[1, 3], [5, 5], [7, 8]]);
});

test('a histogram of the server: bars to ranges and back', () => {
  const bands = { kind: 'bands', bars: [{ lo: 0.1, hi: 0.2, n: 1 }, { lo: 0.2, hi: 0.30000000000000004, n: 2 }, { lo: 0.30000000000000004, hi: 0.4, n: 3 }] };
  assert.equal(tidy(0.30000000000000004), 0.3);
  assert.deepEqual(histRanges(bands, [1, 2]), [{ lo: 0.2, hi: 0.4, hiOpen: true }]);
  assert.deepEqual(barsIn(bands, [{ lo: 0.2, hi: 0.4, hiOpen: true }]), [1, 2]);
  assert.deepEqual(barsIn(bands, [{ lo: 0.25, hi: 0.3, hiOpen: false }]), [1, 2], 'a typed range marks every bar it touches');
  assert.deepEqual(barsIn(bands, [{ lo: null, hi: 0.2, hiOpen: true }]), [0]);
  const months = { kind: 'dates', grain: 'month', bars: [{ key: '2026-01-01', n: 4 }, { key: '2026-02-01', n: 1 }, { key: '2026-04-01', n: 2 }] };
  assert.deepEqual(histRanges(months, [0, 1]), [{ lo: '2026-01-01', hi: '2026-03-01', hiOpen: true }]);
  assert.deepEqual(histRanges(months, [0, 2]), [{ lo: '2026-01-01', hi: '2026-02-01', hiOpen: true }, { lo: '2026-04-01', hi: '2026-05-01', hiOpen: true }]);
  assert.deepEqual(barsIn(months, [{ lo: '2026-02-10', hi: '2026-04-01', hiOpen: false }]), [1, 2]);
  assert.deepEqual(barsIn(months, [{ lo: '2026-02-10 12:00:00', hi: null, hiOpen: false }]), [1, 2]);
});
