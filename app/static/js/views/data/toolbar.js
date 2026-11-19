// The line above the path, and this view's commands in the command palette.
//
//   <PathBar tableId lead />  .dv-bar: the table's name (click or F2 renames it in place) · `lead` (the frame's
//                            Map | Flow toggle) · Tools · Export · Settings
//                            (the sheet the table was made in; "Import settings" for a table read from a file)
//                            · More (duplicate, delete)
//   chooseFiles()            open the browser's file picker (the hidden input that index.js renders)
//
// The palette   every board of the add menu under its label with the catalog's other words for it, the
//               commands of the bar, every table and column to go to, and "find a value": GET C/search, which
//               opens the table showing only the rows that hold the value.
// A delete that takes other tables with it is asked first (ConfirmDelete of canvas.js).

import { html, useEffect, useRef, useState } from '../../lib.js';
import { api, casePath } from '../../api.js';
import { actions, store } from '../../store.js';
import { ConfirmDelete } from '../../canvas.js';
import { descendantsOf } from '../../canvas-layout.js';
import { useShortcut } from '../../shortcuts.js';
import { registerProvider } from '../../palette.js';
import { formatCount } from '../../format.js';
import { LIMITS } from '../../limits.js';
import { Button, IconButton, Menu, MenuItem, MenuLabel, MenuSeparator, TextField, toast } from '../../ui/index.js';
import {
  getData, requestFocus, selectBoard, selectColumn, selectTable, setMode, setSearch, shownFilter, useData, viewArgs,
} from './state.js';
import { addPreviewFilter, chipsOf, clearPreviewFilters } from './preview-filters.js';
import { useCatalog, useColumns, useTables } from './queries.js';
import { duplicateTable, removeTable, renameTable } from './actions.js';
import { renamesNode } from './node-names.js';
import { hasSettings, openSettings } from './preview.js';
import { positionOf } from './boards.js';
import { menuEntries, startOperation } from './add-menu.js';
import { PathTools } from './path-tools.js';

const FORMATS = [['xlsx', 'Excel file (.xlsx)'], ['csv', 'CSV file (.csv)']];
const ICONS = { join: 'join', append: 'stack', group: 'summarize', pivot: 'pivot', unpivot: 'unpivot', sql: 'sql' };
const quiet = () => {};

export function chooseFiles() {
  const input = document.querySelector('input.dv-file');
  if (input) input.click();
}

function exportTable(table, format, onlyShown) {
  const body = { format, filter: onlyShown ? shownFilter() : null, at: onlyShown ? viewArgs().at : null };
  actions.say(`Saving ${table.name}`);
  api.download(casePath(store.get().caseId, `/nodes/${encodeURIComponent(table.id)}/export`), { body })
    .then(() => actions.say(`Saved ${table.name}`))
    .catch((error) => toast(error.message || 'Not saved', { kind: 'error', hint: error.hint }));
}

/** What the palette can do here, from the same functions the bar uses. `ctx` is read when the palette opens. */
function paletteActions(ctx) {
  const { table, tables, columns, catalog, run } = ctx;
  const state = getData();
  const nodeWords = (kind) => ((catalog && catalog.nodes.find((n) => n.kind === kind)) || { synonyms: [] }).synonyms;
  const list = [
    ...menuEntries(catalog).map((entry) => ({
      id: `data.${entry.id}`, title: entry.label, hint: entry.group, icon: entry.view ? 'eye' : entry.op ? 'bolt' : ICONS[entry.kind] || 'table',
      synonyms: entry.synonyms, run: () => startOperation(entry, table.id, { at: positionOf(table.steps, state.board) }),
    })),
    ...FORMATS.map(([format, label]) => ({
      id: `data.export.${format}`, title: `Save ${table.name} as ${/^[AEIOU]/.test(label) ? 'an' : 'a'} ${label}`, icon: 'download',
      synonyms: ['export', 'download', format], run: () => exportTable(table, format, false),
    })),
    { id: 'data.files', title: 'Add files', icon: 'upload', synonyms: nodeWords('source'), run: chooseFiles },
    { id: 'data.rename', title: `Rename ${table.name}`, keys: 'f2', icon: 'edit', run: () => requestFocus('rename') },
    { id: 'data.duplicate', title: `Duplicate ${table.name}`, icon: 'copy', synonyms: ['copy table', 'clone'], run: () => duplicateTable(table.id).catch(quiet) },
    { id: 'data.delete', title: `Delete ${table.name}`, icon: 'trash', synonyms: ['remove table'], run: () => run.remove(table.id) },
    { id: 'data.search', title: `Search ${table.name}`, icon: 'search', synonyms: ['find in table'], run: () => { setMode('rows'); requestFocus('search'); } },
    { id: 'data.mode', title: state.mode === 'rows' ? 'Columns view' : 'Rows view', icon: state.mode === 'rows' ? 'columns' : 'rows',
      synonyms: ['columns view', 'rows view'], run: () => setMode(state.mode === 'rows' ? 'columns' : 'rows') },
  ];
  list.push(table.kind === 'source'
    ? { id: 'data.import', title: `Import settings of ${table.name}`, icon: 'settings', synonyms: ['header row', 'sheet', 'reread'], run: run.settings }
    : { id: 'data.settings', title: `Settings of ${table.name}`, icon: 'settings', synonyms: ['change', 'edit table'], run: run.settings });
  if (state.viewFilter || state.search || chipsOf(table.id).length) list.push({ id: 'data.clear', title: 'Clear filter', icon: 'close', synonyms: ['clear filter'], selection: true, run: () => { clearPreviewFilters(table.id); setSearch(''); } });
  if (state.board) list.push({ id: 'data.latest', title: 'Last node', keys: 'escape', icon: 'undo', selection: true, run: () => selectBoard(null) });
  const go = [
    ...tables.filter((t) => t.id !== table.id).map((t) => ({
      id: `data.table.${t.id}`, title: t.name, hint: t.rows != null ? `Table · ${formatCount(t.rows)} rows` : 'Table', icon: 'table',
      run: () => { selectTable(t.id); requestFocus('grid'); },
    })),
    ...(columns || []).map((col) => ({
      id: `data.column.${table.id}.${col.name}`, title: col.name, hint: `Column of ${table.name}`, icon: 'columns',
      run: () => { setMode('rows'); selectColumn(col.name); },
    })),
  ];
  return [...list.map((action) => ({ group: 'do', ...action })), ...go.map((action) => ({ group: 'goto', ...action }))];
}

/** "Find a value": the tables and columns where the typed text is a value, each opening the rows that hold it. */
async function findValues(query, signal) {
  const { caseId } = store.get();
  const text = query.trim();
  if (!caseId || text.length < LIMITS.SEARCH_MIN_CHARS) return [];
  const { hits, note } = await api.get(casePath(caseId, '/search'), { query: { q: text, limit: LIMITS.SEARCH_HITS }, signal });
  const said = note ? [{ id: 'data.find.note', group: 'find', icon: 'info', title: note, hint: '', run: () => {} }] : [];  // columns left out, with the setting
  return [...said, ...hits.map((hit) => ({
    id: `data.find.${hit.node}.${hit.col}.${hit.value}`, group: 'find', icon: 'search', title: String(hit.value),
    hint: `${hit.table} · ${hit.col} · ${formatCount(hit.rows)} ${hit.rows === 1 ? 'row' : 'rows'}`,
    run: () => {
      selectTable(hit.node);
      setMode('rows');
      addPreviewFilter(hit.node, { col: hit.col, op: 'in', value: [hit.value] }, 'keep');   // a preview filter chip (SPEC 37)
      requestFocus('grid');
    },
  }))];
}

function ExportMenu({ table }) {
  const narrowed = useData((s) => !!(s.viewFilter || s.search.trim() || s.peek));
  return html`<${Menu} label="Export"
      trigger=${(p) => html`<${Button} size="sm" variant="ghost" icon="download" ...${p}>Export<//>`}>
    <${MenuLabel}>All rows<//>
    ${FORMATS.map(([format, label]) => html`<${MenuItem} key=${format} onSelect=${() => exportTable(table, format, false)}>${label}<//>`)}
    ${narrowed && html`
      <${MenuSeparator} />
      <${MenuLabel}>Filtered rows<//>
      ${FORMATS.map(([format, label]) => html`<${MenuItem} key=${format} onSelect=${() => exportTable(table, format, true)}>${label}<//>`)}`}
  <//>`;
}

/** The table's name; click or F2 turns it into a box to type the new name in. */
function TableName({ table }) {
  const [editing, setEditing] = useState(false);
  const focus = useData((s) => s.focus);
  const asked = useRef(focus.n);
  useEffect(() => {
    if (focus.n !== asked.current && focus.what === 'rename') setEditing(true);
    asked.current = focus.n;
  }, [focus.n]);
  useShortcut('f2', () => setEditing(true), {
    label: 'Rename table', group: 'Data', when: () => !document.activeElement.closest('.ag-cell') && !renamesNode(),   // a selected node's F2 renames the node (node-names.js)
  });

  const commit = (text) => {
    setEditing(false);
    const name = text.trim();
    if (name && name !== table.name) renameTable(table.id, name).catch(quiet);
  };
  if (editing) {
    return html`<${TextField} class="dt-rename" size="sm" value=${table.name} autoFocus selectOnFocus maxlength=${LIMITS.NAME_TABLE_CHARS}
      label=${`New name for ${table.name}`} onCommit=${commit} onCancel=${() => setEditing(false)} />`;
  }
  return html`<button type="button" class="dt-name" data-tip="Rename" data-tip-keys="f2" onClick=${() => setEditing(true)}>
    <span class="truncate">${table.name}</span>
  </button>`;
}

export function PathBar({ tableId, lead = null }) {
  const tables = useTables();
  const catalog = useCatalog().data;
  const columns = useColumns(tableId);
  const [asking, setAsking] = useState(null);   // a delete that takes other tables with it: {id, dependents}
  const table = tables.find((t) => t.id === tableId) || null;
  const nameOf = (id) => (tables.find((t) => t.id === id) || { name: 'a table' }).name;

  const remove = (id) => {
    const dependents = [...descendantsOf(tables, id)];
    if (dependents.length) setAsking({ id, dependents });
    else removeTable(id).catch(quiet);
  };
  const run = { remove, settings: () => openSettings(table) };

  const live = useRef(null);
  live.current = { table, tables, columns, catalog, run };
  useEffect(() => registerProvider({
    id: 'data',
    actions: () => (live.current.table ? paletteActions(live.current) : []),
    search: findValues,
  }), []);

  if (!table) return null;
  return html`<div class="dv-bar" role="toolbar" aria-label=${table.name}>
    <${TableName} table=${table} />
    ${lead}
    <div class="dv-bar-fill"></div>
    <${PathTools} tableId=${tableId} />
    <${ExportMenu} table=${table} />
    ${hasSettings(table) && html`<${Button} size="sm" variant="ghost" icon="settings" onClick=${run.settings}>${table.kind === 'source' ? 'Import settings' : 'Settings'}<//>`}
    <${Menu} label=${`More for ${table.name}`}
        trigger=${(p) => html`<${IconButton} size="sm" icon="more" label=${`More for ${table.name}`} ...${p} />`}>
      <${MenuItem} icon="edit" keys="f2" onSelect=${() => requestFocus('rename')}>Rename<//>
      <${MenuItem} icon="copy" onSelect=${() => duplicateTable(tableId).catch(quiet)}>Duplicate<//>
      <${MenuSeparator} />
      <${MenuItem} icon="trash" danger onSelect=${() => remove(tableId)}>Delete<//>
    <//>
    ${asking && html`<${ConfirmDelete} name=${nameOf(asking.id)} dependents=${asking.dependents.map(nameOf)}
        onCancel=${() => setAsking(null)}
        onConfirm=${() => { const { id } = asking; setAsking(null); removeTable(id, { cascade: true }).catch(quiet); }} />`}
  </div>`;
}
