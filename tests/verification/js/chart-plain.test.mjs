// Charts built by hand, drawn: the ECharts option carries the numbers it was given and nothing else
// (app/static/js/charts/plain.js, reached through specToOption and tableModel).
// Run: .venv/lib/python3.12/site-packages/playwright/driver/node --test tests/verification/js/chart-plain.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { LIGHT } from '../../../app/static/js/charts/tokens.js';
import { isEmpty, preferredHeight, specToOption } from '../../../app/static/js/charts/render.js';
import { tableModel } from '../../../app/static/js/charts/table.js';
import { PLAIN_TYPES, exact, gridOf, plainOption } from '../../../app/static/js/charts/plain.js';

const GRID = {
  plain: true, format: 'number', measure: 'Rows', x_title: 'carrier', split_title: null,
  cats: [{ key: 'A', label: 'A' }, { key: 'B', label: 'B' }, { key: null, label: 'Other', other: true, count: 3 }],
  series: [{ name: 'Rows', format: 'number', values: [12, 7, 3] }, { name: 'Late rate', format: 'percent', values: [0.25, null, 0.5] }],
};
const spec = (type, more = {}) => ({ plain: true, node: 'n1', type, ...more });
const option = (type, data, more) => specToOption(spec(type, more), data, LIGHT, 'screen', { width: 640, height: 300 });
const values = (series) => series.data.map((item) => item.value);

test('the ten kinds', () => {
  assert.deepEqual([...PLAIN_TYPES].sort(), ['area', 'bar', 'box', 'heatmap', 'hist', 'line', 'pie', 'scatter', 'stacked', 'table']);
});

test('bars carry the numbers as given, one series per number, with a legend', () => {
  const made = option('bar', GRID);
  assert.deepEqual(made.series.map(values), [[12, 7, 3], [0.25, null, 0.5]]);
  assert.deepEqual(made.xAxis.data.map((band) => band.value), ['A', 'B', 'Other']);
  assert.deepEqual(made.legend.data, ['Rows', 'Late rate']);
  assert.equal(made.series[0].stack, undefined);
  assert.equal(made.series[1].data[0].tip.rows[0].value, '25%');
  assert.equal(made.series[0].label.show, false);
  assert.equal(made.yAxis.scale, false);
});

test('horizontal, value labels and an axis that need not start at zero are choices of the spec', () => {
  const made = option('stacked', GRID, { horizontal: true, values: true, zero: false });
  assert.equal(made.yAxis.type, 'category');
  assert.equal(made.xAxis.scale, true);
  assert.ok(made.series.every((series) => series.stack === 'all' && series.label.show === true));
  assert.equal(made.series[0].label.formatter({ value: 12 }), '12');
});

test('a line and an area differ only in the fill', () => {
  const line = option('line', GRID), area = option('area', GRID);
  assert.deepEqual(line.series.map(values), area.series.map(values));
  assert.equal(line.series[0].areaStyle, undefined);
  assert.ok(area.series[0].areaStyle);
});

test('the rest of the data is drawn in the quiet colour', () => {
  const data = { ...GRID, series: [{ name: 'North', format: 'number', values: [1, 2, 3] }, { name: 'Other', format: 'number', values: [4, 5, 6], other: true }] };
  const made = option('line', data);
  assert.equal(made.series[0].itemStyle.color, LIGHT.series[0]);
  assert.equal(made.series[1].itemStyle.color, LIGHT.deemph);
});

test('a pie draws the first number and leaves out what is not above zero', () => {
  const made = option('pie', { ...GRID, series: [{ name: 'Rows', format: 'number', values: [12, 0, 3] }] }, { values: true });
  assert.deepEqual(made.series[0].data.map((slice) => [slice.name, slice.value]), [['A', 12], ['Other', 3]]);
  assert.equal(made.series[0].label.formatter({ name: 'A', value: 12 }), 'A  12 (80%)');
  assert.equal(made.series[0].data[1].itemStyle.color, LIGHT.deemph);
});

test('a heat map is one cell per pair that has a number', () => {
  const made = option('heatmap', GRID);
  assert.deepEqual(made.series[0].data.map((cell) => cell.value), [[0, 0, 12], [1, 0, 7], [2, 0, 3], [0, 1, 0.25], [2, 1, 0.5]]);
  assert.deepEqual(made.yAxis.data, ['Rows', 'Late rate']);
  assert.deepEqual([made.visualMap.min, made.visualMap.max], [0.25, 12]);
});

test('a scatter is one group per split value', () => {
  const data = { plain: true, format: 'number', points: [[1, 2, 0], [3, 4, 1], [5, 6, 0]], series: [{ name: 'a' }, { name: 'Other', other: true }], x_label: 'w', y_label: 'c', split_title: 's' };
  const made = option('scatter', data);
  assert.deepEqual(made.series.map(values), [[[1, 2], [5, 6]], [[3, 4]]]);
  assert.deepEqual([made.xAxis.name, made.yAxis.name], ['w', 'c']);
  const single = option('scatter', { ...data, series: [], points: [[1, 2, null]] });
  assert.deepEqual(single.series.map(values), [[[1, 2]]]);
  assert.equal(single.legend, undefined);
});

test('a histogram and a box plot', () => {
  const hist = option('hist', { plain: true, format: 'number', bins: [{ lo: 0, hi: 5, n: 3 }, { lo: 5, hi: 10, n: 0 }, { lo: 10, hi: 15, n: 9 }], n: 12, blank: 1, x_label: 'w' });
  assert.deepEqual(values(hist.series[0]), [3, 0, 9]);
  assert.deepEqual(hist.xAxis.data.map((band) => band.value), ['0', '5', '10']);
  assert.equal(hist.series[0].data[2].tip.title, '10 to 15');
  const box = option('box', { plain: true, format: 'number', cats: [{ key: 'A', label: 'A' }], boxes: [{ min: 1, q1: 2, median: 3, q3: 4, max: 9, n: 40 }], y_label: 'w', x_title: 'carrier' });
  assert.deepEqual(values(box.series[0]), [[1, 2, 3, 4, 9]]);
  assert.deepEqual(box.series[0].data[0].tip.rows.map((row) => row.name), ['Min', '25%', 'Median', '75%', 'Max', 'Rows']);
});

test('every mark says what a click on it selects', () => {
  const split = { ...GRID, split_title: 'region' };
  assert.deepEqual(option('bar', GRID).series[1].data.map((item) => item.pick), [{ x: 0, s: null }, { x: 1, s: null }, { x: 2, s: null }]);
  assert.deepEqual(option('stacked', split).series[1].data[2].pick, { x: 2, s: 1 });
  assert.deepEqual(option('line', split).xAxis.data.map((band) => band.pick), [{ x: 0, s: null }, { x: 1, s: null }, { x: 2, s: null }]);
  assert.deepEqual(option('pie', { ...GRID, series: [{ name: 'Rows', format: 'number', values: [12, 0, 3] }] }).series[0].data.map((slice) => slice.pick), [{ x: 0, s: null }, { x: 2, s: null }]);
  assert.deepEqual(option('heatmap', split).series[0].data[3].pick, { x: 0, s: 1 });
  const hist = option('hist', { plain: true, format: 'number', bins: [{ lo: 0, hi: 5, n: 3 }, { lo: 5, hi: 10, n: 1 }], n: 4, blank: 0, x_label: 'w' });
  assert.deepEqual([hist.series[0].data[1].pick, hist.xAxis.data[1].pick], [{ bin: 1 }, { bin: 1 }]);
  const dots = option('scatter', { plain: true, format: 'number', points: [[1.5, 2, null]], series: [], x_label: 'w', y_label: 'c' });
  assert.deepEqual(dots.series[0].data[0].pick, { point: [1.5, 2] });
  const box = option('box', { plain: true, format: 'number', cats: [{ key: 'A', label: 'A' }], boxes: [{ min: 1, q1: 2, median: 3, q3: 4, max: 9, n: 40 }], y_label: 'w', x_title: 'carrier' });
  assert.deepEqual(box.series[0].data[0].pick, { x: 0, s: null });
});

test('the selected mark stays as it is and the others are drawn faint; no number changes', () => {
  const faint = (item) => Boolean(item.itemStyle && item.itemStyle.opacity < 1);
  const plain = option('bar', GRID), one = option('bar', GRID, { selected: { x: 1, s: null } });
  assert.deepEqual(one.series.map(values), plain.series.map(values));
  assert.ok(plain.series.every((series) => series.data.every((item) => !faint(item))));
  assert.deepEqual(one.series.map((series) => series.data.map(faint)), [[true, false, true], [true, false, true]]);
  const split = option('stacked', { ...GRID, split_title: 'region' }, { selected: { x: 1, s: 0 } });
  assert.deepEqual(split.series.map((series) => series.data.map(faint)), [[true, false, true], [true, true, true]]);
  const hist = option('hist', { plain: true, format: 'number', bins: [{ lo: 0, hi: 5, n: 3 }, { lo: 5, hi: 10, n: 1 }], n: 4, blank: 0, x_label: 'w' }, { selected: { bin: 0 } });
  assert.deepEqual(hist.series[0].data.map(faint), [false, true]);
  const dots = option('scatter', { plain: true, format: 'number', points: [[1, 2, null], [3, 4, null]], series: [], x_label: 'w', y_label: 'c' }, { selected: { point: [3, 4] } });
  assert.deepEqual(dots.series[0].data.map(faint), [true, false]);
  const line = option('line', GRID, { selected: { x: 2, s: null } });
  assert.deepEqual(line.series[0].data.map((item) => item.symbolSize), [4, 4, 10]);
  const slices = option('pie', GRID, { selected: { x: 0, s: null } });
  assert.deepEqual(slices.series[0].data.map((slice) => slice.itemStyle.opacity), [1, 0.28, 0.28]);
});

test('nothing is written into a chart: no title on screen, only the typed one in a saved image', () => {
  const titled = spec('bar', { title: 'Typed by hand' });
  assert.equal(plainOption(titled, GRID, LIGHT, 'screen', {}).title, undefined);
  assert.equal(plainOption(titled, GRID, LIGHT, 'slide', {}).title, undefined);
  assert.equal(plainOption(titled, GRID, LIGHT, 'slide', { title: true }).title.text, 'Typed by hand');
  const text = JSON.stringify(plainOption(titled, GRID, LIGHT, 'slide', { title: true }));
  for (const word of ['too few', 'Typical', 'Overall', 'likely', 'noise']) assert.ok(!text.includes(word), word);
});

test('a table, and a chart with nothing in it, have no picture', () => {
  assert.equal(option('table', GRID), null);
  assert.equal(option('bar', { ...GRID, cats: [] }), null);
  assert.equal(isEmpty(spec('bar'), { ...GRID, cats: [] }), true);
  assert.equal(isEmpty(spec('hist'), { bins: [] }), true);
  assert.equal(isEmpty(spec('bar'), GRID), false);
});

test('rows of horizontal marks get the height they need', () => {
  const many = { ...GRID, cats: Array.from({ length: 40 }, (_, i) => ({ key: i, label: `c${i}` })), series: [{ name: 'Rows', format: 'number', values: Array(40).fill(1) }] };
  assert.equal(preferredHeight(spec('bar'), many), 300);
  assert.ok(preferredHeight(spec('bar', { horizontal: true }), many) >= 40 * 22);
});

test('the grid behind a chart holds the numbers unrounded', () => {
  assert.deepEqual(gridOf(spec('bar'), GRID), {
    columns: [{ name: 'carrier', numeric: false }, { name: 'Rows', numeric: true, format: 'number' }, { name: 'Late rate', numeric: true, format: 'percent' }],
    rows: [['A', 12, 0.25], ['B', 7, null], ['Other', 3, 0.5]],
  });
  assert.deepEqual(gridOf(spec('hist'), { bins: [{ lo: 0, hi: 2.5, n: 4 }], format: 'number' }).rows, [[0, 2.5, 4]]);
  assert.deepEqual(gridOf(spec('scatter'), { points: [[1, 2, 0]], series: [{ name: 'a' }], x_label: 'w', y_label: 'c', split_title: 's', format: 'number' }).rows, [[1, 2, 'a']]);
  assert.deepEqual(gridOf(spec('box'), { cats: [{ label: 'A' }], boxes: [{ min: 1, q1: 2, median: 3, q3: 4, max: 9, n: 40 }], x_title: 'carrier', format: 'number' }).rows, [['A', 1, 2, 3, 4, 9, 40]]);
});

test('numbers in the grid are written in full', () => {
  assert.equal(exact(1234567.891), '1,234,567.891');
  assert.equal(exact(0.123456, 'percent'), '12.3456%');
  // the column's own currency, placed the locale's way; none known: the amount alone, never a "$" nobody wrote (H35)
  assert.equal(exact(-1204.5, 'currency', 'USD'), '-$1,204.50');
  assert.equal(exact(-1204.5, 'currency'), '-1,204.50');
  assert.equal(exact(null), '');
  assert.deepEqual(tableModel(spec('table'), GRID).rows, [['A', '12', '25%'], ['B', '7', ''], ['Other', '3', '50%']]);
});
