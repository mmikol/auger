// Free positions in the Horizontal layout of Flow and Map (agent drag, SPEC 39). The places are kept per table and view
// in the recipe (`positions`, PUT C/nodes/{id}/positions): each drop and each Auto arrange is ONE undo step and builds
// nothing. The Vertical layout is fixed: nothing here applies to it.
//
//   useArrange({tableId, view, geo, on, port, gapX, gapY, grip})
//       -> {geo, drag, arrange}: the graph where the nodes stand (arrange-logic.js), and the Graph props `drag` and
//       `arrange` (null when `on` is false: the Vertical layout). While mounted with `on`, the key L (on the graph) and the palette's
//       "Auto arrange" put the table back to the automatic layout.
//   savePlaces(tableId, view, positions, moved) / autoArrange(tableId, view)   the two calls (no toast for a drop; Auto
//       arrange's toast has Undo)
//
// A drop shows at once (a pending copy of the places) and stays when the server answers; a refusal puts them back.
// Several picked nodes (clipboard.js picks, Cmd/Shift+click) are dragged together.

import { useEffect, useMemo, useRef } from '../../lib.js';
import { actions, createStore, store, useStore } from '../../store.js';
import { registerProvider } from '../../palette.js';
import { useShortcut } from '../../shortcuts.js';
import { getData } from './state.js';
import { pickedOf } from './clipboard.js';
import { arrange as merge, hasPlaces, moveBy, placeKey } from './arrange-logic.js';

const VIEW_WORDS = { flow: 'Flow', map: 'Map' };
const pending = createStore({});   // `${tableId}:${view}` -> the places a drop has shown before the server answered
const key = (tableId, view) => `${tableId}:${view}`;
const said = (resp) => (resp.history && resp.history.undo_label) || null;
const path = (tableId) => `/nodes/${encodeURIComponent(tableId)}/positions`;

function send(tableId, view, positions, moved, opts) {
  const at = key(tableId, view);
  pending.set({ [at]: positions });
  const done = () => pending.set({ [at]: undefined });
  return actions.mutate(store.get().caseId, 'PUT', path(tableId), { view, positions, ...(moved ? { moved } : {}) }, opts)
    .then((resp) => { done(); return resp; }, (err) => { done(); throw err; });
}

export const savePlaces = (tableId, view, positions, moved) => send(tableId, view, positions, moved, { label: null });
export const autoArrange = (tableId, view) => send(tableId, view, {}, null, { label: said });

function savedOf(tableId, view) {
  const table = store.get().recipe && store.get().recipe.nodes[tableId];
  return (table && table.positions && table.positions[view]) || null;
}

export function useArrange({ tableId, view, geo, on = true, port, gapX, gapY, grip = null }) {
  const saved = useStore((s) => {
    const table = s.recipe && s.recipe.nodes[tableId];
    return (table && table.positions && table.positions[view]) || null;
  });
  const shown = useStore((s) => s[key(tableId, view)], pending);
  const places = on ? (shown !== undefined ? shown : saved) : null;
  const placed = useMemo(() => (places ? merge(geo, places, { port, gapX, gapY }) : geo), [geo, places, port, gapX, gapY]);
  const live = useRef(null);
  live.current = { placed, on, moved: on && hasPlaces(places) };

  const run = () => { if (live.current.moved) autoArrange(tableId, view).catch(() => {}); };
  // the key is the graph's: while the keyboard is on the graph or on nothing (never in the grid, a form or a cell's code)
  const onGraph = () => {
    const el = document.activeElement;
    return !el || el === document.body || !!el.closest('.dv-graph');
  };
  useShortcut('l', run, { label: 'Auto arrange', group: 'Nodes', when: () => live.current.on && !getData().sheet && onGraph() });
  useEffect(() => (on ? registerProvider({
    id: `data.arrange.${view}`,
    actions: () => (live.current.moved ? [{
      id: 'nodes.arrange', group: 'do', icon: 'arrange', title: 'Auto arrange', keys: 'l', hint: VIEW_WORDS[view],
      synonyms: ['tidy', 'layout', 'reset positions', 'arrange nodes'], run,
    }] : []),
  }) : undefined), [on, tableId, view]);

  if (!on) return { geo, drag: null, arrange: null };
  const drag = {
    grip, port,
    picks: () => pickedOf(tableId),
    onDrop: (ids, dx, dy) => {
      const now = live.current.placed;
      const positions = moveBy(now, ids, dx, dy);
      const keys = now.nodes.filter((n) => ids.includes(n.id)).map((n) => placeKey(n, now.nodes));
      savePlaces(tableId, view, positions, keys).catch(() => {});
    },
  };
  return { geo: placed, drag, arrange: { run, moved: live.current.moved } };
}

export { savedOf };
