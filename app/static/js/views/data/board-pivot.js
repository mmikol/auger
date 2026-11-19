// The Pivot table display board: rows by columns, with numbers (POST C/nodes/{id}/pivot at the board's step).
//
// Spec (SPEC 16.2, plus the page's own `heat` and `sort`): {rows: [Dim], across: Dim | null, values: [{agg,
// col}], show, total_row, total_col, grain, heat, sort: {name, dir} | null}. Dates are grouped by `grain`.
// The result is a compact grid: a click on a column's name sorts by it, a click on a cell or on a row's name
// selects it (further clicks add to it) and Keep / Remove put a filter board right below. "Continue with
// this table" makes the result a table of its own (SPEC 16.4) and opens its path; Copy and CSV hand out
// the grid as it stands.
//
// Selectors: .bd-pivot[data-ready], .bp-wells [data-well=rows|across|values], .bp-grid, th.bp-head[data-name],
// .bp-cell[data-row][data-col] (.is-picked), th.bp-row[data-row], tr.is-total, [data-act=continue|copy|csv|
// add-value], .bd-mark [data-act=keep|remove|unpick].

import { html, cx, useMemo, useState } from '../../lib.js';
import { formatCount, formatNumber } from '../../format.js';
import { Button, Checkbox, Combobox, IconButton, MultiCombobox, ProgressLine, Select, Switch, toast } from '../../ui/index.js';
import { fileName, localDigits } from '../../locale.js';
import { LIMITS } from '../../limits.js';
import { useCatalog, useColumns } from './queries.js';
import { addTable } from './actions.js';
import { registerBoard } from './boards.js';
import { NUMBER_KINDS } from './sheets.js';
import { anyOf, cutNote, heatOf, nextSort, pivotCellFilter, pivotHeaders, pivotRequest, pivotSorted, pivotSummary, toCsv, toTsv } from './board-logic.js';
import { BoardNote, Mark, columnChoices, isDate, isNumber, saveText, useBoardRead, usePicked, useSpec } from './board-parts.js';

const limit = () => LIMITS.PIVOT_ROWS_MAX;  // rows the board reads (AUGER_PIVOT_ROWS_MAX)
const GRAINS = [
  { value: 'day', label: 'Day' }, { value: 'week', label: 'Week' }, { value: 'month', label: 'Month' }, { value: 'quarter', label: 'Quarter' },
  { value: 'year', label: 'Year' },
];
const fill = (spec) => ({
  rows: Array.isArray(spec.rows) ? spec.rows.map((dim) => (typeof dim === 'string' ? { col: dim } : dim)) : [],
  across: spec.across ? (typeof spec.across === 'string' ? { col: spec.across } : spec.across) : null,
  values: Array.isArray(spec.values) && spec.values.length ? spec.values : [{ agg: 'count', col: null }],
  show: spec.show || 'value', total_row: !!spec.total_row, total_col: !!spec.total_col,
  grain: spec.grain || 'month', heat: !!spec.heat, sort: spec.sort || null,
});
const fieldOf = (kind, name) => (kind ? kind.fields.find((field) => field.name === name) : null) || {};

function Wells({ spec, columns, change }) {
  const catalog = useCatalog().data;
  const kind = catalog ? catalog.nodes.find((node) => node.kind === 'pivot') : null;
  const numbers = fieldOf(kind, 'value').numbers || [];
  const shows = fieldOf(kind, 'show').options || [];
  const columnOf = (name) => columns.find((column) => column.name === name) || null;
  const dim = (name) => (isDate(columnOf(name)) ? { col: name, grain: spec.grain } : { col: name });
  const dated = [...spec.rows, spec.across].some((item) => item && isDate(columnOf(item.col)));
  const regrain = (grain) => change({
    grain, rows: spec.rows.map((item) => (item.grain ? { ...item, grain } : item)), across: spec.across && spec.across.grain ? { ...spec.across, grain } : spec.across,
  });
  const setValue = (i, part) => change({ values: spec.values.map((old, at) => (at === i ? part : old)) });
  const pickAgg = (i, agg) => {
    const needs = NUMBER_KINDS[agg] || {};
    const col = needs.column === false || (needs.numbers && !isNumber(columnOf(spec.values[i].col))) ? null : spec.values[i].col;
    setValue(i, { agg, col });
  };
  const percent = spec.show !== 'value';
  return html`<div class="bp-wells">
    <div class="bp-well" data-well="rows" role="group" aria-label="Rows">
      <span class="bp-well-name">Rows</span>
      <${MultiCombobox} size="sm" label="Rows" placeholder="Columns" options=${columnChoices(columns)} value=${spec.rows.map((item) => item.col)}
        onChange=${(names) => change({ rows: names.map((name) => spec.rows.find((item) => item.col === name) || dim(name)) })} />
    </div>
    <div class="bp-well" data-well="across" role="group" aria-label="Across">
      <span class="bp-well-name">Across</span>
      <${Combobox} size="sm" label="Across" placeholder="None" clearable options=${columnChoices(columns)} value=${spec.across ? spec.across.col : null}
        onChange=${(name) => change({ across: name ? dim(name) : null })} />
    </div>
    <div class="bp-well" data-well="values" role="group" aria-label="Values">
      <span class="bp-well-name">Values</span>
      <div class="bp-values">
        ${spec.values.map((part, i) => {
          const needs = NUMBER_KINDS[part.agg] || {};
          return html`<div class="bp-line" key=${i} data-value=${i + 1}>
            <${Select} size="sm" class="bp-agg" label=${`Value ${i + 1}: calculation`} value=${part.agg} onChange=${(agg) => pickAgg(i, agg)}
              options=${numbers.map((option) => ({ ...option, disabled: percent && !['sum', 'count'].includes(option.value) }))} />
            ${needs.column !== false && html`<${Combobox} size="sm" class="bp-grow" label=${`Value ${i + 1}`} placeholder="Column"
              options=${columnChoices(columns, needs.numbers ? isNumber : null)} value=${part.col} onChange=${(col) => setValue(i, { ...part, col })} />`}
            ${spec.values.length > 1 && html`<${IconButton} size="sm" icon="close" label=${`Remove value ${i + 1}`}
              onClick=${() => change({ values: spec.values.filter((_, at) => at !== i) })} />`}
          </div>`;
        })}
        <div><${Button} size="sm" variant="ghost" icon="plus" data-act="add-value" onClick=${() => change({ values: [...spec.values, { agg: 'sum', col: null }] })}>Value<//></div>
      </div>
    </div>
    <div class="bp-well" role="group" aria-label="Options">
      <span class="bp-well-name">Show</span>
      <div class="bp-values">
        <${Select} size="sm" label="Show as" value=${spec.show} onChange=${(show) => change({ show })}
          options=${shows.map((option) => ({ ...option, disabled: option.value !== 'value' && spec.values.some((part) => !['sum', 'count'].includes(part.agg)) }))} />
        ${dated && html`<${Select} size="sm" label="Dates by" options=${GRAINS} value=${spec.grain} onChange=${regrain} />`}
        <${Checkbox} checked=${spec.total_row} onChange=${(on) => change({ total_row: on })}>Total row<//>
        ${spec.across && html`<${Checkbox} checked=${spec.total_col} onChange=${(on) => change({ total_col: on })}>Total column<//>`}
        <${Switch} size="sm" checked=${spec.heat} onChange=${(heat) => change({ heat })}>Shading<//>
      </div>
    </div>
  </div>`;
}

function Grid({ data, rows, spec, picked, onToggle, onSort }) {
  const headers = useMemo(() => pivotHeaders(data), [data]);
  const heat = useMemo(() => (spec.heat ? heatOf(data) : null), [data, spec.heat]);
  const percent = spec.show !== 'value' && !!data.across;
  const text = (value) => (value === null || value === undefined ? '' : typeof value !== 'number' ? String(value)
    : percent ? `${localDigits(value.toFixed(1))}%` : formatNumber(value, { compact: false }));
  const shade = (row, i) => {
    const strength = heat ? heat(row, i) : 0;
    return strength ? { background: `color-mix(in srgb, var(--accent) ${Math.round(strength * 45)}%, transparent)` } : null;
  };
  return html`<table class="bd-table bp-grid">
    <thead><tr>${headers.map((header, i) => {
      const name = data.columns[i].name;
      const sorted = spec.sort && spec.sort.name === name ? spec.sort.dir : null;
      return html`<th key=${name} scope="col" class=${cx('bp-head', header.role === 'value' && 'bd-num', sorted && 'is-sorted')} data-name=${name}
        aria-sort=${sorted === 'asc' ? 'ascending' : sorted === 'desc' ? 'descending' : undefined}>
        <button type="button" onClick=${() => onSort(name)}>${header.label}${sorted ? (sorted === 'asc' ? ' ↑' : ' ↓') : ''}</button>
      </th>`;
    })}</tr></thead>
    <tbody>${rows.map((row) => {
      const total = row[0] === 'total';
      return html`<tr key=${row[0]} class=${cx(total && 'is-total')}>${headers.map((header, i) => {
        const id = `${row[0]}:${header.role === 'row' || !data.across || header.total ? 'row' : i}`;
        const can = !(total && id.endsWith(':row'));
        const props = { key: i, 'data-row': row[0], 'data-col': data.columns[i].name, onClick: can ? () => onToggle(id, row, i) : undefined };
        return header.role === 'row'
          ? html`<th scope="row" class=${cx('bp-row', can && 'bp-cell', picked.includes(id) && 'is-picked')} ...${props}>${row[i + 1] === null ? 'Blank' : String(row[i + 1])}</th>`
          : html`<td class=${cx('bd-num', can && 'bp-cell', picked.includes(id) && 'is-picked')} style=${shade(row, i)} ...${props}>${text(row[i + 1])}</td>`;
      })}</tr>`;
    })}</tbody>
  </table>`;
}

function PivotBody({ caseId, tableId, at, flow, spec: saved, height, onChange, onKeep, onRemove }) {
  const columns = useColumns(tableId, at);
  const [spec, change] = useSpec(saved, onChange, fill);
  const body = useMemo(() => ({ spec: pivotRequest(spec), limit: limit() }), [spec]);
  const read = useBoardRead('pivot', { caseId, tableId, flow, at }, 'pivot', columns ? body : null);
  const data = read.data || null;
  const rows = useMemo(() => (data ? pivotSorted(data, spec.sort) : []), [data, spec.sort]);
  const { picked, toggle, clear } = usePicked(JSON.stringify(body));
  const [filters, setFilters] = useState({});
  const [busy, setBusy] = useState(false);
  const ready = !!data && !read.loading && !read.error;

  const onToggle = (id, row, i) => {
    const filter = pivotCellFilter(data, row, i);
    if (!filter) return;
    setFilters((now) => ({ ...now, [id]: filter }));
    toggle(id);
  };
  const chosen = picked.map((id) => filters[id]).filter(Boolean);
  const label = `${formatCount(chosen.length)} selected`;
  const grid = () => [pivotHeaders(data).map((header) => header.label), rows.map((row) => row.slice(1))];
  // the board reads the first LIMIT rows: a Copy or CSV of a pivot with more says so, with both numbers (H46)
  const cut = data && data.cut ? cutNote(rows.filter((row) => row[0] !== 'total').length, data.count) : '';
  const copy = () => navigator.clipboard.writeText(toTsv(...grid()))
    .then(() => toast(cut ? `Copied: ${cut}` : 'Copied', cut ? { kind: 'warn' } : undefined), () => toast('Not copied', { kind: 'warn' }));
  const save = () => {
    saveText(`${fileName(pivotSummary(spec), 'pivot')}.csv`, toCsv(...grid()), 'text/csv');
    if (cut) toast(`Saved: ${cut}`, { kind: 'warn' });
  };
  const carryOn = async () => {
    if (busy) return;
    setBusy(true);
    try {
      await addTable(data.table.kind, [{ table: tableId, at }], data.table.params);
    } catch {
      // The store has shown why.
    }
    setBusy(false);
  };

  return html`<section class="bd bd-pivot" aria-label="Pivot table" data-ready=${ready ? 'true' : 'false'} style=${{ height: `${height}px` }}>
    <${ProgressLine} active=${read.loading} onCancel=${read.cancel} />
    <div class="bp-body">
      <${Wells} spec=${spec} columns=${columns || []} change=${change} />
      <div class="bp-view">
        <header class="bd-bar">
          ${data && html`<span class="bd-count">${formatCount(data.count)} × ${formatCount(data.columns.length)}${data.cut ? ` · first ${formatCount(limit())} (AUGER_PIVOT_ROWS_MAX)` : ''}</span>`}
          <span class="bd-fill"></span>
          <${Button} size="sm" icon="table" busy=${busy} disabled=${!ready} data-act="continue" onClick=${carryOn}>Continue with this table<//>
          <${IconButton} size="sm" icon="copy" label=${cut ? `Copy: ${cut}` : 'Copy'} disabled=${!ready} data-act="copy" onClick=${copy} />
          <${IconButton} size="sm" icon="download" label=${cut ? `CSV: ${cut}` : 'CSV'} disabled=${!ready} data-act="csv" onClick=${save} />
        </header>
        <div class=${cx('bd-stage', read.loading && 'is-stale')} tabindex="0" role="region" aria-label="Result">
          ${read.error ? html`<${BoardNote} error=${read.error} />`
            : data ? html`<${Grid} data=${data} rows=${rows} spec=${spec} picked=${picked} onToggle=${onToggle} onSort=${(name) => change({ sort: nextSort(spec.sort, name) })} />` : null}
        </div>
        ${chosen.length > 0 && html`<${Mark} label=${label} onClear=${clear}
          onKeep=${() => onKeep(anyOf(chosen), label)} onRemove=${() => onRemove(anyOf(chosen), label)} />`}
      </div>
    </div>
  </section>`;
}

registerBoard('pivot', {
  label: 'Pivot table',
  icon: 'pivot',
  height: 320,
  minHeight: 200,
  start: ({ columns, names }) => ({ rows: names.filter((name) => columns.some((column) => column.name === name && !isNumber(column))).slice(0, 2).map((col) => ({ col })) }),
  summary: (params) => pivotSummary(params.spec || {}),
  Body: PivotBody,
});
