// The Table display board: the first rows of a few columns, in place (POST C/nodes/{id}/rows at the board's
// step, without a lane: the preview grid has the grid lane). Spec: {columns: [names] | null, rows: how many}.
//
// A click on a cell selects its value (further clicks add to it); Keep / Remove put a filter board right
// below: the rows that hold one of the picked values in each of those columns.
//
// Selectors: .bd-rows[data-ready], .bt-grid, td.bt-cell[data-col] (.is-picked), .bd-mark [data-act=keep|
// remove|unpick].

import { html, cx, useState } from '../../lib.js';
import { formatCount } from '../../format.js';
import { LIMITS } from '../../limits.js';
import { displayText, isBlank } from '../../grid.js';
import { MultiCombobox, NumberField, ProgressLine } from '../../ui/index.js';
import { useColumns } from './queries.js';
import { registerBoard } from './boards.js';
import { tableCellsFilter } from './board-logic.js';
import { BoardNote, Mark, columnChoices, isNumber, useBoardRead, usePicked, useSpec } from './board-parts.js';

const fill = (spec) => ({ columns: Array.isArray(spec.columns) && spec.columns.length ? spec.columns : null, rows: spec.rows || LIMITS.TABLE_VIEW_ROWS });

function TableBody({ caseId, tableId, at, flow, spec: saved, height, onChange, onKeep, onRemove }) {
  const columns = useColumns(tableId, at);
  const [spec, change] = useSpec(saved, onChange, fill);
  const read = useBoardRead('rows', { caseId, tableId, flow, at }, 'rows', columns ? { offset: 0, limit: spec.rows } : null);
  const data = read.data || null;
  const { picked, toggle, clear } = usePicked(JSON.stringify(spec));
  const [cells, setCells] = useState({});
  const all = data ? data.columns.map((column, i) => ({ ...column, at: i + 1 })) : [];
  const shown = spec.columns ? spec.columns.map((name) => all.find((column) => column.name === name)).filter(Boolean) : all;
  const pick = (column, value) => {
    const id = JSON.stringify([column.name, isBlank(value) ? null : value]);
    setCells((now) => ({ ...now, [id]: { col: column.name, value } }));
    toggle(id);
  };
  const chosen = picked.map((id) => cells[id]).filter(Boolean);
  const label = `${formatCount(chosen.length)} selected`;

  return html`<section class="bd bd-rows" aria-label="Table" data-ready=${data && !read.loading ? 'true' : 'false'} style=${{ height: `${height}px` }}>
    <${ProgressLine} active=${read.loading} onCancel=${read.cancel} />
    <header class="bd-bar">
      <${MultiCombobox} size="sm" class="bd-cols" label="Columns" placeholder="All columns" options=${columnChoices(columns)} value=${spec.columns || []}
        onChange=${(names) => change({ columns: names.length ? names : null })} />
      <label class="bd-opt"><span>Rows</span>
        <${NumberField} size="sm" label="Rows" min=${1} max=${LIMITS.TABLE_VIEW_ROWS_MAX} value=${spec.rows} onChange=${(rows) => change({ rows: rows || LIMITS.TABLE_VIEW_ROWS })} /></label>
      ${data && html`<span class="bd-count">${formatCount(Math.min(data.rows.length, data.total))} of ${formatCount(data.total)}</span>`}
    </header>
    <div class=${cx('bd-stage', read.loading && 'is-stale')} tabindex="0" role="region" aria-label="Rows">
      ${read.error ? html`<${BoardNote} error=${read.error} />` : data && html`<table class="bd-table bt-grid">
        <thead><tr>${shown.map((column) => html`<th key=${column.name} scope="col" class=${cx(isNumber(column) && 'bd-num')}>${column.name}</th>`)}</tr></thead>
        <tbody>${data.rows.map((row) => html`<tr key=${row[0]}>${shown.map((column) => {
          const value = row[column.at];
          const id = JSON.stringify([column.name, isBlank(value) ? null : value]);
          return html`<td key=${column.name} class=${cx('bt-cell', isNumber(column) && 'bd-num', isBlank(value) && 'bd-blank', picked.includes(id) && 'is-picked')}
            data-col=${column.name} onClick=${() => pick(column, value)}>${isBlank(value) ? 'blank' : displayText(value, column.family, false, column.format)}</td>`;
        })}</tr>`)}</tbody>
      </table>`}
    </div>
    ${chosen.length > 0 && html`<${Mark} label=${label} onClear=${clear}
      onKeep=${() => onKeep(tableCellsFilter(chosen), label)} onRemove=${() => onRemove(tableCellsFilter(chosen), label)} />`}
  </section>`;
}

registerBoard('table', {
  label: 'Table',
  icon: 'table',
  height: 220,
  minHeight: 120,
  start: ({ columns, names }) => ({ columns: names.filter((name) => columns.some((column) => column.name === name)), rows: 20 }),
  summary: (params) => (params.spec && Array.isArray(params.spec.columns) ? params.spec.columns.join(', ') : ''),
  Body: TableBody,
});
