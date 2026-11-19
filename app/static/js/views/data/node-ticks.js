// Several nodes of the graph at once (agent crud, SPEC 38). Mounted once by index.js inside .dv-graph:
//
//   <NodeBulk tableId />   while two or more nodes are picked (Cmd/Ctrl+click, Shift+click: clipboard.js) a bar over
//                          the graph: "N selected" · Duplicate · Delete · ×. Keys while the keyboard is on the graph
//                          (or on nothing): Cmd/Ctrl+A picks every node of the table (Flow), Cmd/Ctrl+D duplicates the
//                          picked nodes (else the selected one) right after the last of them, Delete / Backspace on a
//                          picked node removes all of them (actions.js removeStep), Escape lets go of the picks.
//                          Each is ONE undo step. The palette lists Select all nodes, Duplicate and Delete.
//                          Switching between Flow and Map lets go of the picks (Map does not draw them).
//
// Selectors: .crud-graph-bar (a .crud-bar) [data-act=duplicate | delete | clear].

import { html, useEffect, useRef } from '../../lib.js';
import { registerProvider } from '../../palette.js';
import { useShortcut } from '../../shortcuts.js';
import { counted } from '../../crud-logic.js';
import { toast } from '../../ui/index.js';
import { BulkBar } from '../../ui/bulk.js';
import { getData, useData } from './state.js';
import { useTable } from './queries.js';
import { duplicateSteps, removeSteps, showBoard } from './actions.js';
import { clearPicks, pickedOf, setPicks, usePicks } from './clipboard.js';

const quiet = () => {};

/** The keyboard is on the graph (Flow, Map, the vertical column) or on nothing, and no sheet is open. */
function onGraph() {
  if (getData().sheet) return false;
  const el = document.activeElement;
  if (!el || el === document.body) return true;
  return !!el.closest('.dv-graph') && !el.closest('input, textarea, select, [contenteditable], .fv-form, .fv-body');
}

/** What Duplicate takes: the picked nodes, else the selected one. */
function chosen(table) {
  const picks = pickedOf(table.id);
  if (picks.length) return picks;
  const { board } = getData();
  return board && table.steps.some((step) => step.id === board) ? [board] : [];
}

export async function duplicateNodes(table, stepIds) {
  if (!stepIds.length) return null;
  let resp;
  try {
    resp = await duplicateSteps(table.id, stepIds);
  } catch {
    return null;   // the store has said why
  }
  const failed = (resp.report || []).filter((line) => !line.ok);
  if (failed.length) {
    toast(resp.copied ? `${resp.copied} of ${stepIds.length} duplicated` : 'Nothing duplicated', {
      kind: resp.copied ? 'warn' : 'error', hint: [failed[0].sentence, failed[0].error].filter(Boolean).join(': '),
    });
  }
  const made = resp.step_ids || [];
  if (made.length) {
    setPicks(table.id, made.length > 1 ? made : []);
    showBoard(table.id, made[made.length - 1]);
  }
  return resp;
}

export function NodeBulk({ tableId }) {
  const table = useTable(tableId);
  const picks = usePicks(tableId);
  const view = useData((s) => s.view);
  useEffect(() => { clearPicks(); }, [view, tableId]);

  const all = () => { if (table) setPicks(table.id, table.steps.map((step) => step.id)); };
  const duplicate = (ids) => { if (table) duplicateNodes(table, ids || chosen(table)).catch(quiet); };
  const remove = (ids) => { if (table && ids.length) removeSteps(table.id, ids).then(() => clearPicks(), quiet); };

  const group = 'Nodes';
  useShortcut('mod+a', all, { label: 'Select all nodes', group, whileTyping: false, when: () => onGraph() && view === 'flow' && !!table && table.steps.length > 0 });
  useShortcut('mod+d', () => duplicate(), { label: 'Duplicate node', group, whileTyping: false, when: () => onGraph() && !!table && chosen(table).length > 0 });
  useShortcut(['backspace', 'delete'], () => remove(pickedOf(tableId)), { group, when: () => onGraph() && pickedOf(tableId).length > 1 });
  useShortcut('escape', clearPicks, { group, when: () => onGraph() && pickedOf(tableId).length > 0 });

  const live = useRef(null);
  live.current = { table, view, all, duplicate, remove };
  useEffect(() => registerProvider({
    id: 'data.node-ticks',
    actions: () => {
      const now = live.current;
      if (!now.table || !now.table.steps.length) return [];
      const picked = pickedOf(now.table.id);
      const some = chosen(now.table);
      const list = [];
      if (now.view === 'flow') list.push({ id: 'nodes.all', title: 'Select all nodes', icon: 'check', keys: 'mod+a', synonyms: ['select all steps'], run: now.all });
      if (some.length) list.push({ id: 'nodes.duplicate', title: some.length > 1 ? `Duplicate ${counted(some.length, 'node')}` : 'Duplicate node', icon: 'copy', keys: 'mod+d', synonyms: ['duplicate step', 'clone'], selection: true, run: () => now.duplicate(some) });
      if (picked.length > 1) list.push({ id: 'nodes.delete', title: `Delete ${counted(picked.length, 'node')}`, icon: 'trash', selection: true, run: () => now.remove(picked) });
      return list.map((action) => ({ group: 'do', ...action }));
    },
  }), []);

  if (!table || picks.length < 2) return null;
  return html`<${BulkBar} class="crud-graph-bar" count=${picks.length} onClear=${clearPicks} actions=${[
    { id: 'duplicate', label: 'Duplicate', icon: 'copy', keys: 'mod+d', onClick: () => duplicate(picks) },
    { id: 'delete', label: 'Delete', icon: 'trash', danger: true, keys: 'delete', onClick: () => remove(picks) },
  ]} />`;
}
