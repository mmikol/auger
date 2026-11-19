// The workspace's own state and nothing else. THIS FILE IS THE CONTRACT between the workspace's parts: read
// with useData, change only through the named functions below.
//
// Where things live
//   URL                  the selected table: #/c/<case>/t/<table id>  (a reload returns to it)
//   the recipe           the path: a table's steps are its boards, in order (a display board is a step of op
//                        "view"; see boards.js)
//   the `ui` document    the default table (queries.js: useStarred)
//   this browser         the sizes of the panes and whether the tables are hidden (kit usePane:
//                        auger.split.data.tables, .data.preview.bottom, .data.preview.right, .data.facts);
//                        where the table preview is docked, whether the column facts are open, the tables as
//                        a list or as the map, the view (auger.data.*, below)
//   here (memory only)   everything below; it is about what is on screen right now and is fine to lose on reload
//
// FIELDS                 (useData((s) => s.column); select stored values, never build an object in a selector)
//   tableId      string | null    the selected table, mirrored from the URL by index.js
//   board        string | null    the selected node: a step id, or 'start' (where the rows come from); null = the
//                                 end of the pipeline
//   peek         string | null    what the preview sends as `at`: the selected board's step id, or null when
//                                 the end of the path is shown (nothing selected, or the last board). Set by
//                                 selectBoard only. While it is set the preview is read only.
//   column       string | null    the selected column's name (column facts, footer numbers, header highlight)
//   columns      string[]         every selected column, in the table's order (Shift / Cmd+click on headers);
//                                 a new chart board starts from them
//   view         'flow' | 'map'   which view of the pipeline is showing (views.js; kept in this browser). The
//                                 table preview is docked under either one, always.
//   facts        boolean          the column facts sheet beside the preview grid is open (kept in this browser)
//   tablesView   'list' | 'map'   the left pane: the list of tables, or the map with the lines between them
//   viewFilter   null | {filter, label}   the preview filter chips that apply at the selected node, as ONE Filter of
//                SPEC 2.1 (`label`: their words). A mirror: the chips live in preview-filters.js (per table, this
//                browser tab) and the preview writes them here, for whoever reads "the rows on screen" (the footer,
//                the column facts, an export of the rows shown). Set it through preview-filters.js, not here.
//   search       string           the text typed in the search box (sent as q)
//   searched     null | {q, filter}   what the latest page of rows said about a search text: the search as a
//                                 Filter of SPEC 2.1, for whoever needs "the rows on screen" as one Filter
//   sort         [{col, dir: 'asc' | 'desc'}]   the grid's sort, kept so exports and Keep can follow it
//   mode         'rows' | 'columns'   the Rows | Columns switch of the preview
//   sheet        null | {name, props}   the open sheet; name is a key of SHEETS in sheets.js:
//                'join' | 'stack' | 'summarize' | 'pivot' | 'kind' | 'unpivot' | 'sql' | 'import'
//   stepForm     null | {op, kind, params, stepId, at}   the form open inside the path: stepId = the board
//                being changed; stepId null = a new board, drawn at position `at` (an index among the steps;
//                null = the end of the path). params prefill the form. With `kind` in place of `op` it is
//                the form of a table made at that place (table-form.js: join, group, append).
//   focus        {what: 'grid' | 'search' | 'rename' | null, n}   a request to move keyboard focus; n counts
//                requests. The owner of `what` runs an effect on n and focuses its element.
//
// Changing the table (selectTable, or the URL) clears board, peek, column, columns, viewFilter, search,
// searched, sort and stepForm; mode, the dock and an open sheet stay.
//
// FUNCTIONS
//   useData(selector = (s) => s)     the hook; re-renders when the selected value changes
//   getData()                        the state right now, for event handlers and actions
//   viewArgs(s = getData())          -> {filter, q, at}: what every read of the table on screen sends (rows,
//                                    profile, values, aggregates, export). Blank parts are null.
//   shownFilter(s = getData())       -> Filter | null: the rows on screen as one Filter (the view filter and
//                                    the search text together), for Keep / Remove and an export of what shows
//   selectTable(id, {replace})       go to a table (changes the URL; replace: no Back step). null = none
//   syncTable(id)                    index.js only: the URL now names this table
//   selectBoard(stepId | null, at = stepId)   select a node; `at` is what the preview reads (actions.js showBoard passes
//                                    null for the last board and for one whose rows cannot be shown). Clears
//                                    the view filter and the selected column (columns may differ there)
//   selectColumn(name, {columns = [name]})   select a column; null clears; columns: every selected column
//   setView('flow' | 'map') / setFacts(open) / setTablesView('list' | 'map')
//   setViewFilter(filter, label)     set (replace) the view filter: preview-filters.js useMirror only
//   clearViewFilter()                (the preview writes the chips back at once: clear them in preview-filters.js)
//   setSearch(text)                  the caller debounces typing (250 ms)
//   setSearched(q, filter)           preview.js only: the rows for search text q arrived with this Filter
//   setSort(sort)
//   setMode('rows' | 'columns')
//   openSheet(name, props = {})      one sheet at a time; closes an open step form (they share the preview lane)
//   closeSheet()
//   openStepForm({op, kind, params = {}, stepId = null, at = null, quiet = false})   opens the form in the editor;
//                                    closes an open sheet. quiet: the form does not take the keyboard (flow.js: a
//                                    node was selected, the arrow keys keep walking the graph)
//   closeStepForm()
//   requestFocus('grid' | 'search' | 'rename')

import { createStore, navigate, store, useStore } from '../../store.js';

const PER_TABLE = { board: null, peek: null, column: null, columns: [], viewFilter: null, search: '', searched: null, sort: [], stepForm: null };
const KEPT = 'auger.data.';

function recall(key, allowed, fallback) {
  try {
    const stored = localStorage.getItem(KEPT + key);
    return allowed.includes(stored) ? stored : fallback;
  } catch {
    return fallback;
  }
}

function keep(key, value) {
  // Private mode or a full store: the choice just is not kept.
  try { localStorage.setItem(KEPT + key, value); } catch { /* not kept */ }
}

const data = createStore({
  tableId: null,
  ...PER_TABLE,
  view: recall('view', ['flow', 'map'], 'flow'),
  facts: recall('facts', ['1', '0'], '0') === '1',
  tablesView: recall('tables.view', ['list', 'map'], 'list'),
  mode: 'rows',
  sheet: null,
  focus: { what: null, n: 0 },
});

export const useData = (selector) => useStore(selector, data);
export const getData = () => data.get();

export function viewArgs(s = data.get()) {
  return { filter: s.viewFilter ? s.viewFilter.filter : null, q: s.search.trim() || null, at: s.peek };
}

export function shownFilter(s = data.get()) {
  const args = viewArgs(s);
  const search = args.q && s.searched && s.searched.q === args.q ? s.searched.filter : null;
  const parts = [args.filter, search].filter(Boolean);
  return parts.length > 1 ? { all: parts } : parts[0] || null;
}

export function syncTable(id) {
  if (data.get().tableId !== (id || null)) data.set({ tableId: id || null, ...PER_TABLE });
}

export function selectTable(id, { replace = false } = {}) {
  syncTable(id);
  const { caseId } = store.get().route;
  if (caseId) navigate({ view: 'data', caseId, node: id || null }, { replace });
}

export const selectBoard = (stepId, at = stepId) => {
  const s = data.get();
  if (s.board === (stepId || null) && s.peek === (at || null)) return;
  data.set(s.peek === (at || null) ? { board: stepId || null } : { board: stepId || null, peek: at || null, viewFilter: null, column: null, columns: [] });
};

export function selectColumn(name, { columns = name ? [name] : [] } = {}) {
  data.set({ column: name || null, columns });
}

export function setView(view) {
  keep('view', view);
  data.set({ view });
}
export function setFacts(open) {
  keep('facts', open ? '1' : '0');
  data.set({ facts: !!open });
}
export function setTablesView(view) {
  keep('tables.view', view);
  data.set({ tablesView: view });
}

export const setViewFilter = (filter, label) => data.set({ viewFilter: filter ? { filter, label: label || 'Some rows' } : null });
export const clearViewFilter = () => data.set({ viewFilter: null });
export const setSearch = (text) => data.set({ search: text || '' });
export function setSearched(q, filter) {
  const was = data.get().searched;
  const now = q && filter ? { q, filter } : null;
  if (JSON.stringify(was) !== JSON.stringify(now)) data.set({ searched: now });
}
export const setSort = (sort) => data.set({ sort: sort || [] });
export const setMode = (mode) => data.set({ mode });
export const openSheet = (name, props = {}) => data.set({ sheet: { name, props }, stepForm: null });
export const closeSheet = () => data.set({ sheet: null });
export const openStepForm = ({ op = null, kind = null, params = {}, stepId = null, at = null, quiet = false }) => data.set({ stepForm: { op, kind, params, stepId, at, quiet }, sheet: null });
export const closeStepForm = () => data.set({ stepForm: null });
export const requestFocus = (what) => data.set((s) => ({ focus: { what, n: s.focus.n + 1 } }));
