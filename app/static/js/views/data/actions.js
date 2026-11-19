// Everything the Data view changes, as thin named wrappers over the store's mutate (SPEC 4, 13, 14), so that
// nobody invents a second way. Each takes plain arguments and returns the store's promise: it resolves with the
// server's answer (the new state is already applied, the toast with Undo and the status line are already
// shown) and rejects with the ApiError after toasting it. Pass {inline: true} as the last argument from a form
// that shows the error itself (no toast; the form stays open).
//
// STEPS
//   addStep(tableId, op, params, {at, inline})        -> resp.step_id
//   changeStep(tableId, stepId, params, {inline})
//   switchStep(tableId, stepId, enabled)
//   removeStep(tableId, stepId)
//   reorderSteps(tableId, [step ids in the new order])
//   saveView(tableId, stepId, params)                 a display board's params: no toast (a height alone is not
//       an undo step on the server; anything else is)
//   beforeChange(fn | null)                           editor.js only: what to run before a node or a table is added
//       (the display boards' changes still waiting to be saved go first, so that Undo takes back the new board)
//   showBoard(tableId, stepId | null)                 select that board; the preview shows the table as it leaves it
//       (the end of the path for the last board, a missing one, and one whose rows cannot be shown)
//   stepBelow(tableId, stepId | null, op, params)     a board right below that board (null: at the end), then selected
//   filterBelow(tableId, stepId | null, filter, mode) a filter board there. mode: 'keep' | 'remove'
//   viewBelow(tableId, stepId | null, type, spec)     a display board there (boards.js)
//   anchorOf(tableId, position)                       the step a table made at that place of the path reads the
//       rows after: the id of the step above it, 'start' above the first (position null: the end of the path)
//   keepOnly(tableId, filter?) / removeThese(tableId, filter?)   record the view filter as a filter board right
//       below the selected board (at the end when none is) and clear it. Without `filter` the view filter of state.js is used (pass one to add the search to it:
//       {all: [viewFilter, rows.search]}). Resolves with null when there is nothing to record.
// TABLES
//   addTable(kind, inputs, params, {name, select = true, inline})   kind: join | append | group | pivot | unpivot |
//       sql; inputs: [table id | {table, at: step id | 'start'}] (SPEC 16.4: the table as it leaves that step).
//       -> resp.id; the new table is selected unless select is false
//   changeTable(tableId, {params?, inputs?, note?}, {inline})
//   renameTable(tableId, name, {inline})
//   moveTable(tableId, {x, y} | null)                 a card was dragged; no toast, not an undo step
//   tidyTables()                                      clear every saved position
//   removeTable(tableId, {cascade = false})           cascade also removes the tables built from it; without it
//       the server refuses (409) when there are any. Selects another table when the open one is gone.
//   duplicateTable(tableId)                           -> resp.id, selected
//   removeTables([ids], {cascade}) / duplicateTables([ids]) -> resp.removed / resp.ids (the first copy selected);
//       several tables, ONE undo step (agent crud). removeSteps / duplicateSteps(tableId, [step ids]) the same for nodes.
//   changeLayout(tableId, {sheet?, header_row?, first_row?, last_row?}, {inline})   import settings of a file table
// CELLS AND ROWS
//   editCells(tableId, [{rid, col, value}], {inline = true})   value: the typed text, or null for an emptied cell.
//       inline by default: the grid shows a refused edit in the cell. -> resp.applied, resp.step_id
//   deleteRows(tableId, [rids])
// FILES
//   uploadFiles(files) / pasteTable(text)   new tables: resp.added, resp.notes, resp.failed

import { actions, store } from '../../store.js';
import { clearViewFilter, getData, selectBoard, selectTable, viewArgs } from './state.js';
import { atOf, positionOf, viewParams } from './boards.js';
import { changingSteps } from './step-reads.js';
import { pickedOf } from './clipboard.js';
import { askMade } from './branch.js';   // deleting steps that tables read at asks first (agent page)

const said = (resp) => (resp.history && resp.history.undo_label) || null;
const at = (tableId, rest = '') => `/nodes/${encodeURIComponent(tableId)}${rest}`;
const change = (method, path, body, opts = {}) => actions.mutate(store.get().caseId, method, path, body, { label: said, ...opts });

// ---- steps ------------------------------------------------------------------------------------------------

let first = null;
export const beforeChange = (fn) => { first = fn; };

export function addStep(tableId, op, params, { at: position, ...opts } = {}) {
  if (first) first();
  return change('POST', at(tableId, '/steps'), { op, params: params || {}, at: position }, opts);
}
export const changeStep = (tableId, stepId, params, opts) => change('PATCH', at(tableId, `/steps/${encodeURIComponent(stepId)}`), { params }, opts);
export const switchStep = (tableId, stepId, enabled) => change('PATCH', at(tableId, `/steps/${encodeURIComponent(stepId)}`), { enabled });
// A node that is one of several picked nodes (clipboard.js) goes with all of them, as ONE undo step (agent crud).
// Steps that other tables read at (a Branch, a join at a step ...) ask first: re-hang those tables on the step before,
// or delete them with the steps (branch.js askMade, agent page); Cancel rejects with an AbortError.
const withTables = (tableId, stepIds) => () => changingSteps(() => change('POST', at(tableId, '/steps/delete-with-tables'), { steps: stepIds }));
export function removeStep(tableId, stepId) {
  const picks = pickedOf(tableId);
  if (picks.length > 1 && picks.includes(stepId)) return removeSteps(tableId, picks);
  return askMade(tableId, [stepId], () => changingSteps(() => change('DELETE', at(tableId, `/steps/${encodeURIComponent(stepId)}`))), withTables(tableId, [stepId]));
}
/** Several nodes at once, ONE undo step each (SPEC 38): removed; copied right after the last of them -> resp.step_ids. */
export const removeSteps = (tableId, stepIds) => askMade(tableId, stepIds,
  () => changingSteps(() => change('POST', at(tableId, '/steps/delete'), { steps: stepIds })), withTables(tableId, stepIds));
export const duplicateSteps = (tableId, stepIds) => change('POST', at(tableId, '/steps/duplicate'), { steps: stepIds }, { label: (resp) => (resp && resp.copied ? said(resp) : null) });
export const reorderSteps = (tableId, order) => change('POST', at(tableId, '/steps/reorder'), { order });

export const saveView = (tableId, stepId, params) => change('PATCH', at(tableId, `/steps/${encodeURIComponent(stepId)}`), { params }, { label: null });

const stepsOf = (tableId) => ((store.get().recipe && store.get().recipe.nodes[tableId]) || { steps: [] }).steps;

export function showBoard(tableId, stepId) {
  const steps = stepsOf(tableId);
  if (stepId === 'start') {   // where the rows come from: the table before its first step
    selectBoard('start', steps.length ? 'start' : null);
    return;
  }
  const index = steps.findIndex((step) => step.id === stepId);
  const status = store.get().nodes[tableId] || {};
  const cannot = [...(status.skipped_steps || []), status.error && status.error.step_id].filter(Boolean);
  selectBoard(index < 0 ? null : stepId, index < 0 ? null : atOf(steps, index, cannot));
}

export async function stepBelow(tableId, stepId, op, params) {
  const position = stepId ? positionOf(stepsOf(tableId), stepId) : null;
  const resp = await addStep(tableId, op, params, { at: position === null ? undefined : position });
  if (resp && resp.step_id) showBoard(tableId, resp.step_id);
  return resp;
}
export const filterBelow = (tableId, stepId, filter, mode) => stepBelow(tableId, stepId, 'filter', { where: filter, mode });
export const viewBelow = (tableId, stepId, type, spec) => stepBelow(tableId, stepId, 'view', viewParams(type, spec));

export function anchorOf(tableId, position) {
  const steps = stepsOf(tableId);
  const above = position === null || position > steps.length ? steps.length : position;
  return above > 0 ? steps[above - 1].id : 'start';
}

async function recordFilter(tableId, mode, filter) {
  const where = filter || viewArgs().filter;
  if (!where) return null;
  const resp = await filterBelow(tableId, getData().board, where, mode);
  clearViewFilter();
  return resp;
}
export const keepOnly = (tableId, filter) => recordFilter(tableId, 'keep', filter);
export const removeThese = (tableId, filter) => recordFilter(tableId, 'remove', filter);

// ---- tables -----------------------------------------------------------------------------------------------

export async function addTable(kind, inputs, params, { name, select = true, ...opts } = {}) {
  if (first) first();
  const resp = await change('POST', '/nodes', { kind, inputs, params: params || {}, name }, opts);
  if (select && resp.id) selectTable(resp.id);
  return resp;
}

export const changeTable = (tableId, patch, opts) => change('PATCH', at(tableId), patch, opts);
export const renameTable = (tableId, name, opts) => change('PATCH', at(tableId), { name }, opts);
export const moveTable = (tableId, pos) => change('PATCH', at(tableId), { pos: pos || null }, { label: null, undo: false });

export function tidyTables() {
  const moved = Object.values(store.get().recipe.nodes).filter((node) => node.pos);
  return Promise.all(moved.map((node) => moveTable(node.id, null)));
}

export async function removeTable(tableId, { cascade = false } = {}) {
  // a change that takes tables away: reads of them on their way stop, new ones wait and are not sent (step-reads.js; agent page)
  const resp = await changingSteps(() => change('DELETE', at(tableId, `?cascade=${cascade ? 1 : 0}`)));
  const left = store.get().recipe.nodes;
  if (!left[getData().tableId]) selectTable(Object.keys(left)[0] || null, { replace: true });
  return resp;
}

export async function duplicateTable(tableId) {
  const resp = await change('POST', at(tableId, '/duplicate'));
  if (resp.id) selectTable(resp.id);
  return resp;
}

/** Several tables at once, ONE undo step each (agent crud, SPEC 38). Without cascade the server refuses (409,
 *  `dependents`) when tables that were not picked are built from them. The copies read each other's copies. */
export async function removeTables(ids, { cascade = false } = {}) {
  const resp = await changingSteps(() => change('POST', '/nodes/delete', { ids, cascade }));   // as removeTable (agent page)
  const left = store.get().recipe.nodes;
  if (!left[getData().tableId]) selectTable(Object.keys(left)[0] || null, { replace: true });
  return resp;
}
export async function duplicateTables(ids) {
  if (first) first();
  const resp = await change('POST', '/nodes/duplicate', { ids });
  if (resp.ids && resp.ids[0]) selectTable(resp.ids[0]);
  return resp;
}

export const changeLayout = (tableId, layout, opts) => change('POST', at(tableId, '/layout'), layout, opts);

// ---- cells and rows ---------------------------------------------------------------------------------------

export const editCells = (tableId, edits, opts) => change('POST', at(tableId, '/edits'), { edits }, { inline: true, ...opts });
export const deleteRows = (tableId, rids) => change('POST', at(tableId, '/delete-rows'), { rids });
/** Rows typed by hand at the end of the table: [[cell | null, ...]] in column order -> resp.step_id (SPEC 20.4). */
export const addRows = (tableId, rows, opts) => change('POST', at(tableId, '/add-rows'), { rows }, opts);
/** "Split in two": two tables, the rows where the condition holds and the others, read as they leave `anchor`
 *  (a step id | 'start'; left out: the end of the path) -> resp.ids [yes, no] (SPEC 20.3). */
export async function splitInTwo(tableId, where, anchor = null, opts = {}) {
  if (first) first();
  const resp = await change('POST', at(tableId, '/branch'), anchor ? { where, at: anchor } : { where }, opts);
  if (resp.ids && resp.ids[0]) selectTable(resp.ids[0]);
  return resp;
}

// ---- files ------------------------------------------------------------------------------------------------

export const uploadFiles = (files) => actions.addFiles(files);
export const pasteTable = (text) => actions.pasteTable(text);
