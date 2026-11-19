// Free positions (views/data/arrange-logic.js, agent drag, SPEC 39): the places the person gave merged with the automatic
// layout of flow-layout.js place() (Horizontal). Every expected place, path and bound is worked out by hand from the rules
// in the modules' heads: Flow nodes 208 x 60, 56 px between columns, 20 between rows, a link leaves the right side and
// enters the left 30 px under the top, bend = max(24, half the distance across); the grid is 8 px; a new node keeps
// 8 px from every other.
import test from 'node:test';
import assert from 'node:assert/strict';
import { pipeline, place } from '../../../app/static/js/views/data/flow-layout.js';
import { GRID, arrange, hasPlaces, moveBy, overlaps, placeKey, pointOn, snap, snapshot } from '../../../app/static/js/views/data/arrange-logic.js';

const step = (id) => ({ id, op: 'sort', params: {} });
const table = (ids, extra = {}) => ({ id: 't', kind: 'source', inputs: [], steps: ids.map(step), ...extra });
const geoOf = (t, tables = [t]) => place(pipeline(t, tables));
const at = (geo) => Object.fromEntries(geo.nodes.map((n) => [n.id, [n.x, n.y]]));
const noOverlap = (geo) => {
  for (const a of geo.nodes) for (const b of geo.nodes) if (a !== b) assert.ok(!overlaps(a, b), `${a.id} over ${b.id}`);
};

test('the grid: 8 px, halves go up', () => {
  assert.equal(GRID, 8);
  assert.deepEqual([snap(0), snap(3), snap(4), snap(12), snap(-3), snap(-5), snap(277)], [0, 0, 8, 16, -0, -8, 280]);
});

test('nothing saved is the automatic layout itself (Auto arrange)', () => {
  const geo = geoOf(table(['a', 'b']));
  assert.equal(arrange(geo, null), geo);
  assert.equal(arrange(geo, {}), geo);
  assert.equal(hasPlaces({}), false);
  assert.equal(hasPlaces({ a: { x: 0, y: 0 } }), true);
  assert.deepEqual(at(geo), { start: [0, 0], a: [264, 0], b: [528, 0], end: [792, 0] });
});

test('saved places win, the links and "+" follow them, the bounds cover them', () => {
  const geo = geoOf(table(['a', 'b']));
  const placed = arrange(geo, { start: { x: 0, y: 0 }, a: { x: 264, y: 160 }, b: { x: -320, y: 400 }, end: { x: 792, y: 0 } });
  assert.deepEqual(at(placed), { start: [0, 0], a: [264, 160], b: [-320, 400], end: [792, 0] });
  const edge = (key) => placed.edges.find((e) => e.key === key);
  // start -> a: from (208, 30) to (264, 190); half across 28 > 24
  assert.equal(edge('chain:a').d, 'M 208,30 C 236,30 236,190 264,190');
  assert.deepEqual(edge('chain:a').at, { x: 236, y: 110 });
  // a -> b goes back left: from (472, 190) to (-320, 430); bend 396
  assert.equal(edge('chain:b').d, 'M 472,190 C 868,190 -716,430 -320,430');
  assert.deepEqual(edge('chain:b').at, { x: 76, y: 310 });
  // b -> end: from (-112, 430) to (792, 30); bend 452
  assert.equal(edge('chain:end').d, 'M -112,430 C 340,430 340,30 792,30');
  // Fit covers the moved nodes: from x -320 to 1000, y 0 to 460
  assert.deepEqual(placed.bounds, { x: -320, y: 0, w: 1320, h: 460 });
  assert.deepEqual(placed.positions.b, { x: -320, y: 400 });
});

test('a node added between moved ones stands between them when there is room, else next to them on a free spot', () => {
  // the person spread the four nodes out; a step c is added between a and b
  const spread = { start: { x: 0, y: 0 }, a: { x: 400, y: 0 }, b: { x: 1000, y: 0 }, end: { x: 1400, y: 0 } };
  const roomy = arrange(geoOf(table(['a', 'c', 'b'])), spread);
  // between: (400 + 208 + 1000) / 2 - 104 = 700, on the grid 704: 96 px from a, 88 from b
  assert.deepEqual(at(roomy).c, [704, 0]);
  noOverlap(roomy);
  // a and b close together: (608 + 800) / 2 - 104 = 600 is over a; right of a (664) is over b; left of b (536) is over a;
  // the automatic place (528) is over a: the first try, one row (80 px) down
  const tight = arrange(geoOf(table(['a', 'c', 'b'])), { ...spread, b: { x: 800, y: 0 }, end: { x: 1200, y: 0 } });
  assert.deepEqual(at(tight).c, [600, 80]);
  noOverlap(tight);
  // the chain links run through c
  assert.deepEqual(tight.edges.filter((e) => e.add !== null).map((e) => [e.from, e.to]), [['start', 'a'], ['a', 'c'], ['c', 'b'], ['b', 'end']]);
  // a node added after the last step stands between it and End: x (528 + 208 + 1600) / 2 - 104 = 1064, y (240 + 0) / 2
  const after = arrange(geoOf(table(['a', 'b', 'd'])), { start: { x: 0, y: 0 }, a: { x: 264, y: 240 }, b: { x: 528, y: 240 }, end: { x: 1600, y: 0 } });
  assert.deepEqual(at(after).d, [1064, 120]);
  noOverlap(after);
  // End moved under b: between them is (528, 320), 20 px under b and 20 above End
  const under = arrange(geoOf(table(['a', 'b', 'd'])), { start: { x: 0, y: 0 }, a: { x: 264, y: 240 }, b: { x: 528, y: 240 }, end: { x: 528, y: 400 } });
  assert.deepEqual(at(under).d, [528, 320]);
  noOverlap(under);
  // End right against b: no room between them; right of b where the automatic layout puts it from b (264 px on) is
  // over End too; left of End likewise over b; so the first place (between, 640) a row down, then up: 640, 80
  const against = arrange(geoOf(table(['a', 'b', 'd'])), { start: { x: 0, y: 0 }, a: { x: 0, y: 160 }, b: { x: 528, y: 0 }, end: { x: 752, y: 0 } });
  noOverlap(against);
  assert.deepEqual(at(against).d, [640, 80]);
});

test('a deleted node leaves its place unused and nothing moves', () => {
  const saved = { start: { x: 0, y: 0 }, a: { x: 400, y: 0 }, x: { x: 640, y: 160 }, b: { x: 1000, y: 0 }, end: { x: 1400, y: 0 } };
  const placed = arrange(geoOf(table(['a', 'b'])), saved);
  assert.deepEqual(at(placed), { start: [0, 0], a: [400, 0], b: [1000, 0], end: [1400, 0] });
  assert.deepEqual(placed.edges.find((e) => e.key === 'chain:b').d, 'M 608,30 H 1000');
});

test('the tables read and made keep their places under keys that stay when other tables go', () => {
  const t = { id: 'j', kind: 'join', inputs: ['p', 'q'], steps: [step('a')] };
  const tables = [t, { id: 'y', inputs: ['j'], at: ['a'] }, { id: 'w', inputs: ['j'] }];
  const geo = geoOf(t, tables);
  const keys = geo.nodes.map((n) => placeKey(n, geo.nodes));
  assert.deepEqual(keys, ['in:0', 'in:1', 'start', 'a', 'end', 'out:y:0', 'out:w:0']);
  assert.deepEqual(geo.nodes.map((n) => n.id).slice(5), ['out:y:0', 'out:w:1']);   // the graph's own ids count across tables
  const saved = snapshot(geo);
  saved['out:w:0'] = { x: 1200, y: 400 };
  // y is deleted: w's node id becomes out:w:0 in the graph, its place is found all the same
  const without = geoOf(t, [t, tables[2]]);
  const placed = arrange(without, saved);
  assert.deepEqual(placed.nodes.find((n) => n.table === 'w').x, 1200);
  assert.deepEqual(placed.nodes.find((n) => n.table === 'w').y, 400);
});

test('snapshot keeps every node on the grid; moveBy moves the picked ones together, each on the grid', () => {
  const geo = geoOf(table(['a', 'b']));
  assert.deepEqual(snapshot(geo), { start: { x: 0, y: 0 }, a: { x: 264, y: 0 }, b: { x: 528, y: 0 }, end: { x: 792, y: 0 } });
  // Map's cells are 480 wide, 28 between rows: a place off the grid snaps
  const odd = { ...geo, nodes: geo.nodes.map((n) => (n.id === 'end' ? { ...n, x: 795, y: 3 } : n)) };
  assert.deepEqual(snapshot(odd).end, { x: 792, y: 0 });
  const moved = moveBy(geo, ['a', 'b'], 13, 21);
  assert.deepEqual(moved, { start: { x: 0, y: 0 }, a: { x: 280, y: 24 }, b: { x: 544, y: 24 }, end: { x: 792, y: 0 } });
  // a node being added has no place of its own
  const drafting = place(pipeline(table(['a']), [], { draft: 1 }));
  assert.equal('new' in snapshot(drafting), false);
});

test('Map: other sizes and port, the same rules', () => {
  const graph = pipeline(table(['a']));
  const sizes = { start: { w: 480, h: 200 }, a: { w: 480, h: 120 }, end: { w: 168, h: 60 } };
  const geo = place(graph, { w: 480, h: 60, gapX: 56, gapY: 28, port: 19, sizeOf: (n) => sizes[n.id] });
  const placed = arrange(geo, { start: { x: 0, y: 0 }, a: { x: 0, y: 256 }, end: { x: 600, y: 256 } }, { port: 19, gapX: 56, gapY: 28 });
  // start -> a: from (480, 19) to (0, 275): bend 240
  assert.equal(placed.edges.find((e) => e.key === 'chain:a').d, 'M 480,19 C 720,19 -240,275 0,275');
  assert.deepEqual(placed.bounds, { x: 0, y: 0, w: 768, h: 376 });
});

test('200 nodes: half of them placed by hand, the other half added since, none over another, quickly', () => {
  const ids = Array.from({ length: 198 }, (_, i) => `s${i}`);
  const geo = geoOf(table(ids));
  const saved = {};
  // the first 100 placed in a zigzag of rows, 4 rows of 25
  geo.nodes.slice(0, 100).forEach((n, i) => { saved[n.id] = { x: (i % 25) * 272, y: Math.floor(i / 25) * 96 }; });
  const began = process.hrtime.bigint();
  const placed = arrange(geo, saved);
  const ms = Number(process.hrtime.bigint() - began) / 1e6;
  assert.equal(placed.nodes.length, 200);
  noOverlap(placed);
  assert.ok(placed.nodes.every((n) => n.x % 8 === 0 && n.y % 8 === 0));
  assert.ok(ms < 1000, `${ms} ms`);
  assert.equal(placed.edges.filter((e) => e.add !== null).length, 199);
});

test('a "+" whose middle of the link falls on a node moves along its link off every node', () => {
  // start -> a runs straight from (208, 30) to (600, 30); b was put over its middle (404, 30), at 300..508
  const placed = arrange(geoOf(table(['a', 'b'])), { start: { x: 0, y: 0 }, a: { x: 600, y: 0 }, b: { x: 300, y: 0 }, end: { x: 900, y: 0 } });
  const edge = placed.edges.find((e) => e.key === 'chain:a');
  assert.equal(edge.d, 'M 208,30 H 600');
  // t 0.5, 0.42, 0.58, 0.34, 0.66, 0.26, 0.74 all fall within 12 px of b; t 0.18: x = 208 + 392 * 0.18 = 278.56, clear
  assert.deepEqual(edge.at, { x: 278.56, y: 30 });
  assert.deepEqual(pointOn('M 0,0 C 10,0 10,10 20,10', 0.5), { x: 10, y: 5 });
});
