// The changes the Map view makes, as thin wrappers over the store's mutate (like actions.js): each resolves with
// the server's answer once the new state is applied, and rejects with the ApiError. The saves pass {inline: true}:
// the cell shows the error itself (with its line), no toast.
//
//   saveStepCode(tableId, stepId, code, lang)  PUT C/nodes/{id}/steps/{sid}/code {code, lang}: the step becomes a
//                                           pandas step (op python) or a SQL step (code-lang.js SQL_OP)
//   resetStepCode(tableId, stepId, lang?)   POST .../steps/{sid}/code/reset: the form it came from is back
//   saveTableCode(tableId, code, lang)      PUT C/nodes/{id}/code {code, lang}: a table made by a form becomes a
//                                           Python table (pandas) or a SQL table (sql)
//   resetTableCode(tableId, lang?)          POST C/nodes/{id}/code/reset
//   savePythonTable(tableId, code, inputs?) PATCH C/nodes/{id}: a Python table's code (and its inputs)
//   saveSqlTable(tableId, sql)              PATCH C/nodes/{id}: a SQL table's query (it names the tables it reads)
//   addPython(tableId, at)                  a Python step at that place (an index among the steps; null = the end),
//                                           its rows passed on; selected -> the new step's id
//   addSql(tableId, at)                     the same for a SQL step (code-lang.js SQL_OP): SELECT * FROM input
//   addPythonTable(tableId, at)             a Python table that reads this one there; selected -> its id
//   openInMap(tableId, id)                  the Map view, that node selected ('start' = the table's start)
//   startPython(entry, tableId, {at})       the add menu's Python and SQL step entries (add-menu.js): true when it
//                                           took the entry

import { actions, store } from '../../store.js';
import { selectTable, setView } from './state.js';
import { addStep, addTable, anchorOf, showBoard } from './actions.js';
import { starter } from './code-logic.js';
import { SQL_OP } from './code-lang.js';

export const SQL_STARTER = 'SELECT *\nFROM input\n';   // its rows passed on, in their order (input holds the table's own columns; SPEC 35.8)

const said = (resp) => (resp.history && resp.history.undo_label) || null;
const path = (tableId, rest = '') => `/nodes/${encodeURIComponent(tableId)}${rest}`;
const change = (method, where, body, opts = {}) => actions.mutate(store.get().caseId, method, where, body, { label: said, ...opts });
const step = (stepId) => `/steps/${encodeURIComponent(stepId)}`;

export const saveStepCode = (tableId, stepId, code, lang = 'pandas') => change('PUT', path(tableId, `${step(stepId)}/code`), { code, lang }, { inline: true });
export const resetStepCode = (tableId, stepId, lang) => change('POST', path(tableId, `${step(stepId)}/code/reset`), lang ? { lang } : {});   // lang: the answer's code in it (agent codetidy)
export const saveTableCode = (tableId, code, lang = 'pandas') => change('PUT', path(tableId, '/code'), { code, lang }, { inline: true });
export const resetTableCode = (tableId, lang) => change('POST', path(tableId, '/code/reset'), lang ? { lang } : {});
export const savePythonTable = (tableId, code, inputs = null) => change('PATCH', path(tableId), inputs ? { params: { code }, inputs } : { params: { code } }, { inline: true });
export const saveSqlTable = (tableId, sql) => change('PATCH', path(tableId), { params: { sql } }, { inline: true });

export function openInMap(tableId, id) {
  setView('map');
  showBoard(tableId, id);
}

export async function addPython(tableId, at = null) {
  const resp = await addStep(tableId, 'python', { code: starter(1) }, { at: at === null ? undefined : at });
  if (resp && resp.step_id) openInMap(tableId, resp.step_id);
  return resp && resp.step_id;
}

export async function addSql(tableId, at = null) {
  const resp = await addStep(tableId, SQL_OP, { sql: SQL_STARTER }, { at: at === null ? undefined : at });
  if (resp && resp.step_id) openInMap(tableId, resp.step_id);
  return resp && resp.step_id;
}

export async function addPythonTable(tableId, at = null) {
  const resp = await addTable('python', [{ table: tableId, at: anchorOf(tableId, at) }], { code: starter(1) }, { select: false });
  if (resp && resp.id) {
    setView('map');
    selectTable(resp.id);
  }
  return resp && resp.id;
}

export function startPython(entry, tableId, { at = null } = {}) {
  if (entry.op === 'python') addPython(tableId, at).catch(() => {});
  else if (entry.op === SQL_OP) addSql(tableId, at).catch(() => {});
  else if (entry.kind === 'python') addPythonTable(tableId, at).catch(() => {});
  else return false;
  return true;
}
