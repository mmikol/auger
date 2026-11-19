// The pure rules of the display boards (app/static/js/views/data/board-logic.js).
// Run: .venv/lib/python3.12/site-packages/playwright/driver/node --test tests/verification/js/data-board-logic.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  anyOf, barsFilter, heatOf, histBars, mergeMap, mergeable, nextSort, pivotCellFilter, pivotHeaders, pivotRequest, pivotSorted, pivotSummary,
  tableCellsFilter, toCsv, toTsv,
} from '../../../app/static/js/views/data/board-logic.js';

const values = {
  col: 'carrier', family: 'text', kind: 'values', n: 90, blank: 4,
  bars: [
    { key: 'Summit', label: 'Summit', n: 50, filter: { col: 'carrier', op: '=', value: 'Summit' } },
    { key: 'summit', label: 'summit', n: 30, filter: { col: 'carrier', op: '=', value: 'summit' } },
    { key: null, label: 'Other', other: true, values: 3, n: 10, filter: { all: [{ col: 'carrier', op: 'not_in', value: ['Summit', 'summit'] }, { col: 'carrier', op: 'not_blank' }] } },
  ],
};
const band = (lo, hi, n) => ({ label: `${lo} to ${hi}`, lo, hi, n, filter: { all: [{ col: 'weight', op: '>=', value: lo }, { col: 'weight', op: '<', value: hi }] } });
const bands = { col: 'weight', family: 'decimal', kind: 'bands', n: 60, blank: 0, bars: [band(0, 10, 40), band(10, 20, 15), band(20, 30, 5)] };

test('the blank rows of a histogram are a bar of their own, last', () => {
  assert.deepEqual(histBars(null), []);
  assert.deepEqual(histBars(bands).map((bar) => bar.label), ['0 to 10', '10 to 20', '20 to 30']);
  const bars = histBars(values);
  assert.deepEqual(bars.map((bar) => [bar.label, bar.n]), [['Summit', 50], ['summit', 30], ['Other', 10], ['Blank', 4]]);
  assert.deepEqual(bars[3].filter, { col: 'carrier', op: 'is_blank' });
});

test('the selected bars become one filter', () => {
  const [a, b, other, none] = histBars(values);
  assert.equal(barsFilter(values, []), null);
  assert.deepEqual(barsFilter(values, [a]), { col: 'carrier', op: '=', value: 'Summit' });
  assert.deepEqual(barsFilter(values, [none]), { col: 'carrier', op: 'is_blank' });
  assert.deepEqual(barsFilter(values, [a, b]), { col: 'carrier', op: 'in', value: ['Summit', 'summit'] });
  assert.deepEqual(barsFilter(values, [a, none]), { col: 'carrier', op: 'in', value: ['Summit', null] });
  assert.deepEqual(barsFilter(values, [a, other]), { any: [a.filter, other.filter] });
  const [low, mid] = histBars(bands);
  assert.deepEqual(barsFilter(bands, [low]), low.filter);
  assert.deepEqual(barsFilter(bands, [low, mid]), { any: [low.filter, mid.filter] });
  assert.deepEqual(anyOf([low.filter]), low.filter);
});

test('two or more plain values of a text column can be merged into one', () => {
  const [a, b, other, none] = histBars(values);
  assert.equal(mergeable(values, [a]), false);
  assert.equal(mergeable(values, [a, b]), true);
  assert.equal(mergeable(values, [a, other]), false);
  assert.equal(mergeable(values, [a, none]), false);
  assert.equal(mergeable(bands, histBars(bands)), false);
  assert.equal(mergeable({ ...values, family: 'int' }, [a, b]), false);
  assert.deepEqual(mergeMap([a, b], 'Summit'), { summit: 'Summit' });
  assert.deepEqual(mergeMap([a, b], 'Summit Parcel'), { Summit: 'Summit Parcel', summit: 'Summit Parcel' });
});

test('picked cells of a table board: one of the picked values in each column', () => {
  assert.equal(tableCellsFilter([]), null);
  assert.deepEqual(tableCellsFilter([{ col: 'a', value: 1 }]), { col: 'a', op: '=', value: 1 });
  assert.deepEqual(tableCellsFilter([{ col: 'a', value: '' }]), { col: 'a', op: 'is_blank' });
  assert.deepEqual(tableCellsFilter([{ col: 'a', value: 1 }, { col: 'a', value: null }, { col: 'b', value: 'x' }]),
    { all: [{ col: 'a', op: 'in', value: [1, null] }, { col: 'b', op: '=', value: 'x' }] });
});

const pivot = {
  columns: ['carrier', 'Express - Rows', 'Ground - Rows', 'Total - Rows'].map((name) => ({ name })),
  rows: [['r1', 'BlueLine', 10, 30, 40], ['r2', null, 5, 1, 6], ['r3', 'Summit', 20, null, 20], ['total', 'Total', 35, 31, 66]],
  fields: [
    { name: 'carrier', role: 'row', dim: { col: 'carrier' } },
    { role: 'value', name: 'Express - Rows', value: 'Rows', across: 'Express' },
    { role: 'value', name: 'Ground - Rows', value: 'Rows', across: 'Ground' },
    { role: 'value', name: 'Total - Rows', value: 'Rows', total: true },
  ],
  across: { dim: { col: 'service', grain: 'month' }, keys: ['2026-01-01', 'Ground'], labels: ['Express', 'Ground'] },
};
const group = {
  columns: [{ name: 'carrier' }, { name: 'Rows' }, { name: 'Total units' }],
  rows: [['r1', 'BlueLine', 10, 7], ['r2', 'Summit', 20, 3]],
  fields: [{ name: 'carrier', role: 'row', dim: { col: 'carrier' } }, { role: 'value', name: 'Rows', value: 'Rows' }, { role: 'value', name: 'Total units', value: 'Total units' }],
  across: null,
};

test('what a pivot board asks for leaves out the page\'s own keys and the numbers not filled in yet', () => {
  assert.deepEqual(pivotRequest({ rows: [{ col: 'a' }, { col: null }], across: null, values: [{ agg: 'count', col: null }, { agg: 'sum', col: null }, { agg: 'avg', col: 'w' }], heat: true, sort: { name: 'x', dir: 'asc' }, grain: 'month' }),
    { rows: [{ col: 'a' }], across: null, values: [{ agg: 'count' }, { agg: 'avg', col: 'w' }], show: 'value', total_row: false, total_col: false });
  assert.deepEqual(pivotRequest({ across: { col: 'day', grain: 'week' }, show: 'row', total_row: true, total_col: true }),
    { rows: [], across: { col: 'day', grain: 'week' }, values: [], show: 'row', total_row: true, total_col: true });
  assert.equal(pivotSummary({ rows: [{ col: 'carrier' }, { col: 'mode' }], across: { col: 'day' } }), 'carrier, mode × day');
  assert.equal(pivotSummary({}), '');
});

test('the columns of a pivot are named by what goes across, with the number when there are several', () => {
  assert.deepEqual(pivotHeaders(pivot).map((header) => header.label), ['carrier', 'Express', 'Ground', 'Total']);
  assert.deepEqual(pivotHeaders(pivot).map((header) => header.total), [false, false, false, true]);
  assert.deepEqual(pivotHeaders(group).map((header) => [header.label, header.role]), [['carrier', 'row'], ['Rows', 'value'], ['Total units', 'value']]);
  const two = { ...pivot, fields: [...pivot.fields, { role: 'value', name: 'Express - Total units', value: 'Total units', across: 'Express' }] };
  assert.deepEqual(pivotHeaders(two).map((header) => header.label), ['carrier', 'Express · Rows', 'Ground · Rows', 'Total · Rows', 'Express · Total units']);
});

test('a cell of a pivot is the rows of its row and its column', () => {
  const row = { col: 'carrier', op: '=', value: 'BlueLine' };
  assert.deepEqual(pivotCellFilter(pivot, pivot.rows[0], 1), { all: [row, { col: 'service', grain: 'month', op: '=', value: '2026-01-01' }] });
  assert.deepEqual(pivotCellFilter(pivot, pivot.rows[0], 0), row);                       // the row's name: the whole row
  assert.deepEqual(pivotCellFilter(pivot, pivot.rows[0], 3), row);                       // the total column: the whole row
  assert.deepEqual(pivotCellFilter(pivot, pivot.rows[1], 2), { all: [{ col: 'carrier', op: '=', value: null }, { col: 'service', grain: 'month', op: '=', value: 'Ground' }] });
  assert.deepEqual(pivotCellFilter(pivot, pivot.rows[3], 2), { col: 'service', grain: 'month', op: '=', value: 'Ground' });   // the total row: the column
  assert.equal(pivotCellFilter(pivot, pivot.rows[3], 3), null);                          // the grand total: every row
  assert.deepEqual(pivotCellFilter(group, group.rows[1], 2), { col: 'carrier', op: '=', value: 'Summit' });
});

test('a pivot is sorted by one of its columns, the total row last and blanks after the rest', () => {
  const ids = (sort) => pivotSorted(pivot, sort).map((row) => row[0]);
  assert.equal(pivotSorted(pivot, null), pivot.rows);
  assert.equal(pivotSorted(pivot, { name: 'gone', dir: 'asc' }), pivot.rows);
  assert.deepEqual(ids({ name: 'Express - Rows', dir: 'desc' }), ['r3', 'r1', 'r2', 'total']);
  assert.deepEqual(ids({ name: 'Express - Rows', dir: 'asc' }), ['r2', 'r1', 'r3', 'total']);
  assert.deepEqual(ids({ name: 'Ground - Rows', dir: 'desc' }), ['r1', 'r2', 'r3', 'total']);
  assert.deepEqual(ids({ name: 'Ground - Rows', dir: 'asc' }), ['r2', 'r1', 'r3', 'total']);
  assert.deepEqual(ids({ name: 'carrier', dir: 'asc' }), ['r1', 'r3', 'r2', 'total']);
  assert.deepEqual(nextSort(null, 'a'), { name: 'a', dir: 'desc' });
  assert.deepEqual(nextSort({ name: 'a', dir: 'desc' }, 'a'), { name: 'a', dir: 'asc' });
  assert.equal(nextSort({ name: 'a', dir: 'asc' }, 'a'), null);
  assert.deepEqual(nextSort({ name: 'a', dir: 'asc' }, 'b'), { name: 'b', dir: 'desc' });
});

test('the shade of a pivot cell is its share of the largest cell of that number; totals and names have none', () => {
  const heat = heatOf(pivot);
  assert.equal(heat(pivot.rows[0], 2), 1);           // 30 of 30
  assert.equal(heat(pivot.rows[2], 1), 20 / 30);
  assert.equal(heat(pivot.rows[2], 2), 0);           // blank
  assert.equal(heat(pivot.rows[0], 0), 0);           // the row's name
  assert.equal(heat(pivot.rows[0], 3), 0);           // the total column
  assert.equal(heat(pivot.rows[3], 1), 0);           // the total row
  const each = heatOf(group);
  assert.equal(each(group.rows[0], 1), 0.5);
  assert.equal(each(group.rows[0], 2), 1);           // each number against its own largest
});

test('a grid as text for the clipboard and for a file', () => {
  assert.equal(toTsv(['a', 'b'], [[1, 'x\ty'], [null, 'z']]), 'a\tb\n1\tx y\n\tz');
  // a byte-order mark first, so a spreadsheet reads the letters of every script (H39)
  assert.equal(toCsv(['a', 'b'], [[1, 'x,y'], [null, 'say "hi"']]), '﻿a,b\r\n1,"x,y"\r\n,"say ""hi"""\r\n');
});
