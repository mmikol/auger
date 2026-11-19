// Chart spec + data -> Apache ECharts option (SPEC 9 and 11.7).
//
// Contract
//   specToOption(spec, data, tokens, mode = 'screen', opts = {}) -> option | null
//     Pure: same inputs, same option. `tokens` has the shape of LIGHT in tokens.js. `mode` is
//     'screen' (interactive: tooltip, crosshair, legend for 2+ series, a few direct labels) or
//     'slide' (a still image: no title, legend or tooltip; the measure named once top-left; a value
//     on every bar and then no value axis). Returns null for the plain-HTML types (number, table)
//     and when there is nothing to draw.
//     opts: fmt(value) -> text and fmtDelta(value) -> signed text (default: built from data.format),
//           width / height (the box the chart is drawn in; labels are given room from it),
//           pickable (false = marks do not look clickable).
//   Every mark the reader can point at is a data item carrying
//     tip  {title, rows: [{name, value, color?}], total?, note?}   what the tooltip says
//     pick {key, label, filter, value, n?, series?, other?}        what a click means: the raw key of
//          the mark (never its label text) and a ready-made Filter (SPEC 2.1) selecting its rows.
//   Category axes carry the same pick per label (axis.data[i].pick), so a click anywhere in a band
//   can be resolved without touching label text.
//   The chart is drawn on tokens.surface: gaps, rings and label patches are painted in that colour.
//
// Inputs beyond the SPEC 9 table, all optional: row.key / row.filter (else the label is the key),
// series[i].key, series[i].other (the rest-of-data line), series[i].n (rows per point),
// spec.mark {x, label?} (the change point of a trend), data.a_label / data.b_label (dumbbell ends),
// data.x_label / data.y_label (scatter axes), data.overall on a heatmap (centres the two-hue scale).
//
// A spec with `plain: true` (built by hand in the chart panel) is drawn by plain.js: specToOption, isEmpty and
// preferredHeight hand it over, and opts.title = true then draws spec.title on top (saved images).

import { plainEmpty, plainHeight, plainOption } from './plain.js';
import { divergingSteps, inkOn, sequentialSteps } from './tokens.js';
import { currencyText, formatIsoDate, numberFormat } from '../locale.js';

/** Fewer rows than this is too few to rely on: the mark is drawn hollow. */
export const THIN = 30;
/** The plain-HTML chart types; specToOption returns null for them. */
export const HTML_TYPES = Object.freeze(['number', 'table']);
/** The slide chart slot (5:3) and its half-width variant, in px. */
export const SLOT = Object.freeze({ width: 768, height: 461, half: Object.freeze({ width: 568, height: 341 }) });

const MAX_SERIES = 8;
const RADIUS = 4;
const TYPE = {
  screen: { font: 12, small: 11, line: 16, bar: 18, dot: 10 },
  slide: { font: 16, small: 16, line: 22, bar: 24, dot: 12 }, // 12 pt: the smallest text a slide may carry
};

// ---------------------------------------------------------------------------------------------
// Words and numbers

// Digits and marks of the page's locale (locale.js: navigator.language); the formatters are cached there.
const nf = (options) => ({ format: (v) => numberFormat(options).format(v) });
const NUM = {
  int: nf({ maximumFractionDigits: 0 }),
  one: nf({ maximumFractionDigits: 1 }),
  two: nf({ maximumFractionDigits: 2 }),
  pct0: nf({ style: 'percent', maximumFractionDigits: 0 }),
  pct1: nf({ style: 'percent', maximumFractionDigits: 1 }),
};
const UNITS = [[1e12, 'T'], [1e9, 'B'], [1e6, 'M'], [1e3, 'k']];
const count = (v) => NUM.int.format(v);

/** A number in full under 10,000 and compact from there on ("24.1k", "1.2M"). */
export function plain(v) {
  if (!Number.isFinite(v)) return '';
  const a = Math.abs(v);
  if (a < 10000) return (a >= 100 || Number.isInteger(v) ? NUM.int : a >= 1 ? NUM.one : NUM.two).format(v);
  const [size, unit] = UNITS.find(([s]) => a >= s);
  return `${(a / size < 100 ? NUM.one : NUM.int).format(v / size)}${unit}`;
}

/**
 * The default formatters for a `data.format` of 'number' | 'percent' | 'currency' | 'auto':
 * fmt(value) for values, fmtDelta(value) for signed changes (a change of a percentage is in points).
 * `currency` (an ISO code or a sign: the column's own, data.currency) is placed the locale's way; without one a
 * 'currency' format shows the amount alone - never a "$" nobody wrote.
 */
export function formatters(format = 'auto', currency = null) {
  const percent = format === 'percent';
  const fmt = (v) => {
    if (!Number.isFinite(v)) return '';
    if (percent) return (Math.abs(v) < 0.0995 ? NUM.pct1 : NUM.pct0).format(v);
    return format === 'currency' ? `${v < 0 ? '-' : ''}${currencyText(Math.abs(v), plain(Math.abs(v)), currency)}` : plain(v);
  };
  const fmtDelta = (v) => {
    if (!Number.isFinite(v)) return '';
    const sign = v > 0 ? '+' : v < 0 ? '-' : '';
    if (!percent) return sign + fmt(Math.abs(v));
    const points = NUM.one.format(Math.abs(v) * 100);
    return `${sign}${points} ${points === '1' ? 'point' : 'points'}`;
  };
  return { fmt, fmtDelta };
}

const ISO_DATE = /^(\d{4})-(\d{2})-(\d{2})/;
const isDate = (key) => typeof key === 'string' && ISO_DATE.test(key);

/** Display text for the raw keys of one dimension: blanks named, ISO dates shortened by grain. */
export function labeler(dim, keys) {
  const filled = keys.filter((k) => k != null && k !== '');
  const dates = filled.length > 0 && filled.every(isDate);
  const years = new Set(dates ? filled.map((k) => k.slice(0, 4)) : []);
  return (key) => {
    if (key == null || key === '') return '(blank)';
    if (!dates || !isDate(key)) return String(key);
    const [, y, m] = ISO_DATE.exec(key);
    if (dim?.grain === 'year') return y;
    if (dim?.grain === 'quarter') return `Q${Math.ceil(Number(m) / 3)} ${y}`;
    // month and day names of the page's locale, from Intl ("Mar 9, 2026"; "9. März 2026" in de-DE)
    if (dim?.grain === 'month') return formatIsoDate(key, { year: years.size > 1, time: false, day: false });
    return formatIsoDate(key, { year: years.size > 1, time: false });
  };
}

/** True when the categories have a natural order (time buckets, number bands) that must be kept. */
const isOrdered = (dim, keys) => Boolean(dim?.grain || dim?.bins) || (keys.length > 0 && keys.every(isDate));

const AGG_WORDS = { sum: 'Sum', avg: 'Mean', median: 'Median', min: 'Min', max: 'Max', p90: '90th percentile', count_distinct: 'Count distinct' };

/** The measure's name, said once per chart. */
export function measureName({ spec, data }) {
  const m = spec.measure;
  const given = data.measure?.name ?? (typeof data.measure === 'string' ? data.measure : null) ?? m?.name;
  if (given) return String(given);
  if (m?.kind === 'agg') return m.agg === 'count' ? 'Rows' : `${AGG_WORDS[m.agg] ?? m.agg} ${m.col ?? ''}`.trim();
  return m?.kind === 'share' ? 'Share of rows' : m?.kind === 'ratio' ? 'Rate' : 'Value';
}

const isAdditive = (measure) => measure?.kind === 'agg' && (measure.agg === 'sum' || measure.agg === 'count');

/** Rough width of `text` in the system font, a little generous. It only reserves room; ECharts measures and cuts. */
function textWidth(text, size) {
  let em = 0;
  for (const ch of String(text)) {
    em += /[ .,:;'|!iIlj]/.test(ch) ? 0.29 : /[ftr()[\]-]/.test(ch) ? 0.41 : /[MWmw%@→]/.test(ch) ? 0.88
      : /[0-9$+=#]/.test(ch) ? 0.62 : /[A-Z&]/.test(ch) ? 0.69 : 0.57;
  }
  return Math.ceil(em * size);
}
const widest = (texts, size) => texts.reduce((w, s) => Math.max(w, textWidth(s, size)), 0);

/**
 * A label on at most two lines of about `width` px, broken between words where the two lines come out
 * most even. What would need a third line is cut with an ellipsis; ECharts cuts a single long word.
 */
function twoLines(text, width, size) {
  const words = String(text).split(/\s+/).filter(Boolean);
  const fits = (from, to) => textWidth(words.slice(from, to).join(' '), size) <= width;
  if (words.length < 2 || fits(0, words.length)) return words.join(' ');
  let best = 0, least = Infinity;
  for (let cut = 1; cut < words.length; cut++) {
    const longer = Math.max(textWidth(words.slice(0, cut).join(' '), size), textWidth(words.slice(cut).join(' '), size));
    if (longer < least) { least = longer; best = cut; }
  }
  if (least <= width) return `${words.slice(0, best).join(' ')}\n${words.slice(best).join(' ')}`;
  let first = 1;
  while (first < words.length - 1 && fits(0, first + 1)) first += 1;
  let second = first + 1;
  while (second < words.length && fits(first, second + 1)) second += 1;
  return `${words.slice(0, first).join(' ')}\n${words.slice(first, second).join(' ')}${second < words.length ? '…' : ''}`;
}

/** Text from data inside a rich-text label: a brace can no longer open a style tag. */
const safe = (text) => String(text).replace(/\{/g, `{${String.fromCharCode(0x200b)}`);

/**
 * Round limits and step for values from `low` to `high`; `zero` keeps zero on the scale. Steps are
 * 1, 2 or 5 times a power of ten, so every tick prints exactly at the precision of the values.
 */
function niceScale(low, high, zero) {
  const lo = zero ? Math.min(0, low) : low, hi = zero ? Math.max(0, high) : high;
  const raw = (hi - lo || Math.abs(hi) || 1) / 4;
  const power = 10 ** Math.floor(Math.log10(raw));
  const unit = raw / power;
  const step = (unit < 1.4 ? 1 : unit < 2.8 ? 2 : unit < 7 ? 5 : 10) * power;
  const tidy = (v) => Number(v.toPrecision(12));
  return { min: tidy(Math.floor(lo / step) * step), max: tidy(Math.ceil(hi / step) * step), interval: tidy(step) };
}

/** Positions along one line moved apart until neighbours are `gap` apart; each crowded group stays centred where it was. */
function spread(positions, gap) {
  const blocks = [];
  for (const id of positions.map((_, i) => i).sort((a, b) => positions[a] - positions[b])) {
    blocks.push({ ids: [id], centre: positions[id] });
    while (blocks.length > 1) {
      const b = blocks[blocks.length - 1], a = blocks[blocks.length - 2];
      if (b.centre - a.centre >= ((a.ids.length + b.ids.length) * gap) / 2) break;
      const ids = [...a.ids, ...b.ids];
      blocks.splice(-2, 2, { ids, centre: ids.reduce((sum, i) => sum + positions[i], 0) / ids.length });
    }
  }
  const out = [];
  for (const block of blocks) block.ids.forEach((id, k) => { out[id] = block.centre + (k - (block.ids.length - 1) / 2) * gap; });
  return out;
}

// ---------------------------------------------------------------------------------------------
// Keys, filters, highlights

/** The Filter condition (SPEC 2.1) that selects one raw key of a dimension. */
function condition(dim, key) {
  if (!dim?.col) return null;
  if (key == null) return { col: dim.col, op: 'is_blank' };
  return { col: dim.col, ...(dim.grain && { grain: dim.grain }), ...(dim.bins && { bins: dim.bins }), op: '=', value: key };
}

const both = (...conditions) => {
  const set = conditions.filter(Boolean);
  return set.length > 1 ? { all: set } : set[0] ?? null;
};

function exceptKeys(dim, keys) {
  if (!dim?.col) return null;
  return { col: dim.col, ...(dim.grain && { grain: dim.grain }), ...(dim.bins && { bins: dim.bins }), op: 'not_in', value: keys };
}

function highlights(spec) {
  const set = new Set((spec.highlight ?? []).map(String));
  return (key, label) => set.size > 0 && (set.has(String(key)) || set.has(String(label)));
}

const isThin = (n) => Number.isFinite(n) && n < THIN;
const rowsWord = (n) => `${count(n)} ${n === 1 ? 'row' : 'rows'}`;

/** The small print under a tooltip: how many rows stand behind the number. */
function evidence(row) {
  const parts = [];
  if (Number.isFinite(row.num) && Number.isFinite(row.den) && row.den === row.n) parts.push(`${count(row.num)} of ${rowsWord(row.den)}`);
  else if (Number.isFinite(row.n)) parts.push(rowsWord(row.n));
  return parts.join(' · ');
}

// ---------------------------------------------------------------------------------------------
// Shared option parts

/** Corner radii of a bar: rounded at the data end, square at the base. */
const roundEnd = (horizontal, positive, r = RADIUS) => (horizontal
  ? (positive ? [0, r, r, 0] : [r, 0, 0, r])
  : (positive ? [r, r, 0, 0] : [0, 0, r, r]));

const hollow = (color, radius) => ({ color: 'transparent', borderColor: color, borderWidth: 1.5, borderRadius: radius });

// Axis labels name their font themselves: ECharts reserves their room (grid.containLabel) from the
// label's own settings, not from the chart-wide text style.
function valueAxis(C, shown, extra = {}) {
  const { t, T, F } = C;
  const { axisLabel, ...rest } = extra;
  return {
    type: 'value', show: shown, splitNumber: 4,
    axisLine: { show: false }, axisTick: { show: false },
    axisLabel: { show: shown, color: t.muted, fontSize: T.small, fontFamily: t.font, hideOverlap: true, formatter: (v) => F.fmt(v), ...axisLabel },
    splitLine: { show: true, lineStyle: { color: t.line, width: 1, type: 'solid' } },
    ...rest,
  };
}

/** A category axis: labels cut with an ellipsis, their full text (and numbers) on hover, a pick per label. */
function categoryAxis(C, items, extra = {}) {
  const { t, T, slide } = C;
  const { axisLabel, ...rest } = extra;
  return {
    type: 'category',
    data: items.map((it) => ({
      value: it.label,
      ...(it.pick && { pick: it.pick }),
      ...(it.hot && { textStyle: { fontWeight: 600, color: t.ink } }),
    })),
    axisLine: { show: true, lineStyle: { color: t.axis, width: 1 } },
    axisTick: { show: false },
    splitLine: { show: false },
    axisLabel: {
      color: slide ? t.ink : t.ink2, fontSize: T.font, fontFamily: t.font, interval: 0, margin: 10,
      overflow: 'truncate', ellipsis: '…', ...axisLabel,
    },
    ...(!slide && {
      triggerEvent: true,
      tooltip: { show: true, formatter: (p) => tipNode(items[p.tickIndex]?.tip ?? { title: p.name }) },
    }),
    ...rest,
  };
}

/** Width of the label column beside horizontal marks, and the left padding that goes with it. */
const rowLabelWidth = (C) => Math.round(Math.min(C.slide ? 240 : 190, C.W * 0.34));
// A highlighted (bold) row label runs a little wider than the room ECharts reserves for it.
const rowLabelPad = (C, bold) => (bold ? Math.ceil(rowLabelWidth(C) * 0.08) : 2);

function tooltip(C, kind) {
  const { t } = C;
  const pointer = kind === 'band' ? { type: 'shadow', z: 0, shadowStyle: { color: t.surface2, opacity: 0.8 } }
    : kind === 'cross' ? { type: 'line', snap: true, lineStyle: { color: t.axis, width: 1, type: 'solid' } }
      : { type: 'none' };
  return {
    show: true, trigger: kind === 'item' ? 'item' : 'axis', axisPointer: pointer, confine: true, transitionDuration: 0,
    backgroundColor: t.surface, borderColor: t.line, borderWidth: 1, borderRadius: 6, padding: [8, 10],
    textStyle: { color: t.ink, fontSize: 12, fontFamily: t.font },
    extraCssText: 'box-shadow: var(--shadow);',
    formatter: (params) => tipNode(mergeTips([].concat(params).map((p) => p.data?.tip).filter(Boolean))),
  };
}

/** The legend (screen, 2+ series) and the height it takes: {option, band}. It wraps; it never scrolls or toggles. */
function legend(C, names, key) {
  const { t, W } = C;
  const shape = key === 'line' ? { icon: 'rect', itemWidth: 14, itemHeight: 2 }
    : key === 'dot' ? { icon: 'circle', itemWidth: 9, itemHeight: 9 }
      : { icon: 'roundRect', itemWidth: 10, itemHeight: 10 };
  let rows = 1, x = 0;
  for (const name of names) {
    const width = shape.itemWidth + 8 + textWidth(name, 12);
    if (x > 0 && x + width > W) { rows += 1; x = 0; }
    x += width + 14;
  }
  return {
    band: rows * 16 + (rows - 1) * 14 + 10,
    option: {
      show: true, type: 'plain', data: names, top: 0, left: 0, padding: 0, itemGap: 14, selectedMode: false, ...shape,
      itemStyle: { borderWidth: 0 }, textStyle: { color: t.ink2, fontSize: 12, fontFamily: t.font },
    },
  };
}

/** Slide form: the measure named once, top-left, optionally followed by a key of named dots. */
function caption(C, text, dots = []) {
  const { t, T } = C;
  const style = { fill: t.ink2, fontSize: T.font, fontFamily: t.font };
  const parts = [{ type: 'text', left: 0, top: 0, silent: true, style: { ...style, text } }];
  let x = textWidth(text, T.font) + 22;
  for (const dot of dots) {
    parts.push({ type: 'circle', silent: true, shape: { cx: x + 5, cy: T.font * 0.56, r: 5 }, style: { fill: dot.color } });
    parts.push({ type: 'text', left: x + 16, top: 0, silent: true, style: { ...style, text: dot.name } });
    x += 16 + textWidth(dot.name, T.font) + 22;
  }
  return parts;
}
const captionBand = (C) => C.T.line + 8;

/** The reference the spec asks for: {value, text}, or null. */
function referenceOf({ spec, data, F }) {
  const ref = spec.reference;
  const value = ref?.kind === 'overall' ? data.overall?.value : ref?.kind === 'value' ? ref.value : null;
  if (!Number.isFinite(value)) return null;
  return { value, text: `${ref.kind === 'overall' ? 'Overall' : ref.label || 'Target'} ${F.fmt(value)}` };
}

/** A thin rule with a label at one end, as a markLine item. */
const rule = (C, at, text, position) => ({
  ...at,
  lineStyle: { color: C.t.muted, width: 1, type: 'solid' },
  label: { show: true, position, formatter: () => text, color: C.t.ink2, fontSize: C.T.small, fontFamily: C.t.font },
});

const markLines = (marks) => {
  const data = marks.filter(Boolean);
  return data.length ? { silent: true, symbol: 'none', animation: false, emphasis: { disabled: true }, data } : undefined;
};

/** A value label wears a patch of the surface, so a rule or gridline behind it never strikes through the digits. */
const onSurface = (C) => ({ backgroundColor: C.t.surface, padding: [1, 3], borderRadius: 2 });

/** Up to `max` marks worth a direct label on screen: the highlighted ones, then the largest and smallest. */
function selective(rows, max = 4) {
  const hot = rows.flatMap((r, i) => (r.hot ? [i] : []));
  const ranked = rows.map((_, i) => i).filter((i) => Number.isFinite(rows[i].value) && !rows[i].other)
    .sort((a, b) => rows[b].value - rows[a].value);
  const ends = ranked.length ? [ranked[0], ranked[ranked.length - 1]] : [];
  return new Set([...hot, ...ends].slice(0, max));
}

// ---------------------------------------------------------------------------------------------
// bar (horizontal, ranked) and column (vertical, ordered)

/** rows + other -> the segments to draw, in order, with highlight, thin-evidence flag, pick and tip. */
function segments(C) {
  const { spec, data, slide, W, F } = C;
  const source = data.rows ?? [];
  const label = labeler(spec.x, source.map((r) => (r.key !== undefined ? r.key : r.label)));
  const marked = highlights(spec);
  let rows = source.map((r) => {
    const key = r.key !== undefined ? r.key : r.label;
    const text = label(r.label ?? key);
    return { ...r, key, label: text, hot: marked(key, text) && !isThin(r.n), filter: r.filter ?? condition(spec.x, key) };
  });
  let other = data.other ? { ...data.other } : null;
  let cut = 0;
  const ordered = isOrdered(spec.x, rows.map((r) => r.key));
  if (slide && !ordered) {
    if (spec.type === 'bar') rows = [...rows].sort((a, b) => (b.value ?? -Infinity) - (a.value ?? -Infinity));
    const keep = W < 640 ? 5 : 7;
    const tail = rows.filter((r, i) => i >= keep && !r.hot);
    if (tail.length) {
      const folded = foldRows(spec, tail, other);
      rows = rows.filter((r, i) => i < keep || r.hot);
      if (folded) other = folded; else cut = tail.length;
    }
  }
  const name = measureName(C);
  const finish = (r) => ({
    ...r,
    thin: isThin(r.n),
    pick: { key: r.key, label: r.label, filter: r.filter, value: r.value, n: r.n, ...(r.other && { other: true }) },
    tip: { title: r.label, rows: [{ name, value: F.fmt(r.value) }], note: evidence(r) },
  });
  const out = rows.map(finish);
  if (other && Number.isFinite(other.value)) {
    out.push(finish({
      ...other, other: true, hot: false, key: undefined, label: other.label ?? 'Other',
      filter: other.filter ?? exceptKeys(spec.x, rows.map((r) => r.key)),
    }));
  }
  return { rows: out, cut, ordered, name };
}

/** Fold the tail of a ranking into one "Other" row; null when the measure cannot be added up. */
function foldRows(spec, tail, other) {
  const all = other ? [...tail, other] : tail;
  const sum = (field) => all.reduce((s, r) => s + (Number.isFinite(r[field]) ? r[field] : 0), 0);
  const rate = all.every((r) => Number.isFinite(r.num) && Number.isFinite(r.den));
  if (!rate && !isAdditive(spec.measure)) return null;
  const folded = tail.length + (other ? other.count ?? NaN : 0);
  return {
    label: Number.isFinite(folded) ? `Other (${folded})` : 'Other', n: sum('n'),
    ...(rate && { num: sum('num'), den: sum('den') }),
    value: rate ? (sum('den') ? sum('num') / sum('den') : null) : sum('value'),
  };
}

function barChart(C, horizontal) {
  const { spec, t, T, F, slide, W } = C;
  const { rows, cut, ordered, name } = segments(C);
  const anyHot = rows.some((r) => r.hot);
  const negative = rows.some((r) => r.value < 0);
  const noteAt = slide && spec.note ? Math.max(0, rows.findIndex((r) => r.hot)) : -1;
  const texts = rows.map((r, i) => F.fmt(r.value)
    + (slide && r.thin ? `  {quiet|n = ${count(r.n)}}` : '')
    + (i === noteAt ? `  {quiet|${safe(spec.note)}}` : ''));
  const widths = texts.map((s) => textWidth(s.replace(/\{quiet\||\}/g, ''), T.font));
  const band = (W - 16) / Math.max(1, rows.length);
  const fits = horizontal || widths.every((w) => w + 6 <= band);
  const everyBar = fits && (slide || spec.labels === 'all');
  const shown = everyBar ? new Set(rows.keys()) : spec.labels === 'none' ? new Set() : selective(rows);
  const ref = referenceOf(C);

  const items = rows.map((r, i) => {
    const color = r.other ? t.deemph : anyHot ? (r.hot ? t.accent : t.deemph) : t.series[0];
    const up = !(r.value < 0);
    const radius = roundEnd(horizontal, up);
    return {
      value: r.value,
      itemStyle: r.thin ? hollow(color, radius) : { color, borderRadius: radius },
      label: {
        show: shown.has(i) && Number.isFinite(r.value),
        position: horizontal ? (up ? 'right' : 'left') : (up ? 'top' : 'bottom'),
        color: slide || r.hot ? t.ink : t.ink2, fontWeight: r.hot ? 600 : 400,
      },
      pick: r.pick, tip: { ...r.tip, rows: [{ ...r.tip.rows[0], color }] },
    };
  });

  // Room right of the longest bar for its label; shorter bars leave their own room.
  const peak = Math.max(1e-9, ...rows.map((r) => Math.abs(r.value) || 0));
  const tipRoom = Math.max(8, ...rows.map((r, i) => (shown.has(i) ? widths[i] + 10 - (1 - Math.abs(r.value || 0) / peak) * W * 0.35 : 0)));
  const refRoom = ref ? textWidth(ref.text, T.small) + 12 : 8;
  const top = (slide ? captionBand(C) : 0) + (horizontal ? (ref ? T.line + 6 : 6) : T.line + 8);
  const categories = categoryAxis(C, rows, horizontal
    ? { inverse: true, axisLine: { show: !negative, onZero: false, lineStyle: { color: t.axis, width: 1 } }, axisLabel: { width: rowLabelWidth(C) } }
    : { axisLabel: {
      width: Math.max(28, Math.floor(band) - 4), hideOverlap: true, lineHeight: T.line,
      formatter: (v) => (ordered ? v : twoLines(v, Math.max(28, band - 4), T.font)),
    } });
  const values = valueAxis(C, !everyBar);

  return {
    grid: { left: rowLabelPad(C, horizontal && anyHot), right: Math.ceil(horizontal ? tipRoom : refRoom), top, bottom: 2, containLabel: true },
    xAxis: horizontal ? values : categories,
    yAxis: horizontal ? categories : values,
    series: [{
      type: 'bar', name, data: items, barMaxWidth: T.bar, barCategoryGap: '30%', cursor: C.cursor,
      label: {
        distance: 4, fontSize: T.font, formatter: (p) => texts[p.dataIndex], ...onSurface(C),
        rich: { quiet: { color: t.ink2, fontSize: T.font, fontWeight: 400 } },
      },
      labelLayout: { hideOverlap: true },
      markLine: markLines([
        ref && rule(C, horizontal ? { xAxis: ref.value } : { yAxis: ref.value }, ref.text, horizontal ? 'start' : 'end'),
        horizontal && negative && { xAxis: 0, lineStyle: { color: t.axis, width: 1, type: 'solid' }, label: { show: false } },
      ]),
    }],
    ...(!slide && { tooltip: tooltip(C, 'band') }),
    ...(slide && { graphic: caption(C, cut ? `${name}, top ${rows.length} of ${rows.length + cut}` : name) }),
  };
}

// ---------------------------------------------------------------------------------------------
// line and stacked: one value per x and series

/** data.series -> the series to draw (capped, the tail folded or dropped), each with its palette slot. */
function seriesList(C, { slots, lines = Infinity, additive }) {
  const { spec, data } = C;
  const marked = highlights(spec);
  const all = (data.series ?? []).map((s) => {
    const name = s.name == null || s.name === '' ? '(blank)' : String(s.name);
    const key = s.key !== undefined ? s.key : s.name;
    return { key, name, values: s.values ?? [], n: s.n, other: s.other === true || name === 'Other', hot: marked(key, name) };
  });
  const named = all.filter((s) => !s.other).map((s, slot) => ({ ...s, slot }));
  let rest = all.find((s) => s.other) ?? null;
  const room = Math.max(1, Math.min(slots, lines - (rest ? 1 : 0)));
  const hot = named.filter((s) => s.hot).slice(0, room);
  const keep = new Set([...hot, ...named.filter((s) => !s.hot).slice(0, room - hot.length)]);
  const tail = named.filter((s) => !keep.has(s));
  if (tail.length && additive) {
    const parts = rest ? [...tail, rest] : tail;
    const length = Math.max(...parts.map((s) => s.values.length));
    rest = {
      key: undefined, name: 'Other', other: true, hot: false,
      values: Array.from({ length }, (_, i) => parts.reduce((sum, s) => sum + (Number.isFinite(s.values[i]) ? s.values[i] : 0), 0)),
    };
  }
  return [...named.filter((s) => keep.has(s)), ...(rest ? [rest] : [])];
}

function seriesColors(C, list) {
  const { t } = C;
  const anyHot = list.some((s) => s.hot);
  return list.map((s) => (s.other ? t.deemph : anyHot ? (s.hot ? t.accent : t.deemph) : t.series[s.slot]));
}

function pointPick(C, keys, cats, s, i) {
  const { spec } = C;
  return {
    key: keys[i], label: cats[i], value: s.values[i],
    filter: both(condition(spec.x, keys[i]), s.other ? null : condition(spec.series, s.key)),
    series: { key: s.key, label: s.name, ...(s.other && { other: true }) },
  };
}

const xPicks = (C, keys, cats) => cats.map((label, i) => ({ label, pick: { key: keys[i], label, filter: condition(C.spec.x, keys[i]) } }));

function lineChart(C) {
  const { spec, data, t, T, F, slide, W, H } = C;
  const keys = data.x ?? [];
  const cats = keys.map(labeler(spec.x, keys));
  const list = seriesList(C, { slots: MAX_SERIES, lines: slide ? 4 : Infinity, additive: false });
  const colors = seriesColors(C, list);
  const single = list.length === 1;
  const name = measureName(C);
  const firstOf = (s) => s.values.findIndex(Number.isFinite), lastOf = (s) => s.values.findLastIndex(Number.isFinite);
  const markAt = spec.mark ? keys.findIndex((k) => String(k) === String(spec.mark.x)) : -1;
  const ref = referenceOf(C);
  const all = [...list.flatMap((s) => s.values.filter(Number.isFinite)), ...(ref ? [ref.value] : [])];
  const low = Math.min(...all), high = Math.max(...all);
  const scale = niceScale(low, high, slide || !(low > 0 && low / high > 0.6));

  // Every line is named at its end (a slide adds the last value); the reference line is one of them.
  const endText = (s) => {
    const value = F.fmt(s.values[lastOf(s)]);
    return single ? value : slide ? `${value}  ${s.name}` : s.name;
  };
  const ends = [...list.map((s) => ({ text: endText(s), value: s.values[lastOf(s)] })), ...(ref ? [{ text: ref.text, value: ref.value }] : [])];
  const endShown = slide || (spec.labels !== 'none' && ends.length <= 4 && W >= 480);
  const endWidth = Math.round(Math.min(W * 0.32, widest(ends.map((e) => e.text), T.font) + 6));
  const key = !slide && ends.length > 1 ? legend(C, [...list.map((s) => s.name), ...(ref ? [ref.text] : [])], 'line') : null;
  const top = (slide ? captionBand(C) : key?.band ?? 0) + (markAt >= 0 ? T.line + 6 : 8);

  // Slide form: labels in the first and last column are moved apart by hand, so none is lost or covered.
  const plot = Math.max(40, H - top - T.font - 16);
  const nudges = (values) => {
    const at = values.map((v) => ((scale.max - v) / (scale.max - scale.min)) * plot);
    return spread(at, T.line).map((y, i) => Math.round(y - at[i]));
  };
  const endNudge = slide ? nudges(ends.map((e) => e.value)) : [];
  const firstNudge = slide ? nudges(list.map((s) => s.values[firstOf(s)])) : [];
  // A label moved well away from its point gets a thin leader back to it.
  const placed = (shifts) => ({
    labelLayout: (p) => ({ hideOverlap: true, dy: shifts[p.dataIndex] ?? 0 }),
    labelLine: { show: false, lineStyle: { color: t.axis, width: 1 } },
  });
  const led = (dy) => (Math.abs(dy) >= 6 ? { labelLine: { show: true } } : null);
  const noteOn = slide && spec.note && markAt < 0 ? list.find((s) => s.hot) ?? list[0] : null;
  const endLabel = { distance: 10, fontSize: T.font, width: endWidth, overflow: 'truncate', ellipsis: '…' };
  const quiet = { quiet: { color: t.ink2, fontSize: T.font, fontWeight: 400, lineHeight: T.line } };

  const series = list.map((s, si) => {
    const color = colors[si];
    const first = firstOf(s), last = lastOf(s);
    const weight = { color: slide || s.hot ? t.ink : t.ink2, fontWeight: s.hot ? 600 : 400 };
    const slideLabel = (i) => {
      if (i === last) {
        const note = s === noteOn ? `\n{quiet|${safe(spec.note)}}` : '';
        return { ...endLabel, ...weight, show: true, position: 'right', formatter: () => endText(s) + note, rich: quiet };
      }
      if (i === first) return { show: true, position: 'left', formatter: () => F.fmt(s.values[i]) };
      if (i !== markAt) return null;
      const above = list.every((o) => o === s || !(o.values[i] > s.values[i]));
      return { show: true, position: above ? 'top' : 'bottom', formatter: () => F.fmt(s.values[i]), ...onSurface(C) };
    };
    return {
      type: 'line', name: s.name, cursor: C.cursor, z: s.hot ? 4 : s.other ? 2 : 3, connectNulls: false,
      symbol: 'circle', symbolSize: T.dot, showSymbol: slide || first === last,
      lineStyle: { width: 2, color, type: slide && s.other ? 'dashed' : 'solid', cap: 'round', join: 'round' },
      itemStyle: { color, borderColor: t.surface, borderWidth: 2 },
      emphasis: { lineStyle: { width: 2 } },
      ...(slide
        ? { label: { distance: 8, color: t.ink, fontSize: T.font }, ...placed({ [first]: firstNudge[si], [last]: endNudge[si] }) }
        : { endLabel: { ...endLabel, ...weight, show: endShown, formatter: () => endText(s) }, labelLayout: { moveOverlap: 'shiftY' } }),
      data: s.values.map((v, i) => {
        if (!Number.isFinite(v)) return { value: null };
        const item = {
          value: v,
          pick: pointPick(C, keys, cats, s, i),
          tip: { title: cats[i], rows: [{ name: single ? name : s.name, value: F.fmt(v), color }] },
        };
        if (!slide) return item;
        const label = slideLabel(i);
        const moved = i === last ? led(endNudge[si]) : i === first ? led(firstNudge[si]) : null;
        return { ...item, symbol: label ? 'circle' : 'none', ...(label && { label }), ...moved };
      }),
    };
  });

  if (ref) {
    const end = keys.length - 1;
    series.push({
      type: 'line', name: ref.text, silent: true, z: 1, tooltip: { show: false }, emphasis: { disabled: true },
      symbol: 'circle', symbolSize: 1, showSymbol: slide,
      lineStyle: { width: 1, color: t.muted, type: 'solid' }, itemStyle: { color: t.muted },
      ...(slide
        ? placed({ [end]: endNudge[list.length] })
        : { endLabel: { ...endLabel, show: endShown, color: t.ink2, formatter: () => ref.text }, labelLayout: { moveOverlap: 'shiftY' } }),
      data: keys.map((_, i) => (slide && i === end
        ? { value: ref.value, label: { ...endLabel, show: true, position: 'right', color: t.ink2, formatter: () => ref.text }, ...led(endNudge[list.length]) }
        : { value: ref.value, symbol: 'none' })),
    });
  }

  if (markAt >= 0 && series.length) {
    const where = markAt / Math.max(1, keys.length - 1);
    const text = (spec.mark.label ?? cats[markAt]) + (slide && spec.note ? ` · ${spec.note}` : '');
    const change = rule(C, { xAxis: markAt }, text, 'end');
    change.label.align = where > 0.6 ? 'right' : where < 0.4 ? 'left' : 'center';
    series[0].markLine = markLines([change]);
  }

  const firstRoom = slide ? widest(list.map((s) => F.fmt(s.values[firstOf(s)])), T.font) + 16 : 2;
  const lastTick = Math.ceil(textWidth(cats[cats.length - 1] ?? '', T.font) / 2) + 4; // the last x label is centred on the plot's end
  return {
    grid: { left: firstRoom, right: endShown ? Math.max(endWidth + 18, lastTick) : lastTick, top, bottom: 2, containLabel: true },
    xAxis: categoryAxis(C, xPicks(C, keys, cats), { boundaryGap: false, axisLabel: { hideOverlap: true } }),
    yAxis: valueAxis(C, !slide, scale),
    series,
    ...(!slide && { tooltip: tooltip(C, 'cross') }),
    ...(key && { legend: key.option }),
    ...(slide && { graphic: caption(C, name) }),
  };
}

function stackedChart(C) {
  const { spec, data, t, T, F, slide, W } = C;
  const keys = data.x ?? [];
  const cats = keys.map(labeler(spec.x, keys));
  const horizontal = !isOrdered(spec.x, keys);
  const list = seriesList(C, { slots: MAX_SERIES, additive: true });
  const colors = seriesColors(C, list);
  const at = (s, i) => (Number.isFinite(s.values[i]) ? s.values[i] : 0);
  const totals = keys.map((_, i) => list.reduce((sum, s) => sum + at(s, i), 0));
  const outer = (i, sign) => list.findLastIndex((s) => at(s, i) * sign > 0);
  const named = horizontal ? 0 : keys.length - 1; // slide form: the stack that carries the series names
  const band = (W - 16) / Math.max(1, keys.length);
  const totalsFit = horizontal || widest(totals.map(F.fmt), T.font) + 6 <= band;
  const nameRoom = slide ? Math.round(Math.min(W * 0.3, widest(list.map((s) => s.name), T.font) + 6)) : 0;
  const key = slide ? null : legend(C, list.map((s) => s.name), 'box');

  const series = list.map((s, si) => ({
    type: 'bar', stack: 'all', name: s.name, barMaxWidth: T.bar, barCategoryGap: '30%', cursor: C.cursor,
    itemStyle: { color: colors[si], borderColor: t.surface, borderWidth: 1 },
    ...(slide && {
      label: { color: t.ink, fontSize: T.font, width: nameRoom, overflow: 'truncate', ellipsis: '…', formatter: () => s.name },
      labelLayout: { moveOverlap: horizontal ? 'shiftX' : 'shiftY' },
      labelLine: { show: true, lineStyle: { color: t.axis, width: 1 } },
    }),
    data: s.values.map((v, i) => {
      const value = Number.isFinite(v) ? v : null;
      const radius = si === outer(i, 1) ? roundEnd(horizontal, true) : si === outer(i, -1) ? roundEnd(horizontal, false) : 0;
      return {
        value,
        itemStyle: isThin(s.n?.[i]) ? hollow(colors[si], radius) : { borderRadius: radius },
        ...(slide && i === named && value && { label: { show: true, position: horizontal ? 'top' : 'right', distance: 10 } }),
        pick: pointPick(C, keys, cats, s, i),
        tip: { title: cats[i], rows: [{ name: s.name, value: F.fmt(value), color: colors[si] }], total: { name: 'Total', value: F.fmt(totals[i]) } },
      };
    }),
  }));
  if (slide && totalsFit) {
    series.push({
      type: 'bar', stack: 'all', name: 'Total', silent: true, barMaxWidth: T.bar, itemStyle: { color: 'transparent' },
      label: { show: true, position: horizontal ? 'right' : 'top', distance: 6, color: t.ink, fontSize: T.font, formatter: (p) => F.fmt(totals[p.dataIndex]) },
      data: totals.map(() => 0),
    });
  }

  const categories = categoryAxis(C, xPicks(C, keys, cats), horizontal
    ? { inverse: true, axisLabel: { width: rowLabelWidth(C) } }
    : { axisLabel: { hideOverlap: true, width: Math.max(28, Math.floor(band) - 4) } });
  const values = valueAxis(C, !slide || !totalsFit);
  const top = (slide ? captionBand(C) : key.band) + (horizontal ? (slide ? T.line + 6 : 2) : T.line + 2);
  const right = horizontal ? (slide ? widest(totals.map(F.fmt), T.font) + 12 : 14) : (slide ? nameRoom + 16 : 8);
  return {
    grid: { left: 2, right, top, bottom: 2, containLabel: true },
    xAxis: horizontal ? values : categories,
    yAxis: horizontal ? categories : values,
    series,
    ...(!slide && { tooltip: tooltip(C, 'band'), legend: key.option }),
    ...(slide && { graphic: caption(C, measureName(C)) }),
  };
}

// ---------------------------------------------------------------------------------------------
// heatmap: two dimensions, one number per cell

function heatmap(C) {
  const { spec, data, t, T, F, slide, W } = C;
  const xs = data.x ?? [], ys = data.y ?? [];
  const xText = xs.map(labeler(spec.x, xs)), yText = ys.map(labeler(spec.series, ys));
  const xIndex = new Map(xs.map((k, i) => [String(k), i])), yIndex = new Map(ys.map((k, i) => [String(k), i]));
  const name = measureName(C);
  const overall = data.overall?.value;
  const diverging = !isAdditive(spec.measure) && Number.isFinite(overall);
  const cells = (data.cells ?? [])
    .map(([x, y, value, n]) => ({ x: xIndex.get(String(x)), y: yIndex.get(String(y)), value, n, thin: isThin(n) }))
    .filter((c) => c.x !== undefined && c.y !== undefined && Number.isFinite(c.value));
  const solid = cells.filter((c) => !c.thin).map((c) => c.value);
  // One hue from little to a lot, or two hues around the overall value with as many steps on each side.
  const steps = diverging ? divergingSteps(t, 3) : sequentialSteps(t, 7);
  const reach = diverging ? Math.max(1e-9, ...solid.map((v) => Math.abs(v - overall))) : 0;
  const low = Math.min(0, ...solid), high = Math.max(low + 1e-9, ...solid);
  const stepOf = (value) => (diverging
    ? 3 + Math.max(-3, Math.min(3, Math.round(((value - overall) / reach) * 3)))
    : Math.min(steps.length - 1, Math.floor(((value - low) / (high - low)) * steps.length)));
  const rowLabels = Math.min(slide ? 200 : 150, Math.round(W * 0.3), widest(yText, T.font) + 4);
  const cellWidth = (W - rowLabels - 16) / Math.max(1, xs.length);
  const numbers = widest(solid.map(F.fmt), T.font) + 8 <= cellWidth;
  const headWidth = Math.max(24, Math.floor(cellWidth) - 2);

  const items = cells.map((c) => {
    const step = c.thin ? -1 : stepOf(c.value);
    const title = `${yText[c.y]} · ${xText[c.x]}`;
    return {
      value: [c.x, c.y, c.value, step],
      label: { show: numbers && !c.thin, ...(!c.thin && { color: inkOn(steps[step]) }) },
      pick: {
        key: xs[c.x], label: title, value: c.value, n: c.n,
        filter: both(condition(spec.x, xs[c.x]), condition(spec.series, ys[c.y])),
        series: { key: ys[c.y], label: yText[c.y] },
      },
      tip: {
        title,
        rows: c.thin ? [] : [{ name, value: F.fmt(c.value), color: steps[step] }],
        note: [diverging && !c.thin ? `Overall ${F.fmt(overall)}` : '', evidence(c)].filter(Boolean).join(' · '),
      },
    };
  });

  const axisLabel = { color: slide ? t.ink : t.ink2, fontSize: T.font, fontFamily: t.font, overflow: 'truncate', ellipsis: '…', interval: 0 };
  const axis = { type: 'category', axisLine: { show: false }, axisTick: { show: false }, splitLine: { show: false } };
  return {
    grid: { left: 2, right: 2, top: slide ? captionBand(C) : 2, bottom: 2, containLabel: true },
    xAxis: { ...axis, position: 'top', data: xText, axisLabel: {
      ...axisLabel, width: headWidth, margin: 8, lineHeight: T.line, formatter: (v) => twoLines(v, headWidth, T.font),
    } },
    yAxis: { ...axis, inverse: true, data: yText, axisLabel: { ...axisLabel, width: rowLabels, margin: 10 } },
    visualMap: {
      show: false, type: 'piecewise', dimension: 3, seriesIndex: 0,
      pieces: steps.map((color, value) => ({ value, color })), outOfRange: { color: 'transparent' },
    },
    series: [{
      type: 'heatmap', name, data: items, cursor: C.cursor,
      label: { show: true, fontSize: T.font, formatter: (p) => F.fmt(p.value[2]) },
      itemStyle: { borderColor: t.surface, borderWidth: 2, borderRadius: 2 },
      emphasis: { itemStyle: { borderColor: t.ink, borderWidth: 1 } },
    }],
    ...(!slide && { tooltip: tooltip(C, 'item') }),
    ...(slide && { graphic: caption(C, diverging ? `${name}, overall ${F.fmt(overall)}` : name) }),
  };
}

// ---------------------------------------------------------------------------------------------
// waterfall and the mix / like-for-like bridge: one renderer

const BRIDGE_WORDS = { mix: 'Shift in where volume goes', rate: 'Like-for-like change' };

/** Both shapes as {start, steps, end}: a bridge is a waterfall with two steps. */
export function flowOf(spec, data) {
  if (spec.type !== 'bridge') return { start: data.start, steps: data.steps ?? [], end: data.end };
  const part = (key) => {
    const raw = data[key];
    const delta = typeof raw === 'number' ? raw : raw?.delta ?? raw?.value;
    return { key, label: (typeof raw === 'object' && raw?.label) || BRIDGE_WORDS[key], delta };
  };
  return { start: data.start, steps: [part('mix'), part('rate')], end: data.end };
}

function waterfall(C) {
  const { spec, data, t, T, F, slide, W, H } = C;
  const flow = flowOf(spec, data);
  const marked = highlights(spec);
  const name = measureName(C);
  const totalOf = (end, fallback) => ({ label: end?.label ?? fallback, to: end?.value ?? 0, from: 0, total: true });
  let level = flow.start?.value ?? 0;
  const steps = flow.steps.filter((s) => Number.isFinite(s.delta)).map((s) => {
    const key = s.key !== undefined ? s.key : s.label;
    const from = level;
    level += s.delta;
    return { key, label: s.label ?? '(blank)', delta: s.delta, from, to: level, hot: marked(key, s.label), filter: s.filter ?? condition(spec.x, key) };
  });
  if (!steps.some((s) => s.hot) && steps.length) {
    steps.reduce((a, b) => (Math.abs(b.delta) > Math.abs(a.delta) ? b : a)).hot = true; // no driver named: the largest move is it
  }
  const bars = [totalOf(flow.start, 'Start'), ...steps, totalOf(flow.end, 'End')];
  const band = (W - 16) / bars.length;
  const texts = bars.map((b) => (b.total ? F.fmt(b.to) : F.fmtDelta(b.delta)));
  const everyBar = widest(texts, T.font) + 6 <= band && (slide || spec.labels === 'all');
  const shown = everyBar ? new Set(bars.keys()) : spec.labels === 'none' ? new Set()
    : new Set(bars.flatMap((b, i) => (b.total || b.hot ? [i] : [])).slice(0, 4));

  // The scale is fixed here, so a very short bar can be given corners no rounder than it is tall.
  const levels = bars.flatMap((b) => [b.from, b.to]);
  const scale = niceScale(Math.min(...levels), Math.max(...levels), true);
  const top = (slide ? captionBand(C) : 0) + T.line + 8;
  const plot = Math.max(40, H - top - 2 * T.line - 14);
  const corner = (b) => Math.min(RADIUS, Math.floor(((Math.abs(b.to - b.from) / (scale.max - scale.min)) * plot) / 2));

  // Floating bars are stacks: a see-through base, then the bar; a bar that crosses zero is split in two.
  const base = [], body = [], spill = [];
  bars.forEach((b, i) => {
    const lo = Math.min(b.from, b.to), hi = Math.max(b.from, b.to), up = b.to >= b.from;
    const color = b.total ? t.ink2 : b.hot ? t.accent : t.deemph;
    const crossing = lo < 0 && hi > 0;
    base.push(crossing ? 0 : lo >= 0 ? lo : hi);
    spill.push(crossing ? { value: up ? lo : hi, itemStyle: { color } } : { value: null });
    body.push({
      value: crossing ? (up ? hi : lo) : lo >= 0 ? hi - lo : lo - hi,
      itemStyle: { color, borderRadius: roundEnd(false, up, corner(b)) },
      label: { show: shown.has(i), position: up ? 'top' : 'bottom', color: slide || b.total || b.hot ? t.ink : t.ink2, fontWeight: b.hot ? 600 : 400 },
      ...(!b.total && { pick: { key: b.key, label: b.label, filter: b.filter, value: b.delta } }),
      tip: {
        title: b.label,
        rows: [{ name: b.total ? name : 'Change', value: texts[i], color }],
        note: b.total ? '' : `From ${F.fmt(b.from)} to ${F.fmt(b.to)}`,
      },
    });
  });
  const part = { type: 'bar', stack: 'flow', barMaxWidth: T.bar, barCategoryGap: '30%' };
  const helper = { silent: true, tooltip: { show: false }, emphasis: { disabled: true } };
  const labelWidth = Math.max(28, Math.floor(band) - 4);
  return {
    grid: { left: 2, right: 8, top, bottom: 2, containLabel: true },
    xAxis: categoryAxis(C, bars.map((b, i) => ({ label: b.label, hot: b.hot, pick: body[i].pick, tip: body[i].tip })), {
      axisLabel: { width: labelWidth, lineHeight: T.line, formatter: (v) => twoLines(v, labelWidth, T.font) },
    }),
    yAxis: valueAxis(C, !everyBar, scale),
    series: [
      { type: 'line', name: 'Running total', step: 'end', symbol: 'none', z: 1, ...helper, lineStyle: { color: t.axis, width: 1, type: 'solid' }, data: bars.map((b) => b.to) },
      { ...part, ...helper, name: 'Base', itemStyle: { color: 'transparent' }, data: base },
      {
        ...part, name, cursor: C.cursor, data: body,
        label: { distance: 4, fontSize: T.font, formatter: (p) => texts[p.dataIndex], ...onSurface(C) },
        labelLayout: { hideOverlap: true },
      },
      ...(spill.some((s) => s.value !== null) ? [{ ...part, ...helper, name: 'Across zero', data: spill }] : []),
    ],
    ...(!slide && { tooltip: tooltip(C, 'band') }),
    ...(slide && { graphic: caption(C, name) }),
  };
}

// ---------------------------------------------------------------------------------------------
// dumbbell: before -> after per segment

function dumbbell(C) {
  const { spec, data, t, T, F, slide } = C;
  const source = data.rows ?? [];
  const label = labeler(spec.x, source.map((r) => (r.key !== undefined ? r.key : r.label)));
  const marked = highlights(spec);
  const names = [data.a_label ?? 'Before', data.b_label ?? 'After'];
  const rows = source.map((r) => {
    const key = r.key !== undefined ? r.key : r.label;
    const text = label(r.label ?? key);
    return { ...r, key, label: text, hot: marked(key, text) && !isThin(r.n_a) && !isThin(r.n_b), filter: r.filter ?? condition(spec.x, key) };
  });
  const anyHot = rows.some((r) => r.hot);
  // One hue, two shades: the earlier end nearer the surface, the later end full strength.
  const early = t.seq[t.dark ? 10 : 3], late = anyHot ? t.accent : t.series[0];
  const shade = (r, end) => (anyHot && !r.hot ? (end === 'a' ? t.deemph : t.muted) : end === 'a' ? early : late);
  const labelled = slide || spec.labels === 'all' ? new Set(rows.keys())
    : spec.labels === 'none' ? new Set() : new Set(rows.flatMap((r, i) => (r.hot ? [i] : [])).slice(0, 2));
  const noteAt = slide && spec.note ? Math.max(0, rows.findIndex((r) => r.hot)) : -1;
  // One label per row, right of the row's rightmost dot: "7.1% → 25%".
  const texts = rows.map((r, i) => `${F.fmt(r.a)} → ${F.fmt(r.b)}`
    + (slide && (isThin(r.n_a) || isThin(r.n_b)) ? `  {quiet|n = ${count(Math.min(r.n_a ?? Infinity, r.n_b ?? Infinity))}}` : '')
    + (i === noteAt ? `  {quiet|${safe(spec.note)}}` : ''));
  const room = Math.max(8, ...rows.map((_, i) => (labelled.has(i) ? textWidth(texts[i].replace(/\{quiet\||\}/g, ''), T.font) + 14 : 0)));

  const dots = (end) => rows.map((r, i) => {
    const value = r[end], n = r[`n_${end}`], color = shade(r, end);
    const rightmost = end === 'b' ? !(r.a > r.b) : r.a > r.b;
    return {
      value: [value, i],
      itemStyle: isThin(n) ? { color: t.surface, borderColor: color, borderWidth: 1.5 } : { color, borderColor: t.surface, borderWidth: 2 },
      label: { show: rightmost && labelled.has(i) && Number.isFinite(r.a) && Number.isFinite(r.b), color: slide || r.hot ? t.ink : t.ink2, fontWeight: r.hot ? 600 : 400 },
      pick: { key: r.key, label: r.label, filter: r.filter, value, n },
      tip: {
        title: r.label,
        rows: [{ name: names[end === 'a' ? 0 : 1], value: F.fmt(value), color }],
        ...(end === 'b' && Number.isFinite(r.a) && Number.isFinite(r.b) && { total: { name: 'Change', value: F.fmtDelta(r.b - r.a) } }),
        note: evidence({ n }),
      },
    };
  });
  const series = ['a', 'b'].map((end, si) => ({
    type: 'scatter', name: names[si], data: dots(end), symbol: 'circle', symbolSize: T.dot, cursor: C.cursor, z: 3 + si,
    itemStyle: { color: end === 'a' ? early : late },
    label: {
      position: 'right', distance: 8, fontSize: T.font, formatter: (p) => texts[p.dataIndex],
      rich: { quiet: { color: t.ink2, fontSize: T.font, fontWeight: 400 } },
    },
  }));
  series[0].markLine = {
    silent: true, symbol: 'none', animation: false, emphasis: { disabled: true }, label: { show: false },
    data: rows.flatMap((r, i) => (Number.isFinite(r.a) && Number.isFinite(r.b)
      ? [[{ coord: [r.a, i], lineStyle: { color: shade(r, 'a'), width: 2, type: 'solid' } }, { coord: [r.b, i] }]] : [])),
  };
  const items = rows.map((r, i) => ({ label: r.label, hot: r.hot, pick: series[1].data[i].pick, tip: mergeTips([series[0].data[i].tip, series[1].data[i].tip]) }));
  const key = slide ? null : legend(C, names, 'dot');
  return {
    grid: { left: rowLabelPad(C, anyHot), right: room, top: slide ? captionBand(C) : key.band, bottom: 2, containLabel: true },
    // Slide form: no axis, so the scale hugs the data and the labels take the room to the right of it.
    xAxis: valueAxis(C, !slide, slide ? { min: (v) => v.min - (v.max - v.min || 1) * 0.06, max: (v) => v.max } : { scale: true }),
    yAxis: categoryAxis(C, items, { inverse: true, axisLine: { show: false }, axisLabel: { width: rowLabelWidth(C) } }),
    series,
    ...(!slide && { tooltip: tooltip(C, 'band'), legend: key.option }),
    ...(slide && { graphic: caption(C, measureName(C), [{ name: names[0], color: early }, { name: names[1], color: late }]) }),
  };
}

// ---------------------------------------------------------------------------------------------
// hist and scatter: number against number

function histogram(C) {
  const { spec, data, t, T, slide, W } = C;
  const bins = (data.bins ?? []).filter((b) => Number.isFinite(b.lo) && Number.isFinite(b.hi));
  const total = bins.reduce((sum, b) => sum + (b.n || 0), 0);
  const first = bins[0].lo, last = bins[bins.length - 1].hi;
  const width = bins[0].hi - bins[0].lo;
  const even = bins.every((b) => Math.abs(b.hi - b.lo - width) < Math.abs(width) * 1e-6);
  const texts = bins.map((b) => count(b.n || 0));
  const everyBar = slide && widest(texts, T.font) + 6 <= (W - 16) / bins.length;
  const col = spec.x?.col;
  const apart = Math.abs(data.mean - data.median) > (last - first) * 0.16;
  const items = bins.map((b, i) => ({
    value: [(b.lo + b.hi) / 2, b.n || 0],
    pick: {
      key: [b.lo, b.hi], label: `${plain(b.lo)} to ${plain(b.hi)}`, n: b.n, value: b.n,
      filter: col ? { all: [{ col, op: '>=', value: b.lo }, { col, op: i === bins.length - 1 ? '<=' : '<', value: b.hi }] } : null,
    },
    tip: {
      title: `${plain(b.lo)} to ${plain(b.hi)}`,
      rows: [{ name: 'Rows', value: count(b.n || 0), color: t.series[0] }],
      note: total ? `${NUM.pct1.format((b.n || 0) / total)} of all rows` : '',
    },
  }));
  return {
    grid: { left: 2, right: T.font + 4, top: (slide ? captionBand(C) : 0) + T.line + 8, bottom: col ? T.line + 6 : 2, containLabel: true },
    xAxis: {
      type: 'value', min: first, max: last, ...(even && bins.length <= 14 && { interval: width }),
      name: col ?? '', nameLocation: 'middle', nameGap: T.line + 10, nameTextStyle: { color: t.ink2, fontSize: T.font, fontFamily: t.font },
      axisLine: { show: true, lineStyle: { color: t.axis, width: 1 } }, axisTick: { show: false }, splitLine: { show: false },
      axisLabel: { color: slide ? t.ink : t.ink2, fontSize: T.font, fontFamily: t.font, hideOverlap: true, formatter: plain },
    },
    yAxis: valueAxis(C, !everyBar, { axisLabel: { formatter: plain } }),
    series: [{
      type: 'bar', name: 'Rows', data: items, barMaxWidth: T.bar, barCategoryGap: 2, cursor: C.cursor,
      itemStyle: { color: t.series[0], borderRadius: roundEnd(false, true) },
      label: { show: everyBar, position: 'top', distance: 4, color: t.ink, fontSize: T.font, formatter: (p) => texts[p.dataIndex], ...onSurface(C) },
      markLine: markLines([
        Number.isFinite(data.median) && rule(C, { xAxis: data.median }, `Median ${plain(data.median)}`, 'end'),
        apart && Number.isFinite(data.mean) && rule(C, { xAxis: data.mean }, `Mean ${plain(data.mean)}`, 'end'),
      ]),
    }],
    ...(!slide && { tooltip: tooltip(C, 'item') }),
    ...(slide && { graphic: caption(C, 'Rows') }),
  };
}

function scatter(C) {
  const { spec, data, t, T, F, slide } = C;
  const marked = highlights(spec);
  const xName = data.x_label ?? spec.x?.col ?? 'x', yName = data.y_label ?? measureName(C);
  const points = (data.points ?? []).filter((p) => Number.isFinite(p[0]) && Number.isFinite(p[1])).map(([x, y, label, key]) => {
    const raw = key !== undefined ? key : label;
    return { x, y, key: raw, label: label == null ? '' : String(label), hot: marked(raw, label) };
  });
  const anyHot = points.some((p) => p.hot);
  const named = new Set(spec.labels === 'none' ? [] : points.filter((p) => p.hot).slice(0, 4));
  const xs = points.map((p) => p.x);
  const middle = (Math.min(...xs) + Math.max(...xs)) / 2;
  const layer = (hot) => ({
    type: 'scatter', name: hot ? 'Highlighted' : yName, symbol: 'circle', symbolSize: T.dot, cursor: C.cursor, z: hot ? 4 : 3,
    itemStyle: { color: hot ? t.accent : anyHot ? t.deemph : t.series[0], borderColor: t.surface, borderWidth: 2 },
    label: { distance: 6, color: t.ink, fontSize: T.font, fontWeight: 600, formatter: (p) => p.data.pick.label, ...onSurface(C) },
    labelLayout: { hideOverlap: true },
    data: points.filter((p) => p.hot === hot).map((p) => ({
      value: [p.x, p.y],
      ...(named.has(p) && { label: { show: true, position: p.x > middle ? 'left' : 'right' } }),
      pick: { key: p.key, label: p.label, value: p.y, filter: null },
      tip: { title: p.label, rows: [{ name: yName, value: F.fmt(p.y) }, { name: xName, value: plain(p.x) }] },
    })),
  });
  const nameStyle = { color: t.ink2, fontSize: T.font, fontFamily: t.font };
  // No grid line at either maximum: with one there, the plot would read as a box.
  const quantity = { scale: true, splitLine: { show: true, showMaxLine: false, lineStyle: { color: t.line, width: 1, type: 'solid' } } };
  return {
    grid: { left: 2, right: T.small * 2.5, top: slide ? captionBand(C) + 4 : T.line + 12, bottom: T.line + 6, containLabel: true },
    xAxis: valueAxis(C, true, { ...quantity, name: xName, nameLocation: 'middle', nameGap: T.line + 10, nameTextStyle: nameStyle, axisLabel: { formatter: plain } }),
    // On a slide the caption names the y measure; on screen the axis does, set level above its top end.
    yAxis: valueAxis(C, true, slide ? quantity : { ...quantity, name: yName, nameLocation: 'end', nameGap: 12, nameTextStyle: { ...nameStyle, align: 'left' } }),
    series: [layer(false), ...(anyHot ? [layer(true)] : [])],
    ...(!slide && { tooltip: { ...tooltip(C, 'item'), triggerOn: 'none' } }),
    ...(slide && { graphic: caption(C, yName) }),
  };
}

// ---------------------------------------------------------------------------------------------
// Entry points

const BUILDERS = {
  bar: (C) => barChart(C, true),
  column: (C) => barChart(C, false),
  line: lineChart,
  stacked: stackedChart,
  heatmap,
  waterfall,
  bridge: waterfall,
  dumbbell,
  hist: histogram,
  scatter,
};

/** Every chart type of SPEC 9, in the order of its table. */
export const CHART_TYPES = Object.freeze(['bar', 'column', 'line', 'stacked', 'heatmap', 'waterfall', 'bridge', 'dumbbell', 'hist', 'scatter', 'table', 'number']);

/** True when the data holds nothing to draw (the caller shows a sentence instead of an empty frame). */
export function isEmpty(spec, data) {
  if (!data) return true;
  if (spec.plain) return plainEmpty(spec, data);
  const has = (list) => Array.isArray(list) && list.length > 0;
  switch (spec.type) {
    case 'bar': case 'column': case 'dumbbell': case 'table': return !has(data.rows);
    case 'line': case 'stacked': return !has(data.x) || !has(data.series);
    case 'heatmap': return !has(data.cells);
    case 'waterfall': case 'bridge': return !Number.isFinite(data.start?.value) || !Number.isFinite(data.end?.value);
    case 'hist': return !has(data.bins) || !data.bins.some((b) => Number.isFinite(b.lo) && Number.isFinite(b.hi));
    case 'scatter': return !has(data.points);
    case 'number': return !has(data.items);
    default: return true;
  }
}

/** The height a chart wants on screen so that no bar exceeds its thickness and no label is squeezed. */
export function preferredHeight(spec, data, mode = 'screen') {
  if (mode === 'slide') return SLOT.height;
  if (spec?.plain) return plainHeight(spec, data);
  const rows = (n) => Math.max(140, n * 30 + 44);
  switch (spec?.type) {
    case 'bar': return rows((data?.rows?.length ?? 0) + (data?.other ? 1 : 0));
    case 'dumbbell': return rows(data?.rows?.length ?? 0) + 24;
    case 'heatmap': return Math.max(160, (data?.y?.length ?? 0) * 38 + 36);
    case 'stacked': return isOrdered(spec.x, data?.x ?? []) ? 300 : rows(data?.x?.length ?? 0) + 24;
    default: return 300;
  }
}

export function specToOption(spec, data, tokens, mode = 'screen', opts = {}) {
  if (spec?.plain) return plainOption(spec, data, tokens, mode, opts);
  const build = BUILDERS[spec?.type];
  if (!build || isEmpty(spec, data)) return null;
  const slide = mode === 'slide';
  const defaults = formatters(data.format, data.currency);
  const C = {
    spec, data, t: tokens, slide, T: TYPE[slide ? 'slide' : 'screen'],
    F: { fmt: opts.fmt ?? defaults.fmt, fmtDelta: opts.fmtDelta ?? defaults.fmtDelta },
    W: opts.width ?? (slide ? SLOT.width : 640), H: opts.height ?? preferredHeight(spec, data, mode),
    cursor: !slide && opts.pickable !== false ? 'pointer' : 'default',
  };
  return {
    backgroundColor: 'transparent',
    textStyle: { fontFamily: tokens.font, fontSize: C.T.font, color: tokens.ink2 },
    animation: !slide, animationDuration: 280, animationDurationUpdate: 220, animationEasing: 'cubicOut',
    markLine: { z: 1 }, // rule lines (reference, change point, connectors) lie under the marks, like gridlines
    ...build(C),
  };
}

// ---------------------------------------------------------------------------------------------
// Tooltip content: built as DOM nodes with textContent, so text from data is never parsed as HTML

/** Several tips at one position (one per series) as a single tip. */
export function mergeTips(tips) {
  if (!tips.length) return { title: '', rows: [] };
  const notes = [...new Set(tips.map((tip) => tip.note).filter(Boolean))];
  return { title: tips[0].title, rows: tips.flatMap((tip) => tip.rows ?? []), total: tips.find((tip) => tip.total)?.total, note: notes.join(' · ') };
}

/** One tip -> its DOM node. Values lead (strong), names follow; a short stroke keys each series. */
export function tipNode(tip) {
  const el = (className, text) => {
    const node = document.createElement('div');
    node.className = className;
    if (text != null) node.textContent = text;
    return node;
  };
  const box = el('cd-tip');
  if (tip.title) box.append(el('cd-tip-title', tip.title));
  const keyed = (tip.rows ?? []).some((row) => row.color);
  const line = (row, className) => {
    const node = el(className);
    if (keyed) {
      const key = el('cd-tip-key');
      if (row.color) key.style.background = row.color;
      node.append(key);
    }
    node.append(el('cd-tip-name', row.name), el('cd-tip-value', row.value));
    return node;
  };
  for (const row of tip.rows ?? []) box.append(line(row, 'cd-tip-row'));
  if (tip.total) box.append(line(tip.total, 'cd-tip-row cd-tip-total'));
  if (tip.note) box.append(el('cd-tip-note', tip.note));
  return box;
}
