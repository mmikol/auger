// The pure rules of the Metric view (views/data/metric-logic.js, SPEC 45): how a card writes its value in the page's
// locale, the default names (the server's, measures NAMING 2), and the list operations of its editor. Expected texts
// are written out by hand from the locales' own conventions (CLDR): grouping, decimal marks, digits, currency places.
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  STYLES, copyText, defaultName, duplicateMetric, fillSpec, isMetricView, metricSummary, metricText, moveMetric, names,
  newMetric, setKind, startSpec,
} from '../../../app/static/js/views/data/metric-logic.js';

const NBSP = ' ';
const NNBSP = ' ';
const text = (value, family, format, locale) => metricText(value, family, format, { locale });

test('a number with fixed decimals follows the locale: groups, decimal mark, digits', () => {
  const two = { style: 'number', decimals: 2 };
  assert.equal(text(1234567.891, 'decimal', two, 'en-US'), '1,234,567.89');
  assert.equal(text(1234567.891, 'decimal', two, 'de-DE'), '1.234.567,89');
  assert.equal(text(1234567.891, 'decimal', two, 'fr-FR'), `1${NNBSP}234${NNBSP}567,89`);
  assert.equal(text(1234567.891, 'decimal', two, 'hi-IN'), '12,34,567.89');   // Indian groups
  assert.equal(text(1234567.891, 'decimal', two, 'ar-EG'), '١٬٢٣٤٬٥٦٧٫٨٩');   // Arabic-Indic digits and marks
  assert.equal(text(2, 'int', { style: 'number', decimals: 3 }, 'en-US'), '2.000');
  assert.equal(text(-0.5, 'decimal', { style: 'number', decimals: 0 }, 'en-US'), '-1');   // half away from zero, as Intl rounds
});

test('without decimals a value keeps what it has: whole numbers whole, two places, three significant digits under 1', () => {
  assert.equal(text(1234567, 'int', null, 'en-US'), '1,234,567');   // never shortened to 1.2M unless asked
  assert.equal(text(748.15, 'decimal', null, 'en-US'), '748.15');
  assert.equal(text(748.156, 'decimal', null, 'en-US'), '748.16');
  assert.equal(text(0.004126, 'decimal', null, 'en-US'), '0.00413');
  assert.equal(text(3, 'decimal', undefined, 'de-DE'), '3');
  assert.equal(text('12345678901234567890', 'int', null, 'en-US'), '12,345,678,901,234,567,890');   // too long for a JS number
});

test('percent, compact and currency', () => {
  assert.equal(text(0.4567, 'decimal', { style: 'percent', decimals: 1 }, 'en-US'), '45.7%');
  assert.equal(text(0.4567, 'decimal', { style: 'percent', decimals: 1 }, 'de-DE'), `45,7${NBSP}%`);
  assert.equal(text(0.5, 'decimal', { style: 'percent' }, 'en-US'), '50%');
  assert.equal(text(1234567, 'int', { style: 'compact' }, 'en-US'), '1.2M');
  assert.equal(text(1234567, 'int', { style: 'compact' }, 'de-DE'), `1,2${NBSP}Mio.`);
  assert.equal(text(1234567, 'int', { style: 'compact', decimals: 2 }, 'en-US'), '1.23M');
  assert.equal(text(1234.5, 'decimal', { style: 'currency', decimals: 2, currency: 'EUR' }, 'en-US'), '€1,234.50');
  assert.equal(text(1234.5, 'decimal', { style: 'currency', decimals: 2, currency: 'EUR' }, 'de-DE'), `1.234,50${NBSP}€`);
  assert.equal(text(-3.5, 'decimal', { style: 'currency', currency: 'USD' }, 'en-US'), '-$3.50');
  assert.equal(text(1200, 'int', { style: 'currency', currency: 'kr' }, 'sv-SE'), `1${NBSP}200${NBSP}kr`);
  assert.equal(text(1234.5, 'decimal', { style: 'currency' }, 'en-US'), '1,234.50', 'no currency named: the amount alone, never a "$"');
  assert.equal(metricText(9.5, 'decimal', { style: 'currency' }, { currency: 'JPY', locale: 'en-US' }), '¥9.50', 'the column\'s own currency');
});

test('dates, yes / no, text and no value', () => {
  assert.equal(text('2026-02-01', 'date', null, 'en-US'), 'Feb 1, 2026');
  assert.equal(text(true, 'bool', null, 'en-US'), 'true');
  assert.equal(text('東京', 'text', { style: 'percent' }, 'en-US'), '東京');
  assert.equal(text(null, 'int', null, 'en-US'), '');
  assert.equal(text(undefined, 'decimal', { style: 'currency' }, 'en-US'), '');
  assert.equal(text(Number.NaN, 'decimal', null, 'en-US'), '');
});

test('Copy value gives a number as a box takes it back: no groups, the locale\'s decimal mark', () => {
  assert.equal(copyText(1234567.5, 'decimal', 'en-US'), '1234567.5');
  assert.equal(copyText(2.5, 'decimal', 'de-DE'), '2,5');
  assert.equal(copyText('2026-02-01', 'date', 'de-DE'), '2026-02-01');
  assert.equal(copyText('12345678901234567890', 'int', 'en-US'), '12345678901234567890');
  assert.equal(copyText(null, 'int', 'en-US'), '');
});

test('default names are the server\'s formal ones, made unique', () => {
  assert.equal(defaultName({ agg: 'count' }), 'count');
  assert.equal(defaultName({ agg: 'count', col: 'stops' }), 'count_stops');
  assert.equal(defaultName({ agg: 'avg', col: 'price' }), 'mean_price');
  assert.equal(defaultName({ agg: 'count_distinct', col: 'region' }), 'count_distinct_region');
  assert.equal(defaultName({ agg: 'pct', col: 'Größe', p: 2.5 }), 'p2_5_Größe');
  assert.equal(defaultName({ agg: 'wavg', col: 'x', weight: 'w' }), 'weighted_mean_x_by_w');
  assert.equal(defaultName({ agg: 'at_min', col: 'x', by: 'b' }), 'arg_min_x_by_b');
  assert.equal(defaultName({ agg: 'slope', col: 'y', with: 'x' }), 'slope_y_x');
  assert.equal(defaultName({ agg: 'sum' }), 'sum', 'no column picked yet: the aggregation\'s own word');
  assert.equal(defaultName({ formula: 'sum(a) / sum(b)' }), 'formula');
  // a given name keeps its place; the defaults step around every given one (as app/metrics.py names())
  assert.deepEqual(names([{ agg: 'count' }, { agg: 'count' }, { agg: 'count', name: 'count_2' }, { formula: '' }, { formula: 'x' }]),
    ['count', 'count_3', 'count_2', 'formula', 'formula_2']);
  assert.equal(metricSummary({ spec: { metrics: [{ agg: 'sum', col: 'kg' }, { name: 'ratio', formula: 'a' }] } }), 'sum_kg, ratio');
});

test('ids, the new view, and the editor\'s list operations', () => {
  assert.deepEqual(startSpec(), { metrics: [{ id: 'm1', agg: 'count' }] });
  assert.deepEqual(fillSpec({ metrics: [{ agg: 'count' }, { id: 'm4', agg: 'sum', col: 'x' }, { id: 'm4', formula: 'y' }] }), {
    metrics: [{ agg: 'count', id: 'm5' }, { id: 'm4', agg: 'sum', col: 'x' }, { id: 'm6', formula: 'y' }],
  });
  assert.deepEqual(fillSpec(null), { metrics: [{ agg: 'count', id: 'm1' }] });
  const list = [{ id: 'm1', agg: 'count' }, { id: 'm2', agg: 'sum', col: 'x', name: 'total' }, { id: 'm3', formula: 'max(y)' }];
  assert.deepEqual(newMetric(list), { id: 'm4', agg: 'count' });
  assert.deepEqual(newMetric(list, 'formula'), { id: 'm4', formula: '' });
  assert.deepEqual(duplicateMetric(list, 1).map((m) => [m.id, m.name]), [['m1', undefined], ['m2', 'total'], ['m4', 'total_2'], ['m3', undefined]]);
  assert.deepEqual(moveMetric(list, 2, 0).map((m) => m.id), ['m3', 'm1', 'm2']);
  assert.deepEqual(moveMetric(list, 0, 9).map((m) => m.id), ['m1', 'm2', 'm3'], 'out of range: unchanged');
  assert.deepEqual(setKind({ id: 'm2', agg: 'sum', col: 'x', name: 'total', format: { style: 'compact' } }, 'formula'),
    { id: 'm2', name: 'total', format: { style: 'compact' }, formula: '' });
  assert.deepEqual(setKind({ id: 'm3', formula: 'max(y)' }, 'agg'), { id: 'm3', agg: 'count' });
  assert.ok(isMetricView({ op: 'view', params: { type: 'metric' } }) && !isMetricView({ op: 'view', params: { type: 'stats' } }) && !isMetricView(null));
  assert.deepEqual(STYLES.map((style) => style.label), ['Number', 'Percent', 'Currency', 'Compact']);
});
