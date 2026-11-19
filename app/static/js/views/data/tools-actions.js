// Everything the tools around operations change (SPEC 19), as thin wrappers over the store's mutate, like
// actions.js: each resolves with the server's answer (the new state is applied, the toast with Undo is shown)
// and rejects with the ApiError. Pass {inline: true} from a form that shows the error itself.
//
// NAMED VALUES
//   saveValue(name, {kind, value, name?}, opts)       add or change; `name` inside renames it everywhere
//   removeValue(name, opts)
// SAVED FORMULAS
//   saveFormula(name, {args, expr, note}, opts)
//   removeFormula(name, opts)
// CHECKS
//   addCheck(tableId, check, opts) -> resp.check_id
//   changeCheck(tableId, checkId, check, opts)
//   removeCheck(tableId, checkId, opts)
// COPYING BOARDS AND SAVED STEPS
//   copySteps(tableId, {from, steps, at}, opts) -> resp.copied, resp.step_ids, resp.report   (one undo step)
//   saveSteps(name, tableId, stepIds, opts)
//   removeSaved(name, opts)
//   applySaved(tableId, {name, map, at}, opts) -> as copySteps
//   tryCopy(tableId, body) / tryApply(tableId, body)   the same with "dry": nothing is saved, no toast -> resp.report

import { api, casePath } from '../../api.js';
import { actions, store } from '../../store.js';

const said = (resp) => (resp.history && resp.history.undo_label) || null;
const enc = encodeURIComponent;
const change = (method, path, body, opts = {}) => actions.mutate(store.get().caseId, method, path, body, { label: said, ...opts });

export const saveValue = (name, body, opts) => change('PUT', `/values/${enc(name)}`, body, opts);
export const removeValue = (name, opts) => change('DELETE', `/values/${enc(name)}`, undefined, opts);

export const saveFormula = (name, body, opts) => change('PUT', `/functions/${enc(name)}`, body, opts);
export const removeFormula = (name, opts) => change('DELETE', `/functions/${enc(name)}`, undefined, opts);

export const addCheck = (tableId, check, opts) => change('POST', `/nodes/${enc(tableId)}/user-checks`, check, opts);
export const changeCheck = (tableId, checkId, check, opts) => change('PATCH', `/nodes/${enc(tableId)}/user-checks/${enc(checkId)}`, check, opts);
export const removeCheck = (tableId, checkId, opts) => change('DELETE', `/nodes/${enc(tableId)}/user-checks/${enc(checkId)}`, undefined, opts);

const place = (at) => (at === null || at === undefined ? {} : { at });
// Nothing landed: the server kept the recipe as it was, so there is nothing to undo and nothing to say.
const landed = (resp) => (resp && resp.copied ? said(resp) : null);

export const copySteps = (tableId, { from, steps, at = null }, opts) => change('POST', `/nodes/${enc(tableId)}/steps/copy`, { from, steps, ...place(at) }, { label: landed, ...opts });
export const applySaved = (tableId, { name, map, at = null }, opts) => change('POST', `/nodes/${enc(tableId)}/steps/apply`, { name, map, ...place(at) }, { label: landed, ...opts });
export const saveSteps = (name, tableId, stepIds, opts) => change('POST', '/saved-steps', { name, node: tableId, steps: stepIds }, opts);
export const removeSaved = (name, opts) => change('DELETE', `/saved-steps/${enc(name)}`, undefined, opts);

const dry = (path, body, signal) => api.post(casePath(store.get().caseId, path), { ...body, dry: true }, { signal });
export const tryCopy = (tableId, { from, steps, at = null }, signal) => dry(`/nodes/${enc(tableId)}/steps/copy`, { from, steps, ...place(at) }, signal);
export const tryApply = (tableId, { name, map, at = null }, signal) => dry(`/nodes/${enc(tableId)}/steps/apply`, { name, map, ...place(at) }, signal);
