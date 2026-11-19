// The graph of a pipeline (views/data/flow-layout.js): which nodes and links a table has, and where they go.
// Expected columns, rows and pixels are worked out by hand from the rule in the module's header.
import test from 'node:test';
import assert from 'node:assert/strict';
import { SIZE, chainOf, pipeline, place } from '../../../app/static/js/views/data/flow-layout.js';

const step = (id) => ({ id, op: 'sort', params: {} });
const file = { id: 't1', kind: 'source', inputs: [], steps: [step('a'), step('b'), step('c')] };

test('a file with three steps is one row: start, the steps, end, with a + on every link', () => {
  const graph = pipeline(file, [file]);
  assert.deepEqual(graph.nodes.map((n) => [n.id, n.type, n.col, n.row]),
    [['start', 'start', 0, 0], ['a', 'step', 1, 0], ['b', 'step', 2, 0], ['c', 'step', 3, 0], ['end', 'end', 4, 0]]);
  assert.deepEqual(graph.links.map((l) => [l.from, l.to, l.add]), [['start', 'a', 0], ['a', 'b', 1], ['b', 'c', 2], ['c', 'end', 'end']]);
  assert.deepEqual(chainOf(graph), ['start', 'a', 'b', 'c', 'end']);
});

test('a table with no steps still has a + between start and end', () => {
  const graph = pipeline({ id: 't', kind: 'source', inputs: [], steps: [] }, []);
  assert.deepEqual(graph.links.map((l) => [l.from, l.to, l.add]), [['start', 'end', 'end']]);
});

test('a join shows its two inputs coming together', () => {
  const join = { id: 'j', kind: 'join', inputs: ['t1', 't2'], steps: [step('x')] };
  const graph = pipeline(join, [file, { id: 't2', inputs: [], steps: [] }, join]);
  assert.deepEqual(graph.nodes.slice(0, 3).map((n) => [n.id, n.type, n.table || null, n.col, n.row]),
    [['in:0', 'input', 't1', 0, 0], ['in:1', 'input', 't2', 0, 1], ['start', 'start', null, 1, 0]]);
  assert.deepEqual(graph.links.slice(0, 2).map((l) => [l.from, l.to, l.slot, l.count, l.add]), [['in:0', 'start', 0, 2, null], ['in:1', 'start', 1, 2, null]]);
  const placed = place(graph);
  const [first, second] = placed.edges;
  // the first input enters 7 px above the port, the second 7 px below it: two lines into one node
  assert.equal(first.d, 'M 208,30 C 236,30 236,23 264,23');
  assert.equal(second.d, 'M 208,110 C 236,110 236,37 264,37');
});

test('a split shows two tables going apart from the step they read, and a table made from the whole table stands after the end', () => {
  const yes = { id: 'y', inputs: ['t1'], at: ['a'], steps: [] };
  const no = { id: 'n', inputs: ['t1'], at: ['a'], steps: [] };
  const whole = { id: 'w', inputs: ['t1'], steps: [] };
  const early = { id: 'e', inputs: ['t1'], at: ['start'], steps: [] };
  const graph = pipeline(file, [file, yes, no, whole, early]);
  const outs = graph.nodes.filter((n) => n.type === 'output').map((n) => [n.table, n.from, n.col, n.row]);
  // a is in column 1: its readers stand in column 2, rows 1 and 2; the start's reader in column 1, row 1
  assert.deepEqual(outs, [['y', 'a', 2, 1], ['n', 'a', 2, 2], ['w', 'end', 5, 0], ['e', 'start', 1, 1]]);
  assert.deepEqual(graph.links.filter((l) => l.to.startsWith('out:')).map((l) => [l.from, l.add]), [['a', null], ['a', null], ['end', null], ['start', null]]);
});

test('a table whose step is gone hangs from the end, and a table never reads itself in the graph', () => {
  const lost = { id: 'l', inputs: ['t1'], at: ['zzz'], steps: [] };
  const graph = pipeline(file, [file, lost, { ...file, inputs: ['t1'] }]);
  assert.deepEqual(graph.nodes.filter((n) => n.type === 'output').map((n) => [n.table, n.from]), [['l', 'end']]);
});

test('the node that is being added takes its place in the chain and its links have no +', () => {
  const graph = pipeline(file, [file], { draft: 1 });
  assert.deepEqual(chainOf(graph), ['start', 'a', 'new', 'b', 'c', 'end']);
  assert.deepEqual(graph.links.map((l) => [l.to, l.add]), [['a', 0], ['new', null], ['b', null], ['c', 2], ['end', 'end']]);
  assert.deepEqual(chainOf(pipeline(file, [file], { draft: 99 })), ['start', 'a', 'b', 'c', 'new', 'end']);
});

test('place: a grid of 208 x 60 nodes, 56 apart sideways and 20 apart downwards', () => {
  const yes = { id: 'y', inputs: ['t1'], at: ['a'], steps: [] };
  const placed = place(pipeline(file, [file, yes]));
  const at = Object.fromEntries(placed.nodes.map((n) => [n.id, [n.x, n.y]]));
  assert.deepEqual(at.start, [0, 0]);
  assert.deepEqual(at.a, [264, 0]);
  assert.deepEqual(at.end, [4 * 264, 0]);
  assert.deepEqual(at['out:y:0'], [2 * 264, 80]);
  assert.deepEqual(placed.bounds, { x: 0, y: 0, w: 4 * 264 + 208, h: 140 });
  const link = placed.edges.find((e) => e.key === 'chain:a');
  assert.equal(link.d, 'M 208,30 H 264');
  assert.deepEqual(link.at, { x: 236, y: 30 });   // the + sits in the middle of the link
  assert.equal(placed.edges.find((e) => e.key === 'out:y:0').at, null);
  assert.deepEqual(placed.positions.b, { x: 528, y: 0 });
  assert.equal(SIZE.w, 208);
});

test('place: with sizes of their own a column is as wide as its widest node and links keep one height', () => {
  const graph = pipeline(file, [file]);
  const placed = place(graph, { w: 300, h: 100, gapX: 40, gapY: 10, port: 20, sizeOf: (n) => (n.id === 'a' ? { w: 500, h: 240 } : null) });
  const at = Object.fromEntries(placed.nodes.map((n) => [n.id, [n.x, n.y, n.w, n.h]]));
  assert.deepEqual(at.a, [340, 0, 500, 240]);
  assert.deepEqual(at.b, [340 + 540, 0, 300, 100]);
  assert.equal(placed.edges[1].d, 'M 840,20 H 880');
});

test('200 steps are laid out in well under a frame', () => {
  const many = { id: 't', kind: 'source', inputs: [], steps: Array.from({ length: 200 }, (_, i) => step(`s${i}`)) };
  const began = performance.now();
  for (let i = 0; i < 20; i++) place(pipeline(many, [many]));
  const each = (performance.now() - began) / 20;
  assert.equal(place(pipeline(many, [many])).nodes.length, 202);
  assert.ok(each < 8, `${each.toFixed(2)} ms per layout`);
});

test('flowRows: the count leaving each step; off passes the rows on; nothing after the step that fails', async () => {
  const { flowRows } = await import('../../../app/static/js/views/data/flow-layout.js');
  const table = { rows: 40, steps: [{ id: 'a', op: 'filter' }, { id: 'b', op: 'filter', enabled: false }, { id: 'v', op: 'view' }, { id: 'c', op: 'sort' }] };
  const effects = { effects: { a: { rows_before: 100, rows_after: 60 }, b: { rows_before: 60, rows_after: 10 }, c: { rows_before: 60, rows_after: 60 } } };
  assert.deepEqual(flowRows(table, effects), { start: 100, after: { a: 60, b: 60, v: null, c: 60 }, dim: [] });
  const broken = { ...table, error: { step_id: 'b', message: 'no' }, skipped_steps: ['v', 'c'] };
  assert.deepEqual(flowRows(broken, effects), { start: 100, after: { a: 60, b: null, v: null, c: null }, dim: ['v', 'c'] });
  assert.deepEqual(flowRows({ rows: 7, steps: [] }, null), { start: 7, after: {}, dim: [] });
  assert.deepEqual(flowRows(table, null).start, null);
});
