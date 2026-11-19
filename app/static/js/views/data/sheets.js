// The sheets of the Data view by name (SPEC 12.2). Owner: builder "sheets". index.js renders the open one as
//     <Sheet tableId ...props onClose />
// where tableId is the selected table, props are those given to openSheet(name, props) of state.js (listed
// in each sheet's file) and onClose() is closeSheet. A sheet draws its own kit Dialog with open = true, saves
// nothing until Apply, stays open with the server's message when Apply fails, and closes itself after success.
//
// This file also holds what the sheets share (the sheet files import it from here; nothing below runs while
// the modules load, so the circle is safe):
//   PARTS    SheetDialog, SheetFooter, SheetError, PreviewTable, DimControls, useDebounced, useApply, useKind,
//            columnOptions, GRAINS
//   LOGIC    pure functions, tested in tests/verification/js/data-sheets.test.mjs:
//            join     pairsOf, joinBody, swapJoin, takeFor, joinFacts, joinResult
//            stack    sameName, stackSlots, pointAt, cleanMapping
//            group    NUMBER_KINDS, parseEdges, summaryPlan
//            pivot    dimRow, dimOf, pivotForm, pivotPlan
//            import   layoutOf, rowRole, pickRow, layoutWords
//            sql      sqlName

import { html, cx, useEffect, useMemo, useRef, useState } from '../../lib.js';
import { formatCount } from '../../format.js';
import { displayText, isBlank } from '../../grid.js';
import { Button, Dialog, ErrorBox, Select, TextField, TypeGlyph } from '../../ui/index.js';
import { useCatalog } from './queries.js';
import { joinList, readNumbers } from '../../locale.js';
import { JoinSheet } from './sheet-join.js';
import { StackSheet } from './sheet-stack.js';
import { SummarizeSheet } from './sheet-summarize.js';
import { PivotSheet } from './sheet-pivot.js';
import { KindSheet } from './sheet-kind.js';
import { UnpivotSheet } from './sheet-unpivot.js';
import { SqlSheet } from './sheet-sql.js';
import { ImportSheet } from './sheet-import.js';

export const SHEETS = {
  join: JoinSheet,
  stack: StackSheet,
  summarize: SummarizeSheet,
  pivot: PivotSheet,
  kind: KindSheet,
  unpivot: UnpivotSheet,
  sql: SqlSheet,
  import: ImportSheet,
};

// ---- shared parts -----------------------------------------------------------------------------------------

/** The value as it was `ms` after its last change (compared as JSON): what a live preview asks for. */
export function useDebounced(value, ms = 250) {
  const text = JSON.stringify(value === undefined ? null : value);
  const [settled, setSettled] = useState(text);
  useEffect(() => {
    const timer = setTimeout(() => setSettled(text), ms);
    return () => clearTimeout(timer);
  }, [text, ms]);
  return useMemo(() => JSON.parse(settled), [settled]);
}

/** Runs a sheet's action: busy while it runs, the error kept for the sheet to show, closed only on success. */
export function useApply(onClose) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const run = async (work, { close = true } = {}) => {
    if (busy) return undefined;
    setBusy(true);
    setError(null);
    try {
      const result = await work();
      if (close) onClose();
      return result;
    } catch (err) {
      setError(err);
      return undefined;
    } finally {
      setBusy(false);
    }
  };
  return { busy, error, run };
}

/** The catalog's entry for a kind of table (label, sentence, fields), or null until it is there. */
export function useKind(kind) {
  const { data } = useCatalog();
  return (data && data.nodes.find((entry) => entry.kind === kind)) || null;
}

export const fieldOf = (entry, name) => (entry && entry.fields.find((field) => field.name === name)) || {};
export const columnOptions = (columns) => (columns || []).map((column) => ({ value: column.name, label: column.name, family: column.family }));

const SIZE_KEY = 'auger.sheet.size';

function recallSize() {
  try {
    const size = JSON.parse(localStorage.getItem(SIZE_KEY));
    return size && size.width > 0 && size.height > 0 ? { width: `${size.width}px`, height: `${size.height}px` } : undefined;
  } catch {
    return undefined;
  }
}

/**
 * The kit Dialog as every sheet uses it. Cmd/Ctrl+Enter also applies when the keyboard focus fell back to the
 * page (a button that was just used and is gone leaves it there). The sheet takes the
 * height of the window and can be dragged larger or smaller by its lower right corner; the size it was dragged
 * to is kept in this browser for every sheet.
 */
export function SheetDialog({ onConfirm, class: cls, children, ...props }) {
  const live = useRef(onConfirm);
  live.current = onConfirm;
  const mark = useRef(null);
  const [size] = useState(recallSize);
  useEffect(() => {
    const onKey = (event) => {
      if (event.key !== 'Enter' || !(event.metaKey || event.ctrlKey) || event.target !== document.body || !live.current) return;
      event.preventDefault();
      live.current(event);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);
  useEffect(() => {
    const dialog = mark.current && mark.current.closest('dialog');
    if (!dialog) return undefined;
    // The browser writes the dragged size into the element's style: only then is there something to keep.
    const watcher = new ResizeObserver(() => {
      if (!dialog.style.width || !dialog.style.height) return;
      try {
        localStorage.setItem(SIZE_KEY, JSON.stringify({ width: Math.round(dialog.offsetWidth), height: Math.round(dialog.offsetHeight) }));
      } catch { /* private mode: the size just is not kept */ }
    });
    watcher.observe(dialog);
    return () => watcher.disconnect();
  }, []);
  return html`<${Dialog} open class=${cx('ds-dialog', cls)} style=${size} onConfirm=${onConfirm} ...${props}>
    <span ref=${mark} hidden></span>
    ${children}
  <//>`;
}

export function SheetFooter({ onClose, onApply, busy, disabled, label = 'Apply', note }) {
  return html`
    ${note && html`<span class="ds-foot-note">${note}</span>`}
    <${Button} onClick=${() => onClose('button')}>Cancel<//>
    <${Button} variant="primary" keys="mod+enter" busy=${busy} disabled=${disabled} onClick=${onApply}>${label}<//>`;
}

export function SheetError({ error }) {
  return error ? html`<${ErrorBox} compact error=${error} class="ds-error" />` : null;
}

/** The first rows of a result. rows are [row id, value, ...] as the server sends a page of rows; a column with
 *  format 'percent' holds rates between 0 and 1 and shows them as percentages. */
export function PreviewTable({ columns, rows, stale = false, label = 'First rows' }) {
  return html`<div class=${cx('ds-preview', stale && 'is-stale')} role="region" aria-label=${label} tabIndex=${0}>
    <table class="ds-table">
      <thead><tr>${columns.map((column) => html`<th key=${column.name} class=${cx(isNumber(column) && 'num')} scope="col">
        <${TypeGlyph} family=${column.family} /> ${column.name}
      </th>`)}</tr></thead>
      <tbody>${rows.map((row) => html`<tr key=${row[0]}>${columns.map((column, i) => (isBlank(row[i + 1])
        ? html`<td key=${column.name} class="ds-blank">blank</td>`
        : html`<td key=${column.name} class=${cx(isNumber(column) && 'num')}>${displayText(row[i + 1], column.family, false, column.format)}</td>`))}</tr>`)}</tbody>
    </table>
  </div>`;
}

const isNumber = (column) => !!column && (column.family === 'int' || column.family === 'decimal');
const isDate = (column) => !!column && (column.family === 'date' || column.family === 'datetime');

export const GRAINS = [
  { value: null, label: 'Each date' }, { value: 'week', label: 'By week' }, { value: 'month', label: 'By month' },
  { value: 'quarter', label: 'By quarter' }, { value: 'year', label: 'By year' }, { value: 'dow', label: 'By weekday' },
];
const TIME_GRAINS = [{ value: null, label: 'Each moment' }, { value: 'hour', label: 'By hour of day' }, { value: 'day', label: 'By day' }, ...GRAINS.slice(1),
  { value: 'datehour', label: 'By date and hour' }, { value: 'minute', label: 'By minute' }, { value: 'second', label: 'By second' }];
const BANDS = [{ value: false, label: 'Each value' }, { value: true, label: 'In bands' }];

/** How a column that groups rows is cut: dates by week, month, ...; numbers as they are or in bands.
 *  row: {col, grain, edges} (dimRow); column: its {name, family}; onBands(col): bands were just switched on. */
export function DimControls({ row, column, label, onChange, onBands }) {
  return html`
    ${isDate(column) && html`<${Select} size="sm" options=${column.family === 'datetime' ? TIME_GRAINS : GRAINS} value=${row.grain} label=${`${label}: grain`}
      onChange=${(grain) => onChange({ grain })} />`}
    ${isNumber(column) && html`<${Select} size="sm" options=${BANDS} value=${row.edges !== null} label=${`${label}: binning`}
      onChange=${(on) => { onChange({ edges: on ? '' : null }); if (on) onBands(row.col); }} />`}
    ${isNumber(column) && row.edges !== null && html`<${TextField} size="sm" class="ds-edges" value=${row.edges} placeholder=${edgesText([5, 10, 20])}
      label=${`${label}: bin edges`} invalid=${!parseEdges(row.edges)} onChange=${(edges) => onChange({ edges })} />`}`;
}
// ---- join -------------------------------------------------------------------------------------------------

/** The key pairs of one answer of POST C/join/suggest (a single pair or a two-column key) as [{left, right}]. */
export function pairsOf(suggestion) {
  if (!suggestion) return [];
  if (Array.isArray(suggestion.pairs)) return suggestion.pairs.map(([left, right]) => ({ left, right }));
  return suggestion.left && suggestion.right ? [{ left: suggestion.left, right: suggestion.right }] : [];
}

const fullPairs = (pairs) => (pairs || []).filter((pair) => pair.left && pair.right);

/** What POST C/join/preview and the join table take, or null while something is still to be picked. */
export function joinBody({ left, right, pairs, how = 'left', match = 'exact', take = null, one = null, prefix = null }) {
  // "Every combination" asks for no keys; a pair compared another way than "is" carries its op (SPEC 20.1)
  const on = fullPairs(how === 'cross' ? [] : pairs);
  if (!left || !right || left === right || (how !== 'cross' && (!on.length || on.length !== (pairs || []).length))) return null;
  const body = {
    left, right, on: on.map((pair) => (pair.op && pair.op !== '=' ? { left: pair.left, right: pair.right, op: pair.op } : { left: pair.left, right: pair.right })),
    how, match, take: how === 'left_only' || how === 'left_match' ? null : take,
  };
  if (one && one !== 'all') body.one = one;
  if (prefix) body.prefix = prefix;
  return body;
}

/** The two tables change places; the columns to bring in start over (they belonged to the other table). */
export function swapJoin(form) {
  const turned = { '<': '>', '<=': '>=', '>': '<', '>=': '<=' };
  const flip = (pair) => (pair.op && pair.op !== '=' ? { left: pair.right, right: pair.left, op: turned[pair.op] || pair.op } : { left: pair.right, right: pair.left });
  return { ...form, left: form.right, right: form.left, pairs: form.pairs.map(flip), take: null };
}

/** The `take` to send for a set of ticked columns: null when every column that can be brought in is ticked. */
export function takeFor(offered, ticked) {
  const kept = offered.filter((name) => ticked.includes(name));
  return kept.length === offered.length ? null : kept;
}

/** The match report: one line of numbers per fact, for the left and the right table. */
export function joinFacts(preview) {
  const fact = (label, field) => ({ label, left: preview.left[field], right: preview.right[field] });
  return [
    fact('Rows', 'rows'), fact('Matched', 'matched_rows'), fact('Unmatched', 'unmatched_rows'),
    fact('Null keys', 'key_blank'), fact('Duplicate keys', 'repeated_keys'),
  ];
}

/** The size of the result, and how many rows that is more (or fewer) than the table the join starts from. */
export function joinResult(preview) {
  return { rows: preview.result_rows, columns: preview.result_columns.length, change: preview.result_rows - preview.left.rows };
}

// ---- stack ------------------------------------------------------------------------------------------------

/** Two column names count as the same when they differ only in capitals (the server's rule). */
export const sameName = (a, b) => String(a).toLowerCase() === String(b).toLowerCase();

/** The name itself, or name_2, name_3, ... when it is taken already (the server's rule). */
function freeName(name, taken) {
  let candidate = name;
  for (let n = 2; taken.some((other) => sameName(other, candidate)); n += 1) candidate = `${name}_${n}`;
  return candidate;
}

/**
 * The columns of a stacked table as the server lines them up (app/nodes.py _append_sql, step for step).
 * tables: [{id, name, columns: [{name}]}] in order; mapping: {result column: {table id: column}} | null, the
 * columns lined up by hand: such a column goes where it is sent, every other one by its name or its position.
 * -> [{name, members: [column name | null per table]}]. A column that would land where its table already
 * put another one is left out (the server refuses that stack and says so).
 */
export function stackSlots(tables, by = 'name', mapping = null) {
  const sent = tables.map((table) => {
    const targets = new Map();
    for (const [output, sources] of Object.entries(mapping || {})) {
      const column = sources[table.id] === undefined ? null : (table.columns || []).find((item) => sameName(item.name, sources[table.id]));
      if (column) targets.set(column.name, output);
    }
    return targets;
  });
  const slots = [];
  tables.forEach((table, index) => {
    (table.columns || []).forEach((column, position) => {
      const target = sent[index].get(column.name);
      let slot = by === 'position' && target === undefined
        ? (position < slots.length ? slots[position] : null)
        : slots.find((item) => sameName(item.name, target === undefined ? column.name : target)) || null;
      if (!slot) {
        slot = { name: target === undefined ? freeName(column.name, slots.map((item) => item.name)) : target, members: tables.map(() => null) };
        slots.push(slot);
      }
      if (slot.members[index] === null) slot.members[index] = column.name;
    });
  });
  return slots;
}

/** A mapping without the entries that send nothing; null when nothing is lined up by hand. */
export function cleanMapping(mapping, tables = null) {
  const out = {};
  for (const [output, sources] of Object.entries(mapping || {})) {
    const kept = Object.entries(sources).filter(([id]) => !tables || tables.some((table) => table.id === id));
    if (kept.length) out[output] = Object.fromEntries(kept);
  }
  return Object.keys(out).length ? out : null;
}

/**
 * The mapping after the user pointed the result column `slotName` at `column` of table number `index`
 * (null = that table leaves the column blank). The column that was there is not lost: it takes the place the
 * picked one leaves when other tables fill that place too, and otherwise gets a column of its own.
 */
export function pointAt(tables, by, mapping, slotName, index, column) {
  const table = tables[index];
  const slots = stackSlots(tables, by, mapping);
  const slot = slots.find((item) => item.name === slotName);
  const here = slot ? slot.members[index] : null;
  if (!slot || here === column) return mapping;
  const next = Object.fromEntries(Object.entries(mapping || {}).map(([output, sources]) => [output, { ...sources }]));
  const unsend = (name) => {
    for (const sources of Object.values(next)) if (sources[table.id] !== undefined && sameName(sources[table.id], name)) delete sources[table.id];
  };
  const send = (name, output) => {
    unsend(name);
    const key = Object.keys(next).find((other) => sameName(other, output)) || output;
    next[key] = { ...(next[key] || {}), [table.id]: name };
  };
  if (column) {
    const left = slots.find((item) => item.members[index] === column);
    send(column, slot.name);
    if (here && left && left.members.some((member, i) => i !== index && member)) send(here, left.name);
  } else {
    unsend(here);
  }
  if (here) {
    const after = stackSlots(tables, by, next);
    const placed = after.find((item) => item.members[index] === here);
    if (!placed || sameName(placed.name, slot.name)) send(here, freeName(`${here} (${table.name})`, after.map((item) => item.name)));
  }
  return cleanMapping(next);
}

// ---- summarize --------------------------------------------------------------------------------------------

/** What each kind of number needs: a column (numbers only for some), or a condition. The labels come from the catalog. */
export const NUMBER_KINDS = {
  sum: { numbers: true }, avg: { numbers: true }, median: { numbers: true }, p90: { numbers: true },
  min: {}, max: {}, count_distinct: {},
  count: { column: false },
  share: { column: false, where: true },
  stddev: { numbers: true }, var: { numbers: true }, pct: { numbers: true }, product: { numbers: true }, wavg: { numbers: true },
  corr: { numbers: true }, slope: { numbers: true },
  first: {}, last: {}, mode: {}, list: {}, list_distinct: {}, at_max: {}, at_min: {},
};
/** What some calculations ask for besides their column (the catalog's `numbers` options list them as `fields`). */
const EXTRAS = ['p', 'weight', 'by', 'with', 'sep'];

/** "5, 10, 20" (or "5; 10; 20", or "5 10 20") -> [5, 10, 20], each number read the locale's way ("2,5; 7,5" in
 *  de-DE is [2.5, 7.5]); null when the text holds something that is not one number. */
export function parseEdges(text) {
  const read = readNumbers(String(text || '').trim().replace(/\s+/g, ';'));
  const parts = read.error ? [] : read.values;
  return parts.length ? [...new Set(parts)].sort((a, b) => a - b) : null;
}

/** Edges as the box shows them (parseEdges reads them back). */
export const edgesText = (edges) => joinList(edges || []);

/**
 * What the Summarize sheet's form asks the server for.
 * form: {by: [{col, grain?, bins?}], aggs: [{agg, col?, where: Filter | null, filtered?, name?}]}
 *       agg 'share' is "% of rows where": the summary holds it as a real number, a rate between 0 and 1.
 *       filtered: the row has an "only rows where" condition open, which must then be filled in.
 * -> {params, percents: [index of each percent among the result's columns], problem: string | null}
 */
export function summaryPlan(form) {
  const by = (form.by || []).filter((dim) => dim.col).map((dim) => {
    const clean = { col: dim.col };
    if (dim.grain) clean.grain = dim.grain;
    else if (dim.bins && dim.bins.length) clean.bins = dim.bins;
    return clean;
  });
  const aggs = form.aggs || [];
  const needs = (item) => NUMBER_KINDS[item.agg] || {};
  const problem = !aggs.length && !(form.each && form.each.length) ? 'Required: Aggregation'
    : aggs.some((item) => needs(item).column !== false && !item.col) ? 'Required: Column'
      : aggs.some((item) => (needs(item).where || item.filtered) && !item.where) ? 'Required: Where'
        : null;
  if (problem) return { params: null, percents: [], problem };
  const part = (item) => {
    const out = needs(item).where ? { kind: 'share', where: item.where } : { agg: item.agg };
    if (needs(item).column !== false) out.col = item.col;
    if (!needs(item).where && item.where) out.where = item.where;
    for (const key of EXTRAS) if (!needs(item).where && item[key] !== undefined && item[key] !== null && item[key] !== '') out[key] = item[key];
    const name = item.name ? item.name.trim() : '';
    return name ? { name, ...out } : out;
  };
  const percents = aggs.map((item, i) => (needs(item).where ? by.length + i : -1)).filter((i) => i >= 0);
  const params = { by, aggs: aggs.map((item) => part(item)) };
  // what a summary holds besides its numbers stays as it is (SPEC 2.3: each, each_of, each_cols, subtotals, gaps)
  for (const key of ['each', 'each_of', 'each_cols', 'subtotals', 'gaps']) if (form[key] !== undefined) params[key] = form[key];
  return { params, percents, problem: null };
}

// ---- pivot ------------------------------------------------------------------------------------------------

/** A stored Dim (or a bare column name) as a row of a sheet, and back; edges are typed text, null = no bands. */
export const dimRow = (dim) => (typeof dim === 'string' ? { col: dim, grain: null, edges: null }
  : { col: dim.col, grain: dim.grain || null, edges: dim.bins ? dim.bins.join(', ') : null });
export function dimOf(row) {
  if (!row || !row.col) return null;
  const dim = { col: row.col };
  if (row.grain) dim.grain = row.grain;
  else if (row.edges !== null && row.edges !== undefined && parseEdges(row.edges)) dim.bins = parseEdges(row.edges);
  return dim;
}

/** A pivot table's params as the Pivot sheet holds them (the first number is `value`, the others `more`). */
export function pivotForm(params = {}) {
  return {
    rows: (params.rows || []).map(dimRow),
    across: params.columns ? dimRow(params.columns) : { col: null, grain: null, edges: null },
    values: [params.value || { agg: 'count' }, ...(params.more || [])].map((part) => ({ ...part, col: part.col || null })),
    show: params.show || 'value',
    totalRow: !!params.total_row,
    totalCol: !!params.total_col,
    ...(Array.isArray(params.only) && params.only.length ? { only: params.only } : {}),
  };
}

/** What the Pivot sheet asks the server for: -> {params | null, problem: string | null}. */
export function pivotPlan(form) {
  const dims = [...form.rows, form.across].filter((row) => row.col);
  const needsColumn = (part) => (NUMBER_KINDS[part.agg] || {}).column !== false;
  const problem = !form.across.col ? 'Pick Across'
    : form.values.some((part) => needsColumn(part) && !part.col) ? 'Pick a column'
      : dims.some((row) => row.edges !== null && !parseEdges(row.edges)) ? `Bands: ${edgesText([5, 10, 20])}`
        : null;
  if (problem) return { params: null, problem };
  const part = ({ col, ...rest }) => (needsColumn(rest) ? { ...rest, col } : rest);
  const [value, ...more] = form.values.map(part);
  const { name, ...first } = value;
  const params = { rows: form.rows.map(dimOf).filter(Boolean), columns: dimOf(form.across), value: first, show: form.show, total_row: form.totalRow, total_col: form.totalCol };
  if (more.length) params.more = more;
  if (form.only && form.only.length) params.only = form.only;
  return { params, problem: null };
}

// ---- import settings --------------------------------------------------------------------------------------

/** The four import settings of a file table's params (or of the reader's guess). */
export const layoutOf = (params) => ({
  sheet: params.sheet || 0,
  header_row: params.header_row === undefined ? null : params.header_row,
  first_row: params.first_row || (params.header_row ? params.header_row + 1 : 1),
  last_row: params.last_row === undefined ? null : params.last_row,
});

/** What row number n of the file is under a layout: 'header' | 'data' | 'skipped'. */
export function rowRole(n, layout) {
  if (layout.header_row !== null && n === layout.header_row) return 'header';
  if (n < layout.first_row) return 'skipped';
  return layout.last_row !== null && n > layout.last_row ? 'skipped' : 'data';
}

/** The layout after a click on row n while `what` ('header' | 'first' | 'last') is being picked. */
export function pickRow(layout, what, n) {
  if (what === 'header') {
    return { ...layout, header_row: n, first_row: n + 1, last_row: layout.last_row !== null && layout.last_row <= n ? null : layout.last_row };
  }
  if (what === 'first') {
    return { ...layout, first_row: n, header_row: layout.header_row !== null && layout.header_row >= n ? null : layout.header_row,
      last_row: layout.last_row !== null && layout.last_row < n ? null : layout.last_row };
  }
  return n < layout.first_row ? layout : { ...layout, last_row: n };
}

export function layoutWords(layout) {
  const names = layout.header_row === null ? 'No header' : `Header: row ${formatCount(layout.header_row)}`;
  const data = layout.last_row === null ? `data: row ${formatCount(layout.first_row)} to the end` : `data: rows ${formatCount(layout.first_row)} to ${formatCount(layout.last_row)}`;
  return `${names} · ${data}`;
}

// ---- sql --------------------------------------------------------------------------------------------------

const quoted = (name) => `"${String(name).replace(/"/g, '""')}"`;

/** A table name as it is written in a query: as it is when plain, in double quotes otherwise. */
export const sqlName = (name) => (/^[A-Za-z_][A-Za-z0-9_]*$/.test(name) ? name : quoted(name));
