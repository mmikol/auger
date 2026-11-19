// The table preview of the workspace: the rows as they leave the selected board, always in view.
//
//   <Preview tableId lead? />  the Table tab of the bottom dock (dock.js), inside .dv-preview, always under the view;
//                              lead: what starts its head (the dock's Table | Code tabs)
//   openSettings(table)        open the sheet the table was made in (a file table: its import settings)
//   fixTable(table)            open whatever repairs a broken table: the form of the board that failed, else
//                              the sheet the table was made in
//
// It reads what is on screen from state.js (useData, viewArgs) and the data from queries.js.
//
// Header   which board it shows ("after 3 · Filter", or "End") · rows × columns · Rows | Columns · search (sent
//          as q 250 ms after the last key) · while a search is on: "312 of 24,070" with its words, Keep / Remove
//          (pressed: one Filter step of the search right below the selected node) and Clear · the ticked rows with Delete and
//          Clear · "Read only here" while a node before the end is selected · Column facts (key I)
// Chips    the preview filters (preview-filters.js, SPEC 37): a bar under the header with the chips, "1,204 of 24,034",
//          Save as step and Clear all. They narrow only these rows; Save as step is the one way to make a step of them.
// Grid     rows through rowsFetcher (the server sorts, filters and searches); typing in a cell is a hand edit
//          (editCells: the grid shows it at once and puts the old value back with the server's message when it
//          is refused); cells copied from a spreadsheet and pasted on a cell fill the grid from there (one
//          editCells board; pasted anywhere else they become a new table: the shell); rows are ticked in the
//          first column (Shift+Space) and deleted together (Cmd/Ctrl+Backspace, one board); these boards go to
//          the end of the path. A click on a header selects the column (Shift or Cmd/Ctrl+click: several, which
//          a new chart board starts from); right-click a cell or a header for the menus of menus.js.
// Filters  each header's filter button (Alt+Down), the bars of its small chart and cells picked in the grid end in a
//          preview filter chip (Keep / Remove): column-filter.js (the picked cells show in the header line)
// Facts    the selected column's numbers, values and spread (panel-column.js) in a slim sheet beside the grid
// Footer   rows, and the numbers of the selected column
// Focus    requestFocus('grid') puts the keyboard in the rows, 'search' in the search box.

import { html, cx, debounce, useEffect, useMemo, useRef, useState } from '../../lib.js';
import { createGrid, displayText } from '../../grid.js';
import { blockerOf } from '../../canvas-layout.js';
import { useShortcut } from '../../shortcuts.js';
import { formatCount, formatNumber, plural } from '../../format.js';
import { Button, EmptyState, Icon, IconButton, PaneHandle, ProgressLine, Segmented, TextField, toast, usePane } from '../../ui/index.js';
import {
  getData, openSheet, openStepForm, requestFocus, selectColumn, setFacts, setMode, setSearch, setSearched, setSort,
  useData, viewArgs,
} from './state.js';
import { rowsFetcher, useAggregates, useCatalog, useColumns, useProfile, useTable, useTables } from './queries.js';
import { deleteRows, editCells, keepOnly, removeThese } from './actions.js';
import { nodeTitle } from './node-names.js';   // the node's own name, else its formal name (agent drag)
import { ColumnTab } from './panel-column.js';
import { ColumnsView } from './columns-view.js';
import { CellMenu, ColumnMenu } from './menus.js';
import { useTrial } from './code-store.js';
import { TrialRows } from './code-trial.js';
import { openInMap } from './code-actions.js';
import { isCodeStep } from './code-lang.js';
import { cellEdit } from './locale-forms.js';
import { CellsBar, FilterLayer, GRID_FILTERS, openColumnFilter, resetPicks } from './column-filter.js';   // filtering from the data
import { PreviewFilters, useMirror, usePreviewFilter } from './preview-filters.js';   // the preview filter chips (SPEC 37)

const MODES = [{ value: 'rows', label: 'Rows', icon: 'rows' }, { value: 'columns', label: 'Columns', icon: 'columns' }];
const kindSheet = (t) => ['kind', { editId: t.id }];
const SHEET_OF = {
  join: (t) => ['join', { left: t.inputs[0], right: t.inputs[1], editId: t.id }],
  append: (t) => ['stack', { inputs: t.inputs, editId: t.id }],
  group: (t) => ['summarize', { input: t.inputs[0], params: t.params, editId: t.id }],
  pivot: (t) => ['pivot', { editId: t.id }],
  unpivot: (t) => ['unpivot', { input: t.inputs[0], editId: t.id }],
  sql: (t) => ['sql', { sql: t.params.sql, editId: t.id }],
  source: (t) => ['import', { tableId: t.id }],
  describe: kindSheet, relate: kindSheet, count_values: kindSheet, transpose: kindSheet, explode: kindSheet,
  lookup: kindSheet, sequence: kindSheet, blank: kindSheet,
};

/** A table has settings to open: a sheet of its kind, or its code (a branch has none: agent page). */
export const hasSettings = (table) => !!table && (table.kind === 'python' || !!SHEET_OF[table.kind]);

export function openSettings(table) {
  if (table.kind === 'python') openInMap(table.id, 'start');   // a Python table's settings are its code
  else if (SHEET_OF[table.kind]) openSheet(...SHEET_OF[table.kind](table));
}

export function fixTable(table) {
  const step = table.error && table.error.step_id ? table.steps.find((s) => s.id === table.error.step_id) : null;
  if (step && isCodeStep(step)) openInMap(table.id, step.id);   // code (pandas or SQL) is fixed in the Map view
  else if (step) openStepForm({ op: step.op, params: step.params, stepId: step.id });
  else if (table.status === 'error' && SHEET_OF[table.kind]) openSettings(table);
}

function RowsGrid({ tableId, hash, rowCount, columns, profile, args, editable, grid, filtered, onCounts, onPickRows, onCellMenu, onColumnMenu }) {
  const host = useRef(null);
  const live = useRef(null);
  const column = useData((s) => s.column);
  const picked = useData((s) => s.columns);
  const sort = useData((s) => s.sort);
  const focus = useData((s) => s.focus);
  const argsKey = JSON.stringify(args);
  const fetcher = useMemo(() => rowsFetcher(tableId, args), [tableId, hash, argsKey]);
  live.current = { fetcher, onCounts, q: args.q, argsKey, columns };

  useEffect(() => {
    // A number typed into a number column is read the locale's way ("2,5" is 2.5 in de-DE, never 25); one that reads
    // two ways is refused with both readings (locale-forms.js cellEdit), the grid puts the old value back.
    const typed = (cell) => {
      const column = (live.current.columns || []).find((item) => item.name === cell.col);
      const read = cellEdit(cell.text, column ? column.family : 'text');
      if (read.error) throw new Error(`${cell.col}: ${read.error}`);
      return { rid: cell.rid, col: cell.col, value: read.text };
    };
    const edit = async (cell) => editCells(tableId, [typed(cell)]);
    // Cells pasted from a spreadsheet onto a cell: one step, one Undo.
    const pasteCells = async (cells, { leftOut }) => {
      if (cells.length) await editCells(tableId, cells.map(typed));
      if (leftOut) {
        toast(`${plural(leftOut, 'pasted cell')} not placed`, { kind: 'warn' });
      }
    };
    grid.current = createGrid(host.current, {
      columns, rowCount, profile, sort, selected: picked, passKeys: ['/'],
      fetchRows: (page) => {
        const { q, argsKey: asked } = live.current;
        return live.current.fetcher(page).then((answer) => {
          setSearched(q, answer.search || null);
          live.current.onCounts(answer, asked);
          return answer;
        });
      },
      onEditCell: editable ? edit : undefined,
      onPasteCells: editable ? pasteCells : undefined,
      onPickRows: editable ? onPickRows : undefined,
      onDeleteRows: editable ? (rids) => deleteRows(tableId, rids).catch(() => {}) : undefined,
      onSelectColumn: (name, names) => selectColumn(name, { columns: names }),
      onSortChange: setSort,
      onCellMenu,
      onColumnMenu,
      ...GRID_FILTERS,   // the header's filter button, picked header bars and cells (column-filter.js)
    });
    return () => { grid.current.destroy(); grid.current = null; onPickRows([]); resetPicks(); };
  }, []);

  const shown = useRef({ columns, profile, hash, argsKey });
  useEffect(() => {
    const was = shown.current;
    shown.current = { columns, profile, hash, argsKey };
    if (was.columns !== columns) grid.current.setColumns(columns);
    if (was.profile !== profile && profile) grid.current.setProfile(profile);
    if (was.hash !== hash || was.argsKey !== argsKey) grid.current.refresh();
  }, [columns, profile, hash, argsKey]);

  useEffect(() => { grid.current.selectColumn(column, picked); }, [column, picked]);
  // the headers of the columns a preview filter that applies here reads: their filter button is filled
  useEffect(() => { grid.current.setFiltered(filtered); }, [JSON.stringify(filtered)]);
  useEffect(() => { grid.current.setSort(sort); }, [sort]);
  useEffect(() => { if (focus.what === 'grid') grid.current.focus(); }, [focus.n]);

  return html`<div ref=${host} class="dt-grid"></div>`;
}

function Search() {
  const search = useData((s) => s.search);
  const focus = useData((s) => s.focus);
  const [text, setText] = useState(search);
  const input = useRef(null);
  const sent = useRef(search);
  const send = useMemo(() => debounce((next) => { sent.current = next; setSearch(next); }, 250), []);
  // The box follows the state only when the search was changed from somewhere else (Clear, Keep only these).
  useEffect(() => {
    if (search === sent.current) return;
    sent.current = search;
    send.cancel();
    setText(search);
  }, [search]);
  useEffect(() => send.cancel, []);
  const enter = () => { input.current.focus(); input.current.select(); };
  useEffect(() => { if (focus.what === 'search') enter(); }, [focus.n]);

  const change = (next) => { setText(next); send(next); };
  const leave = () => {
    setSearch('');
    requestFocus('grid');
  };
  return html`<${TextField} class="dt-search" size="sm" icon="search" value=${text} onChange=${change} clearable
    placeholder="Search" label="Search" innerRef=${input}
    onKeyDown=${(event) => {
      if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); leave(); }
      else if (event.key === 'Enter') { event.preventDefault(); send.flush(); }
    }} />`;
}

/** A search: "312 of 24,070" with its words, and the two ways to make a Filter step of it (the preview filter chips
 *  stay chips: their own bar saves them). */
function Showing({ tableId, counts, search }) {
  const words = `any column contains "${search}"`;
  const clear = () => setSearch('');
  const searched = () => { const s = getData(); return s.searched && s.searched.q === search ? s.searched.filter : null; };
  const record = (run) => () => {
    const filter = searched();
    if (!filter) return;
    run(tableId, filter).then(() => setSearch('')).catch(() => {});
  };
  return html`<div class="dt-showing" role="status">
    <${Icon} name="filter" size=${14} />
    <span class="dt-showing-text" title=${words}>
      ${counts ? html`<b>${formatCount(counts.matched)}</b> of ${formatCount(counts.total)}` : 'Some rows'}
      <span class="dt-showing-words">: ${words}</span>
    </span>
    <${Button} size="sm" onClick=${record(keepOnly)}>Keep<//>
    <${Button} size="sm" onClick=${record(removeThese)}>Remove<//>
    <${Button} size="sm" variant="ghost" onClick=${clear}>Clear<//>
  </div>`;
}

/** The ticked rows: how many, and the two things to do with them. */
function Ticked({ tableId, rids, onClear }) {
  return html`<div class="dt-ticked" role="group" aria-label="Selected rows">
    <span><b>${formatCount(rids.length)}</b> ${rids.length === 1 ? 'row' : 'rows'}</span>
    <${Button} size="sm" icon="trash" keys="mod+backspace" onClick=${() => deleteRows(tableId, rids).catch(() => {})}>Delete<//>
    <${Button} size="sm" variant="ghost" onClick=${onClear}>Clear<//>
  </div>`;
}

function NotBuilt({ table }) {
  const tables = useTables();
  if (table.status === 'blocked') {
    const blocker = tables.find((t) => t.id === blockerOf(tables, table.id));
    return html`<${EmptyState} icon="clock" title=${`Waiting on ${blocker ? blocker.name : 'another table'}`}
        action=${blocker && html`<${Button} onClick=${() => fixTable(blocker)}>Fix ${blocker.name}<//>`}>
      ${blocker && blocker.error ? blocker.error.message : null}
    <//>`;
  }
  if (table.status === 'error') {
    return html`<${EmptyState} icon="error" title="Not built" action=${html`<${Button} variant="primary" onClick=${() => fixTable(table)}>Fix<//>`}>
      ${table.error ? table.error.message : null}
    <//>`;
  }
  return html`<${EmptyState} icon="clock" title="Building" />`;
}

/** The step the preview reads at; a step that is gone (Undo took it back a moment ago) reads as the end of the path. */
function usePeek(table) {
  const peek = useData((s) => s.peek);
  return peek && table && (table.steps.some((step) => step.id === peek) || (peek === 'start' && table.steps.length > 0)) ? peek : null;
}

export function Preview({ tableId, lead = null }) {
  const table = useTable(tableId);
  const catalog = useCatalog().data;
  const mode = useData((s) => s.mode);
  const search = useData((s) => s.search);
  const peek = usePeek(table);
  const board = useData((s) => s.board);
  const facts = useData((s) => s.facts);
  // the preview filter chips that apply at this node narrow these rows (and only these: preview-filters.js)
  const chips = usePreviewFilter(tableId);
  useMirror(chips.viewFilter);
  const viewFilter = chips.viewFilter;
  const args = useMemo(() => viewArgs({ viewFilter, search, peek }), [viewFilter, search, peek]);
  const columns = useColumns(tableId, peek);
  const profile = useProfile(tableId, args.filter, args);
  const side = usePane('data.facts', { initial: 300, min: 220, max: 640 });
  const [menu, setMenu] = useState(null);
  const [counts, setCounts] = useState(null);
  const [ticked, setTicked] = useState([]);
  const grid = useRef(null);
  // The counts belong to the filter and the search they were asked with: until the rows of a new filter are
  // there, the line says no number at all instead of the one of the rows shown before.
  const onCounts = (page, asked) => {
    if (!Number.isFinite(page.matched) || !Number.isFinite(page.total)) return;
    setCounts((was) => (was && was.asked === asked && was.matched === page.matched && was.total === page.total
      ? was : { asked, matched: page.matched, total: page.total }));
  };
  useShortcut('i', () => setFacts(!facts), { label: 'Column facts', group: 'Data' });
  const trial = useTrial(tableId);   // the rows of a dry run in the Map view take the table's place until cleared
  if (!table) return null;
  if (trial) return html`<${TrialRows} trial=${trial} lead=${lead} />`;

  const narrowed = !!args.q;
  const mine = counts && counts.asked === JSON.stringify(args) ? counts : null;
  const at = board ? table.steps.findIndex((s) => s.id === board) : -1;
  const rows = peek ? (mine ? mine.total : null) : table.rows;
  const openCell = (event, cell) => setMenu({ kind: 'cell', at: { x: event.clientX, y: event.clientY }, cell });
  const openColumn = (where, name) => setMenu({ kind: 'column', at: where, column: name });

  return html`
    <div class="dt-head">
      ${lead}
      <span class="dt-at" data-at=${peek || 'end'}>${at >= 0 ? `after ${at + 1} · ${nodeTitle(table.steps[at], catalog)}` : peek === 'start' ? 'Start' : 'End'}</span>
      ${rows != null && columns && html`<span class="dt-size">${formatCount(rows)} × ${formatCount(columns.length)}</span>`}
      <${Segmented} options=${MODES} value=${mode} onChange=${setMode} size="sm" label="Show rows or columns" />
      <${Search} />
      ${narrowed ? html`<${Showing} tableId=${tableId} counts=${mine} search=${args.q} />`
        : html`<div class="dt-tools-fill"></div>`}
      ${ticked.length > 0 && html`<${Ticked} tableId=${tableId} rids=${ticked} onClear=${() => grid.current && grid.current.clearRows()} />`}
      <${CellsBar} tableId=${tableId} grid=${grid} />
      ${peek && html`<span class="dt-readonly">Read only</span>`}
      <${IconButton} size="sm" icon="info" label="Column facts" keys="i" pressed=${facts} data-act="facts" onClick=${() => setFacts(!facts)} />
    </div>
    <${PreviewFilters} tableId=${tableId} shown=${chips} counts=${mine} onOpen=${openColumnFilter} />
    <div class="dt-split">
      <div class=${cx('dt-body ui-pane-fill', profile.stale && 'is-stale')}>
        <${ProgressLine} active=${profile.loading || chips.pending || (!columns && table.status !== 'error' && table.status !== 'blocked')} />
        ${!columns
          ? !peek && html`<${NotBuilt} table=${table} />`
          : chips.pending ? null   // the columns here are not known yet: no rows are read without the chips that apply
          : mode === 'columns'
            ? html`<${ColumnsView} tableId=${tableId} />`
            : html`<${RowsGrid} key=${peek || 'latest'} tableId=${tableId} hash=${table.hash} rowCount=${table.rows} columns=${columns}
                profile=${profile.data} args=${args} editable=${!peek} grid=${grid} filtered=${chips.filtered} onCounts=${onCounts} onPickRows=${setTicked} onCellMenu=${openCell} onColumnMenu=${openColumn} />`}
      </div>
      ${facts && html`<${PaneHandle} pane=${side} edge="start" label="the column facts" />
        <aside class="dt-facts" aria-label="Column facts" style=${side.style('row')}>
          <${ColumnTab} tableId=${tableId} />
        </aside>`}
    </div>
    <${Footer} tableId=${tableId} />
    ${menu && menu.kind === 'cell' && html`<${CellMenu} tableId=${tableId} cell=${menu.cell} at=${menu.at} onClose=${() => setMenu(null)} />`}
    ${menu && menu.kind === 'column' && html`<${ColumnMenu} tableId=${tableId} column=${menu.column} at=${menu.at} onClose=${() => setMenu(null)} />`}
    <${FilterLayer} tableId=${tableId} grid=${grid} />`;
}

function Footer({ tableId }) {
  const table = useTable(tableId);
  const column = useData((s) => s.column);
  const viewFilter = useData((s) => s.viewFilter);
  const search = useData((s) => s.search);
  const peek = usePeek(table);
  const args = viewArgs({ viewFilter, search, peek });
  const shown = useProfile(tableId, args.filter, args).data;
  const numbers = useAggregates(tableId, column, args).data;
  const rows = numbers ? numbers.rows : shown ? shown.rows : table && table.rows;
  const all = shown && shown.total != null ? shown.total : table && table.rows;
  const sums = numbers && numbers.sum !== undefined && numbers.sum !== null;
  // A "% of rows where" column of a summary: its lowest and highest read as in the rows; adding percentages
  // up, or averaging them without their weights, would mislead, so neither is shown.
  const percent = ((useColumns(tableId, peek) || []).find((entry) => entry.name === column) || {}).format === 'percent';
  const rate = (value) => displayText(Number(value), 'decimal', false, 'percent');
  const say = (label, value) => html`<span class="dt-foot-part">${label} <b>${value}</b></span>`;
  return html`<footer class="dv-footer" aria-label="Totals">
    ${rows != null && html`<span><b>${formatCount(rows)}</b>${(args.filter || args.q) && all != null ? ` of ${formatCount(all)}` : ''} ${rows === 1 && !args.filter && !args.q ? 'row' : 'rows'}</span>`}
    ${column && numbers && html`<span class="dt-foot-col"><span class="dt-foot-name">${column}</span>
      ${sums && percent ? html`${say('Min', rate(numbers.min))}${say('Max', rate(numbers.max))}`
        : sums
        ? html`${say('Sum', formatNumber(numbers.sum))}${say('Mean', formatNumber(numbers.avg))}${say('Min', formatNumber(numbers.min))}${say('Max', formatNumber(numbers.max))}`
        : html`${say('Non-null', formatCount(numbers.filled))}${say('Distinct', formatCount(numbers.distinct))}`}
    </span>`}
  </footer>`;
}
