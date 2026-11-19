// What changes the list of EDAs, used by the start page (views/home.js) and the EDA menu of the top bar (main.js)
// (agent crud, SPEC 38). Each says what it did in a toast; a delete's toast has Undo, which restores.
// Failures are toasted and resolve to null.
//
//   duplicateEdas(items)        items: [{id, name}] -> [{id, name, updated}] the copies ("<name> copy")
//   deleteEdas(items)           to the trash (Deleted on the start page) -> the items; Undo restores them
//   restoreEdas(ids)            back in the list under the same ids -> [{id, name, updated}]
//   deleteForever(items)        out of the trash for good -> the count
//   undoLastDelete()            restores what the last delete took (Cmd/Ctrl+Z on the start page) -> true when there was one
//   onEdasChanged(fn) -> off    fn() after any of the above, from any window part (the start page reloads its lists)
//   loadTrash(signal)           GET /api/trash -> {cases, days}

import { api, casePath } from './api.js';
import { counted } from './crud-logic.js';
import { toast } from './ui/index.js';

const listeners = new Set();
let lastDeleted = null;

export function onEdasChanged(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}
const changed = () => listeners.forEach((fn) => { try { fn(); } catch { /* one listener does not stop the others */ } });

const said = (items, verb) => (items.length === 1 ? `${verb} "${items[0].name}"` : `${verb} ${counted(items.length, 'EDA')}`);

async function attempt(request) {
  try {
    return await request();
  } catch (err) {
    toast(err.message, { kind: 'error', hint: err.hint });
    return null;
  }
}

export async function duplicateEdas(items) {
  if (!items.length) return [];
  const resp = await attempt(() => (items.length === 1
    ? api.post(casePath(items[0].id, '/duplicate')).then((answer) => ({ cases: [answer.case] }))
    : api.post('/api/cases/duplicate', { ids: items.map((item) => item.id) })));
  if (!resp) return null;
  toast(items.length === 1 ? `Duplicated "${items[0].name}" as "${resp.cases[0].name}"` : said(items, 'Duplicated'), { kind: 'success' });
  changed();
  return resp.cases;
}

export async function restoreEdas(ids, { quiet = false } = {}) {
  if (!ids.length) return [];
  const resp = await attempt(() => api.post('/api/trash/restore', { ids }));
  if (!resp) return null;
  if (lastDeleted && ids.every((id) => lastDeleted.includes(id))) lastDeleted = null;
  if (!quiet) toast(said(resp.cases, 'Restored'), { kind: 'success' });
  changed();
  return resp.cases;
}

export async function deleteEdas(items) {
  if (!items.length) return [];
  const ids = items.map((item) => item.id);
  const resp = await attempt(() => api.post('/api/cases/delete', { ids }));
  if (!resp) return null;
  lastDeleted = ids;
  toast(said(items, 'Deleted'), { undo: () => { restoreEdas(ids); } });
  changed();
  return items;
}

export function undoLastDelete() {
  if (!lastDeleted) return false;
  restoreEdas(lastDeleted);
  return true;
}

export async function deleteForever(items) {
  if (!items.length) return 0;
  const resp = await attempt(() => api.post('/api/trash/delete', { ids: items.map((item) => item.id) }));
  if (!resp) return null;
  toast(`${said(items, 'Deleted')} permanently`, { kind: 'success' });
  changed();
  return resp.deleted;
}

export const loadTrash = (signal) => api.get('/api/trash', { signal });
