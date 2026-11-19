// Branch on every node (agent page, SPEC 47; the owner, 2026-11-18 22:55, said "yes" to a plain Branch): a new table of
// the kind `branch` that reads the rows as they leave a node - a step (`at` = its id), the start (the table as read) or
// End (the whole table: later steps flow into it). The server names it <table>_branch (then _branch_2 ...); it is
// selected at once with its name in the bar's box to type over (Enter keeps it, Escape the default); ONE undo step.
// The pure part is branch-logic.js.
//
//   makeBranch(tableId, nodeId)      nodeId: a step id, 'start', or null / 'end' (End) -> the server's answer
//   askMade(tableId, stepIds, rehang, withTables) -> Promise   deleting steps that other tables read at: a short
//       question first - Re-hang on the step before (rehang()), Delete with the tables (withTables()), Cancel (rejects
//       with an AbortError, as a cancelled read does); no such table: rehang() at once. actions.js removeStep(s).
//   <Branches tableId />             mounted once by index.js: the palette's "Branch" (key B) for the selected node,
//                                    and the question
// Entry points elsewhere: the node's menu (node-names.js), the add menu's Combine group (add-menu.js startOperation).
//
// Selectors: dialog.br-ask (h2, .br-count, li.crud-name, [data-act=rehang|delete-tables|cancel])

import { html, useEffect, useRef } from '../../lib.js';
import { createStore, store, useStore } from '../../store.js';
import { registerProvider } from '../../palette.js';
import { useShortcut } from '../../shortcuts.js';
import { formatCount } from '../../format.js';
import { Button, Dialog } from '../../ui/index.js';
import { getData, requestFocus } from './state.js';
import { addTable } from './actions.js';
import { useCatalog, useTable } from './queries.js';
import { nodeTitle } from './node-names.js';
import { BRANCH_WORDS, branchInput, landingLabel, madeAt, nodeLabel } from './branch-logic.js';

const asking = createStore({ ask: null });   // {tableId, stepIds, made: [table], resolve, reject, rehang, withTables}
const quiet = () => {};

export async function makeBranch(tableId, nodeId) {
  if (!tableId) return null;
  const resp = await addTable('branch', [branchInput(tableId, nodeId)], {});
  // the new table is selected (addTable): its name in the bar's box, to type over at once
  requestAnimationFrame(() => requestAnimationFrame(() => requestFocus('rename')));
  return resp;
}

const tablesNow = () => Object.values((store.get().recipe || { nodes: {} }).nodes || {});

export function askMade(tableId, stepIds, rehang, withTables) {
  const made = madeAt(tablesNow(), tableId, stepIds);
  if (!made.length) return rehang();
  return new Promise((resolve, reject) => {
    asking.set({ ask: { tableId, stepIds, made, resolve, reject, rehang, withTables } });
  });
}

function settle(how) {
  const { ask } = asking.get();
  if (!ask) return;
  asking.set({ ask: null });
  if (how === 'cancel') {
    ask.reject(new DOMException('Not deleted.', 'AbortError'));
    return;
  }
  Promise.resolve().then(how === 'rehang' ? ask.rehang : ask.withTables).then(ask.resolve, ask.reject);
}

function Ask() {
  const ask = useStore((s) => s.ask, asking);
  const catalog = useCatalog().data;
  if (!ask) return null;
  const table = (store.get().recipe || { nodes: {} }).nodes[ask.tableId];
  const one = ask.stepIds.length === 1;
  const step = one && table ? table.steps.find((s) => s.id === ask.stepIds[0]) : null;
  const title = one ? `Delete ${nodeLabel(table, ask.stepIds[0], step ? nodeTitle(step, catalog) : '')}` : `Delete ${formatCount(ask.stepIds.length)} nodes`;
  const n = ask.made.length;
  const tables = `${formatCount(n)} ${n === 1 ? 'table' : 'tables'}`;
  return html`<${Dialog} open=${true} onClose=${() => settle('cancel')} title=${title} size="sm" class="br-ask crud-confirm"
      onConfirm=${() => settle('rehang')}
      footer=${html`<${Button} variant="ghost" data-act="cancel" onClick=${() => settle('cancel')}>Cancel<//>
        <${Button} keys="mod+enter" data-act="rehang" onClick=${() => settle('rehang')}>${`Re-hang on ${landingLabel(table, ask.stepIds)}`}<//>
        <${Button} variant="danger" data-act="delete-tables" onClick=${() => settle('delete-tables')}>${`Delete with ${tables}`}<//>`}>
    <p class="br-count"><b>${formatCount(n)}</b> ${n === 1 ? 'table reads here' : 'tables read here'}</p>
    <ul class="crud-names">
      ${ask.made.map((other) => html`<li key=${other.id} class="crud-name truncate" title=${other.name}>${other.name}</li>`)}
    </ul>
  <//>`;
}

/** The keyboard is on the graph, the column, the cells or nothing: B is Branch's. */
function onNodes() {
  const el = document.activeElement;
  return !el || el === document.body || !!el.closest('.dv-graph, .dv-work');
}

export function Branches({ tableId }) {
  const table = useTable(tableId);
  const catalog = useCatalog().data;
  const live = useRef(null);
  live.current = { table, catalog };
  const run = () => makeBranch(tableId, getData().board).catch(quiet);
  useShortcut('b', run, { label: 'Branch', group: 'Nodes', when: () => !!live.current.table && !getData().sheet && onNodes() });
  useEffect(() => registerProvider({
    id: 'data.branch',
    actions: () => {
      const { table: now, catalog: words } = live.current;
      if (!now) return [];
      const board = getData().board;
      const step = board && board !== 'start' ? now.steps.find((s) => s.id === board) : null;
      return [{
        id: 'nodes.branch', group: 'do', icon: 'branch', title: 'Branch', keys: 'b', selection: true,
        hint: nodeLabel(now, board, step ? nodeTitle(step, words) : ''), synonyms: BRANCH_WORDS,
        run: () => makeBranch(tableId, getData().board).catch(quiet),
      }];
    },
  }), [tableId]);
  return html`<${Ask} />`;
}
