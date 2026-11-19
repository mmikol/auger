// The two views of a pipeline: Flow (point and click) and Map (Python). Both show the same graph of the
// selected table; the table preview stays docked under either one (index.js).
//
//   registerView(name, {label, View})   name: 'flow' | 'map'. View gets {caseId, tableId} and is rendered with
//                                       key = tableId inside section.dv-path[data-view=<name>]; it fills it.
//   viewEntry(name) -> the entry | null
//   VIEWS                               [{value, label}] for the toggle, Map first
//   <ViewSwitch />                      the Map | Flow toggle (state.js view / setView)
//
// WHAT A VIEW BUILDS ON (all exported, none of it tied to the Flow view's looks)
//   flow-layout.js   pipeline(table, tables, {draft}) -> {nodes, links}; place(graph, {w, h, gapX, gapY, port,
//                    sizeOf}) -> {nodes, edges, bounds, positions}; flowRows(table, effects); chainOf(graph)
//   graph.js         <Graph geo node plus reveal label class apiRef onBackground edgeClass />, nodeBox(n),
//                    plusBox(e): the canvas with pan, zoom and fit; `node` is the render prop for a node
//   flow.js          <TableNode n table onOpen /> (an input or output table as a node), nodeIcon(step); a view
//                    owns its own keys
//   editor.js        the panel beside the graph is the Flow view's; index.js shows it only there
//   state.js         the selection: useData((s) => s.board) (a step id, 'start', null = the end);
//                    actions.js showBoard(tableId, id) selects and makes the preview below read the rows as
//                    they leave that node; state.js selectTable(id) goes to another table
//   the preview      nothing to do: it follows the selection

import { html } from '../../lib.js';
import { Segmented } from '../../ui/index.js';
import { setView, useData } from './state.js';

const ENTRIES = new Map();

export const VIEWS = [{ value: 'map', label: 'Map' }, { value: 'flow', label: 'Flow' }];

export function registerView(name, entry) {
  ENTRIES.set(name, entry);
}

export const viewEntry = (name) => ENTRIES.get(name) || null;

export function ViewSwitch() {
  const view = useData((s) => s.view);
  return html`<${Segmented} class="dv-view-switch" options=${VIEWS} value=${view} onChange=${setView} size="sm" label="View" />`;
}
