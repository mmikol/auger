// Home: the list of EDAs and, under it, the Deleted ones (agent crud, SPEC 38; the lists are views/home-list.js).
//   default export Home()      loads GET /api/cases and GET /api/trash and wires every button to the API
//
// Several at once: a box per row, the head's box ticks every row shown, Shift+click ticks a run of rows; the bar
// over the list duplicates or deletes the ticked rows (a delete of ticked rows is asked first, with the count and
// the names). Sorted by a click on a column's name (kept in this browser), narrowed by the search box.
// A delete moves the EDA to the trash at once; the toast's Undo (and Cmd/Ctrl+Z here) brings it back. Deleted lists
// the trash with Restore and Delete permanently; the server empties it after AUGER_TRASH_DAYS.

import { html, useEffect, useMemo, useRef, useState } from '../lib.js';
import { api, casePath, isAbort } from '../api.js';
import { navigate } from '../store.js';
import { registerProvider } from '../palette.js';
import { useShortcut } from '../shortcuts.js';
import { caseNameNow } from '../format.js';
import { counted, nextSort, searchRows, sortRows } from '../crud-logic.js';
import { deleteEdas, deleteForever, duplicateEdas, loadTrash, onEdasChanged, restoreEdas, undoLastDelete } from '../eda-actions.js';
import { Button, ErrorBox, ProgressLine, toast } from '../ui/index.js';
import { ConfirmMany, useTicks } from '../ui/bulk.js';
import { DeletedList, EdaList, KINDS } from './home-list.js';
import { SettingsButton } from './settings-view.js';

const SORT_KEY = 'auger.home.sort';
const OPEN_KEY = 'auger.home.deleted';

function pickZip(onPick) {
  const input = document.createElement('input');
  input.type = 'file';
  input.accept = '.zip,application/zip';
  input.onchange = () => { if (input.files.length) onPick(input.files[0]); };
  input.click();
}

const readKept = (key, fallback) => {
  try {
    const kept = JSON.parse(localStorage.getItem(key));
    return kept === null || kept === undefined ? fallback : kept;
  } catch {
    return fallback;
  }
};
const keep = (key, value) => { try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* storage blocked: kept for this page only */ } };

export function CaseList({ busy = false, onNew, onImport, children }) {
  return html`<div class="home">
    <${ProgressLine} active=${busy} />
    <div class="home-inner">
      <header class="home-head">
        <h1>EDAs</h1>
        <${Button} icon="upload" onClick=${() => pickZip(onImport)}>Import<//>
        <${Button} variant="primary" icon="plus" onClick=${onNew}>New EDA<//>
        <${SettingsButton} />
      </header>
      ${children}
    </div>
  </div>`;
}

export default function Home() {
  const [cases, setCases] = useState(null);
  const [trash, setTrash] = useState({ cases: [], days: null });
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(0);
  const [query, setQuery] = useState('');
  const [sort, setSortState] = useState(() => readKept(SORT_KEY, { key: 'updated', dir: 'desc' }));
  const [trashSort, setTrashSort] = useState({ key: 'deleted', dir: 'desc' });
  const [openTrash, setOpenTrash] = useState(() => !!readKept(OPEN_KEY, false));
  const [renaming, setRenaming] = useState(null);
  const [asking, setAsking] = useState(null);   // {what: 'delete' | 'forever', items}

  const shown = useMemo(() => sortRows(searchRows(cases || [], query), sort, KINDS), [cases, query, sort]);
  const shownTrash = useMemo(() => sortRows(searchRows(trash.cases, query), trashSort, KINDS), [trash, query, trashSort]);
  const ticks = useTicks(shown.map((item) => item.id));
  const trashTicks = useTicks(shownTrash.map((item) => item.id));

  const load = () => Promise.all([
    api.latest('cases', (signal) => api.get('/api/cases', { signal })).then(
      (resp) => { setCases(resp.cases || []); setError(null); },
      (err) => { if (!isAbort(err)) setError(err); },
    ),
    api.latest('trash', loadTrash).then((resp) => setTrash({ cases: resp.cases || [], days: resp.days }), () => {}),
  ]);
  /** Run a request with the progress line on; failures become a toast and resolve to null. */
  const run = async (request) => {
    setBusy((n) => n + 1);
    try {
      return await request();
    } catch (err) {
      toast(err.message, { kind: 'error', hint: err.hint });
      return null;
    } finally {
      setBusy((n) => n - 1);
    }
  };
  const open = (resp) => { if (resp && resp.case) navigate({ view: 'data', caseId: resp.case.id }); };

  const working = async (request) => {
    setBusy((n) => n + 1);
    try {
      return await request();
    } finally {
      setBusy((n) => n - 1);
    }
  };
  const duplicate = (items) => working(() => duplicateEdas(items)).then((made) => { if (made) ticks.clear(); });
  const remove = (items, { ask = false } = {}) => {
    if (!items.length) return;
    if (ask) { setAsking({ what: 'delete', items }); return; }
    working(() => deleteEdas(items)).then((done) => { if (done) ticks.clear(); });
  };
  const restore = (items) => working(() => restoreEdas(items.map((item) => item.id))).then((done) => { if (done) trashTicks.clear(); });
  const forever = (items) => { if (items.length) setAsking({ what: 'forever', items }); };
  const confirm = () => {
    const { what, items } = asking;
    setAsking(null);
    if (what === 'delete') remove(items);
    else working(() => deleteForever(items)).then((done) => { if (done !== null) trashTicks.clear(); });
  };
  const setSort = (key) => setSortState((now) => { const next = nextSort(now, key, KINDS); keep(SORT_KEY, next); return next; });
  const toggleTrash = () => setOpenTrash((now) => { keep(OPEN_KEY, !now); return !now; });

  useEffect(() => {
    load();
    return onEdasChanged(load);
  }, []);
  // Rows that left the list (deleted, restored, narrowed by the search) are no longer ticked.
  useEffect(() => { ticks.keepOnly(shown.map((item) => item.id)); }, [shown]);
  useEffect(() => { trashTicks.keepOnly(shownTrash.map((item) => item.id)); }, [shownTrash]);

  // Cmd/Ctrl+Z on the start page takes back the last delete, as the toast's Undo does.
  useShortcut('mod+z', () => (undoLastDelete() ? undefined : false), { label: 'Undo delete', group: 'EDAs', whileTyping: false });
  const listed = { group: 'EDAs', when: () => false };   // handled by the lists themselves (home-list.js listKeys)
  useShortcut('mod+a', () => {}, { label: 'Select all', ...listed });
  useShortcut('mod+d', () => {}, { label: 'Duplicate', ...listed });
  useShortcut('delete', () => {}, { label: 'Delete', ...listed });
  useShortcut('f2', () => {}, { label: 'Rename', ...listed });

  const live = useRef(null);
  live.current = { shown, ticks, trash, duplicate, remove, toggleTrash };
  useEffect(() => registerProvider({
    id: 'home',
    actions: () => {
      const now = live.current;
      const chosen = now.shown.filter((item) => now.ticks.selected.has(item.id));
      const list = [{ id: 'home.all', title: 'Select all EDAs', icon: 'check', keys: 'mod+a', synonyms: ['select all'], run: () => now.ticks.all(true) }];
      if (chosen.length) {
        list.push({ id: 'home.duplicate', title: `Duplicate ${counted(chosen.length, 'EDA')}`, icon: 'copy', keys: 'mod+d', selection: true, run: () => now.duplicate(chosen) });
        list.push({ id: 'home.delete', title: `Delete ${counted(chosen.length, 'EDA')}`, icon: 'trash', selection: true, run: () => now.remove(chosen, { ask: true }) });
      }
      if (now.trash.cases.length) list.push({ id: 'home.deleted', title: 'Deleted', icon: 'trash', synonyms: ['trash', 'restore', 'bin'], run: now.toggleTrash });
      return list.map((action) => ({ group: 'do', ...action }));
    },
  }), []);

  if (error && !cases) {
    return html`<div class="app-view app-view-center">
      <${ErrorBox} error=${error} title="The EDA list could not be loaded." safe="Your EDAs are untouched."
        actions=${html`<${Button} variant="primary" onClick=${load}>Try again<//>`} />
    </div>`;
  }
  if (!cases) return html`<div class="home"><${ProgressLine} active /></div>`;

  const asked = asking && (asking.what === 'delete'
    ? { title: `Delete ${counted(asking.items.length, 'EDA')}`, action: 'Delete' }
    : { title: `Delete ${counted(asking.items.length, 'EDA')} permanently`, action: 'Delete permanently' });
  return html`<${CaseList} busy=${busy > 0}
      onNew=${() => run(() => api.post('/api/cases', { name: caseNameNow() })).then(open)}
      onImport=${(file) => run(() => api.upload('/api/cases/import', [file], null, { field: 'file' })).then(open)}>
    ${cases.length === 0
      ? html`<div class="home-none muted">No EDAs</div>`
      : html`<${EdaList} cases=${cases} shown=${shown} selected=${ticks.selected} sort=${sort} query=${query} renaming=${renaming}
          onQuery=${setQuery} onPick=${ticks.pick} onAll=${ticks.all} onClear=${ticks.clear} onSort=${setSort} onRenaming=${setRenaming}
          onRename=${(item, name) => {
            setCases((list) => list.map((c) => (c.id === item.id ? { ...c, name } : c)));
            run(() => api.patch(casePath(item.id), { name })).then((resp) => { if (!resp) load(); });
          }}
          onDuplicate=${duplicate} onDelete=${remove} onExport=${(item) => api.download(casePath(item.id, '/export.zip'))} />`}
    <${DeletedList} cases=${trash.cases} shown=${shownTrash} selected=${trashTicks.selected} sort=${trashSort} days=${trash.days}
      open=${openTrash} onToggle=${toggleTrash} onPick=${trashTicks.pick} onAll=${trashTicks.all} onClear=${trashTicks.clear}
      onSort=${(key) => setTrashSort((now) => nextSort(now, key, KINDS))} onRestore=${restore} onForever=${forever} />
    <${ConfirmMany} open=${!!asking} title=${asked ? asked.title : ''} action=${asked ? asked.action : ''}
      names=${asking ? asking.items.map((item) => item.name) : []} onConfirm=${confirm} onCancel=${() => setAsking(null)} />
  <//>`;
}
