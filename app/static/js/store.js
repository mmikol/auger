// App state: one plain observable store, the route, and the actions that talk to the server (SPEC 11.2, 11.4).
//
//   store.get() -> state       store.set(patch | (state) => patch)       store.subscribe(fn) -> off
//   useStore(selector)         re-renders when the selected value changes (Object.is): select stored
//                              references, never build a new object in a selector.
//   createStore(initial)       the same thing for private state
//
// STATE
//   route      {hash, view: 'home'|'data', caseId, node}   from the URL: '#/' is the list of cases, '#/c/<case>'
//              the workspace of a case, '#/c/<case>/t/<table id>' the workspace showing that table
//   caseId     the open case or null     loading  its first state is on the way     loadError  ApiError | null
//   case, recipe, nodes, files, history, rev    the server state (SPEC 4), replaced whole by applyState
//   docs       {ui, charts, ...}: the autosaved documents, present once loaded (useDoc)
//   status     {text, at}  what was just said (say)      saved   ms time of the last successful save
//   busy       mutating requests in flight               conn    {lost, lastOk}  (lost: editing should pause)
//   theme      'light' | 'dark', what is on screen       lastAdded  {at, nodes, notes, failed} after files or pasted cells came in
//
// ROUTE      parseRoute(hash) -> route     routeHash(route) -> '#/c/<case>/t/n4'
//            navigate(hash | routePatch, {replace})   a patch is merged into the current route:
//            navigate({view: 'data', caseId}), navigate({node: 'n4'}). Every push is a Back step.
//            Addresses of earlier versions ('#/c/<case>/data/n4', '.../explore', '.../charts', '.../deck')
//            open the workspace and are rewritten in place.
//
// ACTIONS    (the only code that calls mutating endpoints; later actions are built on mutate)
//   openCase(id) / closeCase()
//   applyState(resp)             swap in a state object; asks state?wait=1 once when a table is still pending
//   mutate(caseId, method, path, body, {label, undo = true, quiet, inline}) -> the response
//       path is relative to the case ('/nodes/n1/steps'). Requests run one at a time, in order, and carry
//       X-Rev. On success the state is applied and `label` (text, or (resp) => text) is shown as a toast
//       with Undo (unless undo: false) and in the status line. On failure the server's message is toasted
//       (inline: true leaves it to the caller's form) and the error is thrown again, so a dialog stays open.
//       If the case was changed in another window the newest state is loaded instead and the action is
//       not applied (ApiError code 'stale').
//   undo() / redo() / renameCase(name)
//   say(text)                    a short word in the status line, gone after a few seconds
//   loadDoc(name) / patchDoc(name, patch | (doc) => patch) / flushDocs()
//       patchDoc merges top-level keys and saves 300 ms after the last change. Everything that writes a
//       document goes through it, or two writers overwrite each other; each module owns its own keys.
//   catchUp()                    another window may have changed the case: take the newest state and the
//       newest copy of every loaded document this window has no unsaved change in (the shell calls it
//       when the window is shown again, so a change made in one window is not wiped by typing in another)
//   useDoc(name)                 the document, loading it when needed; undefined until it is there
//   addFiles(files) / pasteTable(text)   new tables; on the case list they create the case first

import { useEffect, useReducer, useRef, debounce } from './lib.js';
import { api, ApiError, casePath, isAbort } from './api.js';
import { caseNameNow, plural } from './format.js';
import { toast } from './ui/toast.js';

export function createStore(initial) {
  let state = initial;
  const listeners = new Set();
  return {
    get: () => state,
    set(patch) {
      const next = typeof patch === 'function' ? patch(state) : patch;
      if (!next) return;
      state = { ...state, ...next };
      listeners.forEach((fn) => fn(state));
    },
    subscribe(fn) { listeners.add(fn); return () => listeners.delete(fn); },
  };
}

// ---- route ------------------------------------------------------------------------------------------------

const decode = (text) => { try { return decodeURIComponent(text); } catch { return text; } };

export function routeHash({ view = 'home', caseId = null, node = null } = {}) {
  if (view === 'home' || !caseId) return '#/';
  const base = `#/c/${encodeURIComponent(caseId)}`;
  return node ? `${base}/t/${encodeURIComponent(node)}` : base;
}

export function parseRoute(hash) {
  const parts = String(hash || '').replace(/^#/, '').split('?')[0].split('/').filter(Boolean).map(decode);
  const route = { hash: '#/', view: 'home', caseId: null, node: null };
  if (parts[0] === 'c' && parts[1]) {
    route.caseId = parts[1];
    route.view = 'data';
    if (parts[2] === 't' || parts[2] === 'data') route.node = parts[3] || null;
  }
  route.hash = routeHash(route);
  return route;
}

// ---- the store --------------------------------------------------------------------------------------------

const NO_HISTORY = { can_undo: false, undo_label: null, can_redo: false, redo_label: null };
const NO_CASE = {
  caseId: null, loading: false, loadError: null,
  case: null, recipe: null, nodes: {}, files: {}, history: NO_HISTORY, rev: 0,
  docs: {}, lastAdded: null,
};

export const store = createStore({
  route: parseRoute('#/'),
  ...NO_CASE,
  status: { text: '', at: 0 },
  saved: null,
  busy: 0,
  conn: { lost: false, lastOk: null },
  theme: 'light',
});

export function useStore(selector = (s) => s, source = store) {
  const [, rerender] = useReducer((n) => n + 1, 0);
  const select = useRef(selector);
  select.current = selector;
  const value = useRef();
  value.current = selector(source.get());
  useEffect(() => {
    const check = () => { if (!Object.is(select.current(source.get()), value.current)) rerender(); };
    check();
    return source.subscribe(check);
  }, [source]);
  return value.current;
}

/** Bring store.route in line with the address bar (the shell calls this on hashchange). */
export function syncRoute() {
  const { hash } = window.location;
  const route = parseRoute(hash);
  if (hash !== route.hash && !['', '#'].includes(hash)) window.history.replaceState(null, '', route.hash);
  if (route.hash !== store.get().route.hash) store.set({ route });
}

export function navigate(to, { replace = false } = {}) {
  const current = store.get().route;
  const route = parseRoute(typeof to === 'string' ? to : routeHash({ ...current, node: null, ...to }));
  if (route.hash === current.hash) return;
  window.history[replace ? 'replaceState' : 'pushState'](null, '', route.hash);
  store.set({ route });
}

// ---- talking to the server --------------------------------------------------------------------------------

let queue = Promise.resolve();
const docLoads = new Map();
const docSaves = new Map();
const docSavers = new Map();
const dirtyDocs = new Set();
const docEdits = new Map();

function errorToast(err) {
  if (isAbort(err)) return;
  err.shown = true;
  if (err.code === 'network') toast('Not done: lost contact with the app.', { kind: 'error', hint: err.hint, id: 'network' });
  else toast(err.message || 'That did not work.', { kind: 'error', hint: err.hint });
}

function applyServerState(resp) {
  const s = store.get();
  if (!resp || !resp.recipe || !resp.case || resp.case.id !== s.caseId) return false;
  if (typeof resp.rev === 'number' && resp.rev < s.rev) return false;
  store.set({
    case: resp.case, recipe: resp.recipe, nodes: resp.nodes || {}, files: resp.files || {},
    history: resp.history || NO_HISTORY, rev: typeof resp.rev === 'number' ? resp.rev : s.rev,
  });
  return true;
}

function followUpPending(caseId) {
  api.latest(`state-wait:${caseId}`, (signal) => api.get(casePath(caseId, '/state'), { query: { wait: 1 }, signal }))
    .then(applyServerState, () => {});
}

/** Send with X-Rev. If the server says the case moved on, load the newest state; the action is only tried
    again when the recipe on screen was in fact the newest one (nothing the user saw has changed). */
async function sendAtRev(caseId, send) {
  const seen = store.get();
  try {
    return await send({ 'X-Rev': String(seen.rev) });
  } catch (err) {
    if (err.code !== 'stale' || seen.caseId !== caseId) throw err;
    const fresh = await api.get(casePath(caseId, '/state'), { query: { wait: 0 } });
    actions.applyState(fresh);
    if (JSON.stringify(fresh.recipe) === JSON.stringify(seen.recipe)) return send({ 'X-Rev': String(fresh.rev) });
    throw new ApiError({
      message: 'Changed in another window: newest version shown.',
      hint: 'Nothing changed. Do it again.',
      code: 'stale', status: 409,
    });
  }
}

/** Run one mutating request after the ones already queued, then apply and announce its answer. */
function runMutation(caseId, send, { label = null, undo = true, quiet = false, inline = false } = {}) {
  const job = async () => {
    store.set((s) => ({ busy: s.busy + 1 }));
    try {
      const resp = await sendAtRev(caseId, send);
      if (!resp) return null;
      store.set({ saved: Date.now() });
      actions.applyState(resp);
      const text = typeof label === 'function' ? label(resp) : label;
      if (text && !quiet) toast(text, undo && resp.history && resp.history.can_undo ? { undo: actions.undo } : {});
      return resp;
    } catch (err) {
      if (!inline) errorToast(err);
      throw err;
    } finally {
      store.set((s) => ({ busy: s.busy - 1 }));
    }
  };
  const run = queue.then(job);
  queue = run.catch(() => {});
  return run;
}

async function stepHistory(kind) {
  const caseId = store.get().caseId;
  if (!caseId) return null;
  let before = null;
  const resp = await runMutation(caseId, (headers) => {
    const { history } = store.get();
    if (!(kind === 'undo' ? history.can_undo : history.can_redo)) return null;
    before = kind === 'undo' ? history.undo_label : history.redo_label;
    return api.post(casePath(caseId, `/${kind}`), undefined, { headers });
  }, { quiet: true });
  if (!resp) {
    actions.say(kind === 'undo' ? 'Nothing to undo.' : 'Nothing to redo.');
    return null;
  }
  const what = resp.label || before || 'the last change';
  if (kind === 'undo') toast(`Undone: ${what}`, { action: { label: 'Redo', run: actions.redo, keys: 'shift+mod+z' } });
  else toast(`Redone: ${what}`, { action: { label: 'Undo', run: actions.undo, keys: 'mod+z' } });
  return resp;
}

function saveDoc(caseId, name, keepalive = false) {
  const key = `${caseId}/${name}`;
  const run = (docSaves.get(key) || Promise.resolve()).then(async () => {
    const s = store.get();
    if (s.caseId !== caseId || !dirtyDocs.has(name)) return;
    dirtyDocs.delete(name);
    try {
      await api.put(casePath(caseId, `/docs/${name}`), s.docs[name], { keepalive });
      store.set({ saved: Date.now() });
    } catch (err) {
      if (store.get().caseId === caseId) dirtyDocs.add(name);
      if (err.code !== 'network') errorToast(err);
    }
  });
  docSaves.set(key, run);
  return run;
}

function saveDocSoon(caseId, name) {
  const key = `${caseId}/${name}`;
  if (!docSavers.has(key)) docSavers.set(key, debounce(() => saveDoc(caseId, name), 300));
  docSavers.get(key)();
}

function largestOf(resp) {
  const rows = (id) => (resp.nodes && resp.nodes[id] && resp.nodes[id].rows) || 0;
  return (resp.added || []).reduce((best, id) => (best === null || rows(id) > rows(best) ? id : best), null);
}

/** New tables from files or pasted cells. Without an open case one is created first, named by date and time. */
async function addTables(send, describe) {
  let caseId = store.get().caseId;
  if (!caseId) {
    try {
      caseId = (await api.post('/api/cases', { name: caseNameNow() })).case.id;
    } catch (err) {
      errorToast(err);
      throw err;
    }
    navigate({ view: 'data', caseId });
    await actions.openCase(caseId);
  }
  const resp = await runMutation(caseId, (headers) => send(caseId, headers), { label: describe });
  if (store.get().caseId === caseId) {
    store.set({ lastAdded: { at: Date.now(), nodes: resp.added || [], notes: resp.notes || [], failed: resp.failed || [] } });
    navigate({ view: 'data', caseId, node: largestOf(resp) });
  }
  return resp;
}

// ---- actions ----------------------------------------------------------------------------------------------

export const actions = {
  say(text) {
    store.set({ status: { text: text || '', at: Date.now() } });
  },

  async openCase(caseId) {
    if (store.get().caseId === caseId) return;
    actions.flushDocs();
    dirtyDocs.clear();
    store.set({ ...NO_CASE, caseId, loading: true });
    try {
      const resp = await api.latest('state', (signal) => api.get(casePath(caseId, '/state'), { query: { wait: 0 }, signal }));
      if (store.get().caseId !== caseId) return;
      store.set({ loading: false });
      actions.applyState(resp);
    } catch (err) {
      if (!isAbort(err) && store.get().caseId === caseId) store.set({ loading: false, loadError: err });
    }
  },

  closeCase() {
    if (!store.get().caseId) return;
    actions.flushDocs();
    dirtyDocs.clear();
    store.set({ ...NO_CASE });
  },

  applyState(resp) {
    if (!applyServerState(resp)) return false;
    if (Object.values(resp.nodes || {}).some((node) => node && node.status === 'pending')) followUpPending(resp.case.id);
    return true;
  },

  mutate(caseId, method, path, body, opts) {
    const url = casePath(caseId, path);
    const verb = { POST: api.post, PATCH: api.patch, PUT: api.put }[method];
    return runMutation(caseId, (headers) => (method === 'DELETE' ? api.del(url, { headers }) : verb(url, body, { headers })), opts);
  },

  undo: () => stepHistory('undo'),
  redo: () => stepHistory('redo'),

  async renameCase(name) {
    const caseId = store.get().caseId;
    const resp = await actions.mutate(caseId, 'PATCH', '', { name }, { label: `Renamed the EDA to "${name}"`, undo: false });
    if (store.get().caseId !== caseId) return resp;
    store.set({ case: resp.case });
    // The rename moved the case's revision on; pick it up so the next change is not taken for a stale one.
    api.get(casePath(caseId, '/state'), { query: { wait: 0 } }).then(applyServerState, () => {});
    return resp;
  },

  loadDoc(name) {
    const { caseId, docs } = store.get();
    if (!caseId) return Promise.resolve(undefined);
    if (name in docs) return Promise.resolve(docs[name]);
    const key = `${caseId}/${name}`;
    if (!docLoads.has(key)) {
      docLoads.set(key, api.get(casePath(caseId, `/docs/${name}`)).then((doc) => {
        const s = store.get();
        if (s.caseId !== caseId) return undefined;
        if (!(name in s.docs)) store.set({ docs: { ...s.docs, [name]: doc || {} } });
        return store.get().docs[name];
      }).finally(() => docLoads.delete(key)));
    }
    return docLoads.get(key);
  },

  async patchDoc(name, patch) {
    const caseId = store.get().caseId;
    if (!caseId) return;
    if (!(name in store.get().docs)) await actions.loadDoc(name);
    const s = store.get();
    if (s.caseId !== caseId || !(name in s.docs)) return;
    const doc = s.docs[name];
    store.set({ docs: { ...s.docs, [name]: { ...doc, ...(typeof patch === 'function' ? patch(doc) : patch) } } });
    dirtyDocs.add(name);
    docEdits.set(name, (docEdits.get(name) || 0) + 1);
    saveDocSoon(caseId, name);
  },

  async catchUp() {
    const caseId = store.get().caseId;
    if (!caseId) return;
    api.get(casePath(caseId, '/state'), { query: { wait: 0 } }).then(actions.applyState, () => {});
    await Promise.all(Object.keys(store.get().docs).map(async (name) => {
      // A copy read while this window's own save is on its way, or edited while the read was, is not newer.
      await docSaves.get(`${caseId}/${name}`);
      const edits = docEdits.get(name);
      if (dirtyDocs.has(name)) return;
      let doc;
      try {
        doc = (await api.get(casePath(caseId, `/docs/${name}`))) || {};
      } catch {
        return;
      }
      const s = store.get();
      if (s.caseId !== caseId || !(name in s.docs) || dirtyDocs.has(name) || docEdits.get(name) !== edits) return;
      if (JSON.stringify(doc) !== JSON.stringify(s.docs[name])) store.set({ docs: { ...s.docs, [name]: doc }, saved: Date.now() });
    }));
  },

  /** Save every changed document now (leaving the page, hiding the window, contact restored). */
  flushDocs({ keepalive = false } = {}) {
    const caseId = store.get().caseId;
    if (!caseId) return Promise.resolve();
    return Promise.all([...dirtyDocs].map((name) => {
      const saver = docSavers.get(`${caseId}/${name}`);
      if (saver) saver.cancel();
      return saveDoc(caseId, name, keepalive);
    }));
  },

  addFiles(files) {
    const list = [...files];
    if (!list.length) return Promise.resolve(null);
    const reading = `Reading ${plural(list.length, 'file')}`;
    actions.say(`${reading}...`);
    return addTables(
      (caseId, headers) => api.upload(casePath(caseId, '/files'), list,
        (done) => actions.say(`${reading}... ${Math.round(done * 100)}%`), { headers }),
      (resp) => `Added ${plural((resp.added || []).length, 'table')} from ${plural(list.length, 'file')}`,
    );
  },

  pasteTable(text) {
    return addTables(
      (caseId, headers) => api.post(casePath(caseId, '/paste'), { text }, { headers }),
      () => 'Pasted a table',
    );
  },
};

export function useDoc(name) {
  const caseId = useStore((s) => s.caseId);
  const doc = useStore((s) => s.docs[name]);
  const missing = doc === undefined;
  useEffect(() => {
    if (caseId && missing) actions.loadDoc(name).catch(errorToast);
  }, [caseId, name, missing]);
  return doc;
}
