// Charts built by hand in the chart panel: a spec with `plain: true` and the data app/charts.py answers for it.
// Nothing here judges or words a chart; it draws the numbers it is given.
//
//   PLAIN_TYPES                                   bar, stacked, line, area, pie, heatmap, table, scatter, hist, box
//   plainOption(spec, data, tokens, mode, opts)   -> ECharts option | null (a table, or nothing to draw)
//       spec look keys: horizontal (bar, stacked, box), values (a number on every mark), zero (false = the
//       number axis need not start at 0), title, selected (the pick of the mark that is selected, or a list
//       of picks when several are: the others are drawn faint). opts: width, height, title (true = draw spec.title on top).
//       Every mark carries tip {title, rows: [{name, value, color}]}, which EChart shows and reads out, and
//       pick, what a click on it selects: {x: index in cats, s: index in series | null} for the category
//       charts and the box (a click in the band of a category picks {x, s: null}), {bin: index} for a
//       histogram, {point: [x, y]} for a scatter.
//   plainEmpty(spec, data)                        true when there is nothing to draw
//   gridOf(spec, data) -> {columns: [{name, numeric, format}], rows: [[label | number, ...]]}
//       the numbers behind the chart, unrounded: the Data grid, Copy and the table form are made from it
//   exact(value, format) -> text                  a number of that grid in full ("12,345.67", "12.34%", "$1,204.50")
//   plainTable(spec, data) -> tableModel          the same grid as text, for ChartTable

import { formatters, mergeTips, tipNode } from './render.js';
import { sequentialSteps } from './tokens.js';
import { currencyText, numberFormat } from '../locale.js';

export const PLAIN_TYPES = Object.freeze(['bar', 'stacked', 'line', 'area', 'pie', 'heatmap', 'table', 'scatter', 'hist', 'box']);
const GRID_TYPES = ['bar', 'stacked', 'line', 'area', 'pie', 'heatmap', 'table'];
const SIZE = { screen: { font: 12, title: 14 }, slide: { font: 16, title: 18 } };
const BOX_COLUMNS = ['Min', '25%', 'Median', '75%', 'Max'];
const BOX_KEYS = ['min', 'q1', 'median', 'q3', 'max'];

const has = (list) => Array.isArray(list) && list.length > 0;
const finite = (v) => (Number.isFinite(v) ? v : null);
// the page's locale (locale.js: navigator.language)
const localNumber = (options) => ({ format: (v) => numberFormat(options).format(v) });
const count = localNumber({ maximumFractionDigits: 0 });
const full = localNumber({ maximumFractionDigits: 4 });
const cents = localNumber({ minimumFractionDigits: 2, maximumFractionDigits: 2 });
const edge = localNumber({ maximumFractionDigits: 6 });

export function plainEmpty(spec, data) {
  if (!data) return true;
  if (spec.type === 'scatter') return !has(data.points);
  if (spec.type === 'hist') return !has(data.bins);
  if (spec.type === 'box') return !has(data.boxes);
  return !has(data.cats) || !has(data.series);
}

export function exact(value, format = 'number', currency = null) {
  if (!Number.isFinite(value)) return '';
  if (format === 'percent') return `${full.format(Math.round(value * 1e6) / 1e4)}%`;
  if (format === 'currency') return `${value < 0 ? '-' : ''}${currencyText(Math.abs(value), cents.format(Math.abs(value)), currency)}`;
  return full.format(value);
}

export function gridOf(spec, data) {
  if (!spec || !data) return { columns: [], rows: [] };
  const text = (name) => ({ name: name || '', numeric: false });
  const number = (name, format = 'number') => ({ name, numeric: true, format });
  if (spec.type === 'scatter') {
    const split = has(data.series);
    return {
      columns: [number(data.x_label), number(data.y_label, data.format), ...(split ? [text(data.split_title)] : [])],
      rows: data.points.map(([x, y, s]) => (split ? [x, y, data.series[s].name] : [x, y])),
    };
  }
  if (spec.type === 'hist') {
    return {
      columns: [number('From', data.format), number('To', data.format), number('Rows')],
      rows: (data.bins || []).map((bar) => [bar.lo, bar.hi, bar.n]),
    };
  }
  if (spec.type === 'box') {
    return {
      columns: [text(data.x_title), ...BOX_COLUMNS.map((name) => number(name, data.format)), number('Rows')],
      rows: (data.boxes || []).map((box, i) => [data.cats[i].label, ...BOX_KEYS.map((key) => box[key]), box.n]),
    };
  }
  const series = data.series || [];
  return {
    columns: [text(data.x_title), ...series.map((s) => number(s.name, s.format))],
    rows: (data.cats || []).map((cat, i) => [cat.label, ...series.map((s) => finite(s.values[i]))]),
  };
}

export function plainTable(spec, data) {
  const grid = gridOf(spec, data);
  return {
    columns: grid.columns.map(({ name, numeric }) => ({ name, numeric })),
    rows: grid.rows.map((row) => row.map((value, i) => (grid.columns[i].numeric ? exact(value, grid.columns[i].format) : String(value ?? '')))),
  };
}

// ---- the parts every chart shares -------------------------------------------------------------------------

const textWidth = (text, size) => String(text).length * size * 0.56;

function context(spec, data, tokens, mode, opts) {
  const slide = mode === 'slide';
  const T = SIZE[slide ? 'slide' : 'screen'];
  const fmt = (format) => formatters(format || data.format, data.currency).fmt;
  const color = (i, other) => (other ? tokens.deemph : tokens.series[i % tokens.series.length]);
  return { spec, data, t: tokens, slide, T, fmt, color, W: opts.width || 640, titled: Boolean(opts.title && spec.title) };
}

function legendOf(C, names) {
  const { t, T, W } = C;
  let rows = 1, x = 0;
  for (const name of names) {
    const width = 22 + textWidth(name, T.font);
    if (x > 0 && x + width > W) { rows += 1; x = 0; }
    x += width + 14;
  }
  return {
    band: rows * (T.font + 10),
    option: {
      show: true, type: 'plain', data: names, left: 4, padding: 0, itemGap: 14, itemWidth: 10, itemHeight: 10, icon: 'roundRect',
      selectedMode: false, textStyle: { color: t.ink2, fontSize: T.font, fontFamily: t.font },
    },
  };
}

/** The title (images only) and the legend stacked at the top: {top: px they take, parts: option keys}. */
function header(C, names) {
  const { t, T, spec } = C;
  const parts = {};
  let top = 0;
  if (C.titled) {
    parts.title = { text: spec.title, left: 4, top: 0, padding: 0, textStyle: { color: t.ink, fontSize: T.title, fontWeight: 600, fontFamily: t.font } };
    top += T.title + 12;
  }
  if (names && names.length > 1) {
    const key = legendOf(C, names);
    parts.legend = { ...key.option, top };
    top += key.band;
  }
  return { top: top + 8, parts };
}

const tooltipOf = (C, trigger) => ({
  show: !C.slide, trigger, confine: true, transitionDuration: 0,
  axisPointer: trigger === 'axis' ? { type: 'shadow', z: 0, shadowStyle: { color: C.t.surface2, opacity: 0.8 } } : { type: 'none' },
  backgroundColor: C.t.surface, borderColor: C.t.line, borderWidth: 1, borderRadius: 6, padding: [8, 10],
  textStyle: { color: C.t.ink, fontSize: 12, fontFamily: C.t.font },
  formatter: (params) => tipNode(mergeTips([].concat(params).map((p) => p.data && p.data.tip).filter(Boolean))),
});

function numberAxis(C, format, extra = {}) {
  const { t, T, spec } = C;
  return {
    type: 'value', scale: spec.zero === false, splitNumber: 4, axisLine: { show: false }, axisTick: { show: false },
    axisLabel: { color: t.muted, fontSize: T.font, fontFamily: t.font, hideOverlap: true, formatter: (v) => C.fmt(format)(v) },
    splitLine: { show: true, lineStyle: { color: t.line, width: 1 } },
    nameTextStyle: { color: t.muted, fontSize: T.font, fontFamily: t.font },
    ...extra,
  };
}

function labelAxis(C, labels, extra = {}) {
  const { t, T } = C;
  const { axisLabel, ...rest } = extra;
  return {
    type: 'category', data: labels, axisLine: { show: true, lineStyle: { color: t.axis, width: 1 } }, axisTick: { show: false },
    splitLine: { show: false },
    axisLabel: { color: t.ink2, fontSize: T.font, fontFamily: t.font, hideOverlap: true, overflow: 'truncate', ellipsis: '…', ...axisLabel },
    ...rest,
  };
}

const valueLabel = (C, format, position) => ({
  show: C.spec.values === true, position, distance: 4, color: C.t.ink, fontSize: C.T.font, fontFamily: C.t.font,
  formatter: (p) => C.fmt(format)(Array.isArray(p.value) ? p.value[p.value.length - 1] : p.value),
});

/** True when `pick` is the selected mark `chosen`. A selection without a series stands for the whole category. */
function hits(chosen, pick) {
  if (chosen.point) return Boolean(pick.point) && pick.point[0] === chosen.point[0] && pick.point[1] === chosen.point[1];
  if (chosen.bin !== undefined) return pick.bin === chosen.bin;
  return pick.x === chosen.x && (chosen.s === null || chosen.s === undefined || pick.s === chosen.s);
}
/** The selected marks as a list: spec.selected is one pick or several (Shift / Cmd+click adds one). */
export const selectedOf = (spec) => (Array.isArray(spec.selected) ? spec.selected : spec.selected ? [spec.selected] : []);
/** True when other marks are selected and this one is not. */
function faint(C, pick) {
  const chosen = selectedOf(C.spec);
  return chosen.length > 0 && !chosen.some((one) => hits(one, pick));
}
const FAINT = 0.28;
const look = (C, pick) => (faint(C, pick) ? { itemStyle: { opacity: FAINT } } : {});
const bands = (labels, pickAt) => labels.map((value, i) => ({ value, pick: pickAt(i) }));
const whole = (i) => ({ x: i, s: null });

const frame = (C, head, extra = {}) => ({ left: 4, right: 12, top: head.top, bottom: 4, containLabel: true, ...extra });

// ---- one builder per kind of chart ------------------------------------------------------------------------

function bars(C) {
  const { spec, data } = C;
  const flat = spec.horizontal === true;
  const stacked = spec.type === 'stacked';
  const labels = data.cats.map((cat) => cat.label);
  const head = header(C, data.series.map((s) => s.name));
  const split = Boolean(data.split_title);
  const series = data.series.map((s, si) => ({
    type: 'bar', name: s.name, stack: stacked ? 'all' : undefined, barMaxWidth: 36, barGap: '10%',
    itemStyle: { color: C.color(si, s.other), borderRadius: stacked ? 0 : 2 },
    label: valueLabel(C, s.format, stacked ? 'inside' : flat ? 'right' : 'top'),
    data: s.values.map((v, i) => {
      const pick = { x: i, s: split ? si : null };
      return { value: finite(v), pick, ...look(C, pick), tip: { title: labels[i], rows: [{ name: s.name, value: C.fmt(s.format)(v), color: C.color(si, s.other) }] } };
    }),
  }));
  const cats = labelAxis(C, bands(labels, whole), flat ? { inverse: true, axisLabel: { width: Math.round(Math.min(220, C.W * 0.32)), hideOverlap: false, interval: 0 } } : {});
  const numbers = numberAxis(C, data.format);
  return {
    ...head.parts, grid: frame(C, head, flat && spec.values ? { right: 48 } : {}), tooltip: tooltipOf(C, 'axis'),
    xAxis: flat ? numbers : cats, yAxis: flat ? cats : numbers, series,
  };
}

function lines(C) {
  const { spec, data } = C;
  const area = spec.type === 'area';
  const labels = data.cats.map((cat) => cat.label);
  const head = header(C, data.series.map((s) => s.name));
  const picked = selectedOf(spec).length > 0;
  const dots = labels.length <= 40 || picked;
  const split = Boolean(data.split_title);
  const series = data.series.map((s, si) => ({
    type: 'line', name: s.name, showSymbol: dots, symbol: 'circle', symbolSize: 6, connectNulls: false,
    lineStyle: { width: 2, color: C.color(si, s.other) }, itemStyle: { color: C.color(si, s.other) },
    areaStyle: area ? { color: C.color(si, s.other), opacity: 0.22 } : undefined,
    label: valueLabel(C, s.format, 'top'),
    data: s.values.map((v, i) => {
      const pick = { x: i, s: split ? si : null };
      const size = picked ? { symbolSize: faint(C, pick) ? 4 : 10 } : {};
      return { value: finite(v), pick, ...size, tip: { title: labels[i], rows: [{ name: s.name, value: C.fmt(s.format)(v), color: C.color(si, s.other) }] } };
    }),
  }));
  return {
    ...head.parts, grid: frame(C, head, { right: 20 }), tooltip: { ...tooltipOf(C, 'axis'), axisPointer: { type: 'line', lineStyle: { color: C.t.axis, width: 1 } } },
    // the first and the last label would hang over the ends of the plot (they sit on its edges): they are
    // drawn from the first point to the right and up to the last point from the left, so none is cut
    xAxis: labelAxis(C, bands(labels, whole), { boundaryGap: false, axisLabel: { alignMinLabel: 'left', alignMaxLabel: 'right' } }),
    yAxis: numberAxis(C, data.format), series,
  };
}

function pie(C) {
  const { spec, data, t, T } = C;
  const first = data.series[0];
  const shown = data.cats.map((cat, i) => ({ cat, value: finite(first.values[i]), i })).filter((item) => item.value > 0);
  const total = shown.reduce((sum, item) => sum + item.value, 0);
  const share = formatters('percent').fmt;
  const head = header(C, null);
  return {
    ...head.parts, tooltip: tooltipOf(C, 'item'),
    series: [{
      type: 'pie', top: head.top, radius: ['0%', '72%'], avoidLabelOverlap: true, startAngle: 90, clockwise: true,
      itemStyle: { borderColor: t.surface, borderWidth: 1 },
      label: {
        color: t.ink2, fontSize: T.font, fontFamily: t.font,
        formatter: (p) => (spec.values === true ? `${p.name}  ${C.fmt(first.format)(p.value)} (${share(p.value / total)})` : p.name),
      },
      labelLine: { lineStyle: { color: t.axis } },
      data: shown.map(({ cat, value, i }) => ({
        name: cat.label, value, pick: whole(i), itemStyle: { color: C.color(i, cat.other), opacity: faint(C, whole(i)) ? FAINT : 1 },
        tip: { title: cat.label, rows: [{ name: first.name, value: C.fmt(first.format)(value), color: C.color(i, cat.other) }, { name: 'Share', value: share(value / total) }] },
      })),
    }],
  };
}

function heat(C) {
  const { spec, data, t, T } = C;
  const xs = data.cats.map((cat) => cat.label), ys = data.series.map((s) => s.name);
  const cells = data.series.flatMap((s, yi) => s.values.map((v, xi) => ({ xi, yi, v: finite(v), s })).filter((cell) => cell.v !== null));
  const low = Math.min(...cells.map((cell) => cell.v)), high = Math.max(...cells.map((cell) => cell.v));
  const head = header(C, null);
  return {
    ...head.parts, grid: frame(C, head), tooltip: tooltipOf(C, 'item'),
    xAxis: labelAxis(C, xs, { position: 'top', axisLine: { show: false }, splitArea: { show: false } }),
    yAxis: labelAxis(C, ys, { inverse: true, axisLine: { show: false }, axisLabel: { width: Math.round(Math.min(200, C.W * 0.3)), hideOverlap: false, interval: 0 } }),
    visualMap: { show: false, min: cells.length ? low : 0, max: cells.length && high > low ? high : low + 1, inRange: { color: sequentialSteps(t, 7) } },
    series: [{
      type: 'heatmap', itemStyle: { borderColor: t.surface, borderWidth: 2 },
      label: {
        show: spec.values === true, color: t.ink, fontSize: T.font, fontFamily: t.font, textBorderColor: t.surface, textBorderWidth: 2,
        formatter: (p) => C.fmt(data.format)(p.value[2]),
      },
      data: cells.map(({ xi, yi, v, s }) => ({ value: [xi, yi, v], pick: { x: xi, s: yi }, ...look(C, { x: xi, s: yi }), tip: { title: `${xs[xi]} · ${ys[yi]}`, rows: [{ name: data.measure, value: C.fmt(s.format)(v) }] } })),
    }],
  };
}

function scatter(C) {
  const { data } = C;
  const groups = has(data.series) ? data.series : [{ name: data.y_label }];
  const split = has(data.series);
  const head = header(C, split ? groups.map((g) => g.name) : null);
  const value = C.fmt(data.format), across = C.fmt('number');   // a number format is for the Y axis
  const series = groups.map((group, si) => ({
    type: 'scatter', name: group.name, symbolSize: 6, itemStyle: { color: C.color(si, group.other), opacity: 0.7 },
    data: data.points.filter((point) => !split || point[2] === si).map(([x, y]) => ({
      value: [x, y], pick: { point: [x, y] }, ...look(C, { point: [x, y] }),
      tip: { title: split ? group.name : '', rows: [{ name: data.x_label, value: across(x) }, { name: data.y_label, value: value(y) }] },
    })),
  }));
  // The Y name stands above the top of its axis, read level: beside the axis it was turned on its side and pushed
  // past the chart's left edge by labels as long as the longest value (polish, defects-limits 3).
  const above = { nameLocation: 'end', nameGap: 10, nameTextStyle: { color: C.t.muted, fontSize: C.T.font, fontFamily: C.t.font, align: 'left' } };
  return {
    ...head.parts, grid: frame(C, head, { top: head.top + C.T.font + 12, bottom: C.T.font + 14, right: 28 }), tooltip: tooltipOf(C, 'item'),
    xAxis: numberAxis(C, 'number', { nameLocation: 'middle', name: data.x_label, nameGap: C.T.font + 16 }),
    yAxis: numberAxis(C, data.format, { ...above, name: data.y_label }),
    series,
  };
}

function histogram(C) {
  const { data, t } = C;
  const head = header(C, null);
  const span = (bar) => `${edge.format(bar.lo)} to ${edge.format(bar.hi)}`;
  return {
    ...head.parts, grid: frame(C, head, { bottom: 24 }), tooltip: tooltipOf(C, 'axis'),
    xAxis: labelAxis(C, bands(data.bins.map((bar) => edge.format(bar.lo)), (i) => ({ bin: i })), { name: data.x_label, nameLocation: 'middle', nameGap: 28,
      nameTextStyle: { color: t.muted, fontSize: C.T.font, fontFamily: t.font } }),
    yAxis: numberAxis(C, 'number', { scale: false }),
    series: [{
      type: 'bar', name: 'Rows', barCategoryGap: '6%', itemStyle: { color: C.color(0), borderRadius: 1 }, label: valueLabel(C, 'number', 'top'),
      data: data.bins.map((bar, i) => ({ value: bar.n, pick: { bin: i }, ...look(C, { bin: i }), tip: { title: span(bar), rows: [{ name: 'Rows', value: count.format(bar.n) }] } })),
    }],
  };
}

function boxes(C) {
  const { spec, data, t } = C;
  const flat = spec.horizontal === true;
  const head = header(C, null);
  const labels = data.cats.map((cat) => cat.label);
  const value = C.fmt(data.format);
  const cats = labelAxis(C, bands(labels, whole), flat ? { inverse: true, axisLabel: { width: Math.round(Math.min(220, C.W * 0.32)), hideOverlap: false, interval: 0 } } : {});
  const numbers = numberAxis(C, data.format);
  return {
    ...head.parts, grid: frame(C, head), tooltip: tooltipOf(C, 'item'),
    xAxis: flat ? numbers : cats, yAxis: flat ? cats : numbers,
    series: [{
      type: 'boxplot', name: data.y_label, boxWidth: [8, 40], itemStyle: { color: t.surface2, borderColor: C.color(0), borderWidth: 1.5 },
      data: data.boxes.map((box, i) => ({
        value: BOX_KEYS.map((key) => box[key]), pick: whole(i), ...look(C, whole(i)),
        tip: { title: labels[i], rows: [...BOX_KEYS.map((key, k) => ({ name: BOX_COLUMNS[k], value: value(box[key]) })), { name: 'Rows', value: count.format(box.n) }] },
      })),
    }],
  };
}

const BUILDERS = { bar: bars, stacked: bars, line: lines, area: lines, pie, heatmap: heat, scatter, hist: histogram, box: boxes };

export function plainOption(spec, data, tokens, mode = 'screen', opts = {}) {
  const build = BUILDERS[spec.type];
  if (!build || plainEmpty(spec, data)) return null;
  const C = context(spec, data, tokens, mode, opts);
  return {
    backgroundColor: 'transparent',
    textStyle: { fontFamily: tokens.font, fontSize: C.T.font, color: tokens.ink2 },
    animation: !C.slide, animationDuration: 200, animationDurationUpdate: 160,
    ...build(C),
  };
}

/** The height a chart built by hand wants: rows of horizontal marks and of a heat map need room each. */
export function plainHeight(spec, data) {
  if (!data || plainEmpty(spec, data) || !GRID_TYPES.concat('box').includes(spec.type)) return 300;
  if (spec.type === 'heatmap') return Math.max(200, data.series.length * 30 + 70);
  if (spec.horizontal === true && ['bar', 'stacked', 'box'].includes(spec.type)) {
    const each = spec.type === 'bar' ? Math.max(22, data.series.length * 14 + 8) : 26;
    return Math.max(200, data.cats.length * each + 80);
  }
  return 300;
}
