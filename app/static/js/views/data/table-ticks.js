// Several tables at once in the list of tables (agent crud, SPEC 38). Used by tables-pane.js:
//
//   useTableTicks()                  {selected: Set, pick(id, event, order), all(order), clear()} for the EDA shown
//   <TablesBulk order />             the head of the list while tables are ticked: the select-all box, then the bar
//                                    "N selected" · Duplicate · Delete · ×; else just the select-all box
//   tableListKeys(event, order)      the list's keys (onKeyDown of ul.dv-list): Cmd/Ctrl+A ticks every table,
//                                    Cmd/Ctrl+D duplicates the ticked tables (else the one the keyboard is on),
//                                    Delete / Backspace deletes them, Escape lets go
// Deleting is ONE undo step; it asks only when tables that were not ticked are built from the ticked ones (they
// would go too), and the question names every table that goes. Duplicate copies each with its steps; a copy of a
// table built from another ticked table reads that table's copy. The palette lists the same.
//
// Selectors: li.dv-list-row[data-table] (.is-picked) > label.dv-list-tick input; .dv-list.is-ticking;
// .dv-tables-top .crud-all; .dv-tables-top .crud-bar [data-act=duplicate | delete | clear].

import { html, useEffect, useRef, useState } from '../../lib.js';
import { createStore, store, useStore } from '../../store.js';
import { registerProvider } from '../../palette.js';
import { allState, counted, pickAfter, picked } from '../../crud-logic.js';
import { BulkBar, ConfirmMany, SelectAll } from '../../ui/bulk.js';
import { duplicateTables, removeTables } from './actions.js';

const NONE = new Set();
const ticks = createStore({ caseId: null, selected: NONE, anchor: null });
const quiet = () => {};

const own = (s) => (s.caseId === store.get().caseId ? s : { selected: NONE, anchor: null });
const tableName = (id) => ((store.get().recipe && store.get().recipe.nodes[id]) || { name: id }).name;

export function useTableTicks() {
  const selected = useStore((s) => own(s).selected, ticks);
  return {
    selected,
    pick: (id, event, order) => {
      const now = own(ticks.get());
      ticks.set({ caseId: store.get().caseId, ...pickAfter(now.selected, order, id, { shift: !!(event && event.shiftKey), anchor: now.anchor }) });
    },
    all: (order) => ticks.set({ caseId: store.get().caseId, selected: new Set(order), anchor: null }),
    clear: () => ticks.set({ caseId: store.get().caseId, selected: NONE, anchor: null }),
  };
}

const ticked = (order) => picked(own(ticks.get()).selected, order);
const clearTicks = () => ticks.set({ selected: NONE, anchor: null });

/** Tables built from these that were not ticked: they would go too. */
function builtFrom(ids) {
  const nodes = (store.get().recipe && store.get().recipe.nodes) || {};
  const found = new Set(ids);
  let grew = true;
  while (grew) {
    grew = false;
    for (const node of Object.values(nodes)) {
      if (!found.has(node.id) && (node.inputs || []).some((input) => found.has(input))) { found.add(node.id); grew = true; }
    }
  }
  return Object.keys(nodes).filter((id) => found.has(id) && !ids.includes(id));
}

let ask = null;   // set by the mounted TablesBulk: show the question for {ids, more}

export function deleteTables(ids) {
  if (!ids.length) return;
  const more = builtFrom(ids);
  if (more.length && ask) { ask({ ids, more }); return; }
  removeTables(ids).then(clearTicks, quiet);
}
export const copyTables = (ids) => { if (ids.length) duplicateTables(ids).then(clearTicks, quiet); };

export function tableListKeys(event, order) {
  const mod = event.metaKey || event.ctrlKey;
  const key = event.key.toLowerCase();
  if (event.target.closest('input[type=text], input:not([type]), textarea, [contenteditable]')) return;
  const row = event.target.closest('[data-table]');
  const chosen = ticked(order);
  const some = chosen.length ? chosen : row ? [row.dataset.table] : [];
  let done = true;
  if (mod && key === 'a') ticks.set({ caseId: store.get().caseId, selected: new Set(order), anchor: null });
  else if (mod && key === 'd') copyTables(some);
  else if (!mod && (key === 'delete' || key === 'backspace')) deleteTables(some);
  else if (!mod && key === 'escape' && chosen.length) clearTicks();
  else done = false;
  if (done) {
    event.preventDefault();
    event.stopPropagation();
  }
}

export function TablesBulk({ order }) {
  const { selected, all, clear } = useTableTicks();
  const [asking, setAsking] = useState(null);
  useEffect(() => { ask = setAsking; return () => { if (ask === setAsking) ask = null; }; }, []);
  const chosen = picked(selected, order);
  const state = allState(selected, order);

  const live = useRef(null);
  live.current = { order, chosen };
  useEffect(() => registerProvider({
    id: 'data.table-ticks',
    actions: () => {
      const now = live.current;
      if (!now.order.length) return [];
      const list = [{ id: 'tables.all', title: 'Select all tables', icon: 'check', synonyms: ['select all tables'], run: () => all(now.order) }];
      if (now.chosen.length) {
        list.push({ id: 'tables.duplicate', title: `Duplicate ${counted(now.chosen.length, 'table')}`, icon: 'copy', selection: true, run: () => copyTables(now.chosen) });
        list.push({ id: 'tables.delete', title: `Delete ${counted(now.chosen.length, 'table')}`, icon: 'trash', selection: true, run: () => deleteTables(now.chosen) });
      }
      return list.map((action) => ({ group: 'do', ...action }));
    },
  }), []);

  const confirm = () => {
    const { ids } = asking;
    setAsking(null);
    removeTables(ids, { cascade: true }).then(clearTicks, quiet);
  };
  const gone = asking ? [...asking.ids, ...asking.more] : [];
  return html`
    <${SelectAll} state=${state} onChange=${() => (state === 'all' ? clear() : all(order))} label="Select all tables" disabled=${!order.length} />
    <${BulkBar} count=${chosen.length} onClear=${clear} compact actions=${[
      { id: 'duplicate', label: 'Duplicate', icon: 'copy', keys: 'mod+d', onClick: () => copyTables(chosen) },
      { id: 'delete', label: 'Delete', icon: 'trash', danger: true, keys: 'delete', onClick: () => deleteTables(chosen) },
    ]} />
    <${ConfirmMany} open=${!!asking} title=${`Delete ${counted(gone.length, 'table')}`} names=${gone.map(tableName)}
      onConfirm=${confirm} onCancel=${() => setAsking(null)} />`;
}
