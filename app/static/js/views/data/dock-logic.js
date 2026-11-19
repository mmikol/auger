// The bottom dock's rules, as pure functions: no DOM, no Preact, so they run under `node --test`
// (tests/verification/js/data-dock.test.mjs). Owner: dock. The dock itself is dock.js, its state dock-store.js.
//
// TABS (one choice for this browser, in both views and both layouts)
//   TABS                          [{id: 'table', label: 'Table'}, {id: 'code', label: 'Code'}]
//   DEFAULT_TAB                   'table'
//   TAB_KEY                       localStorage key auger.data.dock
//   readTab(text)                 what was kept; anything else is the default
//   tabAfter(tab, event)          the tab after an event: 'table' / 'code' (a tab chosen) -> that tab, 'open-code' ->
//                                 'code', 'ran' (a run that gave rows: they show in the Table tab) -> 'table'; any
//                                 other event keeps the tab
//
// THE SELECTED NODE (state.js board: a step id, 'start', or null for the end)
//   cellOf(board)                 'base' for the start, the step id for a step, null for the end
//   nodeOf(cellId)                the other way round: 'start', the step id, 'end' for null
//   codeShown(table, board)       what the Code tab holds for it: {cell, show, own}
//                                   show 'code'  code the user wrote (a pandas or SQL step, a Python or SQL table):
//                                                editable, in its own language `own` ('pandas' | 'sql')
//                                        'form'  the generated code of a form step or a form table (Join, Group by
//                                                ...): editable in the Map switch's language; saved, it becomes code
//                                        'file'  a file's read: read only
//                                        'view'  a chart or another view: no code
//                                        'end'   the table's whole code, read only
//   trialStale(trial, tableId, board)   the rows of a run belong to another table or node than the selected one
//   editDraft(entry, was, text, inputs) the draft after `text` was typed: null when it is the server's code again
//                                 (and the inputs, a Python table's, are its own); a draft's inputs are kept
//   withSpots(table, ids)         inputs as POST / PATCH C/nodes take them: a kept input is still read at its step
//   stepName(step)                the name the user gave the node, else null
//   titleOf(table, board, catalog, own = true)  the node's name for the Code tab's head: the user's name (step.name,
//                                 agent drag's node names; own = false leaves it out), else the formal name of the form
//                                 its code came from ("Filter", "Join"), else the catalog's ("Python", "SQL")

export const TABS = [{ id: 'table', label: 'Table' }, { id: 'code', label: 'Code' }];
export const DEFAULT_TAB = 'table';
export const TAB_KEY = 'auger.data.dock';
const IDS = TABS.map((tab) => tab.id);

export const readTab = (text) => (IDS.includes(text) ? text : DEFAULT_TAB);

export function tabAfter(tab, event) {
  if (IDS.includes(event)) return event;
  if (event === 'open-code') return 'code';
  if (event === 'ran') return 'table';
  return readTab(tab);
}

// ---- the selected node ---------------------------------------------------------------------------------------

export const cellOf = (board) => (board === 'start' ? 'base' : board || null);
export const nodeOf = (cellId) => (cellId === 'base' ? 'start' : cellId || 'end');

const STEP_LANGS = { python: 'pandas', sql: 'sql' };
const TABLE_LANGS = { python: 'pandas', sql: 'sql' };

export function codeShown(table, board) {
  if (!table) return { cell: null, show: 'end', own: null };
  if (board === 'start') {
    if (table.kind === 'source') return { cell: 'base', show: 'file', own: null };
    const own = Object.hasOwn(TABLE_LANGS, table.kind) ? TABLE_LANGS[table.kind] : null;
    return { cell: 'base', show: own ? 'code' : 'form', own };
  }
  const step = board ? (table.steps || []).find((s) => s.id === board) : null;
  if (!step) return { cell: null, show: 'end', own: null };
  if (step.op === 'view') return { cell: step.id, show: 'view', own: null };
  const own = Object.hasOwn(STEP_LANGS, step.op) ? STEP_LANGS[step.op] : null;
  return { cell: step.id, show: own ? 'code' : 'form', own };
}

export function trialStale(trial, tableId, board) {
  if (!trial) return false;
  return trial.tableId !== tableId || nodeOf(trial.cellId) !== (board === 'start' ? 'start' : board || 'end');
}

const sameList = (a, b) => (a || []).join('\n') === (b || []).join('\n');

export function editDraft(entry, was, text, inputs = null) {
  const kept = was && was.inputs ? was.inputs : null;
  const clean = !!entry && text === entry.code && (!kept || sameList(kept, inputs));
  if (clean) return null;
  return kept ? { code: text, inputs: [...kept] } : { code: text };
}

export function withSpots(table, ids) {
  return (ids || []).map((id) => {
    const at = table.inputs.indexOf(id);
    return at >= 0 && table.at && table.at[at] ? { table: id, at: table.at[at] } : id;
  });
}

export const stepName = (step) => (step && typeof step.name === 'string' && step.name.trim() ? step.name.trim() : null);

export function titleOf(table, board, catalog, own = true) {
  if (!table) return '';
  if (board === 'start') {
    const named = own ? stepName(table.start || null) : null;
    if (named) return named;
    const kind = table.from && table.from.kind ? table.from.kind : table.kind;
    const entry = catalog && catalog.nodes ? catalog.nodes.find((item) => item.kind === kind) : null;
    return entry ? entry.label : kind;
  }
  if (!board) return 'End';
  const step = (table.steps || []).find((s) => s.id === board);
  if (!step) return 'End';
  const named = own ? stepName(step) : null;
  if (named) return named;
  const op = step.from && step.from.op ? step.from.op : step.op;
  const entry = catalog && catalog.steps ? catalog.steps.find((item) => item.op === op) : null;
  return entry ? entry.label : op;
}
