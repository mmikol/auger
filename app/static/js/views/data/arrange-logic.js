// Free positions (agent drag, SPEC 39), as pure data: no DOM, no Preact, so it runs under `node --test`.
//
// In the Horizontal layout of Flow and Map the person drags nodes anywhere; where they put them is kept per table and
// view (the recipe's `positions`, app/arrange.py). This merges those places into the automatic layout.
//
//   GRID                          8: a dropped node snaps to it
//   snap(v)                       v on the grid
//   placeKey(node, nodes)         the key a node's place is kept under: its id, but 'out:<table id>:<k>' for a table
//                                 made from this one (k: the k-th time that table reads this one), which stays the same
//                                 when other tables come and go
//   arrange(geo, saved, {port, gapX, gapY, chain})   geo: place(graph)'s answer (dir 'right'); saved {key: {x, y}}.
//       -> a geo of the same shape: every node with a saved place stands there; a node without one (added since the
//       places were saved) stands next to its neighbours - where the automatic layout puts it relative to the node it
//       hangs from (the node before it on the chain, the start for a table read, the node a made table hangs from),
//       else between its two neighbours on the chain - on a free spot: never over another node. Links and "+" are
//       drawn again from where the nodes stand; bounds cover every node (Fit covers moved nodes). A place of a node
//       that is gone is ignored. Nothing saved: geo itself.
//   snapshot(geo, nodesGraph)     {key: {x, y}} of every node as it stands, on the grid: what a drop saves
//   moveBy(geo, ids, dx, dy)      {key: {x, y}} of every node after moving those by (dx, dy), each on the grid
//   overlaps(a, b, margin)        two boxes {x, y, w, h} closer than margin
//   relink(geo, nodes, port)      links drawn again; a "+" that would stand on a node moves along its link off it
//   pointOn(d, t)                 the point of a link's path at t
//   hasPlaces(saved)              any place saved

import { finished, linkRight, SIZE } from './flow-layout.js';

export const GRID = 8;
export const snap = (v, grid = GRID) => Math.round(v / grid) * grid;
const MARGIN = 8;   // the least room between two nodes a new one is put between
const TRIES = 64;

export const hasPlaces = (saved) => !!saved && Object.keys(saved).length > 0;

export function placeKey(node, nodes) {
  if (node.type !== 'output') return node.id;
  let k = 0;
  for (const other of nodes) {
    if (other === node || other.id === node.id) break;
    if (other.type === 'output' && other.table === node.table) k += 1;
  }
  return `out:${node.table}:${k}`;
}

export const overlaps = (a, b, margin = 0) => a.x < b.x + b.w + margin && b.x < a.x + a.w + margin && a.y < b.y + b.h + margin && b.y < a.y + a.h + margin;

/** The node a node hangs from in the automatic layout: the one before it on the chain, the start (a table it reads),
 *  the node a made table hangs from. */
function anchorOf(node, byId, chain) {
  if (node.type === 'input') return byId.get('start') || null;
  if (node.type === 'output') return byId.get(node.from) || null;
  const at = chain.indexOf(node.id);
  return at > 0 ? byId.get(chain[at - 1]) : null;
}

function nextOf(node, byId, chain) {
  const at = chain.indexOf(node.id);
  return at >= 0 && at < chain.length - 1 ? byId.get(chain[at + 1]) : null;
}

const CHAIN = ['start', 'step', 'draft', 'end'];

export function arrange(geo, saved, { port = SIZE.port, gapX = SIZE.gapX, gapY = SIZE.gapY } = {}) {
  if (!geo || !hasPlaces(saved)) return geo;
  const auto = new Map(geo.nodes.map((n) => [n.id, n]));
  const chain = geo.nodes.filter((n) => CHAIN.includes(n.type)).map((n) => n.id);
  const keys = new Map(geo.nodes.map((n) => [n.id, placeKey(n, geo.nodes)]));
  const placed = new Map();   // id -> node where it stands
  for (const n of geo.nodes) {
    const at = saved[keys.get(n.id)];
    if (at && Number.isFinite(at.x) && Number.isFinite(at.y)) placed.set(n.id, { ...n, x: at.x, y: at.y });
  }
  const free = (box) => ![...placed.values()].some((other) => overlaps(box, other, MARGIN - 1));
  const spot = (n) => {
    const tries = [];
    const anchor = anchorOf(n, placed, chain);
    const next = CHAIN.includes(n.type) ? nearestPlaced(n, placed, chain, 1) : null;
    const before = CHAIN.includes(n.type) ? nearestPlaced(n, placed, chain, -1) : anchor;
    if (before && next) {   // between its two neighbours on the chain
      tries.push({ x: (before.x + before.w + next.x) / 2 - n.w / 2, y: (before.y + next.y) / 2 });
    }
    const hang = before || anchor;
    const hangAuto = hang && auto.get(hang.id);
    if (hang && hangAuto) tries.push({ x: hang.x + (n.x - hangAuto.x), y: hang.y + (n.y - hangAuto.y) });
    if (next) {
      const nextAuto = auto.get(next.id);
      tries.push({ x: next.x - (nextAuto.x - n.x), y: next.y - (nextAuto.y - n.y) });
    }
    tries.push({ x: n.x, y: n.y });
    for (const at of tries) {
      const box = { ...n, x: snap(at.x), y: snap(at.y) };
      if (free(box)) return box;
    }
    // nothing free there: the first place, moved down (then up) a row at a time, then a column to the right
    const first = { x: snap(tries[0].x), y: snap(tries[0].y) };
    const rowStep = snap(n.h + gapY) || GRID;
    const colStep = snap(n.w + gapX) || GRID;
    for (let col = 0; col < TRIES; col++) {
      for (let row = 1; row <= 4; row++) {
        for (const sign of [1, -1]) {
          const box = { ...n, x: first.x + col * colStep, y: first.y + sign * row * rowStep };
          if (free(box)) return box;
        }
      }
      const box = { ...n, x: first.x + (col + 1) * colStep, y: first.y };
      if (free(box)) return box;
    }
    return { ...n, ...first };
  };
  // the nodes without a place, in reading order: each one is a neighbour of the next
  for (const n of geo.nodes) if (!placed.has(n.id)) placed.set(n.id, spot(n));
  const nodes = geo.nodes.map((n) => placed.get(n.id));
  return relink(geo, nodes, port);
}

/** The nearest node with a place before (by = -1) or after (by = 1) n on the chain. */
function nearestPlaced(n, placed, chain, by) {
  const at = chain.indexOf(n.id);
  if (at < 0) return null;
  for (let i = at + by; i >= 0 && i < chain.length; i += by) if (placed.has(chain[i])) return placed.get(chain[i]);
  return null;
}

/** Links and "+" drawn again from where the nodes stand; bounds and positions. A "+" whose middle of the link falls on a
 *  node (a link that runs back under the nodes) moves along its link to the nearest point that is on none. */
export function relink(geo, nodes, port = SIZE.port) {
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const edges = geo.edges.filter((e) => byId.has(e.from) && byId.has(e.to)).map((e) => {
    const shape = linkRight(byId.get(e.from), byId.get(e.to), e, port);
    return { ...e, ...shape, at: shape.at && clearOf(shape.d, shape.at, nodes) };
  });
  return finished(nodes, edges);
}

const PLUS = 12;   // half the room a "+" takes
const ALONG = [0.5, 0.42, 0.58, 0.34, 0.66, 0.26, 0.74, 0.18, 0.82, 0.1, 0.9];

/** The point of the curve `d` ("M x,y H x" or "M x,y C x,y x,y x,y") at t (0..1). */
export function pointOn(d, t) {
  const n = d.match(/-?[\d.]+/g).map(Number);
  if (n.length === 3) return { x: n[0] + (n[2] - n[0]) * t, y: n[1] };
  const [x0, y0, x1, y1, x2, y2, x3, y3] = n;
  const u = 1 - t;
  const at = (a, b, c, e) => u * u * u * a + 3 * u * u * t * b + 3 * u * t * t * c + t * t * t * e;
  return { x: Math.round(at(x0, x1, x2, x3) * 100) / 100, y: Math.round(at(y0, y1, y2, y3) * 100) / 100 };
}

function clearOf(d, middle, nodes) {
  const on = (p) => nodes.some((n) => p.x > n.x - PLUS && p.x < n.x + n.w + PLUS && p.y > n.y - PLUS && p.y < n.y + n.h + PLUS);
  if (!on(middle)) return middle;
  for (const t of ALONG.slice(1)) {
    const p = pointOn(d, t);
    if (!on(p)) return p;
  }
  return middle;
}

export function snapshot(geo) {
  const out = {};
  for (const n of geo.nodes) {
    if (n.type === 'draft') continue;   // a node being added has no place of its own yet
    out[placeKey(n, geo.nodes)] = { x: snap(n.x), y: snap(n.y) };
  }
  return out;
}

export function moveBy(geo, ids, dx, dy) {
  const out = snapshot(geo);
  const moving = geo.nodes.filter((n) => ids.includes(n.id));
  if (!moving.length) return out;
  for (const n of moving) out[placeKey(n, geo.nodes)] = { x: snap(n.x + dx), y: snap(n.y + dy) };
  return out;
}
