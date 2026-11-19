// The chart board's form and what is made from it. Pure: no DOM, no requests.
//
//   TYPES / AGGS / GRAINS / SORTS / FORMATS   the pick lists, [{value, label}]
//   EMPTY        a form with nothing picked. A form is
//                {type, x, ys: [{agg, col}], split, grain, step, sort, top, other, bins, horizontal, values, zero,
//                 format, title (null = the default one), auto (true = drawn from the selected columns, untouched)}
//                A scatter and a box read their one Y column from ys[0].col and calculate nothing.
//   kindOf(family) -> 'number' | 'date' | 'text'
//   uses(type)   which controls the type takes: {xNumber, xOptional, rows (Y is a column, nothing is calculated),
//                many, split, splitNeeded, sort, top, bins, horizontal, values, zero, format}
//   yName(y) -> "Sum of units"          defaultTitle(form) -> "Sum of units by region"
//   toSpec(form, tableId, columns, filter) -> {spec, missing}   spec: the chart (POST C/charts/data, app/charts.py
//                "plain charts"), or null with `missing` (two or three words)
//   dataPart(spec) -> the spec without what only changes how it is drawn (the key of a request)
//   fitForm(form, columns) -> the form with columns the table does not have (or cannot use there) taken out
//   withType(form, type) / withX(form, col)   a change of type or of X, with what follows from it
//   firstChart(names, columns) -> form | null   the chart drawn from the columns selected in the grid
//   offered(columns, names) -> columns, the selected ones first
//   pickOf(spec, data, pick) -> {label, filter} | null   what a clicked mark stands for: its words and the rows
//                behind it as a Filter (null filter: "Other", which has no simple filter)
//   toTsv(grid) -> text                        the Data grid for the clipboard, numbers in full

import { localDigits } from '../../locale.js';
import { LIMITS } from '../../limits.js';

export const TYPES = Object.freeze([
  { value: 'bar', label: 'Bar' }, { value: 'stacked', label: 'Stacked bar' }, { value: 'line', label: 'Line' },
  { value: 'area', label: 'Area' }, { value: 'scatter', label: 'Scatter' }, { value: 'hist', label: 'Histogram' },
  { value: 'box', label: 'Box' }, { value: 'pie', label: 'Pie' }, { value: 'heatmap', label: 'Heat map' },
]);
export const AGGS = Object.freeze([
  { value: 'count', label: 'Count' }, { value: 'sum', label: 'Sum' }, { value: 'avg', label: 'Mean' },
  { value: 'median', label: 'Median' }, { value: 'min', label: 'Min' }, { value: 'max', label: 'Max' },
  { value: 'count_distinct', label: 'Count distinct' },
]);
export const GRAINS = Object.freeze(['day', 'week', 'month', 'quarter', 'year'].map((value) => ({ value, label: value[0].toUpperCase() + value.slice(1) })));
export const SORTS = Object.freeze([
  { value: 'auto', label: 'Auto' }, { value: 'value_desc', label: 'Descending' }, { value: 'value_asc', label: 'Ascending' },
  { value: 'label', label: 'By label' },
]);
export const FORMATS = Object.freeze([
  { value: 'auto', label: 'Auto' }, { value: 'number', label: 'Number' }, { value: 'percent', label: '%' }, { value: 'currency', label: 'Currency' },
]);   // Currency: the column's own currency (form.currency, else the one detected), never a fixed "$"
export const MAX_YS = 6;  // the default of AUGER_CHART_MEASURES; maxYs() is the server's value
export const maxYs = () => LIMITS.CHART_MEASURES;
const COUNT = Object.freeze({ agg: 'count', col: null });
export const EMPTY = Object.freeze({
  type: 'bar', x: null, ys: Object.freeze([COUNT]), split: null, grain: 'month', step: null, sort: 'auto', top: null, other: true,
  get bins() { return LIMITS.HIST_BINS; },   // the server's AUGER_HIST_BINS once loadLimits() has read it
  horizontal: false, values: false, zero: true, format: 'auto', title: null, auto: false,
});
const NUMBERS = ['int', 'decimal'];
const DATES = ['date', 'datetime'];
const NEEDS_NUMBER = ['sum', 'avg', 'median', 'min', 'max'];
const WORD = { sum: 'Sum', avg: 'Mean', median: 'Median', min: 'Min', max: 'Max' };
const GROUPED = { sort: true, top: true, values: true, format: true };
const USES = {
  bar: { ...GROUPED, many: true, split: true, horizontal: true, zero: true },
  stacked: { ...GROUPED, many: true, split: true, horizontal: true, zero: true },
  line: { ...GROUPED, many: true, split: true, zero: true },
  area: { ...GROUPED, many: true, split: true, zero: true },
  pie: { ...GROUPED },
  heatmap: { ...GROUPED, split: true, splitNeeded: true },
  scatter: { xNumber: true, rows: true, split: true, zero: true, format: true },
  hist: { xNumber: true, bins: true, values: true },
  box: { xOptional: true, rows: true, sort: true, top: true, horizontal: true, zero: true, format: true },
};

export const kindOf = (family) => (NUMBERS.includes(family) ? 'number' : DATES.includes(family) ? 'date' : 'text');
export const uses = (type) => USES[type] || USES.bar;
const find = (columns, name) => (columns || []).find((column) => column.name === name) || null;
const kindIn = (columns, name) => { const column = find(columns, name); return column ? kindOf(column.family) : null; };
const isNumber = (columns, name) => kindIn(columns, name) === 'number';

export function yName(y) {
  if (y.agg === 'count') return 'Rows';
  if (y.agg === 'count_distinct') return `Count distinct ${y.col || '...'}`;
  return `${WORD[y.agg]} ${y.col || '...'}`;
}

export function defaultTitle(form) {
  const take = uses(form.type);
  if (form.type === 'hist') return form.x ? `Rows by ${form.x}` : '';
  if (take.rows) return form.ys[0].col ? [form.ys[0].col, form.x].filter(Boolean).join(' by ') : '';
  if (!form.x) return '';
  const ys = (take.many && !form.split ? form.ys : form.ys.slice(0, 1)).map(yName);
  return `${ys.join(', ')} by ${form.x}${form.split && take.split ? ` and ${form.split}` : ''}`;
}

function measureOf(y, columns) {
  if (y.agg === 'count') return { measure: { kind: 'agg', agg: 'count', name: 'Rows' } };
  if (!find(columns, y.col)) return { missing: 'Pick Y' };
  if (NEEDS_NUMBER.includes(y.agg) && !isNumber(columns, y.col)) return { missing: 'Y must be a number' };
  return { measure: { kind: 'agg', agg: y.agg, col: y.col, name: yName(y) } };
}

function dimOf(name, columns, grain, step) {
  const kind = kindIn(columns, name);
  if (kind === 'date') return { col: name, grain: grain || 'month' };
  return kind === 'number' && step > 0 ? { col: name, step } : { col: name };
}

export function toSpec(form, tableId, columns, filter = null) {
  const take = uses(form.type);
  const missing = (text) => ({ spec: null, missing: text });
  if (!tableId || !(columns || []).length) return missing('No table');
  const spec = { plain: true, node: tableId, type: form.type };
  if (!(take.xOptional && !form.x)) {
    if (!find(columns, form.x)) return missing('Pick X');
    if (take.xNumber && !isNumber(columns, form.x)) return missing('X must be a number');
    spec.x = take.xNumber ? { col: form.x } : dimOf(form.x, columns, form.grain, form.step);
  }
  if (take.rows) {
    if (!find(columns, form.ys[0].col)) return missing('Pick Y');
    if (!isNumber(columns, form.ys[0].col)) return missing('Y must be a number');
    spec.y = { col: form.ys[0].col };
  } else if (!take.bins) {
    const listed = (take.many && !form.split ? form.ys : form.ys.slice(0, 1)).map((y) => measureOf(y, columns));
    const gap = listed.find((made) => made.missing);
    if (gap) return missing(gap.missing);
    spec.measures = listed.map((made) => made.measure);
  }
  if (take.split && form.split) {
    if (!find(columns, form.split)) return missing('Pick Split');
    spec.series = dimOf(form.split, columns, form.grain, null);
  } else if (take.splitNeeded) {
    return missing('Pick Split');
  }
  if (filter) spec.filter = filter;
  if (take.sort && form.sort !== 'auto') spec.sort = form.sort;
  if (take.top && form.top >= 1) spec.top = Math.floor(form.top);
  if ((take.top || take.split) && form.other === false) spec.other = false;
  if (take.bins && form.bins >= 1) spec.bins = Math.floor(form.bins);
  if (take.format && form.format !== 'auto') spec.format = form.format;
  if (take.horizontal && form.horizontal) spec.horizontal = true;
  if (take.values && form.values) spec.values = true;
  if (take.zero && !form.zero) spec.zero = false;
  spec.title = (form.title === null ? defaultTitle(form) : form.title).trim();
  return { spec, missing: null };
}

export function dataPart(spec) {
  const { title, horizontal, values, zero, selected, ...rest } = spec;
  return rest;
}

export function fitForm(form, columns) {
  const take = uses(form.type);
  const keep = (name) => (find(columns, name) ? name : null);
  const number = (name) => (isNumber(columns, name) ? name : null);
  const ys = form.ys.map((y) => (y.agg === 'count' ? y : { ...y, col: take.rows || NEEDS_NUMBER.includes(y.agg) ? number(y.col) : keep(y.col) }));
  return { ...form, x: take.xNumber ? number(form.x) : keep(form.x), split: keep(form.split), ys: ys.length ? ys : [COUNT] };
}

export function withType(form, type) {
  const take = uses(type);
  const first = form.ys[0];
  const ys = take.rows ? [{ agg: 'sum', col: first.col }] : take.many ? form.ys : [first];
  return { ...form, type, ys, split: take.split ? form.split : null };
}

export const withX = (form, col) => ({ ...form, x: col, split: form.split === col ? null : form.split });

export function firstChart(names, columns) {
  const picked = [...new Set(names || [])].map((name) => find(columns, name)).filter(Boolean);
  const of = (kind) => picked.filter((column) => kindOf(column.family) === kind).map((column) => column.name);
  const numbers = of('number'), dates = of('date'), texts = of('text');
  const sums = numbers.slice(0, maxYs()).map((col) => ({ agg: 'sum', col }));
  const made = (patch) => ({ ...EMPTY, ...patch, auto: true });
  if (!picked.length) return null;
  if (dates.length) {
    return made({ type: 'line', x: dates[0], ys: sums.length ? sums : [COUNT], split: sums.length > 1 ? null : texts[0] || null });
  }
  if (texts.length) {
    return made({ type: 'bar', x: texts[0], ys: sums.length ? sums : [COUNT], split: sums.length > 1 ? null : texts[1] || null });
  }
  if (numbers.length === 1) return made({ type: 'hist', x: numbers[0] });
  return made({ type: 'scatter', x: numbers[0], ys: [{ agg: 'sum', col: numbers[1] }] });
}

export function offered(columns, names) {
  const first = new Set(names || []);
  return [...columns.filter((column) => first.has(column.name)), ...columns.filter((column) => !first.has(column.name))];
}

// ---- a clicked mark -----------------------------------------------------------------------------------------

const iso = (day) => day.toISOString().slice(0, 10);

/** The day after the last one of the period that starts on `start` ("2026-12-28", week -> "2027-01-04"). */
function periodEnd(start, grain) {
  const day = new Date(`${start.slice(0, 10)}T00:00:00Z`);
  if (grain === 'day') day.setUTCDate(day.getUTCDate() + 1);
  else if (grain === 'week') day.setUTCDate(day.getUTCDate() + 7);
  else if (grain === 'year') day.setUTCFullYear(day.getUTCFullYear() + 1);
  else day.setUTCMonth(day.getUTCMonth() + (grain === 'quarter' ? 3 : 1));
  return iso(day);
}

const span = (col, from, to) => ({ all: [{ col, op: '>=', value: from }, { col, op: '<', value: to }] });

function dimFilter(dim, key) {
  if (key === null || key === undefined) return { col: dim.col, op: 'is_blank' };
  if (dim.grain) return span(dim.col, String(key).slice(0, 10), periodEnd(String(key), dim.grain));
  if (dim.step) return span(dim.col, key, key + dim.step);
  return { col: dim.col, op: '=', value: key };
}

export function pickOf(spec, data, pick) {
  if (!spec || !data || !pick) return null;
  if (spec.type === 'hist') {
    const bar = (data.bins || [])[pick.bin];
    return bar ? { label: `${data.x_label}: ${bar.lo} to ${bar.hi}`, filter: span(spec.x.col, bar.lo, bar.hi) } : null;
  }
  if (spec.type === 'scatter') {
    if (!Array.isArray(pick.point)) return null;
    const [x, y] = pick.point;
    return {
      label: `${data.x_label}: ${x}, ${data.y_label}: ${y}`,
      filter: { all: [{ col: spec.x.col, op: '=', value: x }, { col: spec.y.col, op: '=', value: y }] },
    };
  }
  const cat = (data.cats || [])[pick.x];
  if (!cat || !spec.x) return null;
  const head = spec.series && spec.type !== 'box' && pick.s !== null && pick.s !== undefined ? (data.series || [])[pick.s] : null;
  const label = [`${data.x_title}: ${cat.label}`, head && `${data.split_title}: ${head.name}`].filter(Boolean).join(', ');
  if (cat.other || (head && head.other)) return { label, filter: null };
  const across = dimFilter(spec.x, cat.key);
  return { label, filter: head ? { all: [across, dimFilter(spec.series, head.key)] } : across };
}

/** The selection after a click on a mark: a plain click selects it alone (a second click lets go); with
 *  Shift / Cmd / Ctrl held the mark is added to the selection, or taken out of it. */
export function togglePick(picks, pick, add = false) {
  const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
  const had = (picks || []).some((one) => same(one, pick));
  if (!add) return had && picks.length === 1 ? [] : [pick];
  return had ? picks.filter((one) => !same(one, pick)) : [...(picks || []), pick];
}

/** Several selected marks as one {label, filter}: the rows of any of them. One mark reads as pickOf says. */
export function picksOf(spec, data, picks) {
  const marks = (picks || []).map((pick) => pickOf(spec, data, pick)).filter(Boolean);
  if (!marks.length) return null;
  if (marks.length === 1) return marks[0];
  const filters = marks.map((mark) => mark.filter);
  return { label: `${marks.length} selected`, filter: filters.every(Boolean) ? { any: filters } : null };
}

export function toTsv(grid) {
  // numbers with the locale's decimal mark: what a spreadsheet of the same locale reads as a number
  const cell = (value) => (value === null || value === undefined ? '' : typeof value === 'number' ? localDigits(String(value))
    : String(value).replace(/[\t\n\r]+/g, ' '));
  return [grid.columns.map((column) => cell(column.name)), ...grid.rows.map((row) => row.map(cell))].map((row) => row.join('\t')).join('\n');
}
