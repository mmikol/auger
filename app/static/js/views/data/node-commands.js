// What the command palette (Cmd/Ctrl+K) and the keys list (?) offer about the views and the selected node, so
// that every action of the frame can be reached from both. Owner: nodes. Mounted once by index.js:
//
//   <NodeCommands tableId />   draws nothing. Registers the palette provider 'data.nodes' and, for the keys list,
//                              the keys that other parts handle themselves (the graph's 0, the grid's row keys,
//                              a form's Cmd/Ctrl+Enter), each with its formal label.
//
// Palette, group Do:
//   Map view / Flow view (the other one)        Fit (0)            Hide tables / Show tables (T)
//   Column facts (I)
//   for the selected node of the graph (they lead while nothing is typed): Edit node, Turn off node / Turn on node,
//   Move node earlier / later, Delete node, Split in two (a filter); for the start: the table's settings are the
//   bar's "Settings of <table>".
// The list itself is pure: node-words.js commandList, tested in tests/verification/js/data-node-words.test.mjs.

import { useEffect, useRef } from '../../lib.js';
import { registerProvider } from '../../palette.js';
import { useShortcut } from '../../shortcuts.js';
import { getData, openStepForm, setFacts, setView } from './state.js';
import { useCatalog, useTable } from './queries.js';
import { removeStep, reorderSteps, splitInTwo, switchStep } from './actions.js';
import { moved } from './panel-logic.js';
import { commandList } from './node-words.js';
import { VIEWS } from './views.js';

const quiet = () => {};
/** The tab on the divider of the tables pane (kit PaneHandle, collapsible): a click from the keyboard toggles it. */
const toggleTables = () => { const tab = document.querySelector('.ui-pane-handle[aria-label="Resize the tables"] .ui-pane-tab'); if (tab) tab.click(); };
const fit = () => { const button = document.querySelector('.fg-tools [data-act="fit"]'); if (button) button.click(); };
/** The keyboard is on the graph or on nothing: the graph's keys apply. */
const onGraph = () => {
  const el = document.activeElement;
  return !!document.querySelector('.fg-tools') && (!el || el === document.body || !!el.closest('.pp'));
};

function run(action, table) {
  const steps = table.steps;
  const index = steps.findIndex((step) => step.id === getData().board);
  const step = steps[index];
  if (action.act === 'view') setView(action.arg);
  else if (action.act === 'fit') fit();
  else if (action.act === 'tables') toggleTables();
  else if (action.act === 'facts') setFacts(!getData().facts);
  else if (!step) return;
  else if (action.act === 'edit') openStepForm({ op: step.op, params: step.params, stepId: step.id });
  else if (action.act === 'switch') switchStep(table.id, step.id, action.arg).catch(quiet);
  else if (action.act === 'move') reorderSteps(table.id, moved(steps.map((s) => s.id), index, action.arg)).catch(quiet);
  else if (action.act === 'split') splitInTwo(table.id, step.params.where, index > 0 ? steps[index - 1].id : 'start').catch(quiet);
  else if (action.act === 'delete') removeStep(table.id, step.id).catch(quiet);
}
/** One command of commandList for the selected node, as the palette runs it (node-names.js: the node's menu). */
export const runCommand = run;

export function NodeCommands({ tableId }) {
  const table = useTable(tableId);
  const catalog = useCatalog().data;
  const live = useRef(null);
  live.current = { table, catalog };
  useEffect(() => registerProvider({
    id: 'data.nodes',
    actions: () => {
      const { table: now, catalog: words } = live.current;
      if (!now) return [];
      const s = getData();
      const tablesShown = !!document.querySelector('.dv-tables');
      return commandList({ views: VIEWS, view: s.view, facts: s.facts, tablesShown, table: now, board: s.board, catalog: words })
        .map((action) => ({ group: 'do', icon: 'bolt', ...action, run: () => run(action, live.current.table) }));
    },
  }), []);

  // keys handled elsewhere, listed here with their formal names (and 0 also from nothing focused)
  useShortcut('0', fit, { label: 'Fit', group: 'Nodes', when: onGraph });
  const listed = { when: () => false };
  useShortcut('shift+space', quiet, { label: 'Select row', group: 'Table', ...listed });
  useShortcut('mod+backspace', quiet, { label: 'Delete selected rows', group: 'Table', ...listed });
  useShortcut('mod+enter', quiet, { label: 'Apply form', group: 'Data', ...listed });
  return null;
}

