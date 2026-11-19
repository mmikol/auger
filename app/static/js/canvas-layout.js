// Pure geometry for the pipeline canvas (SPEC 11.6). No DOM and no Preact, so it runs under `node --test`.
//
// A node is {id, inputs: [ids], pos: {x, y} | null, ...}; a position is the top-left corner of its card.
//
//   layout(nodes)                          -> {id: {x, y}}  where every card goes
//   edgesOf(nodes, positions)              -> [{key, from, to, slot, count, via}]  one per input, with its lane
//   edgePath(a, b, slotIndex, slotCount, via) -> SVG path from card a's right side into card b's left side
//   ghostLayout(ghosts, positions)         -> [{x, y, w, h, centred, d}]  suggested joins: label box + dashed path
//   ancestorsOf / descendantsOf(nodes, id) -> Set of ids up / down the graph
//   lineageOf(nodes, id, towards)          -> [ids]  the main line through a table (folded breadcrumb)
//   blockerOf(nodes, id)                   -> id | null  the table a waiting table is waiting on
//   nearestInDirection(positions, id, dir) -> id | null  arrow-key target ('left' | 'right' | 'up' | 'down')
//   boundsOf, fitView, zoomAbout, clampView, revealView     view maths for {tx, ty, k}
//
// Layout rule: rank = 0 for a table that reads no other table, else 1 + the highest rank among its inputs.
// Rows within a rank are ordered by four barycenter sweeps. An edge that skips ranks keeps one free row
// (a lane) in every rank it passes, so it never runs behind a card. x = 40 + rank * 264, y = 40 + row * 80.
// A saved position always wins. A table without one keeps its grid slot unless a table it reads has been
// moved off the grid (by hand, or by following its own inputs); then it lands at max(input x) + 264,
// mean(input y), pushed down a row at a time until it is clear of every card placed so far. So the
// automatic layout never overlaps cards, and nothing the user did not touch or build on ever moves.

export const CARD_W = 184;
export const CARD_H = 56;
export const COL = 264;
export const ROW = 80;
export const ORIGIN = 40;
export const ZOOM_MIN = 0.3;
export const ZOOM_MAX = 2;

const SWEEPS = 4;
const CLEAR_X = 16;        // smallest gap kept between two cards, sideways
const CLEAR_Y = 12;        // and up/down
const GHOST_DOCK = 46;     // where a suggested join meets a card's left side, below the real inputs
const GHOST_GAP = COL - CARD_W;   // a same-column suggestion's label starts where the next rank would

const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
const round2 = v => Math.round(v * 100) / 100;
const slotX = rank => ORIGIN + rank * COL;
const slotY = row => ORIGIN + row * ROW;

/** Inputs per node id, in the given order, limited to tables that exist. */
function inputsById(nodes) {
  const ids = new Set(nodes.map(n => n.id));
  return new Map(nodes.map(n => [n.id, (n.inputs || []).filter(i => ids.has(i))]));
}

function ranksOf(inputsOf) {
  const rank = new Map();
  const visit = (id, trail) => {
    if (rank.has(id)) return rank.get(id);
    if (trail.has(id)) return -1;              // a loop (the server never saves one): ignore the closing edge
    trail.add(id);
    const r = Math.max(0, ...inputsOf.get(id).map(input => visit(input, trail) + 1));
    trail.delete(id);
    rank.set(id, r);
    return r;
  };
  for (const id of inputsOf.keys()) visit(id, new Set());
  return rank;
}

/** Ranks, rows and lanes of the automatic layout, ignoring saved positions. */
function arrange(nodes) {
  const inputsOf = inputsById(nodes);
  const rank = ranksOf(inputsOf);
  const layers = [];
  for (const id of inputsOf.keys()) (layers[rank.get(id)] ||= []).push(id);

  const above = new Map(), below = new Map();  // item -> [{key, bias}] in the rank before / after it
  const lanes = new Map();                     // edge key -> [{key, rank}] rows it passes through
  const tie = (map, key, other, bias) => map.set(key, [...(map.get(key) || []), {key: other, bias}]);
  for (const [id, inputs] of inputsOf) {
    inputs.forEach((input, slot) => {
      const hops = [];
      let prev = input;
      for (let r = rank.get(input) + 1; r < rank.get(id); r++) {
        const key = `${id}#${slot}@${r}`;
        layers[r].push(key);
        hops.push({key, rank: r});
        tie(below, prev, key, 0);
        tie(above, key, prev, 0);
        prev = key;
      }
      // The bias is the dock's offset within the card, so a join's first input sorts above its second.
      tie(below, prev, id, (slot + 1) / (inputs.length + 1) - 0.5);
      tie(above, id, prev, 0);
      if (hops.length) lanes.set(`${id}#${slot}`, hops);
    });
  }

  const row = new Map();
  const number = layer => layer.forEach((key, i) => row.set(key, i));
  layers.forEach(number);
  // One sweep: items tied to the neighbouring rank are re-ordered by the mean row of what they are tied to;
  // items with no tie there keep their row.
  const sweep = (layer, ties) => {
    const mean = key => ties.get(key).reduce((sum, n) => sum + row.get(n.key) + n.bias, 0) / ties.get(key).length;
    const tied = layer.filter(key => ties.has(key)).map(key => ({key, at: mean(key)}))
      .sort((a, b) => a.at - b.at || row.get(a.key) - row.get(b.key));
    layer.forEach((key, i) => { if (ties.has(key)) layer[i] = tied.shift().key; });
    number(layer);
  };
  for (let pass = 0; pass < SWEEPS; pass++) {
    if (pass % 2 === 0) for (let r = 1; r < layers.length; r++) sweep(layers[r], above);
    else for (let r = layers.length - 2; r >= 0; r--) sweep(layers[r], below);
  }
  return {inputsOf, rank, row, layers, lanes};
}

const isPos = p => !!p && Number.isFinite(p.x) && Number.isFinite(p.y);
const tooClose = (p, q) => Math.abs(p.x - q.x) < CARD_W + CLEAR_X && Math.abs(p.y - q.y) < CARD_H + CLEAR_Y;

export function layout(nodes) {
  const {inputsOf, rank, row, layers} = arrange(nodes);
  const slot = id => ({x: slotX(rank.get(id)), y: slotY(row.get(id))});
  const out = {}, moved = new Set(), landing = [];   // moved: off the grid, by hand or by following its inputs
  for (const n of nodes) {
    if (!isPos(n.pos)) continue;
    out[n.id] = {x: n.pos.x, y: n.pos.y};
    if (n.pos.x !== slot(n.id).x || n.pos.y !== slot(n.id).y) moved.add(n.id);
  }
  for (const id of layers.flat()) {
    if (!inputsOf.has(id) || out[id]) continue;                       // a lane, or saved
    if (inputsOf.get(id).some(input => moved.has(input))) landing.push(id);
    else out[id] = slot(id);
    if (!out[id]) moved.add(id);
  }
  const placed = Object.values(out);
  for (const id of landing) {
    const read = inputsOf.get(id).filter(input => out[input]);
    const p = read.length === 0 ? slot(id) : {
      x: Math.max(...read.map(input => out[input].x)) + COL,
      y: Math.round(read.reduce((sum, input) => sum + out[input].y, 0) / read.length)};
    while (placed.some(q => tooClose(p, q))) p.y += ROW;
    placed.push(out[id] = p);
  }
  return out;
}

export function edgesOf(nodes, positions = layout(nodes)) {
  const {inputsOf, rank, row, lanes} = arrange(nodes);
  const onGrid = id => !!positions[id]
    && positions[id].x === slotX(rank.get(id)) && positions[id].y === slotY(row.get(id));
  const edges = [];
  for (const [id, inputs] of inputsOf) {
    inputs.forEach((from, slot) => {
      const key = `${id}#${slot}`;
      const hops = (onGrid(from) && onGrid(id) && lanes.get(key)) || [];
      edges.push({key, from, to: id, slot, count: inputs.length,
                  via: hops.map(h => ({x: slotX(h.rank), y: slotY(row.get(h.key)) + CARD_H / 2}))});
    });
  }
  return edges;
}

/** The edge curve of the spec from (x1, y1) to (x2, y2): its four points, with d = max(40, |x2-x1|/2). */
function curve(x1, y1, x2, y2) {
  const d = Math.max(40, Math.abs(x2 - x1) / 2);
  return [{x: x1, y: y1}, {x: x1 + d, y: y1}, {x: x2 - d, y: y2}, {x: x2, y: y2}];
}
const point = p => `${round2(p.x)},${round2(p.y)}`;
const curveTo = ([, c1, c2, end]) => ` C ${point(c1)} ${point(c2)} ${point(end)}`;
const pathOf = points => `M ${point(points[0])}${curveTo(points)}`;
const along = ([p0, p1, p2, p3], t) => {
  const u = 1 - t, mix = k => u * u * u * p0[k] + 3 * u * u * t * p1[k] + 3 * u * t * t * p2[k] + t * t * t * p3[k];
  return {x: mix('x'), y: mix('y')};
};

/** `M x1,y1 C x1+d,y1 x2-d,y2 x2,y2`; a lane adds a straight run across its column. */
export function edgePath(a, b, slotIndex = 0, slotCount = 1, via = []) {
  const end = {x: b.x, y: b.y + CARD_H * (slotIndex + 1) / (slotCount + 1)};
  let x = a.x + CARD_W, y = a.y + CARD_H / 2;
  let d = `M ${point({x, y})}`;
  for (const p of [...via, end]) {
    d += curveTo(curve(x, y, p.x, p.y));
    if (p !== end) {
      x = p.x + CARD_W;
      y = p.y;
      d += ` H ${round2(x)}`;
    }
  }
  return d;
}

/** Where along a curve (t from 0.1 to 0.9) a label is free: the middle of the free stretch nearest the centre. */
function clearestSpot(isFree) {
  let best = null, run = [];
  const close = () => {
    const mid = run[run.length >> 1];
    if (run.length && (best === null || Math.abs(mid - 0.5) < Math.abs(best - 0.5))) best = mid;
    run = [];
  };
  for (let i = 0; i <= 400; i++) {
    const t = 0.1 + i * 0.002;
    if (isFree(t)) run.push(t); else close();
  }
  close();
  return best ?? 0.5;
}

/** Suggested joins. ghosts: [{from, to, w, h}] with the label's size -> [{x, y, w, h, centred, d}], same order.
    Two tables in one column: the label sits on the row of `to`, where the next rank would start, and a dashed
    curve runs to it from `from`. Side by side: one curve from the left card into the right one, the label
    centred on it. A label never covers a card or another label: it moves by half rows (towards `from`
    first), or slides along its curve, until it is free. */
export function ghostLayout(ghosts, positions) {
  const taken = Object.values(positions).map(p => ({x: p.x, y: p.y, w: CARD_W, h: CARD_H}));
  const free = box => !taken.some(t =>
    box.x < t.x + t.w + 4 && t.x < box.x + box.w + 4 && box.y < t.y + t.h + 1 && t.y < box.y + box.h + 1);
  return ghosts.map(({from, to, w, h}) => {
    const a = positions[from], b = positions[to];
    const [left, right] = a.x <= b.x ? [a, b] : [b, a];
    const centred = right.x - (left.x + CARD_W) >= 40;
    let box, points;
    if (centred) {
      points = curve(left.x + CARD_W, left.y + CARD_H / 2, right.x, right.y + GHOST_DOCK);
      const boxAt = t => ({x: along(points, t).x - w / 2, y: along(points, t).y - h / 2, w, h});
      box = boxAt(clearestSpot(t => free(boxAt(t))));
    } else {
      const x = Math.max(a.x, b.x) + CARD_W + GHOST_GAP, y = b.y + (CARD_H - h) / 2;
      const step = (Math.sign(a.y - b.y) || -1) * ROW / 2;
      const spots = [0, 1, -1, 2, -2, 3, -3].map(n => ({x, y: y + n * step, w, h}));
      box = spots.find(free) || spots[0];
      points = curve(a.x + CARD_W, a.y + CARD_H / 2, box.x, box.y + h / 2);
    }
    taken.push(box);
    return {...box, centred, d: pathOf(points)};
  });
}

function reach(start, next) {
  const seen = new Set(), queue = [start];
  while (queue.length) {
    for (const id of next(queue.pop())) {
      if (id !== start && !seen.has(id)) { seen.add(id); queue.push(id); }
    }
  }
  return seen;
}

export function ancestorsOf(nodes, id) {
  const inputsOf = inputsById(nodes);
  return reach(id, n => inputsOf.get(n) || []);
}

export function descendantsOf(nodes, id) {
  const inputsOf = inputsById(nodes);
  return reach(id, n => nodes.filter(m => inputsOf.get(m.id).includes(n)).map(m => m.id));
}

/** Back along first inputs to a file, forward along what the table feeds (towards `towards` at a fork). */
export function lineageOf(nodes, id, towards = null) {
  const inputsOf = inputsById(nodes);
  if (!inputsOf.has(id)) return [];
  const goal = inputsOf.has(towards) ? new Set([towards, ...ancestorsOf(nodes, towards)]) : new Set();
  const feeds = n => {
    const fed = nodes.filter(m => inputsOf.get(m.id).includes(n)).map(m => m.id);
    return fed.find(m => goal.has(m)) ?? fed[0];
  };
  const chain = [id];
  for (let n = inputsOf.get(id)[0]; n && !chain.includes(n); n = inputsOf.get(n)[0]) chain.unshift(n);
  for (let n = feeds(id); n && !chain.includes(n); n = feeds(n)) chain.push(n);
  return chain;
}

/** Follows inputs that are not ready; a waiting input is followed further up to the table that holds it up. */
export function blockerOf(nodes, id) {
  const byId = new Map(nodes.map(n => [n.id, n]));
  const seen = new Set([id]);
  const walk = n => {
    const input = (byId.get(n)?.inputs || []).find(i => byId.has(i) && !seen.has(i) && byId.get(i).status !== 'ok');
    if (!input) return null;
    seen.add(input);
    return byId.get(input).status === 'blocked' ? walk(input) ?? input : input;
  };
  return walk(id);
}

/** The nearest card strictly in that direction; distance off the axis counts double. */
export function nearestInDirection(positions, id, dir) {
  const from = positions[id];
  const [axis, sign] = {left: ['x', -1], right: ['x', 1], up: ['y', -1], down: ['y', 1]}[dir] || [];
  if (!from || !axis) return null;
  const cross = axis === 'x' ? 'y' : 'x';
  let best = null, bestCost = Infinity;
  for (const [other, p] of Object.entries(positions)) {
    const along = (p[axis] - from[axis]) * sign;
    if (other === id || along <= 0) continue;
    const cost = along + 2 * Math.abs(p[cross] - from[cross]);
    if (cost < bestCost) { best = other; bestCost = cost; }
  }
  return best;
}

/** The box around a list of {x, y, w, h}, or null when the list is empty. */
export function boundsOf(rects) {
  if (!rects.length) return null;
  const x = Math.min(...rects.map(r => r.x)), y = Math.min(...rects.map(r => r.y));
  return {x, y, w: Math.max(...rects.map(r => r.x + r.w)) - x, h: Math.max(...rects.map(r => r.y + r.h)) - y};
}

/** A view showing all of `bounds` in a `size` {w, h} viewport: scaled down to fit (never past `min`, never
    above `max`), starting at the left, centred vertically when it fits and from the top when it does not. */
export function fitView(bounds, size, {pad = 20, min = ZOOM_MIN, max = 1} = {}) {
  const k = clamp(Math.min((size.w - 2 * pad) / bounds.w, (size.h - 2 * pad) / bounds.h), min, max);
  const spare = size.h - bounds.h * k;
  return {k, tx: Math.round(pad - bounds.x * k), ty: Math.round((spare > 2 * pad ? spare / 2 : pad) - bounds.y * k)};
}

/** Zoom to k keeping the screen point (cx, cy) on the same spot of the canvas. */
export function zoomAbout(view, k, cx, cy) {
  const next = clamp(k, ZOOM_MIN, ZOOM_MAX);
  return {k: next, tx: cx - (cx - view.tx) * next / view.k, ty: cy - (cy - view.ty) * next / view.k};
}

/** Stop the canvas from being panned away: at least `keep` pixels of `bounds` stay inside the viewport. */
export function clampView(view, bounds, size, keep = 48) {
  if (!bounds) return view;
  const limit = (t, start, length, room) =>
    clamp(t, keep - (start + length) * view.k, room - keep - start * view.k);
  return {k: view.k, tx: limit(view.tx, bounds.x, bounds.w, size.w), ty: limit(view.ty, bounds.y, bounds.h, size.h)};
}

/** The smallest pan that brings `rect` fully into the viewport (its start, when it is larger than the room). */
export function revealView(view, rect, size, margin = 16) {
  const shift = (t, start, length, room) => {
    const lo = t + start * view.k, hi = lo + length * view.k;
    if (lo < margin || hi - lo > room - 2 * margin) return t + margin - lo;
    return hi > room - margin ? t + room - margin - hi : t;
  };
  return {k: view.k, tx: shift(view.tx, rect.x, rect.w, size.w), ty: shift(view.ty, rect.y, rect.h, size.h)};
}
