// The Metric view's pure rules (SPEC 45; board-metric.js draws it). No DOM, no requests: node tests import it as is.
//
// A metric (app/metrics.py): {id, name?, agg, col?, p?, weight?, by?, with?, sep?, where?, format?} or
// {id, name?, formula, format?}; format {style: 'number' | 'percent' | 'currency' | 'compact', decimals?, currency?}.
//
//   STYLES                              the formats a card can take, formal labels
//   fillSpec(spec)                      {metrics} with an id on every metric (new ids m1, m2 ... never reused)
//   startSpec()                         a new Metric view: one card, the count of rows
//   isMetricView(step)                  a view step of type "metric"
//   newMetric(metrics, kind)            a new metric ('agg': Count; 'formula': an empty formula) with a fresh id
//   duplicateMetric(metrics, index)     the list with a copy after `index` (a named one gets name_2 ...)
//   moveMetric(metrics, from, to)       the list with one metric moved
//   setKind(metric, kind)               the same metric as an aggregation or as a formula (name, id and format kept)
//   defaultName(metric)                 the name the server gives a metric without one (measures NAMING 2): sum_units,
//                                       mean_price, count, p25_price, formula; names(metrics) makes them unique
//   names(metrics)                      the name each metric shows, as the server says it
//   metricText(value, family, format, {currency, locale})   the value as its card shows it, in the page's locale;
//                                       '' for no value
//   copyText(value, family, locale)     what "Copy value" puts on the clipboard: a number as a box takes it back
//                                       (no groups, the locale's decimal mark), a date as ISO, a text as is
//   metricSummary(params)               the one line of the node: the names

import { currencyText, numberFormat, pageLocale, printNumber } from '../../locale.js';
import { formatCount, formatDate, formatPercent } from '../../format.js';

export const STYLES = [
  { value: 'number', label: 'Number' },
  { value: 'percent', label: 'Percent' },
  { value: 'currency', label: 'Currency' },
  { value: 'compact', label: 'Compact' },
];

const NAMES = {
  sum: 'sum', avg: 'mean', median: 'median', min: 'min', max: 'max', count: 'count', count_distinct: 'count_distinct',
  p90: 'p90', stddev: 'stddev', var: 'var', first: 'first', last: 'last', mode: 'mode', list: 'list',
  list_distinct: 'list_distinct', product: 'product',
};
const PAIRED = { wavg: ['weighted_mean', 'weight', '_by_'], at_max: ['arg_max', 'by', '_by_'], at_min: ['arg_min', 'by', '_by_'], corr: ['corr', 'with', '_'], slope: ['slope', 'with', '_'] };
const NUMBERS = ['int', 'decimal'];

export const isMetricView = (step) => !!step && step.op === 'view' && !!step.params && step.params.type === 'metric';

const idNumber = (id) => (typeof id === 'string' && /^m\d+$/.test(id) ? Number(id.slice(1)) : 0);

function freshId(metrics) {
  return `m${Math.max(0, ...(metrics || []).map((metric) => idNumber(metric && metric.id))) + 1}`;
}

export function fillSpec(spec) {
  const listed = spec && Array.isArray(spec.metrics) ? spec.metrics : [{ agg: 'count' }];
  const out = [];
  for (const metric of listed) {
    const item = metric && typeof metric === 'object' ? { ...metric } : { agg: 'count' };
    if (typeof item.id !== 'string' || !item.id || out.some((other) => other.id === item.id)) item.id = freshId([...listed, ...out]);
    out.push(item);
  }
  return { metrics: out };
}

export const startSpec = () => ({ metrics: [{ id: 'm1', agg: 'count' }] });

export function newMetric(metrics, kind = 'agg') {
  const id = freshId(metrics);
  return kind === 'formula' ? { id, formula: '' } : { id, agg: 'count' };
}

function lower(name) {
  return String(name).toLocaleLowerCase('en-US');
}

function uniqueName(name, taken) {
  const used = new Set(taken.map(lower));
  let candidate = name;
  let number = 1;
  while (used.has(lower(candidate))) {
    number += 1;
    candidate = `${name}_${number}`;
  }
  return candidate;
}

export function duplicateMetric(metrics, index) {
  const list = [...(metrics || [])];
  const was = list[index];
  if (!was) return list;
  const copy = { ...was, id: freshId(list) };
  if (copy.name) copy.name = uniqueName(copy.name, list.map((metric) => metric.name).filter(Boolean));
  list.splice(index + 1, 0, copy);
  return list;
}

export function moveMetric(metrics, from, to) {
  const list = [...(metrics || [])];
  if (from === to || from < 0 || from >= list.length || to < 0 || to >= list.length) return list;
  const [item] = list.splice(from, 1);
  list.splice(to, 0, item);
  return list;
}

export function setKind(metric, kind) {
  const keep = { id: metric.id, ...(metric.name ? { name: metric.name } : {}), ...(metric.format ? { format: metric.format } : {}) };
  return kind === 'formula' ? { ...keep, formula: typeof metric.formula === 'string' ? metric.formula : '' } : { ...keep, agg: metric.agg || 'count' };
}

const pWord = (p) => String(p).replace('.', '_');

export function defaultName(metric) {
  if (!metric) return '';
  if (Object.prototype.hasOwnProperty.call(metric, 'formula') && metric.formula !== undefined && metric.formula !== null) return 'formula';
  const { agg, col } = metric;
  if (agg === 'count' && !col) return 'count';
  if (!col) return agg || '';
  if (agg === 'pct') return metric.p === undefined || metric.p === null || metric.p === '' ? 'pct' : `p${pWord(metric.p)}_${col}`;
  if (PAIRED[agg]) {
    const [word, key, join] = PAIRED[agg];
    return metric[key] ? `${word}_${col}${join}${metric[key]}` : agg;
  }
  return NAMES[agg] ? `${NAMES[agg]}_${col}` : agg || '';
}

export function names(metrics) {
  const list = metrics || [];
  const taken = list.map((metric) => metric && metric.name).filter(Boolean);
  return list.map((metric) => {
    if (metric && metric.name) return metric.name;
    const name = uniqueName(defaultName(metric), taken);
    taken.push(name);
    return name;
  });
}

const isBlank = (value) => value === null || value === undefined || value === '' || (typeof value === 'number' && Number.isNaN(value));

function fixed(value, decimals, locale, extra = {}) {
  return numberFormat({ ...extra, minimumFractionDigits: decimals, maximumFractionDigits: decimals }, locale).format(value);
}

export function metricText(value, family, format = null, { currency = null, locale = pageLocale() } = {}) {
  if (isBlank(value)) return '';
  const style = (format && format.style) || 'number';
  const decimals = format && Number.isInteger(format.decimals) ? format.decimals : null;
  const big = typeof value === 'string' && /^-?\d{16,}$/.test(value);   // a whole number too long for JavaScript: its digits
  const number = NUMBERS.includes(family) || typeof value === 'number' || big;
  if (!number) {
    if (family === 'date' || family === 'datetime') return formatDate(value);
    if (family === 'bool' || typeof value === 'boolean') return value ? 'true' : 'false';
    return String(value);
  }
  if (big) return style === 'number' && decimals === null ? formatCount(value) : metricText(Number(value), family, format, { currency, locale });
  const v = Number(value);
  if (!Number.isFinite(v)) return '';
  if (style === 'percent') {
    return decimals === null ? formatPercent(v) : fixed(v, decimals, locale, { style: 'percent' });
  }
  if (style === 'compact') {
    return numberFormat({ notation: 'compact', maximumFractionDigits: decimals === null ? 1 : decimals, minimumFractionDigits: decimals === null ? 0 : decimals }, locale).format(v);
  }
  if (style === 'currency') {
    const places = decimals === null ? (Number.isInteger(v) ? 0 : 2) : decimals;
    const text = fixed(Math.abs(v), places, locale);
    return `${v < 0 ? '-' : ''}${currencyText(Math.abs(v), text, currency || (format && format.currency) || null, locale)}`;
  }
  if (decimals !== null) return fixed(v, decimals, locale);
  if (family === 'int' || Number.isInteger(v)) return fixed(v, 0, locale);
  return numberFormat({ maximumFractionDigits: autoDecimals(Math.abs(v)) }, locale).format(v);
}

/** Decimals of a number shown as it is: two from 1 up, three significant digits under 1 (0.00412), never more than 10. */
function autoDecimals(abs) {
  if (abs === 0 || abs >= 1) return 2;
  return Math.min(10, Math.max(2, 2 - Math.floor(Math.log10(abs))));
}

export function copyText(value, family, locale = pageLocale()) {
  if (isBlank(value)) return '';
  if (typeof value === 'number') return printNumber(value, locale);
  return String(value);
}

export function metricSummary(params) {
  const spec = params && params.spec;
  return spec && Array.isArray(spec.metrics) ? names(spec.metrics).join(', ') : '';
}
