// The pure rules of the newer field kinds: columns by type, if / else, the numbers of a summary, join settings,
// typed rows; and of a chart's selection of several marks. Expected values are written out by hand.
import test from 'node:test';
import assert from 'node:assert/strict';

import {
  KIND_SETS, aggNeeds, aggPart, aggRowOf, filledCases, filledResult, joinParams, jsonFields, kindSetOf, kindSetsFor, moveAgg, parseList,
  readResult, rowsValue, upgradeIfElse, writeResult,
} from '../../../app/static/js/views/data/form-logic.js';
import { describeFilter, missingField, toBuilder } from '../../../app/static/js/views/data/panel-logic.js';
import { joinBody, pivotForm, pivotPlan, summaryPlan, swapJoin } from '../../../app/static/js/views/data/sheets.js';
import { picksOf, togglePick } from '../../../app/static/js/views/chart/state.js';
import { plainOption } from '../../../app/static/js/charts/plain.js';

const NUMBERS = [
  { value: 'count', label: 'Count' },
  { value: 'sum', label: 'Total', families: ['int', 'decimal'] },
  { value: 'pct', label: 'Percent below', families: ['int', 'decimal'], fields: [{ name: 'p', kind: 'number', label: 'Percent' }] },
  { value: 'wavg', label: 'Weighted average', families: ['int', 'decimal'], fields: [{ name: 'weight', kind: 'col', label: 'Weight', families: ['int', 'decimal'] }] },
  { value: 'list', label: 'List of values', fields: [{ name: 'sep', kind: 'text', label: 'Between', default: ', ' }] },
  { value: 'share', label: '% of rows where' },
];

test('a column picker offers all number, text and date columns, as far as the field takes them', () => {
  assert.deepEqual(KIND_SETS.map((set) => set.label), ['All number columns', 'All text columns', 'All date columns']);
  assert.deepEqual(kindSetsFor({}).map((set) => set.key), ['number', 'text', 'date']);
  assert.deepEqual(kindSetsFor({ families: ['text'] }).map((set) => set.key), ['text']);
  assert.deepEqual(kindSetsFor({ families: ['int', 'decimal'] }).map((set) => set.key), ['number']);
  assert.deepEqual(kindSetsFor({ families: ['date', 'datetime'] }).map((set) => set.key), ['date']);
  assert.equal(kindSetOf({ families: ['decimal', 'int'] }), 'number');
  assert.equal(kindSetOf({ families: ['text'] }), 'text');
  assert.equal(kindSetOf(['a', 'b']), null);
  assert.equal(kindSetOf(undefined), null);
  const entry = { fields: [{ name: 'cols', kind: 'cols', label: 'Columns' }] };
  assert.equal(missingField(entry, { cols: { families: ['int', 'decimal'] } }), null);
  assert.equal(missingField(entry, { cols: [] }).name, 'cols');
  assert.equal(missingField(entry, { cols: { families: [] } }).name, 'cols');
});

test('an older if / else step becomes a list of cases; results are a value, a column or a formula', () => {
  const old = { name: 'size', where1: { col: 'w', op: '>', value: 50 }, then1: 'heavy', where2: { col: 'w', op: '>', value: 10 }, then2: 'mid', otherwise: 'light' };
  assert.deepEqual(upgradeIfElse(old), {
    name: 'size', otherwise: 'light',
    cases: [{ where: { col: 'w', op: '>', value: 50 }, then: 'heavy' }, { where: { col: 'w', op: '>', value: 10 }, then: 'mid' }],
  });
  const listed = { name: 'x', cases: [] };
  assert.equal(upgradeIfElse(listed), listed);
  assert.deepEqual(upgradeIfElse({ name: 'x' }), { name: 'x' });

  assert.deepEqual(readResult('heavy'), { mode: 'value', text: 'heavy' });
  assert.deepEqual(readResult(12.5), { mode: 'value', text: '12.5' });
  assert.deepEqual(readResult(true), { mode: 'value', text: 'true' });
  assert.deepEqual(readResult(null), { mode: 'value', text: '' });
  assert.deepEqual(readResult({ col: 'carrier' }), { mode: 'col', text: 'carrier' });
  assert.deepEqual(readResult({ expr: 'a * 2' }), { mode: 'expr', text: 'a * 2' });
  assert.equal(writeResult('value', '12.5'), 12.5);
  assert.equal(writeResult('value', '-3'), -3);
  assert.equal(writeResult('value', 'heavy'), 'heavy');
  assert.equal(writeResult('value', '1e'), '1e');
  assert.equal(writeResult('value', ''), null);
  assert.deepEqual(writeResult('col', 'carrier'), { col: 'carrier' });
  assert.deepEqual(writeResult('expr', 'a * 2'), { expr: 'a * 2' });

  assert.equal(filledResult(null), true);          // blank is a result
  assert.equal(filledResult({ col: '' }), false);
  assert.equal(filledResult({ expr: '  ' }), false);
  assert.equal(filledResult({ col: 'a' }), true);
  assert.equal(filledCases([{ where: { col: 'a', op: '=', value: 1 }, then: 'x' }]), true);
  assert.equal(filledCases([{ where: null, then: 'x' }]), false);
  assert.equal(filledCases([{ where: { col: 'a', op: '=', value: 1 }, then: { col: '' } }]), false);
  assert.equal(filledCases([]), false);
  const entry = { fields: [{ name: 'cases', kind: 'cases', label: 'Conditions' }, { name: 'otherwise', kind: 'result', label: 'Otherwise', optional: true }] };
  assert.equal(missingField(entry, { cases: [{ where: { col: 'a', op: '=', value: 1 }, then: null }] }), null);
  assert.equal(missingField(entry, { cases: [{ where: { col: 'a', op: '=', value: 1 }, then: null }], otherwise: { col: '' } }).name, 'otherwise');
});

test('a number of a summary carries what its calculation asks for', () => {
  assert.deepEqual(aggNeeds('count', NUMBERS), { column: false, numbers: false, where: false, fields: [] });
  assert.deepEqual(aggNeeds('share', NUMBERS), { column: false, numbers: false, where: true, fields: [] });
  assert.equal(aggNeeds('sum', NUMBERS).numbers, true);
  assert.equal(aggNeeds('list', NUMBERS).numbers, false);
  assert.deepEqual(aggNeeds('pct', NUMBERS).fields.map((field) => field.name), ['p']);

  assert.deepEqual(aggPart({ agg: 'count', col: null }, NUMBERS), { agg: 'count' });
  assert.equal(aggPart({ agg: 'sum', col: null }, NUMBERS), null);
  assert.equal(aggPart({ agg: 'pct', col: 'w' }, NUMBERS), null, 'the percent is still to be typed');
  assert.deepEqual(aggPart({ agg: 'pct', col: 'w', p: 90, name: ' p90 ' }, NUMBERS), { name: 'p90', agg: 'pct', col: 'w', p: 90 });
  assert.equal(aggPart({ agg: 'wavg', col: 'w' }, NUMBERS), null);
  assert.deepEqual(aggPart({ agg: 'wavg', col: 'w', weight: 'units' }, NUMBERS), { agg: 'wavg', col: 'w', weight: 'units' });
  assert.deepEqual(aggPart({ agg: 'list', col: 'c' }, NUMBERS), { agg: 'list', col: 'c', sep: ', ' });
  assert.deepEqual(aggPart({ agg: 'list', col: 'c', sep: ' / ' }, NUMBERS), { agg: 'list', col: 'c', sep: ' / ' });
  const where = { col: 'status', op: '=', value: 'Delivered' };
  assert.deepEqual(aggPart({ agg: 'count', filtered: true, where }, NUMBERS), { agg: 'count', where });
  assert.equal(aggPart({ agg: 'count', filtered: true, where: null }, NUMBERS), null);
  assert.deepEqual(aggPart({ agg: 'share', where }, NUMBERS), { kind: 'share', where });

  assert.deepEqual(aggRowOf({ name: 'p90', agg: 'pct', col: 'w', p: 90 }), { agg: 'pct', col: 'w', where: null, filtered: false, name: 'p90', p: 90 });
  assert.deepEqual(aggRowOf({ kind: 'share', where }), { agg: 'share', col: null, where, filtered: true, name: '' });

  const isNumber = (name) => name === 'w';
  assert.deepEqual(moveAgg({ agg: 'pct', col: 'w', p: 90, name: '' }, 'wavg', NUMBERS, isNumber), { agg: 'wavg', col: 'w', name: '', filtered: false });
  assert.deepEqual(moveAgg({ agg: 'list', col: 'c', sep: '; ' }, 'sum', NUMBERS, isNumber), { agg: 'sum', col: null, filtered: false });
  assert.deepEqual(moveAgg({ agg: 'sum', col: 'w' }, 'list', NUMBERS, isNumber), { agg: 'list', col: 'w', filtered: false, sep: ', ' });
  assert.equal(moveAgg({ agg: 'sum', col: 'w' }, 'count', NUMBERS, isNumber).col, null);

  // the sheet's plan keeps the extras and what a summary holds besides its numbers
  const plan = summaryPlan({ by: [{ col: 'carrier' }], aggs: [{ agg: 'pct', col: 'w', p: 90, where: null }], each: ['sum'], each_of: 'numbers', each_cols: null, subtotals: true, gaps: false });
  assert.deepEqual(plan.params, { by: [{ col: 'carrier' }], aggs: [{ agg: 'pct', col: 'w', p: 90 }], each: ['sum'], each_of: 'numbers', each_cols: null, subtotals: true, gaps: false });
  assert.equal(summaryPlan({ by: [], aggs: [], each: ['sum'] }).problem, null);
  assert.equal(summaryPlan({ by: [], aggs: [] }).problem, 'Required: Aggregation');
});

test('a join: every combination needs no keys, a pair carries how it is compared, one match and a prefix', () => {
  const pairs = [{ left: 'a', right: 'b', op: '=' }, { left: 'day', right: 'date', op: 'nearest_before' }];
  assert.deepEqual(joinParams({ pairs, how: 'left', match: 'exact', one: 'first', prefix: 'x_' }), {
    on: [{ left: 'a', right: 'b' }, { left: 'day', right: 'date', op: 'nearest_before' }], how: 'left', match: 'exact', take: null, one: 'first', prefix: 'x_',
  });
  assert.equal(joinParams({ pairs: [], how: 'left' }), null);
  assert.equal(joinParams({ pairs: [{ left: 'a', right: null }], how: 'left' }), null);
  assert.deepEqual(joinParams({ pairs: [], how: 'cross' }), { on: [], how: 'cross', match: 'exact', take: null, one: 'all', prefix: null });
  assert.equal(joinParams({ pairs: [{ left: 'a', right: 'b' }], how: 'left_match', take: ['c'] }).take, null);

  assert.deepEqual(joinBody({ left: { table: 'n1', at: 's2' }, right: 'n2', pairs: [{ left: 'a', right: 'b', op: '<=' }], one: 'last', prefix: 'p_' }), {
    left: { table: 'n1', at: 's2' }, right: 'n2', on: [{ left: 'a', right: 'b', op: '<=' }], how: 'left', match: 'exact', take: null, one: 'last', prefix: 'p_',
  });
  assert.deepEqual(joinBody({ left: 'n1', right: 'n2', pairs: [], how: 'cross' }), { left: 'n1', right: 'n2', on: [], how: 'cross', match: 'exact', take: null });
  assert.deepEqual(joinBody({ left: 'n1', right: 'n2', pairs: [{ left: 'a', right: 'b' }] }), { left: 'n1', right: 'n2', on: [{ left: 'a', right: 'b' }], how: 'left', match: 'exact', take: null });
  assert.deepEqual(swapJoin({ left: 'n1', right: 'n2', pairs: [{ left: 'a', right: 'b', op: '<' }, { left: 'c', right: 'd' }], take: ['x'] }).pairs,
    [{ left: 'b', right: 'a', op: '>' }, { left: 'd', right: 'c' }]);
});

test('typed rows, lists, JSON paths, a pivot with only some values, a column compared with a column', () => {
  assert.deepEqual(rowsValue([['bolt', '12'], ['', ''], ['nut', '']]), [['bolt', '12'], ['nut', null]]);
  assert.deepEqual(rowsValue([['', '']]), []);
  assert.deepEqual(parseList(' a, b ,, c '), ['a', 'b', 'c']);
  assert.deepEqual(jsonFields({ 'dims.w': ' width ', 'parts[1]': '' }), { 'dims.w': 'width', 'parts[1]': '' });
  const params = { rows: [{ col: 'carrier' }], columns: { col: 'level' }, value: { agg: 'count' }, only: ['Ground', 'Express'] };
  assert.deepEqual(pivotForm(params).only, ['Ground', 'Express']);
  assert.deepEqual(pivotPlan(pivotForm(params)).params.only, ['Ground', 'Express']);
  assert.equal('only' in pivotPlan(pivotForm({ ...params, only: null })).params, false);
  const pair = { col: 'due', op: '<', value_col: 'day' };
  assert.deepEqual(toBuilder(pair), { join: 'all', items: [{ col: 'due', op: '<', value: null, other: 'day' }] });
  assert.equal(describeFilter(pair), 'due < day');
});

test('a chart takes several selected marks: Shift / Cmd+click adds one, a plain click starts over', () => {
  const a = { x: 0, s: null }, b = { x: 1, s: null };
  assert.deepEqual(togglePick([], a), [a]);
  assert.deepEqual(togglePick([a], a), []);                 // a second plain click lets go
  assert.deepEqual(togglePick([a], b), [b]);                // a plain click on another mark selects it alone
  assert.deepEqual(togglePick([a], b, true), [a, b]);
  assert.deepEqual(togglePick([a, b], a, true), [b]);
  assert.deepEqual(togglePick([a, b], a), [a]);

  const spec = { type: 'bar', x: { col: 'carrier' } };
  const data = { x_title: 'carrier', cats: [{ key: 'DHL', label: 'DHL' }, { key: 'UPS', label: 'UPS' }, { key: null, label: 'Other', other: true }], series: [] };
  assert.deepEqual(picksOf(spec, data, [a]), { label: 'carrier: DHL', filter: { col: 'carrier', op: '=', value: 'DHL' } });
  assert.deepEqual(picksOf(spec, data, [a, b]), {
    label: '2 selected', filter: { any: [{ col: 'carrier', op: '=', value: 'DHL' }, { col: 'carrier', op: '=', value: 'UPS' }] },
  });
  assert.deepEqual(picksOf(spec, data, [a, { x: 2, s: null }]), { label: '2 selected', filter: null });   // "Other" stands for no rows that can be named
  assert.equal(picksOf(spec, data, []), null);

  const tokens = { series: ['#111', '#222'], deemph: '#999', ink: '#000', ink2: '#333', muted: '#666', line: '#ddd', axis: '#aaa', surface: '#fff', surface2: '#eee', font: 'sans' };
  const grid = { plain: true, format: 'number', x_title: 'carrier', cats: [{ label: 'DHL' }, { label: 'UPS' }, { label: 'FedEx' }], series: [{ name: 'Rows', values: [3, 2, 1] }] };
  const faint = (selected) => plainOption({ type: 'bar', plain: true, selected }, grid, tokens).series[0].data.map((item) => Boolean(item.itemStyle));
  assert.deepEqual(faint(null), [false, false, false]);
  assert.deepEqual(faint(a), [false, true, true]);
  assert.deepEqual(faint([a, b]), [false, false, true]);
  assert.deepEqual(faint([]), [false, false, false]);

  // a line over dates: the first and the last label start and end at the plot's edges instead of hanging over them
  const line = plainOption({ type: 'line', plain: true }, grid, tokens);
  assert.equal(line.xAxis.axisLabel.alignMinLabel, 'left');
  assert.equal(line.xAxis.axisLabel.alignMaxLabel, 'right');
  assert.equal(line.xAxis.boundaryGap, false);
});
