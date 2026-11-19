// The chart panel's form: the spec it becomes, the first chart of the selected columns, what a clicked mark
// stands for and the summarize table with the same grouping (app/static/js/views/chart/state.js).
// Run: .venv/lib/python3.12/site-packages/playwright/driver/node --test tests/verification/js/chart-state.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  AGGS, EMPTY, TYPES, dataPart, defaultTitle, firstChart, fitForm, kindOf, offered, pickOf, toSpec, toTsv, uses, withType, withX, yName,
} from '../../../app/static/js/views/chart/state.js';

const COLUMNS = [
  { name: 'carrier', family: 'text' }, { name: 'ship_date', family: 'date' }, { name: 'units', family: 'int' },
  { name: 'weight', family: 'decimal' }, { name: 'late', family: 'bool' }, { name: 'origin_dc', family: 'text' },
];
const form = (patch) => ({ ...EMPTY, ...patch });
const spec = (patch, filter) => toSpec(form(patch), 'n1', COLUMNS, filter);
const sum = (col) => ({ agg: 'sum', col });

test('the nine kinds of chart, and the seven things a Y can calculate', () => {
  assert.deepEqual(TYPES.map((type) => type.value), ['bar', 'stacked', 'line', 'area', 'scatter', 'hist', 'box', 'pie', 'heatmap']);
  assert.deepEqual(AGGS.map((agg) => agg.value), ['count', 'sum', 'avg', 'median', 'min', 'max', 'count_distinct']);
  assert.deepEqual(AGGS.map((agg) => agg.label), ['Count', 'Sum', 'Mean', 'Median', 'Min', 'Max', 'Count distinct']);
});

test('a form with nothing picked says what is missing, in a few words', () => {
  assert.deepEqual(toSpec(EMPTY, null, COLUMNS), { spec: null, missing: 'No table' });
  assert.deepEqual(toSpec(EMPTY, 'n1', []), { spec: null, missing: 'No table' });
  assert.equal(spec({}).missing, 'Pick X');
  assert.equal(spec({ x: 'carrier', ys: [sum(null)] }).missing, 'Pick Y');
  assert.equal(spec({ x: 'carrier', ys: [sum('carrier')] }).missing, 'Y must be a number');
  assert.equal(spec({ type: 'heatmap', x: 'carrier' }).missing, 'Pick Split');
  assert.equal(spec({ type: 'scatter', x: 'carrier' }).missing, 'X must be a number');
  assert.equal(spec({ type: 'scatter', x: 'units' }).missing, 'Pick Y');
  assert.equal(spec({ type: 'box' }).missing, 'Pick Y');
});

test('a bar of rows by a column is the smallest spec', () => {
  const made = spec({ x: 'carrier' });
  assert.equal(made.missing, null);
  assert.deepEqual(dataPart(made.spec), {
    plain: true, node: 'n1', type: 'bar', x: { col: 'carrier' }, measures: [{ kind: 'agg', agg: 'count', name: 'Rows' }],
  });
  assert.equal(made.spec.title, 'Rows by carrier');
});

test('every choice of the form lands in the spec', () => {
  const made = spec({
    type: 'stacked', x: 'ship_date', grain: 'week', ys: [{ agg: 'median', col: 'weight' }], split: 'carrier', sort: 'label', top: 5.9, other: false,
    format: 'currency', horizontal: true, values: true, zero: false, title: ' Typed ',
  }).spec;
  assert.deepEqual(made, {
    plain: true, node: 'n1', type: 'stacked', x: { col: 'ship_date', grain: 'week' },
    measures: [{ kind: 'agg', agg: 'median', col: 'weight', name: 'Median weight' }], series: { col: 'carrier' },
    sort: 'label', top: 5, other: false, format: 'currency', horizontal: true, values: true, zero: false, title: 'Typed',
  });
  assert.deepEqual(Object.keys(dataPart(made)).sort(), ['format', 'measures', 'node', 'other', 'plain', 'series', 'sort', 'top', 'type', 'x']);
});

test('the filter of the grid goes into the spec, and into the key of the request', () => {
  const where = { col: 'late', op: '=', value: true };
  const made = spec({ x: 'carrier' }, where).spec;
  assert.deepEqual(made.filter, where);
  assert.deepEqual(dataPart(made).filter, where);
  assert.equal('filter' in spec({ x: 'carrier' }, null).spec, false);
});

test('how a chart is drawn, and the selected mark, are not part of the request', () => {
  const made = { ...spec({ x: 'carrier', horizontal: true, values: true, zero: false, title: 'T' }).spec, selected: { x: 0, s: null } };
  assert.deepEqual(dataPart(made), { plain: true, node: 'n1', type: 'bar', x: { col: 'carrier' }, measures: [{ kind: 'agg', agg: 'count', name: 'Rows' }] });
});

test('several Ys go side by side; with a split only the first is used', () => {
  const ys = [sum('units'), { agg: 'avg', col: 'weight' }, { agg: 'count_distinct', col: 'carrier' }];
  assert.deepEqual(spec({ x: 'carrier', ys }).spec.measures.map((measure) => measure.name), ['Sum units', 'Mean weight', 'Count distinct carrier']);
  const split = spec({ x: 'carrier', ys, split: 'origin_dc' }).spec;
  assert.deepEqual([split.measures.length, split.series, split.title], [1, { col: 'origin_dc' }, 'Sum units by carrier and origin_dc']);
  assert.equal(spec({ type: 'pie', x: 'carrier', ys, split: 'origin_dc' }).spec.series, undefined);
});

test('bands along a number, bars of a histogram, the two columns of a scatter, a box with or without groups', () => {
  assert.deepEqual(spec({ x: 'weight', step: 5 }).spec.x, { col: 'weight', step: 5 });
  assert.deepEqual(spec({ x: 'weight' }).spec.x, { col: 'weight' });
  const hist = spec({ type: 'hist', x: 'weight', bins: 12.7, step: 5 }).spec;
  assert.deepEqual(dataPart(hist), { plain: true, node: 'n1', type: 'hist', x: { col: 'weight' }, bins: 12 });
  assert.equal(hist.title, 'Rows by weight');
  const dots = spec({ type: 'scatter', x: 'weight', ys: [sum('units')], split: 'carrier' }).spec;
  assert.deepEqual(dataPart(dots), { plain: true, node: 'n1', type: 'scatter', x: { col: 'weight' }, y: { col: 'units' }, series: { col: 'carrier' } });
  assert.equal(dots.title, 'units by weight');
  assert.deepEqual(dataPart(spec({ type: 'box', ys: [sum('weight')] }).spec), { plain: true, node: 'n1', type: 'box', y: { col: 'weight' } });
  assert.deepEqual(spec({ type: 'box', x: 'carrier', ys: [sum('weight')] }).spec.x, { col: 'carrier' });
});

test('names and titles', () => {
  assert.equal(yName({ agg: 'count', col: null }), 'Rows');
  assert.equal(yName({ agg: 'min', col: 'weight' }), 'Min weight');
  assert.equal(defaultTitle(form({ x: 'carrier', ys: [sum('units'), sum('weight')] })), 'Sum units, Sum weight by carrier');
  assert.equal(defaultTitle(form({})), '');
  assert.equal(kindOf('decimal'), 'number');
  assert.equal(kindOf('datetime'), 'date');
  assert.equal(kindOf('bool'), 'text');
  assert.equal(uses('heatmap').splitNeeded, true);
});

test('a change of type or of X keeps what still fits', () => {
  const bar = form({ x: 'weight', ys: [sum('units'), sum('weight')], split: null });
  assert.deepEqual(withType(bar, 'pie').ys, [sum('units')]);
  assert.deepEqual(withType(bar, 'scatter').ys, [sum('units')]);
  assert.equal(withType(form({ x: 'carrier', split: 'origin_dc' }), 'pie').split, null);
  assert.equal(withX(form({ split: 'carrier' }), 'carrier').split, null);
  assert.equal(fitForm(withType(form({ x: 'carrier' }), 'hist'), COLUMNS).x, null);
});

test('columns the table no longer has are taken out of the form', () => {
  const fitted = fitForm(form({ x: 'gone', split: 'carrier', ys: [sum('gone'), { agg: 'count_distinct', col: 'carrier' }, sum('carrier')] }), COLUMNS);
  assert.deepEqual([fitted.x, fitted.split, fitted.ys.map((y) => y.col)], [null, 'carrier', [null, 'carrier', null]]);
});

test('the first chart is drawn from the columns selected in the grid', () => {
  const first = (...names) => { const made = firstChart(names, COLUMNS); return made && [made.type, made.x, made.ys, made.split, made.auto]; };
  assert.deepEqual(first('carrier', 'units'), ['bar', 'carrier', [sum('units')], null, true]);
  assert.deepEqual(first('units', 'carrier'), ['bar', 'carrier', [sum('units')], null, true]);
  assert.deepEqual(first('ship_date', 'units'), ['line', 'ship_date', [sum('units')], null, true]);
  assert.deepEqual(first('units', 'weight'), ['scatter', 'units', [sum('weight')], null, true]);
  assert.deepEqual(first('weight'), ['hist', 'weight', [{ agg: 'count', col: null }], null, true]);
  assert.deepEqual(first('carrier'), ['bar', 'carrier', [{ agg: 'count', col: null }], null, true]);
  assert.deepEqual(first('ship_date'), ['line', 'ship_date', [{ agg: 'count', col: null }], null, true]);
  assert.deepEqual(first('carrier', 'origin_dc'), ['bar', 'carrier', [{ agg: 'count', col: null }], 'origin_dc', true]);
  assert.deepEqual(first('carrier', 'units', 'weight'), ['bar', 'carrier', [sum('units'), sum('weight')], null, true]);
  assert.equal(first(), null);
  assert.equal(first('gone'), null);
  for (const names of [['carrier', 'units'], ['ship_date', 'units'], ['units', 'weight'], ['weight'], ['carrier']]) {
    assert.equal(toSpec(firstChart(names, COLUMNS), 'n1', COLUMNS).missing, null, names.join());
  }
});

test('the selected columns are offered first', () => {
  assert.deepEqual(offered(COLUMNS, ['weight', 'carrier']).map((column) => column.name), ['carrier', 'weight', 'ship_date', 'units', 'late', 'origin_dc']);
  assert.deepEqual(offered(COLUMNS, []), COLUMNS);
});

const GRID = {
  x_title: 'carrier', split_title: 'origin_dc',
  cats: [{ key: 'DHL', label: 'DHL' }, { key: null, label: '(blank)' }, { key: null, label: 'Other', other: true }],
  series: [{ name: 'East', key: 'East', values: [1, 2, 3] }, { name: 'Other', other: true, values: [4, 5, 6] }],
};

test('a clicked bar stands for the rows of its value; a blank one for the blank rows; Other for none', () => {
  const bar = spec({ x: 'carrier' }).spec;
  assert.deepEqual(pickOf(bar, GRID, { x: 0, s: null }), { label: 'carrier: DHL', filter: { col: 'carrier', op: '=', value: 'DHL' } });
  assert.deepEqual(pickOf(bar, GRID, { x: 1, s: null }), { label: 'carrier: (blank)', filter: { col: 'carrier', op: 'is_blank' } });
  assert.deepEqual(pickOf(bar, GRID, { x: 2, s: null }), { label: 'carrier: Other', filter: null });
  assert.equal(pickOf(bar, GRID, { x: 9, s: null }), null);
  assert.equal(pickOf(bar, GRID, null), null);
});

test('a clicked piece of a split bar stands for both values', () => {
  const split = spec({ type: 'stacked', x: 'carrier', split: 'origin_dc' }).spec;
  assert.deepEqual(pickOf(split, GRID, { x: 0, s: 0 }), {
    label: 'carrier: DHL, origin_dc: East',
    filter: { all: [{ col: 'carrier', op: '=', value: 'DHL' }, { col: 'origin_dc', op: '=', value: 'East' }] },
  });
  assert.deepEqual(pickOf(split, GRID, { x: 0, s: 1 }), { label: 'carrier: DHL, origin_dc: Other', filter: null });
  assert.deepEqual(pickOf(split, GRID, { x: 0, s: null }).filter, { col: 'carrier', op: '=', value: 'DHL' });
});

test('a clicked period is the days from its first to before the next one, also across new year', () => {
  const period = (grain, key) => pickOf(spec({ type: 'line', x: 'ship_date', grain }).spec, { x_title: 'd', cats: [{ key, label: 'p' }], series: [] }, { x: 0, s: null }).filter;
  const days = (from, to) => ({ all: [{ col: 'ship_date', op: '>=', value: from }, { col: 'ship_date', op: '<', value: to }] });
  assert.deepEqual(period('day', '2026-02-28'), days('2026-02-28', '2026-03-01'));
  assert.deepEqual(period('week', '2025-12-29'), days('2025-12-29', '2026-01-05'));
  assert.deepEqual(period('month', '2025-12-01'), days('2025-12-01', '2026-01-01'));
  assert.deepEqual(period('quarter', '2025-10-01'), days('2025-10-01', '2026-01-01'));
  assert.deepEqual(period('year', '2024-01-01'), days('2024-01-01', '2025-01-01'));
  assert.deepEqual(period('month', '2024-02-01T00:00:00'), days('2024-02-01', '2024-03-01'));
});

test('a clicked band, bar of a histogram, point and box', () => {
  const band = pickOf(spec({ x: 'weight', step: 5 }).spec, { x_title: 'weight', cats: [{ key: 10, label: '10 to 15' }], series: [] }, { x: 0, s: null });
  assert.deepEqual(band.filter, { all: [{ col: 'weight', op: '>=', value: 10 }, { col: 'weight', op: '<', value: 15 }] });
  const hist = pickOf(spec({ type: 'hist', x: 'weight' }).spec, { x_label: 'weight', bins: [{ lo: 0, hi: 2.5, n: 4 }] }, { bin: 0 });
  assert.deepEqual(hist, { label: 'weight: 0 to 2.5', filter: { all: [{ col: 'weight', op: '>=', value: 0 }, { col: 'weight', op: '<', value: 2.5 }] } });
  const dots = spec({ type: 'scatter', x: 'weight', ys: [sum('units')] }).spec;
  assert.deepEqual(pickOf(dots, { x_label: 'weight', y_label: 'units', points: [[1.5, 2, null]] }, { point: [1.5, 2] }), {
    label: 'weight: 1.5, units: 2', filter: { all: [{ col: 'weight', op: '=', value: 1.5 }, { col: 'units', op: '=', value: 2 }] },
  });
  const box = spec({ type: 'box', x: 'carrier', ys: [sum('weight')] }).spec;
  assert.deepEqual(pickOf(box, GRID, { x: 0, s: null }).filter, { col: 'carrier', op: '=', value: 'DHL' });
  assert.equal(pickOf(spec({ type: 'box', ys: [sum('weight')] }).spec, { cats: [{ key: null, label: 'weight' }] }, { x: 0, s: null }), null);
});

test('the grid as text for the clipboard', () => {
  assert.equal(toTsv({ columns: [{ name: 'a' }, { name: 'b' }], rows: [['x\ty', 1.5], [null, 2]] }), 'a\tb\nx y\t1.5\n\t2');
});
