// The add-board menu: every step, every kind of table and every display board of GET /api/catalog (a display
// board only once its type is registered: boards.js), by group - the display boards first - with the boards
// used last on top, and a box that narrows the list as it is typed in (labels and the catalog's other words:
// "lag", "bin", "zscore", "vlookup", "group by").
//
//   <AddMenu tableId at trigger />          at: where the new board goes (an index among the steps; null = the
//                                           end of the path); trigger: a render function, as for the kit's Popover
//   startOperation(entry, tableId, {column, at})   what picking an entry does (an entry of menuEntries, or of
//                                           operations.js columnOperations): a step opens its form in the path at
//                                           `at`, and the table below shows the rows going into it (the node
//                                           before `at` is selected); a view is added there at once and shown in
//                                           Flow, also when it was picked in Map (entry.spec fills it
//                                           in); a join, a summary, a stack, a replacement from a table, a list of
//                                           numbers or dates and a blank table open their form there too; any
//                                           other kind of table opens its sheet, or is made at once from the
//                                           rows as they are there when there is nothing to ask.
//   menuEntries(catalog) -> [{id, label, group, synonyms, op | kind | view}]   (operations.js operationList)
//
// Keys: type to narrow, Enter takes the first, Down / Up walk the list, Escape closes. The boards used last
// are kept in this browser (auger.data.recent).
//
// Layout: the groups stand in columns, each group whole in one column (menu-columns.js); the menu opens under or
// over the row of nodes its + sits on, never over that row or the table at the bottom (add-place.js).

import { html, useState } from '../../lib.js';
import { store } from '../../store.js';
import { Icon, Popover, TextField } from '../../ui/index.js';
import { useCatalog } from './queries.js';
import { getData, openSheet, openStepForm, setView } from './state.js';
import { addStep, addTable, anchorOf, showBoard } from './actions.js';
import { boardType, viewParams } from './boards.js';
import { startPython } from './code-actions.js';
import { findOperations, menuGroups, operationList, recentOperations, remember, tableStart } from './operations.js';
import { columnCount, splitGroups, splitItems } from './menu-columns.js';
import { placeAddMenu } from './add-place.js';
import { makeBranch } from './branch.js';

// the menu's width (css/page.css .ui-popover.dv-ops: min(1100px, 100vw - 16px), 8 px padding each side): six columns of
// 150 px or more where the window allows, so the menu is short enough to stand whole beside its + (agent page)
const columnsNow = () => columnCount(Math.min(1100, document.documentElement.clientWidth - 16) - 16, { most: 8 });

export const menuEntries = (catalog) => operationList(catalog).filter((entry) => !entry.view || boardType(entry.view));

const RECENT = 'auger.data.recent';

function recentIds() {
  try {
    const kept = JSON.parse(localStorage.getItem(RECENT) || '[]');
    return Array.isArray(kept) ? kept : [];
  } catch { return []; }
}

function used(id) {
  // Private mode or a full store: the list just is not kept.
  try { localStorage.setItem(RECENT, JSON.stringify(remember(recentIds(), id))); } catch { /* not kept */ }
}

async function addView(tableId, type, at, given) {
  const kind = boardType(type);
  const columns = (store.get().nodes[tableId] || {}).columns || [];
  const spec = given || (kind.start ? kind.start({ columns, names: getData().columns }) : {});
  const resp = await addStep(tableId, 'view', viewParams(type, spec), { at: at === null ? undefined : at });
  if (resp && resp.step_id) showBoard(tableId, resp.step_id);
}

/** While a step is being added, the table below shows the rows going into it: those leaving the node before its
 *  place (the start for the first place, End for the last). The node before is the one selected meanwhile. */
function showInput(tableId, at) {
  const steps = (store.get().recipe.nodes[tableId] || { steps: [] }).steps || [];
  const before = at === null || at >= steps.length ? null : at <= 0 ? 'start' : steps[at - 1].id;
  const now = getData().board || null;
  const last = steps.length ? steps[steps.length - 1].id : null;
  if (now !== before && !(before === null && now === last)) showBoard(tableId, before);   // the last node's rows are End's
}

export function startOperation(entry, tableId, { column = null, at = null } = {}) {
  if (entry.id) used(entry.id);
  if (startPython(entry, tableId, { at })) return;   // Python and Python table: added at once, then shown in Map (code-actions.js)
  if (entry.view) {
    if (getData().view === 'map') setView('flow');   // a view has no code: it is drawn in Flow's editor, so Flow shows at once
    addView(tableId, entry.view, at, entry.spec).catch(() => {});
    return;
  }
  if (entry.op) {
    showInput(tableId, at);
    openStepForm({ op: entry.op, params: entry.params || {}, at });
    return;
  }
  if (entry.kind === 'branch') {   // Branch: the rows as they leave the node before the +, its name to type over (agent page)
    makeBranch(tableId, anchorOf(tableId, at)).catch(() => {});
    return;
  }
  const [how, name, props] = tableStart(entry.kind, tableId, { column });
  if (how === 'form') openStepForm({ kind: name, at });
  else if (how === 'sheet') openSheet(name, props);
  else addTable(name, [{ table: tableId, at: anchorOf(tableId, at) }], props).catch(() => {});
}

function List({ catalog, tableId, at, close }) {
  const [text, setText] = useState('');
  const all = menuEntries(catalog);
  const found = findOperations(all, text);
  const typed = text.trim() !== '';
  const pick = (entry) => { close(); startOperation(entry, tableId, { at }); };
  const items = (root) => [...root.querySelectorAll('.dv-ops-item')];
  const keyDown = (event) => {
    const root = event.currentTarget;
    const list = items(root);
    const now = list.indexOf(document.activeElement);
    if (event.key === 'ArrowDown' && list.length) list[Math.min(now + 1, list.length - 1)].focus();
    else if (event.key === 'ArrowUp' && now >= 0) (now === 0 ? root.querySelector('input') : list[now - 1]).focus();
    else if (event.key === 'Enter' && now < 0 && typed && found.length) pick(found[0]);
    else return;
    event.preventDefault();
  };
  const item = (entry) => html`<button type="button" role="menuitem" class="dv-ops-item" key=${entry.id} data-entry=${entry.id} onClick=${() => pick(entry)}>
    <span class="dv-ops-name">${entry.label}</span>
    ${entry.kind && html`<${Icon} name="table" size=${12} label="New table" />`}
  </button>`;
  const recent = recentOperations(all, recentIds());
  const groups = [...(recent.length ? [['Recent', recent]] : []), ...menuGroups(catalog, all)];
  const n = columnsNow();
  const group = ([name, entries]) => html`<div class="dv-ops-group" key=${name} data-group=${name} role="group" aria-label=${name}>
    <div class="ui-menu-label">${name}</div>
    ${entries.map(item)}
  </div>`;
  const columns = typed
    ? splitItems(found.length, n).map(([a, b]) => found.slice(a, b).map(item))
    : splitGroups(groups.map(([, entries]) => entries.length + 1), n).map(([a, b]) => groups.slice(a, b).map(group));
  return html`<div class="dv-ops-body" onKeyDown=${keyDown}>
    <${TextField} size="sm" icon="search" value=${text} onChange=${setText} placeholder="Search" label="Search operations" />
    <div class="dv-ops-list" role="menu" aria-label="Operations" style=${{ '--dv-ops-cols': n }}>
      ${columns.map((column, i) => html`<div class="dv-ops-col" key=${i}>${column}</div>`)}
      ${typed && !found.length && html`<div class="dv-ops-none">No match</div>`}
    </div>
  </div>`;
}

export function AddMenu({ tableId, at = null, trigger }) {
  const catalog = useCatalog().data;
  return html`<${Popover} trigger=${trigger} label="Add" class="dv-ops" place=${placeAddMenu}>
    ${({ close }) => catalog && html`<${List} catalog=${catalog} tableId=${tableId} at=${at} close=${close} />`}
  <//>`;
}
