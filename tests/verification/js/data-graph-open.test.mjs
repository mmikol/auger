// The first open of a graph (views/data/graph.js firstShow / leadOf): fit when the whole graph shows at 60 % or more,
// else 100 % with the first node in sight. Expected values worked out by hand from flow-layout.js SIZE
// (nodes 208 x 60, 56 px between columns, 20 between rows).
import test from 'node:test';
import assert from 'node:assert/strict';
import { FIT_LEAST, firstShow, leadOf } from '../../../app/static/js/views/data/graph.js';
import { pipeline, place } from '../../../app/static/js/views/data/flow-layout.js';

const step = (id) => ({ id, op: 'sort', params: {} });
const wide = (n) => ({ x: 0, y: 0, w: n * 208 + (n - 1) * 56, h: 60 });

test('the threshold is 60 %', () => {
  assert.equal(FIT_LEAST, 0.6);
});

test('a graph that fits the room at 100 % shows as it is', () => {
  // 4 columns: 4 * 208 + 3 * 56 = 1000 px in a room of 1192 x 300
  assert.deepEqual(firstShow(wide(4), 1192, 300), { how: 'as-is', k: 1 });
  assert.deepEqual(firstShow({ x: 0, y: 0, w: 1192, h: 300 }, 1192, 300), { how: 'as-is', k: 1 });
});

test('a graph that shows at 60 % or more is fitted', () => {
  // 6 columns: 6 * 208 + 5 * 56 = 1528 px; 1192 / 1528 = 0.7801...
  const six = firstShow(wide(6), 1192, 300);
  assert.equal(six.how, 'fit');
  assert.ok(Math.abs(six.k - 1192 / 1528) < 1e-12);
  // exactly 60 %: 1192 / 0.6 = 1986.67 px wide
  assert.equal(firstShow({ x: 0, y: 0, w: 1192 / 0.6, h: 60 }, 1192, 300).how, 'fit');
  // the height can decide: 1000 x 500 in a room of 1192 x 300 -> 300 / 500 = 0.6
  assert.deepEqual(firstShow({ x: 0, y: 0, w: 1000, h: 500 }, 1192, 300), { how: 'fit', k: 0.6 });
});

test('a larger graph stays at 100 % and leads with its first node', () => {
  // 8 columns: 8 * 208 + 7 * 56 = 2056 px; 1192 / 2056 = 0.58 < 0.6
  assert.deepEqual(firstShow(wide(8), 1192, 300), { how: 'lead', k: 1 });
  assert.deepEqual(firstShow({ x: 0, y: 0, w: 1000, h: 501 }, 1192, 300), { how: 'lead', k: 1 });
});

test('no bounds or no room: as it is', () => {
  assert.deepEqual(firstShow(null, 1192, 300), { how: 'as-is', k: 1 });
  assert.deepEqual(firstShow(wide(8), 0, 300), { how: 'as-is', k: 1 });
});

test('the first node is the leftmost, then the topmost: the first table a join reads', () => {
  const join = { id: 'j', kind: 'join', inputs: ['a', 'b'], steps: [step('s1'), step('s2')] };
  const placed = place(pipeline(join, [join, { id: 'a', name: 'a', inputs: [] }, { id: 'b', name: 'b', inputs: [] }]));
  const lead = leadOf(placed.nodes);
  assert.equal(lead.id, 'in:0');
  assert.deepEqual([lead.x, lead.y], [0, 0]);
  // a file: its start
  const file = { id: 'f', kind: 'source', inputs: [], steps: [step('x')] };
  assert.equal(leadOf(place(pipeline(file, [file])).nodes).id, 'start');
  assert.equal(leadOf([]), null);
});
