// The two layouts of a pipeline (views/data/flow-layout.js place({dir}), pipeline({chips}); layout-logic.js; graph.js
// leadOf): Horizontal places the graph left to right, Vertical top to bottom (Flow's column of cards, Map's column of
// cells). Every expected position, path and bound below is worked out by hand from the rules in the modules' heads:
// nodes 208 x 60 unless said, 56 px between lanes (gapX), 20 px between ranks (gapY), inputs spread 14 px apart.
import test from 'node:test';
import assert from 'node:assert/strict';
import { chainOf, pipeline, place } from '../../../app/static/js/views/data/flow-layout.js';
import { firstShow, leadOf } from '../../../app/static/js/views/data/graph.js';
import { CARD, CHIP_ROW, COLUMN, PAD, VIEW, cardHeight, chipsHeight, columnWidth, viewHeight } from '../../../app/static/js/views/data/layout-logic.js';

const step = (id, extra = {}) => ({ id, op: 'sort', params: {}, ...extra });
const view = (id, params = {}, extra = {}) => ({ id, op: 'view', params: { type: 'histogram', ...params }, ...extra });

// a join of t1 and t2 with steps a, b; y and n split at a, e reads the start, w the whole table
const joined = { id: 'j', kind: 'join', inputs: ['t1', 't2'], steps: [step('a'), step('b')] };
const around = [
  { id: 't1', inputs: [], steps: [] }, { id: 't2', inputs: [], steps: [] }, joined,
  { id: 'y', inputs: ['j'], at: ['a'], steps: [] }, { id: 'n', inputs: ['j'], at: ['a'], steps: [] },
  { id: 'w', inputs: ['j'], steps: [] }, { id: 'e', inputs: ['j'], at: ['start'], steps: [] },
];

test('chips: the Vertical layout has the chain only; the tables read and made are lists on their chain node', () => {
  const graph = pipeline(joined, around, { chips: true });
  assert.deepEqual(graph.nodes.map((n) => [n.id, n.type, n.col, n.row]),
    [['start', 'start', 0, 0], ['a', 'step', 1, 0], ['b', 'step', 2, 0], ['end', 'end', 3, 0]]);
  const [start, a, b, end] = graph.nodes;
  assert.deepEqual(start.inputs, [{ id: 'in:0', table: 't1', slot: 0 }, { id: 'in:1', table: 't2', slot: 1 }]);
  // the counter of made tables runs over the whole list: y 0, n 1, w 2, e 3
  assert.deepEqual(a.outputs, [{ id: 'out:y:0', table: 'y', from: 'a' }, { id: 'out:n:1', table: 'n', from: 'a' }]);
  assert.equal(b.outputs, undefined);
  assert.deepEqual(end.outputs, [{ id: 'out:w:2', table: 'w', from: 'end' }]);
  assert.deepEqual(start.outputs, [{ id: 'out:e:3', table: 'e', from: 'start' }]);
  assert.deepEqual(graph.links.map((l) => [l.key, l.from, l.to, l.add]),
    [['chain:a', 'start', 'a', 0], ['chain:b', 'a', 'b', 1], ['chain:end', 'b', 'end', 'end']]);
  assert.deepEqual(chainOf(graph), ['start', 'a', 'b', 'end']);
});

test('chips: a node being added stands in the chain and no + is on its two links', () => {
  const graph = pipeline(joined, around, { chips: true, draft: 1 });
  assert.deepEqual(chainOf(graph), ['start', 'a', 'new', 'b', 'end']);
  assert.deepEqual(graph.links.map((l) => [l.from, l.to, l.add]),
    [['start', 'a', 0], ['a', 'new', null], ['new', 'b', null], ['b', 'end', 'end']]);
});

test('without chips the same table is the graph of the Horizontal layout: inputs and outputs are nodes', () => {
  const graph = pipeline(joined, around);
  assert.deepEqual(graph.nodes.filter((n) => n.type === 'input' || n.type === 'output').map((n) => n.id),
    ['in:0', 'in:1', 'out:y:0', 'out:n:1', 'out:w:2', 'out:e:3']);
  assert.ok(graph.nodes.every((n) => n.inputs === undefined && n.outputs === undefined));
});

test('down: a file with three steps is one column, a straight link and a + between two nodes', () => {
  const file = { id: 't', kind: 'source', inputs: [], steps: [step('a'), step('b'), step('c')] };
  const placed = place(pipeline(file, [file]), { dir: 'down' });
  // ranks 0..4 at y = 0, 80, 160, 240, 320 (60 + 20 each); one lane at x = 0
  assert.deepEqual(placed.nodes.map((n) => [n.id, n.x, n.y, n.w, n.h]),
    [['start', 0, 0, 208, 60], ['a', 0, 80, 208, 60], ['b', 0, 160, 208, 60], ['c', 0, 240, 208, 60], ['end', 0, 320, 208, 60]]);
  // from the middle of the bottom (104, 60) to the middle of the top (104, 80)
  assert.deepEqual(placed.edges.map((e) => [e.key, e.d, e.at]), [
    ['chain:a', 'M 104,60 V 80', { x: 104, y: 70 }],
    ['chain:b', 'M 104,140 V 160', { x: 104, y: 150 }],
    ['chain:c', 'M 104,220 V 240', { x: 104, y: 230 }],
    ['chain:end', 'M 104,300 V 320', { x: 104, y: 310 }],
  ]);
  assert.deepEqual(placed.bounds, { x: 0, y: 0, w: 208, h: 380 });
  assert.deepEqual(placed.positions.c, { x: 0, y: 240 });
});

test('right: the same file is one row (the Horizontal layout is unchanged)', () => {
  const file = { id: 't', kind: 'source', inputs: [], steps: [step('a'), step('b'), step('c')] };
  const placed = place(pipeline(file, [file]));
  // columns at x = 0, 264, 528, 792, 1056 (208 + 56 each); links leave the right side 30 px under the top
  assert.deepEqual(placed.nodes.map((n) => [n.id, n.x, n.y]), [['start', 0, 0], ['a', 264, 0], ['b', 528, 0], ['c', 792, 0], ['end', 1056, 0]]);
  assert.equal(placed.edges[0].d, 'M 208,30 H 264');
  assert.deepEqual(placed.edges[0].at, { x: 236, y: 30 });
  assert.deepEqual(placed.bounds, { x: 0, y: 0, w: 1264, h: 60 });
});

test('down: a join stands under its two inputs, which stand side by side and enter the middle of its top', () => {
  const join = { id: 'j', kind: 'join', inputs: ['t1', 't2'], steps: [step('x')] };
  const placed = place(pipeline(join, [join]), { dir: 'down' });
  // lanes at x = 0 and 264; ranks at y = 0 (the inputs), 80 (start), 160 (x), 240 (end)
  assert.deepEqual(placed.nodes.map((n) => [n.id, n.x, n.y]), [['in:0', 0, 0], ['in:1', 264, 0], ['start', 0, 80], ['x', 0, 160], ['end', 0, 240]]);
  const [first, second, chain] = placed.edges;
  // the first input enters 7 px left of the middle of start (104 - 7 = 97), the second 7 px right of it (111);
  // a bent link curves 24 px (half the 20 px between them is less than 24)
  assert.equal(first.d, 'M 104,60 C 104,84 97,56 97,80');
  assert.equal(second.d, 'M 368,60 C 368,84 111,56 111,80');
  assert.equal(first.at, null);
  assert.equal(chain.d, 'M 104,140 V 160');
  assert.deepEqual(placed.bounds, { x: 0, y: 0, w: 472, h: 300 });
});

test('down: a table made at a step hangs in the next lane one rank lower; one made from the whole table after the end', () => {
  const file = { id: 't', kind: 'source', inputs: [], steps: [step('a'), step('b')] };
  const split = { id: 'y', inputs: ['t'], at: ['a'], steps: [] };
  const whole = { id: 'w', inputs: ['t'], steps: [] };
  const graph = pipeline(file, [file, split, whole]);
  const placed = place(graph, { dir: 'down' });
  const at = Object.fromEntries(placed.nodes.map((n) => [n.id, [n.x, n.y]]));
  // y: column 2 (after a), row 1 -> rank 2 (y 160), lane 1 (x 264); w: column 4, row 0 -> rank 4 (y 320), lane 0
  assert.deepEqual(at['out:y:0'], [264, 160]);
  assert.deepEqual(at['out:w:1'], [0, 320]);
  const edge = (key) => placed.edges.find((e) => e.key === key).d;
  assert.equal(edge('out:y:0'), 'M 104,140 C 104,164 368,136 368,160');
  assert.equal(edge('out:w:1'), 'M 104,300 V 320');
});

test('down: cards of their own heights follow one another; a narrower node stands in the middle of its lane', () => {
  const file = { id: 't', kind: 'source', inputs: [], steps: [step('a'), view('v'), step('b')] };
  const tall = { start: 100, a: 62, v: 300, b: 62, end: 62 };
  const placed = place(pipeline(file, [file], { chips: true }), {
    dir: 'down', w: 600, h: CARD, gapX: 0, gapY: 36, sizeOf: (n) => ({ w: n.id === 'end' ? 400 : 600, h: tall[n.id] }),
  });
  // y: 0, 136 (100 + 36), 234 (136 + 62 + 36), 570 (234 + 300 + 36), 668 (570 + 62 + 36)
  assert.deepEqual(placed.nodes.map((n) => [n.id, n.x, n.y, n.w, n.h]),
    [['start', 0, 0, 600, 100], ['a', 0, 136, 600, 62], ['v', 0, 234, 600, 300], ['b', 0, 570, 600, 62], ['end', 100, 668, 400, 62]]);
  // every link drops from the middle of one card to the middle of the next (x 300), its + halfway in the gap
  assert.deepEqual(placed.edges.map((e) => [e.d, e.at.y]), [
    ['M 300,100 V 136', 118], ['M 300,198 V 234', 216], ['M 300,534 V 570', 552], ['M 300,632 V 668', 650],
  ]);
  assert.deepEqual(placed.bounds, { x: 0, y: 0, w: 600, h: 730 });
});

test('a first open of the Vertical column (fitLeast 1) never zooms out: as it is when it fits, else from its top', () => {
  // a column of 880 x 1200 in a room of 1151 x 425 (1440 x 900 window less the bars): 425 / 1200 = 0.35
  assert.deepEqual(firstShow({ x: 0, y: 0, w: 880, h: 1200 }, 1151, 425, 1), { how: 'lead', k: 1 });
  // 0.9 would be fitted in the Horizontal layout, not in the column
  assert.deepEqual(firstShow({ x: 0, y: 0, w: 880, h: 472 }, 1151, 425, 1), { how: 'lead', k: 1 });
  assert.equal(firstShow({ x: 0, y: 0, w: 880, h: 472 }, 1151, 425).how, 'fit');
  assert.deepEqual(firstShow({ x: 0, y: 0, w: 880, h: 400 }, 1151, 425, 1), { how: 'as-is', k: 1 });
});

test('the first node of a placed graph follows the direction', () => {
  const nodes = [{ id: 'p', x: 300, y: 0 }, { id: 'q', x: 0, y: 80 }, { id: 'r', x: 0, y: 200 }];
  assert.equal(leadOf(nodes).id, 'q');            // right: the leftmost, then the topmost
  assert.equal(leadOf(nodes, 'down').id, 'p');    // down: the topmost, then the leftmost
  assert.equal(leadOf([{ id: 'a', x: 50, y: 0 }, { id: 'b', x: 10, y: 0 }], 'down').id, 'b');
});

test('the width of a column: the room less 56 px each side (the zoom tools stand in the left one), between its least and its most', () => {
  assert.equal(PAD, 56);
  assert.deepEqual(COLUMN.flow, { max: 880, min: 320 });
  assert.deepEqual(COLUMN.map, { max: 960, min: 360 });
  assert.equal(columnWidth(0, COLUMN.flow), 880);           // not measured yet
  assert.equal(columnWidth(1199, COLUMN.flow), 880);        // 1087 is more than 880 (1440 px window)
  assert.equal(columnWidth(899, COLUMN.flow), 787);         // 899 - 112 (1100 px window)
  assert.equal(columnWidth(700, COLUMN.flow), 588);         // 700 - 112
  assert.equal(columnWidth(300, COLUMN.flow), 320);         // never under 320
  assert.equal(columnWidth(900.6, COLUMN.map), 789);        // 788.6 rounded
});

test('the height of a view inline: dragged, else saved, else its kind, never under its least or over 4000', () => {
  const kind = { minHeight: 160, height: 300 };
  assert.equal(viewHeight({ height: null }, kind), 300);
  assert.equal(viewHeight({ height: 420 }, kind), 420);
  assert.equal(viewHeight({ height: 420 }, kind, 333.4), 333);
  assert.equal(viewHeight({ height: 50 }, kind), 160);
  assert.equal(viewHeight({ height: 9000 }, kind), VIEW.most);
  assert.equal(viewHeight({ height: 250.5 }, kind), 300);    // not a whole number: not a saved height
  assert.equal(viewHeight({}, null), 240);
  assert.equal(viewHeight({ height: 10 }, null), VIEW.least);
});

test('the height a card is expected to take before it is measured', () => {
  const kindOf = () => ({ minHeight: 160, height: 300 });
  assert.equal(chipsHeight({}), 0);
  assert.equal(chipsHeight({ inputs: [{}], outputs: [{}, {}] }), 2 * CHIP_ROW);
  assert.equal(cardHeight({ type: 'step', step: step('a') }, kindOf), CARD);
  assert.equal(cardHeight({ type: 'start', inputs: [{}] }, kindOf), CARD + CHIP_ROW);
  // a view that is on: its body (300) and the room above and under it (22)
  assert.equal(cardHeight({ type: 'step', step: view('v') }, kindOf), 62 + 300 + 22);
  assert.equal(cardHeight({ type: 'step', step: view('v', { height: 200 }), outputs: [{}] }, kindOf), 62 + 30 + 200 + 22);
  assert.equal(cardHeight({ type: 'step', step: view('v', {}, { enabled: false }) }, kindOf), CARD);
});

test('200 nodes place in both directions without overlap, the chain in order', () => {
  const steps = Array.from({ length: 200 }, (_, i) => step(`s${i}`));
  const big = { id: 'big', kind: 'join', inputs: ['p', 'q'], steps };
  const made = Array.from({ length: 20 }, (_, i) => ({ id: `m${i}`, inputs: ['big'], at: [`s${i * 10}`], steps: [] }));
  for (const dir of ['right', 'down']) {
    for (const chips of [false, true]) {
      const started = performance.now();
      const placed = place(pipeline(big, [big, ...made], { chips }), { dir });
      const took = performance.now() - started;
      assert.ok(took < 250, `${dir} ${chips}: ${took} ms`);
      assert.equal(placed.nodes.filter((n) => n.type === 'step').length, 200);
      assert.equal(placed.nodes.length, chips ? 202 : 202 + 2 + 20);
      const chain = chainOf({ nodes: placed.nodes });
      const along = chain.map((id) => placed.positions[id][dir === 'down' ? 'y' : 'x']);
      assert.ok(along.every((v, i) => i === 0 || v > along[i - 1]), `${dir}: the chain runs one way`);
      const boxes = placed.nodes;
      for (let i = 0; i < boxes.length; i++) {
        for (let k = i + 1; k < boxes.length; k++) {
          const [a, b] = [boxes[i], boxes[k]];
          const apart = a.x + a.w <= b.x || b.x + b.w <= a.x || a.y + a.h <= b.y || b.y + b.h <= a.y;
          assert.ok(apart, `${dir}: ${a.id} and ${b.id} overlap`);
        }
      }
      // the bounds hold every node
      const { bounds } = placed;
      assert.ok(boxes.every((n) => n.x >= bounds.x && n.y >= bounds.y && n.x + n.w <= bounds.x + bounds.w && n.y + n.h <= bounds.y + bounds.h));
    }
  }
});
