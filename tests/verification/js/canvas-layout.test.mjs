// Behaviour of app/static/js/canvas-layout.js against SPEC 11.6.
// Run: .venv/lib/python3.12/site-packages/playwright/driver/node --test tests/verification/js/canvas-layout.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  CARD_W, CARD_H, COL, ROW, ORIGIN,
  layout, edgesOf, edgePath, ghostLayout, ancestorsOf, descendantsOf, lineageOf, blockerOf,
  nearestInDirection, boundsOf, fitView, zoomAbout, clampView, revealView,
} from '../../../app/static/js/canvas-layout.js';

const node = (id, inputs = [], pos = null, extra = {}) => ({id, name: id, inputs, pos, ...extra});
const at = (rank, row) => ({x: ORIGIN + rank * COL, y: ORIGIN + row * ROW});
const overlap = (p, q) => Math.abs(p.x - q.x) < CARD_W && Math.abs(p.y - q.y) < CARD_H;
const pairs = list => list.flatMap((a, i) => list.slice(i + 1).map(b => [a, b]));
const rankOf = p => (p.x - ORIGIN) / COL;
const rowOf = p => (p.y - ORIGIN) / ROW;

/** The star most cases look like: one big table joined with one small table after another. */
const star = () => [
  node('fact'), node('dim1'), node('dim2'), node('dim3'),
  node('j1', ['fact', 'dim1']), node('j2', ['j1', 'dim2']), node('j3', ['j2', 'dim3']),
];

/** A repeatable 40-table case: 12 files, then joins, stacks and summaries built from earlier tables. */
function forty() {
  let seed = 7;
  const pick = n => Math.floor((seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648 * n);
  const nodes = Array.from({length: 12}, (_, i) => node(`n${i + 1}`));
  while (nodes.length < 40) {
    const from = () => nodes[pick(nodes.length)].id;
    const count = [1, 2, 2, 3][pick(4)];
    const inputs = [...new Set(Array.from({length: count}, from))];
    nodes.push(node(`n${nodes.length + 1}`, inputs));
  }
  return nodes;
}

test('a chain runs left to right on one row', () => {
  const pos = layout([node('a'), node('b', ['a']), node('c', ['b'])]);
  assert.deepEqual(pos, {a: {x: 40, y: 40}, b: {x: 304, y: 40}, c: {x: 568, y: 40}});
});

test('a diamond puts the two middle tables in one rank and the result after them', () => {
  const pos = layout([node('a'), node('b', ['a']), node('c', ['a']), node('d', ['b', 'c'])]);
  assert.deepEqual(pos, {a: at(0, 0), b: at(1, 0), c: at(1, 1), d: at(2, 0)});
});

test('rank is one more than the highest rank among the inputs', () => {
  const pos = layout([node('a'), node('b', ['a']), node('c', ['b']), node('d', ['a', 'c'])]);
  assert.equal(rankOf(pos.d), 3);
});

test('a join puts its first input above its second, whatever order the files arrived in', () => {
  const pos = layout([node('right'), node('left'), node('j', ['left', 'right'])]);
  assert.deepEqual(pos, {left: at(0, 0), right: at(0, 1), j: at(1, 0)});
});

test('the two inputs of a join dock at one third and two thirds of the card height', () => {
  const nodes = [node('l'), node('r'), node('j', ['l', 'r'])];
  const pos = layout(nodes);
  const [first, second] = edgesOf(nodes, pos);
  assert.deepEqual([first.from, first.slot, first.count, second.from, second.slot], ['l', 0, 2, 'r', 1]);
  assert.ok(edgePath(pos.l, pos.j, 0, 2).endsWith(`304,${Math.round((40 + CARD_H / 3) * 100) / 100}`));
  assert.ok(edgePath(pos.r, pos.j, 1, 2).endsWith(`304,${Math.round((40 + CARD_H * 2 / 3) * 100) / 100}`));
});

test('a stack of three tables keeps their order and docks them at quarters', () => {
  const nodes = [node('q1'), node('q2'), node('q3'), node('all', ['q1', 'q2', 'q3'])];
  const pos = layout(nodes);
  assert.deepEqual(pos, {q1: at(0, 0), q2: at(0, 1), q3: at(0, 2), all: at(1, 0)});
  const docks = edgesOf(nodes, pos).map(e => edgePath(pos[e.from], pos[e.to], e.slot, e.count).split(',').pop());
  assert.deepEqual(docks.map(Number), [54, 68, 82]);
});

test('tables with nothing between them stay in one column in the order given', () => {
  const pos = layout(['shipments', 'carriers', 'lanes', 'dc_daily'].map(id => node(id)));
  assert.deepEqual(pos, {shipments: at(0, 0), carriers: at(0, 1), lanes: at(0, 2), dc_daily: at(0, 3)});
});

test('an edge that skips a rank gets a free row there, so it never runs behind a card', () => {
  const nodes = star();
  const pos = layout(nodes);
  assert.deepEqual([pos.j1, pos.j2, pos.j3], [at(1, 0), at(2, 0), at(3, 0)]);
  const long = edgesOf(nodes, pos).find(e => e.from === 'dim3');
  assert.equal(long.via.length, 2);
  const cards = Object.values(pos);
  for (const lane of long.via) {
    assert.ok(!cards.some(p => p.x === lane.x && p.y === lane.y - CARD_H / 2), 'no card sits in the lane');
  }
  const d = edgePath(pos.dim3, pos.j3, long.slot, long.count, long.via);
  assert.equal((d.match(/ H /g) || []).length, 2);
  assert.equal((d.match(/ C /g) || []).length, 3);
});

test('40 tables: every card on the grid, none overlapping, lanes clear of cards and of each other', () => {
  const nodes = forty();
  const pos = layout(nodes);
  assert.equal(Object.keys(pos).length, 40);
  for (const p of Object.values(pos)) {
    assert.ok(Number.isInteger(rankOf(p)) && Number.isInteger(rowOf(p)), 'on the grid');
  }
  for (const [p, q] of pairs(Object.values(pos))) assert.ok(!overlap(p, q));
  const cells = new Set(Object.values(pos).map(p => `${p.x}:${p.y}`));
  for (const lane of edgesOf(nodes, pos).flatMap(e => e.via)) {
    const cell = `${lane.x}:${lane.y - CARD_H / 2}`;
    assert.ok(!cells.has(cell), 'a lane never shares a slot');
    cells.add(cell);
  }
});

test('every table sits to the right of the tables it reads', () => {
  const nodes = forty();
  const pos = layout(nodes);
  for (const n of nodes) for (const input of n.inputs) assert.ok(pos[input].x < pos[n.id].x);
});

test('the same case always gives the same picture and the nodes are left untouched', () => {
  const nodes = forty();
  const before = JSON.stringify(nodes);
  assert.deepEqual(layout(nodes), layout(forty()));
  assert.deepEqual(edgesOf(nodes), edgesOf(forty()));
  assert.equal(JSON.stringify(nodes), before);
});

test('a saved position wins and tables that read nothing moved keep their slot', () => {
  const nodes = [node('a'), node('b', [], {x: 500, y: 333}), node('c', ['a'])];
  assert.deepEqual(layout(nodes), {a: at(0, 0), b: {x: 500, y: 333}, c: at(1, 0)});
});

test('a table built from a moved table lands to its right: max(input x) + 264, mean(input y)', () => {
  const nodes = [node('a', [], {x: 700, y: 400}), node('b', [], {x: 900, y: 600}), node('j', ['a', 'b'])];
  assert.deepEqual(layout(nodes).j, {x: 900 + COL, y: 500});
});

test('a landing table is pushed down a row at a time until it is free', () => {
  const nodes = [
    node('a', [], {x: 700, y: 400}),
    node('taken', [], {x: 700 + COL, y: 400}), node('also_taken', [], {x: 700 + COL + 20, y: 480}),
    node('b', ['a']),
  ];
  assert.deepEqual(layout(nodes).b, {x: 700 + COL, y: 400 + 2 * ROW});
});

test('tables further down follow a moved table, keeping their order', () => {
  const nodes = [node('a', [], {x: 40, y: 300}), node('b', ['a']), node('c', ['a']), node('d', ['b'])];
  const pos = layout(nodes);
  assert.deepEqual(pos, {a: {x: 40, y: 300}, b: {x: 304, y: 300}, c: {x: 304, y: 380}, d: {x: 568, y: 300}});
});

test('a table that reads nothing moved keeps its slot, even when a card is dropped next to it', () => {
  const nodes = [node('a'), node('b'), node('c', [], {x: 48, y: 44}), node('d', ['b'])];
  assert.deepEqual(layout(nodes), {a: at(0, 0), b: at(0, 1), c: {x: 48, y: 44}, d: at(1, 0)});
});

test('a landing table keeps clear of tables that are still on the grid', () => {
  const nodes = [node('a', [], {x: 40, y: 124}), node('b'), node('c', ['b']), node('d', ['a'])];
  const pos = layout(nodes);
  assert.deepEqual(pos.c, at(1, 1));                      // reads b, which never moved
  assert.deepEqual(pos.d, {x: 304, y: 124 + ROW});         // would land on c, so one row further down
});

test('Tidy (every position cleared) gives the grid back', () => {
  const moved = [node('a', [], {x: 9, y: 9}), node('b', ['a'], {x: 1, y: 700})];
  const tidy = moved.map(n => ({...n, pos: null}));
  assert.deepEqual(layout(tidy), {a: at(0, 0), b: at(1, 0)});
});

test('a long edge goes straight once one of its ends has been moved', () => {
  const nodes = star().map(n => (n.id === 'dim3' ? {...n, pos: {x: 40, y: 600}} : n));
  const long = edgesOf(nodes, layout(nodes)).find(e => e.from === 'dim3');
  assert.deepEqual(long.via, []);
});

test('edgePath is the curve of the spec, with d = max(40, half the distance)', () => {
  assert.equal(edgePath({x: 40, y: 40}, {x: 304, y: 40}), 'M 224,68 C 264,68 264,68 304,68');
  assert.equal(edgePath({x: 40, y: 40}, {x: 832, y: 200}), 'M 224,68 C 528,68 528,228 832,228');
  assert.equal(edgePath({x: 40, y: 40}, {x: 240, y: 200}), 'M 224,68 C 264,68 200,228 240,228');
});

test('edgePath crosses a lane with a straight run', () => {
  const d = edgePath({x: 40, y: 200}, {x: 568, y: 40}, 1, 2, [{x: 304, y: 148}]);
  assert.equal(d, 'M 224,228 C 264,228 264,148 304,148 H 488 C 528,148 528,77.33 568,77.33');
});

test('ancestors and descendants follow the inputs both ways', () => {
  const nodes = star();
  assert.deepEqual([...ancestorsOf(nodes, 'j2')].sort(), ['dim1', 'dim2', 'fact', 'j1']);
  assert.deepEqual([...ancestorsOf(nodes, 'fact')], []);
  assert.deepEqual([...descendantsOf(nodes, 'dim2')].sort(), ['j2', 'j3']);
  assert.deepEqual([...descendantsOf(nodes, 'j3')], []);
  assert.deepEqual([...ancestorsOf(nodes, 'nope')], []);
});

test('the lineage runs back along first inputs and forward towards the starred table', () => {
  const nodes = [
    node('shipments'), node('carriers'), node('shipments_carriers', ['shipments', 'carriers']),
    node('by_carrier', ['shipments_carriers']), node('by_lane', ['shipments_carriers']),
  ];
  assert.deepEqual(lineageOf(nodes, 'by_lane'), ['shipments', 'shipments_carriers', 'by_lane']);
  assert.deepEqual(lineageOf(nodes, 'shipments'), ['shipments', 'shipments_carriers', 'by_carrier']);
  assert.deepEqual(lineageOf(nodes, 'shipments', 'by_lane'), ['shipments', 'shipments_carriers', 'by_lane']);
  assert.deepEqual(lineageOf(nodes, 'carriers'), ['carriers', 'shipments_carriers', 'by_carrier']);
  assert.deepEqual(lineageOf(nodes, 'gone'), []);
});

test('a waiting table names the table that holds it up', () => {
  const nodes = [
    node('a', [], null, {status: 'ok'}), node('broken', ['a'], null, {status: 'error'}),
    node('wait1', ['a', 'broken'], null, {status: 'blocked'}), node('wait2', ['wait1'], null, {status: 'blocked'}),
  ];
  assert.equal(blockerOf(nodes, 'wait1'), 'broken');
  assert.equal(blockerOf(nodes, 'wait2'), 'broken');
  assert.equal(blockerOf(nodes, 'a'), null);
});

test('arrow keys go to the nearest card in that direction', () => {
  const pos = {a: at(0, 0), b: at(0, 1), c: at(0, 2), j: at(1, 0), k: at(2, 1)};
  assert.equal(nearestInDirection(pos, 'a', 'down'), 'b');
  assert.equal(nearestInDirection(pos, 'c', 'up'), 'b');
  assert.equal(nearestInDirection(pos, 'a', 'right'), 'j');
  assert.equal(nearestInDirection(pos, 'j', 'left'), 'a');
  assert.equal(nearestInDirection(pos, 'j', 'right'), 'k');
  assert.equal(nearestInDirection(pos, 'c', 'right'), 'j');
  assert.equal(nearestInDirection(pos, 'a', 'up'), null);
  assert.equal(nearestInDirection(pos, 'a', 'left'), null);
  assert.equal(nearestInDirection(pos, 'missing', 'down'), null);
});

test('every card can be reached with the arrow keys in the 40-table case', () => {
  const pos = layout(forty());
  const seen = new Set(['n1']), queue = ['n1'];
  while (queue.length) {
    const id = queue.pop();
    for (const dir of ['left', 'right', 'up', 'down']) {
      const next = nearestInDirection(pos, id, dir);
      if (next && !seen.has(next)) { seen.add(next); queue.push(next); }
    }
  }
  assert.equal(seen.size, 40);
});

const clearOf = (box, positions) => Object.values(positions).every(p =>
  box.x >= p.x + CARD_W || p.x >= box.x + box.w || box.y >= p.y + CARD_H || p.y >= box.y + box.h);

test('a suggested join inside one column: the label sits on the row of the second table, one rank over', () => {
  const [g] = ghostLayout([{from: 'a', to: 'b', w: 200, h: 18}], {a: at(0, 0), b: at(0, 2)});
  assert.deepEqual({x: g.x, y: g.y, w: g.w, h: g.h, centred: g.centred}, {x: 304, y: 219, w: 200, h: 18, centred: false});
  assert.equal(g.d, 'M 224,68 C 264,68 264,228 304,228');
});

test('a label gives way to a card: it moves half a row towards the first table and the curve follows', () => {
  const positions = {a: at(0, 0), b: at(0, 2), taken: at(1, 2)};
  const [g] = ghostLayout([{from: 'a', to: 'b', w: 200, h: 18}], positions);
  assert.equal(g.y, 179);
  assert.ok(clearOf(g, positions));
  assert.ok(g.d.endsWith('304,188'));
});

test('two suggestions for the same table never share a spot', () => {
  const positions = {a: at(0, 0), b: at(0, 1), c: at(0, 2)};
  const [first, second] = ghostLayout([{from: 'a', to: 'c', w: 200, h: 18}, {from: 'b', to: 'c', w: 200, h: 18}], positions);
  assert.equal(first.y, 219);
  assert.ok(Math.abs(first.y - second.y) >= 18);
});

test('a suggested join between columns is one curve into the lower left of the right card, the label clear of cards', () => {
  const positions = {shipments: at(0, 0), carriers: at(0, 1), lanes: at(0, 2), joined: at(1, 0), returns_all: at(1, 2)};
  const [g] = ghostLayout([{from: 'returns_all', to: 'carriers', w: 240, h: 18}], positions);
  assert.equal(g.d, 'M 224,148 C 264,148 264,246 304,246');
  assert.equal(g.centred, true);
  assert.ok(clearOf(g, positions), 'the label found the free band between the rows');
  assert.ok(g.y > 176 && g.y + g.h < 200);
});

test('a label with nowhere free to go still gets a place on its curve', () => {
  const positions = {a: at(0, 0), b: {x: 304, y: 40}, wall: {x: 180, y: 0}, wall2: {x: 180, y: 60}};
  const [g] = ghostLayout([{from: 'a', to: 'b', w: 240, h: 18}], positions);
  assert.ok(Number.isFinite(g.x) && Number.isFinite(g.y));
});

test('fit shows everything, never zooms past 100 %, and starts at the left', () => {
  const bounds = boundsOf(Object.values(layout(star())).map(p => ({...p, w: CARD_W, h: CARD_H})));
  assert.deepEqual(bounds, {x: 40, y: 40, w: 3 * COL + CARD_W, h: 3 * ROW + CARD_H});
  const roomy = fitView(bounds, {w: 2000, h: 1000});
  assert.equal(roomy.k, 1);
  assert.equal(roomy.tx + bounds.x * roomy.k, 20);
  assert.equal(roomy.ty + (bounds.y + bounds.h / 2) * roomy.k, 500);
  const tight = fitView(bounds, {w: 1100, h: 204});
  assert.ok(tight.k < 1 && tight.k >= 0.3);
  assert.ok(tight.ty + bounds.y * tight.k >= 19 && tight.ty + (bounds.y + bounds.h) * tight.k <= 204 - 19);
  const floor = fitView(bounds, {w: 1100, h: 204}, {min: 0.75});
  assert.equal(floor.k, 0.75);
  assert.equal(floor.ty + bounds.y * floor.k, 20);
  assert.equal(boundsOf([]), null);
});

test('zooming keeps the point under the cursor still and stays within 30 % to 200 %', () => {
  const view = {tx: 30, ty: -10, k: 1};
  const world = {x: (400 - view.tx) / view.k, y: (120 - view.ty) / view.k};
  const zoomed = zoomAbout(view, 1.6, 400, 120);
  assert.equal(zoomed.k, 1.6);
  assert.ok(Math.abs(zoomed.tx + world.x * zoomed.k - 400) < 1e-9);
  assert.ok(Math.abs(zoomed.ty + world.y * zoomed.k - 120) < 1e-9);
  assert.equal(zoomAbout(view, 9, 0, 0).k, 2);
  assert.equal(zoomAbout(view, 0.01, 0, 0).k, 0.3);
});

test('the canvas cannot be panned out of sight', () => {
  const bounds = {x: 40, y: 40, w: 400, h: 200}, size = {w: 800, h: 200};
  const far = clampView({tx: -5000, ty: 5000, k: 1}, bounds, size);
  assert.equal(far.tx + (bounds.x + bounds.w) * far.k, 48);
  assert.equal(far.ty + bounds.y * far.k, size.h - 48);
  const fine = {tx: 10, ty: 10, k: 1};
  assert.deepEqual(clampView(fine, bounds, size), fine);
});

test('revealing a card pans just enough to show it', () => {
  const size = {w: 800, h: 200}, view = {tx: 0, ty: 0, k: 1};
  const card = p => ({...p, w: CARD_W, h: CARD_H});
  assert.deepEqual(revealView(view, card({x: 40, y: 40}), size), view);
  assert.deepEqual(revealView(view, card({x: 40, y: 280}), size), {k: 1, tx: 0, ty: 200 - 16 - 336});
  assert.deepEqual(revealView(view, card({x: 900, y: 40}), size), {k: 1, tx: 800 - 16 - 1084, ty: 0});
  assert.deepEqual(revealView({tx: -300, ty: 0, k: 1}, card({x: 40, y: 40}), size), {k: 1, tx: 16 - 40, ty: 0});
});

test('odd graphs do not break the layout: missing inputs, a loop, a table joined with itself, nothing at all', () => {
  assert.deepEqual(layout([]), {});
  assert.deepEqual(edgesOf([]), []);
  assert.deepEqual(layout([node('a', ['ghost'])]), {a: at(0, 0)});
  const loop = layout([node('a', ['b']), node('b', ['a'])]);
  assert.equal(Object.keys(loop).length, 2);
  assert.ok(!overlap(loop.a, loop.b));
  const self = [node('a'), node('twice', ['a', 'a'])];
  assert.deepEqual(layout(self), {a: at(0, 0), twice: at(1, 0)});
  assert.deepEqual(edgesOf(self).map(e => e.key), ['twice#0', 'twice#1']);
});
