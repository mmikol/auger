// The left pane of the workspace: the tables of the EDA.
//
//   <TablesPane tableId style onHide />
//     tableId   the selected table (state.js)     style   the pane's size (kit usePane)     onHide()   hide the pane
//
// List (the default)   each file, then the tables made from it one level in (joins, branches of a split, lookups,
//                      Python ...): kind icon, name and rows × columns; a click (or Enter) opens that table's
//                      pipeline. A table that could not be built, or waits on one, says so in place of its size.
//                      Selectors: li[data-depth] > button.dv-list-item[data-table][data-kind] .dv-list-icon
//                      Several at once (agent crud, table-ticks.js): li.dv-list-row (.is-picked) > label.dv-list-tick,
//                      the select-all box and the bar in .dv-tables-top; Cmd/Ctrl+A, Cmd/Ctrl+D, Delete, Escape
// Map                  the same tables as cards with the lines between a table and the ones it is built from
//                      (canvas.js): click selects, Enter or a double-click opens the rows, drag / Tidy / Fit, F2
//                      renames on the card, Delete removes (asked first only when other tables are built from
//                      it); a broken card's Fix opens what repairs it (preview.js fixTable).
// Which of the two is showing is kept in this browser (state.js tablesView).

import { html, cx, useMemo } from '../../lib.js';
import { PipelineCanvas } from '../../canvas.js';
import { formatCount } from '../../format.js';
import { Checkbox, Icon, IconButton, Segmented } from '../../ui/index.js';
import { TablesBulk, tableListKeys, useTableTicks } from './table-ticks.js';
import { requestFocus, selectTable, setTablesView, useData } from './state.js';
import { useCatalog, useTables } from './queries.js';
import { tableIcon, tableTree } from './node-words.js';
import { moveTable, removeTable, renameTable, tidyTables } from './actions.js';
import { fixTable } from './preview.js';
import { chooseFiles } from './toolbar.js';
import { BreakableName } from './name-breaks.js';   // a long name goes on after its _ - . marks, not inside a word (agent page)

const VIEWS = [{ value: 'list', label: 'List' }, { value: 'map', label: 'Graph' }];
const quiet = () => {};

function sizeOf(table) {
  if (table.status === 'error') return 'Not built';
  if (table.status === 'blocked') return 'Waiting';
  if (table.rows == null || !table.columns) return '…';
  return `${formatCount(table.rows)} × ${formatCount(table.columns.length)}`;
}

// List: every file, each followed by the tables made from it (a join, a branch of a split, a lookup, Python ...)
// right under the table they read first, one level in per step away, then the tables that read none (a series,
// SQL); each with its kind's icon (node-words.js tableTree / tableIcon). Choosing one opens its pipeline.
// Several at once (agent crud, table-ticks.js): a box in place of the kind's icon (on hover, and on every row while
// any is ticked); Cmd/Ctrl+click or Shift+click on a row ticks it in place of opening it.
function TableList({ tables, tableId, rows, order }) {
  const catalog = useCatalog().data;
  const { selected, pick } = useTableTicks();
  const ticking = order.some((id) => selected.has(id));
  const kindLabel = (kind) => ((catalog && catalog.nodes.find((entry) => entry.kind === kind)) || { label: '' }).label;
  const open = (event, id) => {
    if (event.metaKey || event.ctrlKey || event.shiftKey) {
      event.preventDefault();
      if (event.shiftKey && window.getSelection) window.getSelection().removeAllRanges();
      pick(id, event, order);
      return;
    }
    selectTable(id);
  };
  const line = ({ table, depth }) => html`<li key=${table.id} data-depth=${depth} class=${cx('dv-list-row', selected.has(table.id) && 'is-picked')}
      style=${{ '--indent': `${Math.min(depth, 4) * 12}px` }}>
    <${Checkbox} class="dv-list-tick" checked=${selected.has(table.id)} aria-label=${`Select ${table.name}`} tabIndex=${-1}
      onClick=${(event) => pick(table.id, event, order)} />
    <button type="button" class=${cx('dv-list-item', table.id === tableId && 'is-selected', table.status === 'error' && 'is-error')}
        style=${depth ? { paddingLeft: `calc(var(--sp-2) + ${Math.min(depth, 4) * 12}px)` } : null}
        aria-current=${table.id === tableId ? 'true' : null} title=${`${table.name} · ${kindLabel(table.kind)}`} data-table=${table.id} data-kind=${table.kind}
        onClick=${(event) => open(event, table.id)}>
      <${Icon} name=${tableIcon(table)} size=${12} class="dv-list-icon" />
      <span class="dv-list-name"><${BreakableName} name=${table.name} /></span>
      <span class="dv-list-size">${sizeOf(table)}</span>
    </button>
  </li>`;
  return html`<ul class=${cx('dv-list', ticking && 'is-ticking')} aria-label="Tables" onKeyDown=${(event) => tableListKeys(event, order)}>
    ${rows.map(line)}
  </ul>`;
}

function TableMap({ tables, tableId }) {
  const nodes = useMemo(() => tables.map((t) => ({
    id: t.id, name: t.name, kind: t.kind, inputs: t.inputs, pos: t.pos,
    rows: t.rows ?? null, cols: t.columns ? t.columns.length : null,
    status: t.status || 'pending', error: t.error || null,
  })), [tables]);
  const act = (id, what, detail) => {
    if (what === 'delete') removeTable(id, { cascade: !!(detail && detail.cascade) }).catch(quiet);
    if (what === 'fix') { selectTable(id); fixTable(tables.find((t) => t.id === id)); }
  };
  return html`<${PipelineCanvas} nodes=${nodes} selected=${tableId}
      onSelect=${selectTable} onOpen=${(id) => { selectTable(id); requestFocus('grid'); }}
      onMove=${(id, pos) => moveTable(id, pos).catch(quiet)} onRename=${(id, name) => renameTable(id, name).catch(quiet)}
      onTidy=${() => tidyTables().catch(quiet)} onAction=${act} />`;
}

export function TablesPane({ tableId, style, onHide }) {
  const tables = useTables();
  const view = useData((s) => s.tablesView);
  const rows = useMemo(() => tableTree(tables), [tables]);
  const order = rows.map((row) => row.table.id);
  const { selected } = useTableTicks();
  const ticking = view !== 'map' && order.some((id) => selected.has(id));
  return html`<aside class="dv-tables" aria-label="Tables" style=${style}>
    <div class="dv-tables-top">
      ${view !== 'map' && html`<${TablesBulk} order=${order} />`}
      ${!ticking && html`<${Segmented} options=${VIEWS} value=${view} onChange=${setTablesView} size="sm" label="Tables view" />
        <div class="dv-bar-fill"></div>
        <${IconButton} size="sm" icon="plus" label="Add files" onClick=${chooseFiles} />
        <${IconButton} size="sm" icon="chevron-left" label="Hide the tables" keys="t" onClick=${onHide} />`}
    </div>
    <div class="dv-tables-body">
      ${view === 'map' ? html`<${TableMap} tables=${tables} tableId=${tableId} />` : html`<${TableList} tables=${tables} tableId=${tableId} rows=${rows} order=${order} />`}
    </div>
  </aside>`;
}
