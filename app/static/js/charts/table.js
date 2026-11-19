// The plain-HTML chart forms: the table twin of every chart, and number tiles.
//
// Contract
//   tableModel(spec, data, {fmt, fmtDelta}) -> {columns: [{name, numeric}], rows: [[text, ...]], note} | null
//     Pure. The same numbers the chart draws, as text; the first cell of a row is its heading.
//   <ChartTable spec data fmt fmtDelta label />   renders that model (and is itself the `table` chart).
//   <NumberTiles data mode />                     renders the `number` chart: one tile per item
//     {label, value, format, delta?}; delta is a number or {value, label?, good?: 'up' | 'down'}.
//     Without `good` a change is shown in neutral ink; with it, in the status colour plus an arrow.
// Everything is rendered as text nodes; nothing from the data is ever parsed as HTML.

import { html } from '../lib.js';
import { plainTable } from './plain.js';
import { flowOf, formatters, labeler, measureName, plain } from './render.js';
import { numberFormat } from '../locale.js';

const SCATTER_ROWS = 100;
const whole = { format: (v) => numberFormat({ maximumFractionDigits: 0 }).format(v) };   // the page's locale (locale.js)
const rowsOf = (n) => (Number.isFinite(n) ? whole.format(n) : '');
const keyOf = (row) => (row.key !== undefined ? row.key : row.label);
const text = (name) => ({ name, numeric: false });
const number = (name) => ({ name, numeric: true });

export function tableModel(spec, data, opts = {}) {
  if (!spec || !data) return null;
  if (spec.plain) return plainTable(spec, data);
  const defaults = formatters(data.format, data.currency);
  const fmt = opts.fmt ?? defaults.fmt, fmtDelta = opts.fmtDelta ?? defaults.fmtDelta;
  const name = measureName({ spec, data });
  const dim = spec.x?.col ?? 'Segment';

  switch (spec.type) {
    case 'bar':
    case 'column': {
      const label = labeler(spec.x, (data.rows ?? []).map(keyOf));
      const line = (title, r) => [title, fmt(r.value), rowsOf(r.n)];
      return {
        columns: [text(dim), number(name), number('Rows')],
        rows: [
          ...(data.rows ?? []).map((r) => line(label(r.label ?? r.key), r)),
          ...(data.other ? [line(data.other.label ?? 'Other', data.other)] : []),
          ...(data.overall ? [line('Overall', data.overall)] : []),
        ],
      };
    }
    case 'line':
    case 'stacked': {
      const label = labeler(spec.x, data.x ?? []);
      const series = data.series ?? [];
      return {
        columns: [text(dim), ...series.map((s) => number(s.name ?? '(blank)'))],
        rows: (data.x ?? []).map((key, i) => [label(key), ...series.map((s) => fmt(s.values?.[i]))]),
      };
    }
    case 'heatmap': {
      const xs = data.x ?? [], ys = data.y ?? [];
      const xLabel = labeler(spec.x, xs), yLabel = labeler(spec.series, ys);
      const at = (x, y) => JSON.stringify([x, y]);
      const cells = new Map((data.cells ?? []).map(([x, y, value, n]) => [at(x, y), { value, n }]));
      const cell = (x, y) => {
        const c = cells.get(at(x, y));
        if (!c || !Number.isFinite(c.value)) return '';
        return fmt(c.value);   // the value as it is: no judgement of how many rows it rests on (agent page, defects-words 6)
      };
      return {
        columns: [text(spec.series?.col ?? 'Segment'), ...xs.map((x) => number(xLabel(x)))],
        rows: ys.map((y) => [yLabel(y), ...xs.map((x) => cell(x, y))]),
        note: `${name} by ${spec.series?.col ?? 'row'} and ${dim}.`,
      };
    }
    case 'waterfall':
    case 'bridge': {
      const flow = flowOf(spec, data);
      let level = flow.start?.value ?? 0;
      return {
        columns: [text('Step'), number('Change'), number(name)],
        rows: [
          [flow.start?.label ?? 'Start', '', fmt(flow.start?.value)],
          ...flow.steps.filter((s) => Number.isFinite(s.delta)).map((s) => {
            level += s.delta;
            return [s.label ?? '(blank)', fmtDelta(s.delta), fmt(level)];
          }),
          [flow.end?.label ?? 'End', '', fmt(flow.end?.value)],
        ],
      };
    }
    case 'dumbbell': {
      const label = labeler(spec.x, (data.rows ?? []).map(keyOf));
      return {
        columns: [text(dim), number(data.a_label ?? 'Before'), number(data.b_label ?? 'After'), number('Change')],
        rows: (data.rows ?? []).map((r) => [label(r.label ?? r.key), fmt(r.a), fmt(r.b), fmtDelta(r.b - r.a)]),
      };
    }
    case 'hist': {
      const bins = data.bins ?? [];
      const total = bins.reduce((sum, b) => sum + (b.n || 0), 0);
      const share = formatters('percent').fmt;
      return {
        columns: [number('From'), number('To'), number('Rows'), number('Share of rows')],
        rows: bins.map((b) => [plain(b.lo), plain(b.hi), rowsOf(b.n), total ? share((b.n || 0) / total) : '']),
        note: [Number.isFinite(data.median) && `Typical ${plain(data.median)}`, Number.isFinite(data.mean) && `average ${plain(data.mean)}`]
          .filter(Boolean).join(', '),
      };
    }
    case 'scatter': {
      const points = data.points ?? [];
      return {
        columns: [text('Point'), number(data.x_label ?? spec.x?.col ?? 'x'), number(data.y_label ?? name)],
        rows: points.slice(0, SCATTER_ROWS).map(([x, y, label]) => [label ?? '', plain(x), fmt(y)]),
        note: points.length > SCATTER_ROWS ? `First ${SCATTER_ROWS} of ${rowsOf(points.length)} points` : '',
      };
    }
    case 'number':
      return {
        columns: [text('Number'), number('Value'), number('Change')],
        rows: (data.items ?? []).map((item) => {
          const change = changeOf(item);
          return [item.label ?? '', formatters(item.format).fmt(item.value), change ? [change.text, change.label].filter(Boolean).join(' ') : ''];
        }),
      };
    case 'table': {
      const columns = (data.columns ?? []).map((c) => (typeof c === 'string' ? { name: c } : c));
      const rows = data.rows ?? [];
      const numeric = columns.map((_, i) => rows.some((r) => typeof r[i] === 'number') && rows.every((r) => r[i] == null || typeof r[i] === 'number'));
      return {
        columns: columns.map((c, i) => ({ name: c.name ?? '', numeric: numeric[i] })),
        rows: rows.map((r) => columns.map((c, i) => (r[i] == null ? '' : typeof r[i] === 'number' ? formatters(c.format).fmt(r[i]) : String(r[i])))),
      };
    }
    default:
      return null;
  }
}

/** A tile's change as {text, label, tone, up}; null when the item has none. */
function changeOf(item) {
  const raw = typeof item.delta === 'number' ? { value: item.delta } : item.delta;
  if (!raw || !Number.isFinite(raw.value)) return null;
  const up = raw.value > 0;
  const tone = raw.good && raw.value !== 0 ? (up === (raw.good === 'up') ? 'good' : 'bad') : 'plain';
  return { text: formatters(item.format).fmtDelta(raw.value), label: raw.label ?? '', tone, up, flat: raw.value === 0 };
}

export function ChartTable({ spec, data, fmt, fmtDelta, label, class: className }) {
  const model = tableModel(spec, data, { fmt, fmtDelta });
  if (!model || !model.rows.length) return html`<p class="cd-chart-empty">No rows</p>`;
  const align = (i) => (model.columns[i]?.numeric ? 'cd-num' : undefined);
  return html`
    <div class=${['cd-table-wrap', className].filter(Boolean).join(' ')} role="region" tabindex="0"
      aria-label=${`${label ?? spec.title ?? 'Chart'}, as a table`}>
      <table class="cd-table">
        <thead>
          <tr>${model.columns.map((c, i) => html`<th scope="col" class=${align(i)}>${c.name}</th>`)}</tr>
        </thead>
        <tbody>
          ${model.rows.map((row) => html`
            <tr>${row.map((cell, i) => (i === 0
              ? html`<th scope="row" class=${align(i)}>${cell}</th>`
              : html`<td class=${align(i)}>${cell}</td>`))}</tr>`)}
        </tbody>
      </table>
      ${model.note && html`<p class="cd-table-note">${model.note}</p>`}
    </div>`;
}

const Arrow = ({ up }) => html`
  <svg class="cd-tile-arrow" viewBox="0 0 10 10" width="10" height="10" aria-hidden="true">
    <path d=${up ? 'M5 1.5 9 8.5H1z' : 'M5 8.5 1 1.5h8z'} />
  </svg>`;

export function NumberTiles({ data, mode = 'screen', class: className }) {
  const items = data?.items ?? [];
  if (!items.length) return html`<p class="cd-chart-empty">No rows</p>`;
  return html`
    <div class=${['cd-tiles', mode === 'slide' && 'cd-tiles-slide', className].filter(Boolean).join(' ')}>
      ${items.map((item) => {
        const value = formatters(item.format).fmt(item.value);
        const change = changeOf(item);
        return html`
          <div class="cd-tile">
            <div class="cd-tile-label">${item.label}</div>
            <div class=${value.length > 8 ? 'cd-tile-value cd-tile-value-long' : 'cd-tile-value'}>${value}</div>
            ${change && html`
              <div class="cd-tile-change" data-tone=${change.tone}>
                ${!change.flat && html`<${Arrow} up=${change.up} />`}
                <span class="cd-tile-delta">${change.text}</span>
                ${change.label && html`<span class="cd-tile-versus">${change.label}</span>`}
              </div>`}
          </div>`;
      })}
    </div>`;
}
