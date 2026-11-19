// The layout of the views of a pipeline: Horizontal (the graph left to right, as Flow and Map were first drawn) or
// Vertical (top to bottom: Flow is a column of cards as wide as the room, flow-column.js; Map a column of cells,
// like a notebook, map.js). One choice per view, kept in this browser (auger.data.layout.flow / .map): Flow opens
// Vertical, Map Horizontal (agent drag; the owner, 2026-11-18 18:45: "the flow show run vertically for sure, no node
// movements"). The switch changes the view that shows. The table below stays docked in both. Nodes are dragged and
// "Auto arrange" exists in the Horizontal layout only (arrange.js); the Vertical layout is fixed.
//
//   LAYOUTS                       [{value, icon, tip}] for the switch
//   LAYOUT_DEFAULTS               {flow: 'vertical', map: 'horizontal'}
//   useLayout(view?) / getLayout(view?)   'horizontal' | 'vertical' of that view (default: the view that shows)
//   setLayout(value, view?)       changes that view's (default: the one that shows) and keeps it in this browser
//   <LayoutSwitch />              the icon pair in the bar (tooltips "Horizontal" / "Vertical"), for the view that
//                                 shows; it also puts "Vertical layout" / "Horizontal layout" in the command palette
//   useRoom(ref, ready)           the width of the room a column is laid out in: the canvas (.fg-view) inside ref,
//                                 else ref itself, as it is resized (0 until measured). ready: draw again when true
//   COLUMN, CHIP_ROW, columnWidth(room, {max, min}), chipsHeight(n)   from layout-logic.js (pure; the measures)
//   <TableChips items side byId />   one row of chips: the tables read (side 'in') or made (side 'out'); a click (or
//                                 Enter) selects that table
//   withChips(n, draw, byId)      for a node drawn by someone else (a Map cell): [its tables read as a row above it,
//                                 draw(the node less its chip rows), its tables made as a row under it]
//   walkChips(chips, by, home)    Right / Left across the chips of one node (Flow's card, Map's cell): the keys of
//                                 the Vertical layout across the branches; Enter on a chip opens its table
//
// Selectors: .dv-layout-switch [role=radio][aria-checked] (data-tip Horizontal / Vertical); .fv-chips[data-side=in |
// out] button.fv-chip[data-table]; li.fv-chip-row (a row of chips beside a Map cell).

import { html, cx, useEffect, useLayoutEffect, useState } from '../../lib.js';
import { createStore, useStore } from '../../store.js';
import { registerProvider } from '../../palette.js';
import { formatCount } from '../../format.js';
import { Icon, Segmented } from '../../ui/index.js';
import { getData, selectTable, useData } from './state.js';
import { CHIP_ROW, COLUMN, chipsHeight, columnWidth } from './layout-logic.js';

export { CHIP_ROW, COLUMN, chipsHeight, columnWidth };

const KEPT = 'auger.data.layout';   // + '.flow' / '.map'
export const LAYOUT_DEFAULTS = { flow: 'vertical', map: 'horizontal' };
export const LAYOUTS = [
  { value: 'horizontal', icon: 'flow-across', tip: 'Horizontal' },
  { value: 'vertical', icon: 'flow-down', tip: 'Vertical' },
];
const VALUES = LAYOUTS.map((option) => option.value);


const fallback = (view) => LAYOUT_DEFAULTS[view] || 'horizontal';

function recall(view) {
  try {
    const kept = localStorage.getItem(`${KEPT}.${view}`);
    return VALUES.includes(kept) ? kept : fallback(view);
  } catch {
    return fallback(view);
  }
}

const layout = createStore({ flow: recall('flow'), map: recall('map') });

export function useLayout(view = null) {
  const shown = useData((s) => s.view);
  return useStore((s) => s[view || shown] || fallback(view || shown), layout);
}
export const getLayout = (view = null) => { const which = view || getData().view; return layout.get()[which] || fallback(which); };

export function setLayout(value, view = null) {
  const which = view || getData().view;
  if (!VALUES.includes(value) || !which) return;
  try { localStorage.setItem(`${KEPT}.${which}`, value); } catch { /* not kept: private mode or a full store */ }
  layout.set({ ...layout.get(), [which]: value });
}

export function LayoutSwitch() {
  const value = useLayout();
  useEffect(() => registerProvider({
    id: 'data.layout',
    actions: () => {
      const other = getLayout() === 'vertical' ? LAYOUTS[0] : LAYOUTS[1];
      return [{
        id: `layout.${other.value}`, group: 'do', icon: other.icon, title: `${other.tip} layout`,
        synonyms: other.value === 'vertical' ? ['top to bottom', 'column', 'stacked'] : ['left to right', 'graph', 'side by side'],
        run: () => setLayout(other.value),
      }];
    },
  }), []);
  return html`<${Segmented} class="dv-layout-switch" size="sm" label="Layout" value=${value} onChange=${(next) => setLayout(next)}
    options=${LAYOUTS} />`;
}

export function useRoom(ref, ready = true) {
  const [room, setRoom] = useState(0);
  useLayoutEffect(() => {
    const host = ref.current;
    if (!host || typeof ResizeObserver === 'undefined') return undefined;
    let el = host.querySelector('.fg-view') || host;
    const measure = () => {
      const now = host.querySelector('.fg-view') || host;
      if (now !== el) { watch.unobserve(el); el = now; watch.observe(el); }
      setRoom(el.clientWidth);
    };
    const watch = new ResizeObserver(measure);
    watch.observe(el);
    measure();
    return () => watch.disconnect();
  }, [ready]);
  return room;
}

function sizeOf(table) {
  if (!table || table.rows == null || !table.columns) return '';
  return `${formatCount(table.rows)} × ${formatCount(table.columns.length)}`;
}

/** One row of chips: the tables a node reads (side 'in') or the tables made from it (side 'out'). */
export function TableChips({ items, side, byId }) {
  if (!items || !items.length) return null;
  const word = side === 'in' ? 'Inputs' : 'Outputs';
  return html`<div class="fv-chips" data-side=${side} role="group" aria-label=${word}>
    <span class="fv-chips-label" aria-hidden="true">${word}</span>
    ${items.map((item) => {
      const table = byId.get(item.table);
      const name = table ? table.name : 'Deleted table';
      return html`<button key=${item.id} type="button" class=${cx('fv-chip', table && table.status === 'error' && 'is-broken')} data-table=${item.table}
          data-side=${side} data-chip=${item.id} tabIndex=${-1} title=${name} aria-label=${`Table ${name}`} disabled=${!table}
          onClick=${(event) => { event.stopPropagation(); selectTable(item.table); }}>
        <${Icon} name=${side === 'in' ? 'table' : 'arrow-down'} size=${12} />
        <span class="fv-chip-name">${name}</span>
        ${table && html`<span class="fv-chip-size">${sizeOf(table)}</span>`}
      </button>`;
    })}
  </div>`;
}

/** Right / Left across the chips of one node (by = 1 / -1): from the node to its first chip, then along them; Left on
 *  the first chip goes back to `home` (the node). -> false when the node has no chip to go to. */
export function walkChips(chips, by, home) {
  const list = chips.filter((el) => !el.disabled);
  if (!list.length) return false;
  const at = list.indexOf(document.activeElement);
  if (at < 0) {
    if (by > 0) list[0].focus();
    return by > 0;
  }
  const next = at + by;
  if (next < 0) { if (home) home.focus({ preventScroll: true }); return true; }
  if (next < list.length) list[next].focus();
  return true;
}

const rowBox = (x, y, w) =>({ style: { transform: `translate(${x}px, ${y}px)`, width: `${w}px`, height: `${CHIP_ROW}px` } });

export function withChips(n, draw, byId) {
  const top = n.inputs && n.inputs.length ? CHIP_ROW : 0;
  const bottom = n.outputs && n.outputs.length ? CHIP_ROW : 0;
  if (!top && !bottom) return draw(n);
  return [
    top ? html`<li key=${`${n.id}:in`} class="fv-chip-row" data-for=${n.id} ...${rowBox(n.x, n.y, n.w)}><${TableChips} items=${n.inputs} side="in" byId=${byId} /></li>` : null,
    draw({ ...n, y: n.y + top, h: n.h - top - bottom }),
    bottom ? html`<li key=${`${n.id}:out`} class="fv-chip-row" data-for=${n.id} ...${rowBox(n.x, n.y + n.h - bottom, n.w)}><${TableChips} items=${n.outputs} side="out" byId=${byId} /></li>` : null,
  ];
}
