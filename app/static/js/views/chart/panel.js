// A chart of a table: the body of a chart board in the path (boards are registered in board.js of this folder).
//
//   <ChartPanel caseId tableId at flow form names height onChange onKeep onRemove />
//     caseId    the open case                       tableId   the table (a node id)
//     at        the step the chart reads the rows after (a step id; left out: the table as it ends)
//     flow      a text that changes only when the rows flowing in change (boards.js flowKey); left out: the
//               table's hash. With the data part of the form it is the key of the request: nothing else redraws
//     form      the saved form (state.js; left out or blank: a first chart from `names`)
//     names     column names to start a first chart from (text + number: bar, date + number: line, two
//               numbers: scatter, one number: histogram, one text: bar of counts)
//     height    the height of the whole body in px (left out: it fills its parent)
//     onChange(form)          the form was changed by hand (the caller saves it)
//     onKeep(filter, label) / onRemove(filter, label)   the selected mark, as a Filter: keep or remove its rows
//
// The form becomes a spec, the spec is drawn from POST C/charts/data. A click on a mark selects it (a second
// click lets go); Keep and Remove hand its rows to the caller. Nothing is written about a chart.

import { html, cx, useEffect, useMemo, useRef, useState } from '../../lib.js';
import { api, casePath, isAbort } from '../../api.js';
import { Chart, exact, gridOf, preferredHeight, renderPng } from '../../charts/index.js';
import { useQuery } from '../../query.js';
import { useColumns } from '../data/queries.js';
import { columnCurrency } from '../data/locale-forms.js';
import { fileName, numberFormat } from '../../locale.js';
import { useStore } from '../../store.js';
import { LIMITS } from '../../limits.js';
import {
  Button, Checkbox, Combobox, IconButton, NumberField, PaneHandle, Popover, ProgressLine, Select, Switch, TextField, toast, usePane,
} from '../../ui/index.js';
import {
  AGGS, EMPTY, FORMATS, GRAINS, maxYs, SORTS, TYPES, dataPart, defaultTitle, firstChart, fitForm, kindOf, offered, picksOf, togglePick,
  toSpec, toTsv, uses, withType, withX,
} from './state.js';

const NONE = Object.freeze([]);
const IMAGE = { width: 1200, height: 720 };
const PICTURES = {
  bar: 'M2.5 13.25h11M4.75 13.25V8.5M8 13.25v-9.5M11.25 13.25V6',
  stacked: 'M2.5 13.25h11M4 13.25v-7h3v7M4 9.5h3M9 13.25V3.5h3v9.75M9 7h3M9 10.5h3',
  line: 'M2.5 13.25h11M2.75 10.25 6 6.5l2.75 2.5 4.5-5.5',
  area: 'M2.5 13.25h11M2.75 13V9.5L6 6l2.75 2.5 4.5-5V13',
  scatter: 'M2.75 2.5v10.75H13.5M6 10v.01M7.5 7v.01M10 8.5v.01M11.5 4.5v.01M9 5.5v.01',
  hist: 'M2 13.25h12M3 13.25V10h2.5V6.5H8V4h2.5v4H13v5.25',
  box: 'M8 2v2.5M8 11.5V14M4.5 4.5h7v7h-7zM4.5 8h7M6.5 2h3M6.5 14h3',
  pie: 'M8 2.25A5.75 5.75 0 1 0 13.75 8H8zM10 2.25V6h3.75A5.75 5.75 0 0 0 10 2.25z',
  heatmap: 'M2.5 2.5h11v11h-11zM6.17 2.5v11M9.83 2.5v11M2.5 6.17h11M2.5 9.83h11',
};

// ---- small parts ----------------------------------------------------------------------------------------------

/** The room an element has, in steps of 8 px. */
function useHeight(ref) {
  const [height, setHeight] = useState(0);
  useEffect(() => {
    const watcher = new ResizeObserver(([entry]) => setHeight(Math.max(120, Math.floor(entry.contentRect.height / 8) * 8)));
    watcher.observe(ref.current);
    return () => watcher.disconnect();
  }, []);
  return height;
}

function TypeIcon({ type }) {
  return html`<svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5"
    stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"><path d=${PICTURES[type]} /></svg>`;
}

function Well({ name, children }) {
  return html`<div class="cp-well" data-well=${name.toLowerCase()} role="group" aria-label=${name}>
    <span class="cp-well-name">${name}</span>
    <div class="cp-well-body">${children}</div>
  </div>`;
}

function Wells({ form, columns, names, onChange }) {
  const take = uses(form.type);
  const set = (patch) => onChange({ ...form, ...patch });
  const listed = useMemo(() => offered(columns, names), [columns, names]);
  const options = (only) => listed.filter((column) => !only || kindOf(column.family) === only)
    .map((column) => ({ value: column.name, label: column.name, family: column.family }));
  const several = take.many && form.ys.length > 1;
  const ys = take.many ? form.ys : form.ys.slice(0, 1);
  const setY = (i, y) => set({ ys: form.ys.map((old, at) => (at === i ? y : old)) });
  return html`<div class="cp-wells">
    <${Well} name="X">
      <div class="cp-line">
        <${Combobox} size="sm" class="cp-grow" label="X" placeholder="Column" clearable=${Boolean(take.xOptional)}
          options=${options(take.xNumber ? 'number' : null)} value=${form.x} onChange=${(col) => onChange(withX(form, col || null))} />
      </div>
    <//>
    ${!take.bins && html`<${Well} name="Y">
      ${ys.map((y, i) => html`<div class="cp-line" key=${i} data-y=${i + 1}>
        ${!take.rows && html`<${Select} size="sm" class="cp-agg" label=${`Y ${i + 1}: calculation`} options=${AGGS} value=${y.agg}
          onChange=${(agg) => setY(i, { agg, col: agg === 'count' ? null : y.col })} />`}
        ${(take.rows || y.agg !== 'count') && html`<${Combobox} size="sm" class="cp-grow" label=${`Y ${i + 1}`} placeholder="Column"
          options=${options(take.rows || y.agg !== 'count_distinct' ? 'number' : null)} value=${y.col}
          onChange=${(col) => setY(i, { ...y, col })} />`}
        ${several && html`<${IconButton} size="sm" icon="close" label=${`Remove Y ${i + 1}`} onClick=${() => set({ ys: form.ys.filter((_, at) => at !== i) })} />`}
        ${take.many && i === ys.length - 1 && html`<${IconButton} size="sm" icon="plus" label="Add Y" data-act="add-y"
          disabled=${form.ys.length >= maxYs() || Boolean(form.split)} onClick=${() => set({ ys: [...form.ys, { agg: 'sum', col: null }] })} />`}
      </div>`)}
    <//>`}
    ${take.split && html`<${Well} name="Split">
      <div class="cp-line">
        <${Combobox} size="sm" class="cp-grow" label="Split" placeholder="None" clearable disabled=${several}
          options=${options().filter((option) => option.value !== form.x)} value=${several ? null : form.split}
          onChange=${(split) => set({ split: split || null })} />
      </div>
    <//>`}
  </div>`;
}

function Options({ form, columns, onChange, currency = null }) {
  const take = uses(form.type);
  const set = (patch) => onChange({ ...form, ...patch });
  const kind = (name) => { const column = columns.find((found) => found.name === name); return column ? kindOf(column.family) : null; };
  const dated = (!take.xNumber && kind(form.x) === 'date') || (take.split && kind(form.split) === 'date');
  const banded = !take.xNumber && kind(form.x) === 'number';
  const row = (label, control) => html`<label class="cp-opt"><span>${label}</span>${control}</label>`;
  return html`<div class="cp-options">
    ${row('Title', html`<${TextField} size="sm" label="Title" placeholder=${defaultTitle(form)} value=${form.title === null ? '' : form.title}
      onChange=${(title) => set({ title: title.trim() ? title : null })} />`)}
    ${dated && row('Dates by', html`<${Select} size="sm" label="Dates by" options=${GRAINS} value=${form.grain} onChange=${(grain) => set({ grain })} />`)}
    ${banded && row('Band width', html`<${NumberField} size="sm" label="Band width" placeholder="None" min=${0} value=${form.step}
      onChange=${(step) => set({ step: step > 0 ? step : null })} />`)}
    ${take.bins && row('Bars', html`<${NumberField} size="sm" label="Bars" min=${1} max=${LIMITS.HIST_BINS_MAX} value=${form.bins} onChange=${(bins) => set({ bins })} />`)}
    ${take.sort && row('Sort', html`<${Select} size="sm" label="Sort" options=${SORTS} value=${form.sort} onChange=${(sort) => set({ sort })} />`)}
    ${take.top && row('Top', html`<${NumberField} size="sm" label="Top" placeholder="All" min=${1} max=${LIMITS.CHART_TOP_MAX} value=${form.top} onChange=${(top) => set({ top })} />`)}
    ${(take.top || take.split) && html`<${Checkbox} checked=${form.other} onChange=${(other) => set({ other })}>Other<//>`}
    ${take.format && row('Numbers', html`<${Select} size="sm" label="Number format" options=${FORMATS} value=${form.format} onChange=${(format) => set({ format })} />`)}
    ${take.format && form.format === 'currency' && row('Currency', html`<${TextField} size="sm" label="Currency" placeholder=${currency || ''}
      value=${form.currency || ''} onChange=${(text) => set({ currency: text.trim() || null })} />`)}
    ${take.horizontal && html`<${Switch} size="sm" checked=${form.horizontal} onChange=${(horizontal) => set({ horizontal })}>Horizontal<//>`}
    ${take.values && html`<${Switch} size="sm" checked=${form.values} onChange=${(values) => set({ values })}>Value labels<//>`}
    ${take.zero && html`<${Switch} size="sm" checked=${form.zero} onChange=${(zero) => set({ zero })}>Axis from zero<//>`}
  </div>`;
}

function DataGrid({ grid, currency = null }) {
  return html`<div class="cp-grid" tabindex="0" role="region" aria-label="Data">
    <table class="cd-table">
      <thead><tr>${grid.columns.map((column, i) => html`<th key=${i} class=${column.numeric ? 'cd-num' : undefined}>${column.name}</th>`)}</tr></thead>
      <tbody>
        ${grid.rows.map((row, r) => html`<tr key=${r}>
          ${row.map((value, i) => (grid.columns[i].numeric
            ? html`<td key=${i} class="cd-num" data-v=${value === null || value === undefined ? '' : String(value)}>${exact(value, grid.columns[i].format, currency)}</td>`
            : html`<td key=${i}>${value}</td>`))}
        </tr>`)}
      </tbody>
    </table>
  </div>`;
}

function saveFile(url, name) {
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  document.body.append(link);
  link.click();
  link.remove();
}

/** The picture of a PNG data URL as a file in memory. */
function pngBlob(url) {
  const bytes = atob(url.slice(url.indexOf(',') + 1));
  return new Blob([Uint8Array.from(bytes, (char) => char.charCodeAt(0))], { type: 'image/png' });
}

// ---- the panel ------------------------------------------------------------------------------------------------

const isForm = (form) => !!form && typeof form === 'object' && Array.isArray(form.ys);
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

export function ChartPanel({ caseId, tableId, at = null, flow = null, form: saved = null, names = NONE, height = null, onChange, onKeep, onRemove }) {
  const table = useStore((s) => s.nodes[tableId]) || null;
  const entry = useStore((s) => (s.recipe && s.recipe.nodes[tableId]) || null);
  const columns = useColumns(tableId, at) || NONE;
  const [held, setHeld] = useState(() => (isForm(saved) ? { ...EMPTY, ...saved } : null));
  const [showData, setShowData] = useState(false);
  const [busy, setBusy] = useState(null);
  const [chosen, setChosen] = useState(null);   // {key, picks}: the selected marks of the chart with that key
  const dataPane = usePane('chart.data', { initial: 160, min: 80, max: 480 });
  const stage = useRef(null);
  const room = useHeight(stage);
  const shown = useRef(null);

  // The saved form changed from outside (Undo, another window): the panel follows it.
  const savedKey = isForm(saved) ? JSON.stringify(saved) : null;
  useEffect(() => {
    if (savedKey && !(held && same({ ...EMPTY, ...saved }, held))) setHeld({ ...EMPTY, ...saved });
  }, [savedKey]);
  // No saved form: a first chart from the named columns, once the columns are known.
  useEffect(() => {
    if (!held && columns.length) setHeld(firstChart(names, columns) || EMPTY);
  }, [columns]);

  const form = useMemo(() => (held && columns.length ? fitForm(held, columns) : null), [held, columns]);
  const change = (next) => {
    const made = { ...next, auto: false };
    setHeld(made);
    if (onChange) onChange(made);
  };
  const clear = () => change(firstChart(names, columns) || EMPTY);

  const made = useMemo(() => (form ? toSpec(form, tableId, columns) : { spec: null, missing: 'No table' }), [form, tableId, columns]);
  const part = useMemo(() => (made.spec ? dataPart(made.spec) : null), [made.spec]);
  const partKey = part && table ? JSON.stringify([flow || table.hash, at, part]) : null;
  const query = useQuery(partKey ? ['chart', caseId, partKey] : null,
    (signal) => api.post(casePath(caseId, '/charts/data'), at ? { spec: part, at } : { spec: part }, { signal }), { keep: false });
  if (query.data && partKey) shown.current = { key: partKey, part, data: query.data };
  const pair = partKey && !query.error ? shown.current : null;
  const stale = Boolean(pair) && pair.key !== partKey;
  // one mark, or several (Shift / Cmd+click): one pick is handed on as itself, several as a list
  const picks = chosen && pair && chosen.key === pair.key ? chosen.picks : NONE;
  const pick = picks.length === 0 ? null : picks.length === 1 ? picks[0] : picks;
  const spec = useMemo(() => (pair && made.spec ? { ...made.spec, ...pair.part, selected: pick } : null), [pair && pair.key, made.spec, pick]);
  // the currency of a money format: the one typed in the options, else the Y column's own (locale-forms.js), else none
  const yCol = form && form.ys && form.ys[0] && form.ys[0].agg !== 'count' ? form.ys[0].col : null;
  const currency = (form && form.currency) || columnCurrency(entry ? entry.steps : [], columns, yCol);
  const data = useMemo(() => (pair ? (currency ? { ...pair.data, currency } : pair.data) : null), [pair && pair.data, currency]);
  const grid = useMemo(() => (spec && data ? gridOf(spec, data) : null), [spec, data]);
  // ready once the chart for these numbers is drawn, not only fetched: a click aimed at once then finds its marks
  const [drawn, setDrawn] = useState(null);
  const ready = Boolean(spec && data && !stale && !query.loading) && drawn === (pair && pair.key);
  const mark = ready && pick ? picksOf(spec, data, picks) : null;

  const act = (name, work) => async () => {
    if (busy) return;
    setBusy(name);
    try { await work(); } catch (err) { if (!isAbort(err) && !err.shown) toast(err.message || 'That did not work', { kind: 'error' }); } finally { setBusy(null); }
  };
  const png = () => renderPng(spec, data, { ...IMAGE, title: true });
  const saveImage = act('image', async () => {
    const url = await png();
    if (url) saveFile(url, `${fileName(spec.title, 'chart')}.png`);   // letters of every script kept (locale.js)
  });
  const copyImage = act('copy-image', async () => {
    const url = await png();
    if (!url) return;
    await navigator.clipboard.write([new ClipboardItem({ 'image/png': pngBlob(url) })]);
    toast('Copied');
  });
  const copyData = act('copy', async () => {
    await navigator.clipboard.writeText(toTsv(grid));
    toast('Copied');
  });
  const hand = (give) => act('filter', async () => {
    await give(mark.filter, mark.label);
    setChosen(null);
  });
  const onPick = (picked, event) => {
    const next = togglePick(picks, picked, Boolean(event && (event.shiftKey || event.metaKey || event.ctrlKey)));
    setChosen(next.length ? { key: pair.key, picks: next } : null);
  };

  const wanted = spec && data ? preferredHeight(spec, data) : 0;
  const tall = wanted > 300 ? Math.max(room, wanted) : room;
  return html`<section class="cp" aria-label="Chart" data-ready=${ready ? 'true' : 'false'} style=${height ? { height: `${height}px` } : null}
      onchartdrawn=${() => setDrawn(pair ? pair.key : null)}>
    <${ProgressLine} active=${query.loading} onCancel=${query.cancel} />
    <header class="cp-bar">
      <div class="cp-types" role="group" aria-label="Chart type">
        ${TYPES.map((type) => html`<button key=${type.value} type="button" class=${cx('cp-type', form && form.type === type.value && 'is-on')}
          aria-pressed=${form && form.type === type.value ? 'true' : 'false'} aria-label=${type.label} data-tip=${type.label} data-type=${type.value}
          disabled=${!form} onClick=${() => change(withType(form, type.value))}><${TypeIcon} type=${type.value} /></button>`)}
      </div>
      <div class="cp-acts">
        <${Popover} label="Options" placement="bottom-end" class="cp-pop"
          trigger=${(props) => html`<${IconButton} size="sm" icon="more" label="Options" disabled=${!form} data-act="options" ...${props} />`}>
          ${form && html`<${Options} form=${form} columns=${columns} onChange=${change} currency=${columnCurrency(entry ? entry.steps : [], columns, yCol)} />`}
        <//>
        <${IconButton} size="sm" icon="download" label="Save image" busy=${busy === 'image'} disabled=${!ready} onClick=${saveImage} data-act="image" />
        <${IconButton} size="sm" icon="copy" label="Copy image" busy=${busy === 'copy-image'} disabled=${!ready} onClick=${copyImage} data-act="copy-image" />
        <${IconButton} size="sm" icon="rows" label="Data" pressed=${showData} onClick=${() => setShowData(!showData)} data-act="data" />
        <${IconButton} size="sm" icon="refresh" label="Start over" disabled=${!form} onClick=${clear} data-act="clear" />
      </div>
    </header>
    <div class="cp-body">
      ${form && html`<${Wells} form=${form} columns=${columns} names=${names} onChange=${change} />`}
      <div class="cp-view">
        ${spec && spec.title && html`<div class="cp-title" data-tip=${spec.title}>${spec.title}</div>`}
        <div class=${cx('cp-stage', (stale || query.loading) && 'is-stale')} ref=${stage}>
          ${query.error ? html`<p class="cp-note" role="alert">${query.error.message} ${query.error.hint || ''}</p>`
            : !made.spec ? html`<p class="cp-note">${made.missing}</p>`
            : spec && data && room > 0 ? html`<${Chart} spec=${spec} data=${data} height=${tall} label=${spec.title || 'Chart'} onPick=${onPick} />`
            : null}
        </div>
        ${!query.error && data && data.note && html`<div class="cp-limit" data-note="limit">${data.note}</div>`}
        ${mark && html`<div class="cp-mark">
          <span class="cp-mark-name" data-tip=${mark.label}>${mark.label}</span>
          ${onKeep && html`<${Button} size="sm" busy=${busy === 'filter'} disabled=${!mark.filter} onClick=${hand(onKeep)} data-act="keep">Keep<//>`}
          ${onRemove && html`<${Button} size="sm" disabled=${!mark.filter || busy === 'filter'} onClick=${hand(onRemove)} data-act="remove">Remove<//>`}
          <${IconButton} size="sm" icon="close" label="Clear selection" onClick=${() => setChosen(null)} data-act="unpick" />
        </div>`}
        ${showData && grid && html`
          <${PaneHandle} pane=${dataPane} direction="column" edge="start" label="data" />
          <div class="cp-data" style=${dataPane.style('column')}>
            <div class="cp-data-bar">
              <span class="cp-count">${numberFormat().format(grid.rows.length)}</span>
              <${IconButton} size="sm" icon="copy" label="Copy data" busy=${busy === 'copy'} onClick=${copyData} data-act="copy" />
            </div>
            <${DataGrid} grid=${grid} currency=${currency} />
          </div>`}
      </div>
    </div>
  </section>`;
}
