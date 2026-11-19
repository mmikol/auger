// The person's own name for a node: a step or a view (agent drag, SPEC 39; the owner, 2026-11-18 18:28: "I should also
// be able to name each node"). Saved in the recipe (`step.name`, PUT C/nodes/{id}/steps/{sid}/name), never in the
// table's hash: renaming builds nothing; each rename is ONE undo step; an empty name goes back to the formal name.
//
//   nameOf(step)                      '' or the name
//   nodeTitle(step, catalog)          the name, else the formal title (boards.js boardLabel): the bottom table's "after"
//   <NodeName tableId stepId name formal kind cls where />   the name (class `cls`: pb-title, mc-title, fe-title) and the formal
//                                     name of its operation small beside it (.nn-formal; `kind`, else `formal`); without a
//                                     name, `formal` alone as before. A double click on it renames in place (.nn-edit):
//                                     Enter or leaving the box saves, Escape keeps the old name. `where`: 'graph' (the
//                                     node; default) or 'editor' (the editor's head shows the same name)
//   startRename(tableId, stepId, where = 'graph')   opens that box (F2, the palette's "Rename node", the node's menu)
//   renameStep(tableId, stepId, name) the call (its toast has Undo)
//   renamesNode()                     F2 is the node's: a step is selected and the keyboard is on the graph or nothing
//   <NodeNames tableId />             mounted once by index.js: F2, "Rename node" in the palette, and the node's menu (a
//                                     right click on a step or view node in Flow and Map: Rename, Branch, then the
//                                     palette's commands for that node: Edit, Turn off / on, Move earlier / later, Split
//                                     in two, Delete; on the start or End: Branch, agent page)
//
// Selectors: .nn (the name and the formal name), .nn-formal, input.nn-edit; the menu: [role=menu][aria-label="Node"]
// [data-act=rename].

import { html, useEffect, useRef, useState } from '../../lib.js';
import { actions, createStore, store, useStore } from '../../store.js';
import { registerProvider } from '../../palette.js';
import { useShortcut } from '../../shortcuts.js';
import { Menu, MenuItem, MenuSeparator } from '../../ui/index.js';
import { LIMITS } from '../../limits.js';
import { getData } from './state.js';
import { showBoard } from './actions.js';
import { boardLabel } from './boards.js';
import { commandList } from './node-words.js';
import { runCommand } from './node-commands.js';
import { useCatalog, useTable } from './queries.js';
import { makeBranch } from './branch.js';

const renaming = createStore({ at: null });   // `${tableId}:${stepId}:${where}` of the box that is open (one at a time)
const said = (resp) => (resp.history && resp.history.undo_label) || null;

export const nameOf = (step) => (step && typeof step.name === 'string' ? step.name.trim() : '');
export const nodeTitle = (step, catalog) => nameOf(step) || boardLabel(step, catalog);
export const startRename = (tableId, stepId, where = 'graph') => renaming.set({ at: `${tableId}:${stepId}:${where}` });
const stopRename = () => renaming.set({ at: null });

export function renameStep(tableId, stepId, name) {
  const path = `/nodes/${encodeURIComponent(tableId)}/steps/${encodeURIComponent(stepId)}/name`;
  return actions.mutate(store.get().caseId, 'PUT', path, { name }, { label: said });
}

const stepOf = (tableId, stepId) => {
  const table = store.get().recipe && store.get().recipe.nodes[tableId];
  return table ? table.steps.find((s) => s.id === stepId) || null : null;
};

export function renamesNode() {
  const s = getData();
  if (!s.tableId || !s.board || !stepOf(s.tableId, s.board)) return false;
  const el = document.activeElement;
  return !el || el === document.body || !!el.closest('.dv-graph, .fe');
}

function focusNode(stepId) {
  requestAnimationFrame(() => {
    // agent page: a frame later another box may be open (F2 right after Escape) or the keyboard elsewhere: it stays there
    // (the box lost the keyboard here, blurred and closed itself: .build/defects-finish.md 18)
    const now = document.activeElement;
    if (renaming.get().at || (now && now !== document.body && !now.closest('.dv-graph'))) return;
    const el = document.querySelector(`.dv-graph .fg-node[data-id="${CSS.escape(stepId)}"]`);
    if (el) el.focus({ preventScroll: true });
  });
}

function NameBox({ tableId, stepId, name, cls }) {
  const box = useRef(null);
  const done = useRef(false);
  useEffect(() => { if (box.current) { box.current.focus(); box.current.select(); } }, []);
  const finish = (save) => {
    if (done.current) return;
    done.current = true;
    const text = box.current ? box.current.value : name;
    stopRename();
    focusNode(stepId);
    if (save && text.trim() !== name) renameStep(tableId, stepId, text.trim()).catch(() => {});
  };
  return html`<input ref=${box} class=${`nn-edit ${cls}-edit`} type="text" value=${name} aria-label="Name" maxlength=${LIMITS.NAME_TABLE_CHARS}
    placeholder="Name" spellcheck=${false}
    onKeyDown=${(event) => {
      event.stopPropagation();
      if (event.key === 'Enter') { event.preventDefault(); finish(true); }
      else if (event.key === 'Escape') { event.preventDefault(); finish(false); }
    }}
    onBlur=${() => finish(true)} onClick=${(event) => event.stopPropagation()} onDblClick=${(event) => event.stopPropagation()}
    onPointerDown=${(event) => event.stopPropagation()} />`;
}

export function NodeName({ tableId, stepId, name = '', formal, kind = null, cls = 'pb-title', where = 'graph' }) {
  const open = useStore((s) => s.at === `${tableId}:${stepId}:${where}`, renaming);
  const own = typeof name === 'string' ? name.trim() : '';
  const small = own ? (kind || formal) : null;
  const dbl = (event) => { event.stopPropagation(); startRename(tableId, stepId, where); };
  if (open) return html`<span class="nn is-renaming"><${NameBox} tableId=${tableId} stepId=${stepId} name=${own} cls=${cls} /></span>`;
  return html`<span class="nn" onDblClick=${dbl}>
    <span class=${cls} title=${own ? `${own} · ${small}` : formal} data-named=${own ? '' : undefined}>${own || formal}</span>
    ${small && small !== own && html`<span class="nn-formal">${small}</span>`}
  </span>`;
}

/** F2, the palette's "Rename node" and the node's menu, for the table on screen. */
export function NodeNames({ tableId }) {
  const table = useTable(tableId);
  const catalog = useCatalog().data;
  const [menu, setMenu] = useState(null);   // {x, y, stepId}
  const live = useRef(null);
  live.current = { table, catalog };

  useShortcut('f2', () => startRename(tableId, getData().board), { label: 'Rename node', group: 'Nodes', when: renamesNode });
  useEffect(() => registerProvider({
    id: 'data.names',
    actions: () => {
      const { table: now, catalog: words } = live.current;
      const step = now && now.steps.find((s) => s.id === getData().board);
      if (!step) return [];
      const index = now.steps.indexOf(step);
      return [{ id: 'nodes.rename', group: 'do', icon: 'edit', title: 'Rename node', keys: 'f2', selection: true,
        hint: `${index + 1} · ${nodeTitle(step, words)}`, synonyms: ['name node', 'label', 'title'], run: () => startRename(tableId, step.id) }];
    },
  }), [tableId]);

  useEffect(() => {
    const open = (event) => {
      const el = event.target.closest && event.target.closest('.dv-graph li.fg-node[data-id]');
      const now = live.current.table;
      if (!el || !now || event.target.closest('input, textarea')) return;
      const step = now.steps.find((s) => s.id === el.dataset.id);
      const ends = el.dataset.id === 'start' || el.dataset.id === 'end';   // the start and End have a menu too: Branch (agent page)
      if (!step && !ends) return;
      event.preventDefault();
      if (step && getData().board !== step.id) showBoard(tableId, step.id);
      else if (ends) showBoard(tableId, el.dataset.id === 'start' ? 'start' : null);
      setMenu({ x: event.clientX, y: event.clientY, stepId: step ? step.id : el.dataset.id, n: Date.now() });
    };
    document.addEventListener('contextmenu', open);
    return () => document.removeEventListener('contextmenu', open);
  }, [tableId]);

  if (!menu || !table) return null;
  const ends = menu.stepId === 'start' || menu.stepId === 'end';
  const step = ends ? null : table.steps.find((s) => s.id === menu.stepId);
  if (!step && !ends) return null;
  // Branch: a new table that reads the rows as they leave this node (branch.js, agent page)
  const branch = html`<${MenuItem} icon="branch" keys="b" data-act="branch" onSelect=${() => makeBranch(tableId, menu.stepId).catch(() => {})}>Branch<//>`;
  if (ends) return html`<${Menu} key=${menu.n} at=${{ x: menu.x, y: menu.y }} label="Node" onClose=${() => setMenu(null)}>${branch}<//>`;
  const s = getData();
  const items = commandList({ views: [], view: s.view, facts: s.facts, table, board: step.id, catalog }).filter((item) => item.selection);
  return html`<${Menu} key=${menu.n} at=${{ x: menu.x, y: menu.y }} label="Node" onClose=${() => setMenu(null)}>
    <${MenuItem} icon="edit" keys="f2" data-act="rename" onSelect=${() => startRename(tableId, step.id)}>Rename<//>
    ${branch}
    <${MenuSeparator} />
    ${items.map((item) => html`<${MenuItem} key=${item.id} keys=${item.keys} data-act=${item.act} danger=${item.act === 'delete'}
      onSelect=${() => runCommand(item, live.current.table)}>${item.title}<//>`)}
  <//>`;
}
