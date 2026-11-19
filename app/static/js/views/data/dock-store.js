// The bottom dock's state: which tab shows (Table | Code), kept in this browser, and the requests other parts make of
// it. No components here, so any part may import it (code-flow.js's Open code, the palette). Owner: dock.
//
//   useDockTab() / getDockTab()   'table' | 'code'
//   setDockTab(tab)               changes it and keeps it in this browser (auger.data.dock; dock-logic.js)
//   dockEvent(event)              the tab after an event (dock-logic.js tabAfter): 'open-code', 'ran'
//   openCode(tableId, nodeId)     the Code tab, that node selected ('start', a step id), the keyboard in its code
//   useCodeFocus()                a count that grows with each request to put the keyboard into the dock's code
//   focusGraph()                  Escape in the dock: the keyboard back on the selected node of the graph (Flow or
//                                 Map, either layout), else on the graph itself

import { createStore, useStore } from '../../store.js';
import { getData } from './state.js';
import { showBoard } from './actions.js';
import { DEFAULT_TAB, TAB_KEY, readTab, tabAfter } from './dock-logic.js';

function recall() {
  try {
    return readTab(localStorage.getItem(TAB_KEY));
  } catch {
    return DEFAULT_TAB;   // private mode: the default
  }
}

const dock = createStore({ tab: recall(), focus: 0 });

export const useDockTab = () => useStore((s) => s.tab, dock);
export const getDockTab = () => dock.get().tab;
export const useCodeFocus = () => useStore((s) => s.focus, dock);

export function setDockTab(tab) {
  const next = readTab(tab);
  try { localStorage.setItem(TAB_KEY, next); } catch { /* not kept: private mode or a full store */ }
  if (dock.get().tab !== next) dock.set({ tab: next });
}

export const dockEvent = (event) => setDockTab(tabAfter(dock.get().tab, event));

export function openCode(tableId, nodeId) {
  if (tableId && nodeId) showBoard(tableId, nodeId === 'end' ? null : nodeId);
  dockEvent('open-code');
  dock.set((s) => ({ focus: s.focus + 1 }));
}

export function focusGraph() {
  const { board } = getData();
  const id = board || 'end';
  const graph = document.querySelector('.dv-graph');
  if (!graph) return;
  const el = graph.querySelector(`.fg-node[data-id="${CSS.escape(id)}"]`) || graph.querySelector('.fg-node.is-selected')
    || graph.querySelector('.fg-view');
  if (!el) return;
  if (el.tabIndex < 0 && !el.hasAttribute('tabindex')) el.setAttribute('tabindex', '-1');
  el.focus({ preventScroll: true });
}
