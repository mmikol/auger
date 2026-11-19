// The Stats display board: numbers about each column of the rows flowing in (POST C/nodes/{id}/stats at the
// board's step). Spec (SPEC 16.2): {columns: [names] | null}; null = every column.
//
// One line per column. A click on a column's name puts a Histogram board of it right below; a click anywhere
// else on a line selects the column (further clicks add to it), and Keep / Remove put a keep-columns or a
// remove-columns board right below.
//
// Selectors: .bd-stats[data-ready], tr.bs-row[data-col] (.is-picked), .bs-name, td[data-stat="filled|blank|
// different|min|max|average|lower|median|upper|common"], .bd-mark [data-act=keep|remove|unpick].

import { html, cx } from '../../lib.js';
import { formatCount, formatNumber } from '../../format.js';
import { MultiCombobox, ProgressLine } from '../../ui/index.js';
import { useColumns } from './queries.js';
import { stepBelow, viewBelow } from './actions.js';
import { registerBoard } from './boards.js';
import { BoardNote, Mark, columnChoices, useBoardRead, usePicked, useSpec } from './board-parts.js';

// The answer's columns after the column's name and type, in order.
const STATS = [
  ['filled', 'Non-null'], ['blank', 'Null'], ['different', 'Distinct'], ['min', 'Min'], ['max', 'Max'], ['average', 'Mean'],
  ['lower', 'Q1'], ['median', 'Median'], ['upper', 'Q3'], ['common', 'Mode'],
];
const WHOLE = ['filled', 'blank', 'different'];
const fill = (spec) => ({ columns: Array.isArray(spec.columns) && spec.columns.length ? spec.columns : null });

function shown(key, value) {
  if (value === null || value === undefined || value === '') return '';
  if (WHOLE.includes(key)) return formatCount(value);
  return typeof value === 'number' ? formatNumber(value, { compact: false }) : String(value);
}

function StatsBody({ caseId, tableId, stepId, at, flow, spec: saved, height, onChange }) {
  const columns = useColumns(tableId, at);
  const [spec, change] = useSpec(saved, onChange, fill);
  const read = useBoardRead('stats', { caseId, tableId, flow, at }, 'stats', columns ? { columns: spec.columns } : null);
  const data = read.data || null;
  const { picked, toggle, clear } = usePicked(JSON.stringify(spec));
  const label = picked.length === 1 ? picked[0] : `${formatCount(picked.length)} columns`;
  const columnsBoard = (op) => () => stepBelow(tableId, stepId, op, { cols: picked });

  return html`<section class="bd bd-stats" aria-label="Stats" data-ready=${data && !read.loading ? 'true' : 'false'} style=${{ height: `${height}px` }}>
    <${ProgressLine} active=${read.loading} onCancel=${read.cancel} />
    <header class="bd-bar">
      <${MultiCombobox} size="sm" class="bd-cols" label="Columns" placeholder="All columns" options=${columnChoices(columns)} value=${spec.columns || []}
        onChange=${(names) => change({ columns: names.length ? names : null })} />
    </header>
    <div class=${cx('bd-stage', read.loading && 'is-stale')} tabindex="0" role="region" aria-label="Numbers">
      ${read.error ? html`<${BoardNote} error=${read.error} />` : data && html`<table class="bd-table bs-grid">
        <thead><tr><th scope="col">Column</th><th scope="col">Type</th>${STATS.map(([key, name]) => html`<th key=${key} scope="col" class="bd-num">${name}</th>`)}</tr></thead>
        <tbody>${data.rows.map((row) => html`<tr key=${row[0]} class=${cx('bs-row', picked.includes(row[1]) && 'is-picked')} data-col=${row[1]} onClick=${() => toggle(row[1])}>
          <th scope="row"><button type="button" class="bs-name" data-tip="Histogram" onClick=${(event) => {
            event.stopPropagation();
            viewBelow(tableId, stepId, 'histogram', { col: row[1] }).catch(() => {});
          }}>${row[1]}</button></th>
          <td>${row[2]}</td>
          ${STATS.map(([key], i) => html`<td key=${key} class="bd-num" data-stat=${key}>${shown(key, row[i + 3])}</td>`)}
        </tr>`)}</tbody>
      </table>`}
    </div>
    ${picked.length > 0 && html`<${Mark} label=${label} onClear=${clear} onKeep=${columnsBoard('keep_columns')} onRemove=${columnsBoard('drop_columns')} />`}
  </section>`;
}

registerBoard('stats', {
  label: 'Stats',
  icon: 'hash',
  height: 280,
  minHeight: 140,
  start: ({ columns, names }) => ({ columns: names.length > 1 ? names.filter((name) => columns.some((column) => column.name === name)) : null }),
  summary: (params) => (params.spec && Array.isArray(params.spec.columns) ? params.spec.columns.join(', ') : ''),
  Body: StatsBody,
});
