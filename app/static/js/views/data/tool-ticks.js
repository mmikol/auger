// Several named values, saved formulas, saved steps or checks at once, and their copies (agent crud, SPEC 38).
// Thin wrappers over the store's mutate like tools-actions.js (each ONE undo step, the toast with Undo shown), and
// the pieces the Values and Saved formulas dialogs draw for their ticked rows.
//
//   duplicateValues(names) / removeValues(names)           -> resp.names (the copies)
//   duplicateFormulas(names) / removeFormulas(names)       renameFormula(name, newName): every call moves
//   duplicateSaved(names) / removeSavedSteps(names)        renameSaved(name, newName)
//   duplicateChecks(tableId, ids) / removeChecks(tableId, ids)
//   All take {inline: true} as the last argument from a dialog that shows the error itself.
//
//   <TickBar ticks order what onDuplicate(names) onDelete(names) />   the select-all box and, while rows are ticked,
//       the bar "N selected" · Duplicate · Delete · × (ui/bulk.js); `ticks` is ui/bulk.js useTicks(order)
//   tickKeys(ticks, order, {onDuplicate, onDelete}) -> onKeyDown for the list: Cmd/Ctrl+A, Cmd/Ctrl+D, Delete,
//       Escape (ui/bulk.js listKeys), acting on the ticked rows, else the row the keyboard is on ([data-name])
//
// Selectors: .crud-tools (the row over a list) .crud-all, .crud-bar [data-act=duplicate | delete | clear];
// td.crud-tick / .crud-tick input (a row's box).

import { html } from '../../lib.js';
import { actions, store } from '../../store.js';
import { allState } from '../../crud-logic.js';
import { BulkBar, SelectAll, listKeys } from '../../ui/bulk.js';

const said = (resp) => (resp.history && resp.history.undo_label) || null;
const enc = encodeURIComponent;
const change = (method, path, body, opts = {}) => actions.mutate(store.get().caseId, method, path, body, { label: said, ...opts });

export const duplicateValues = (names, opts) => change('POST', '/values/duplicate', { names }, opts);
export const removeValues = (names, opts) => change('POST', '/values/delete', { names }, opts);
export const duplicateFormulas = (names, opts) => change('POST', '/functions/duplicate', { names }, opts);
export const removeFormulas = (names, opts) => change('POST', '/functions/delete', { names }, opts);
export const renameFormula = (name, to, opts) => change('PATCH', `/functions/${enc(name)}`, { name: to }, opts);
export const duplicateSaved = (names, opts) => change('POST', '/saved-steps/duplicate', { names }, opts);
export const removeSavedSteps = (names, opts) => change('POST', '/saved-steps/delete', { names }, opts);
export const renameSaved = (name, to, opts) => change('PATCH', `/saved-steps/${enc(name)}`, { name: to }, opts);
export const duplicateChecks = (tableId, ids, opts) => change('POST', `/nodes/${enc(tableId)}/user-checks/duplicate`, { ids }, opts);
export const removeChecks = (tableId, ids, opts) => change('POST', `/nodes/${enc(tableId)}/user-checks/delete`, { ids }, opts);

export function TickBar({ ticks, order, what = 'Select all', onDuplicate, onDelete }) {
  const chosen = order.filter((id) => ticks.selected.has(id));
  if (!order.length) return null;
  return html`<div class="crud-tools">
    <${SelectAll} state=${allState(ticks.selected, order)} label=${what} onChange=${() => ticks.all()} />
    <${BulkBar} count=${chosen.length} onClear=${ticks.clear} actions=${[
      { id: 'duplicate', label: 'Duplicate', icon: 'copy', keys: 'mod+d', onClick: () => onDuplicate(chosen) },
      { id: 'delete', label: 'Delete', icon: 'trash', danger: true, keys: 'delete', onClick: () => onDelete(chosen) },
    ]} />
  </div>`;
}

export function tickKeys(ticks, order, { onDuplicate, onDelete }) {
  return (event) => {
    const row = event.target.closest('[data-name]');
    listKeys(event, {
      ids: order, selected: ticks.selected, row: row ? row.dataset.name : null,
      onAll: () => ticks.all(true), onClear: ticks.clear, onPick: ticks.pick,
      onDuplicate: (names) => { if (names.length) onDuplicate(names); },
      onDelete: (names) => { if (names.length) onDelete(names); },
    });
  };
}
