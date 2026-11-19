// The rules the path of boards is drawn with (app/static/js/views/data/boards.js).
// Run: .venv/lib/python3.12/site-packages/playwright/driver/node --test tests/verification/js/data-boards.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  atOf, boardLabel, boardType, flowKey, fold, foldedIn, isView, positionOf, registerBoard, viewParams,
} from '../../../app/static/js/views/data/boards.js';

const view = (id, spec = {}) => ({ id, op: 'view', params: viewParams('chart', spec) });
const STEPS = [
  { id: 's1', op: 'filter', params: { where: { col: 'carrier', op: '=', value: 'A' }, mode: 'keep' } },
  view('s2'),
  { id: 's3', op: 'sort', params: { by: [{ col: 'units', dir: 'asc' }] } },
  view('s4'),
];

test('a display board is a step of op "view" with a type, a title, a spec and a height', () => {
  assert.deepEqual(viewParams('chart', { x: 'carrier' }), { type: 'chart', title: '', spec: { x: 'carrier' }, height: null });
  assert.deepEqual(viewParams('stats'), { type: 'stats', title: '', spec: {}, height: null });
  assert.deepEqual(STEPS.map(isView), [false, true, false, true]);
  assert.equal(isView(null), false);
});

test('a type is registered once and found by its name', () => {
  assert.equal(boardType('gauge'), null);
  const entry = { label: 'Gauge', icon: 'chart-number', Body: () => null };
  registerBoard('gauge', entry);
  assert.equal(boardType('gauge'), entry);
});

test('the flow into a board changes only with the steps above it that change the rows', () => {
  const base = 'n1:abc';
  const at = (steps, index) => flowKey(base, steps, index);
  const key = at(STEPS, 3);
  assert.equal(at([...STEPS, { id: 's5', op: 'filter', params: {} }], 3), key, 'a board below');
  assert.equal(at([STEPS[0], view('s2', { x: 'units' }), STEPS[2], view('s4', { type: 'line' })], 3), key, 'what a display board shows, its own included');
  assert.equal(at([STEPS[0], STEPS[2], STEPS[1], STEPS[3]], 3), key, 'a display board moved');
  assert.equal(at([STEPS[0], { ...STEPS[1], enabled: false }, STEPS[2], STEPS[3]], 3), key, 'a display board switched off');
  assert.notEqual(at([STEPS[0], STEPS[1], { ...STEPS[2], enabled: false }, STEPS[3]], 3), key, 'a step above switched off');
  assert.notEqual(at([STEPS[0], STEPS[1], { ...STEPS[2], params: { by: [{ col: 'units', dir: 'desc' }] } }, STEPS[3]], 3), key, 'a step above changed');
  assert.notEqual(at([STEPS[2], STEPS[1], STEPS[0], STEPS[3]], 3), key, 'two steps above changed places');
  assert.notEqual(flowKey('n1:def', STEPS, 3), key, 'what the table is built from');
  assert.notEqual(at(STEPS, 1), key);
  assert.equal(at(STEPS, 1), at(STEPS, 0));
});

test('the title of a board: its own, else the name of its kind', () => {
  const catalog = { steps: [{ op: 'filter', label: 'Filter rows' }] };
  registerBoard('chart', { label: 'Chart', icon: 'chart-column' });
  assert.equal(boardLabel(STEPS[0], catalog), 'Filter rows');
  assert.equal(boardLabel(STEPS[2], catalog), 'sort');
  assert.equal(boardLabel(STEPS[1], catalog), 'Chart');
  assert.equal(boardLabel({ op: 'view', params: { type: 'chart', title: ' Late by carrier ' } }, catalog), 'Late by carrier');
  assert.equal(boardLabel({ op: 'view', params: { type: 'never' } }, null), 'View');
});

test('the preview reads the table at the selected board, and at the end for the last one', () => {
  assert.equal(atOf(STEPS, 0), 's1');
  assert.equal(atOf(STEPS, 2), 's3');
  assert.equal(atOf(STEPS, 3), null);
  assert.equal(atOf(STEPS, 1, ['s2']), null, 'a board whose rows cannot be shown');
  assert.equal(atOf(STEPS, 9), null);
});

test('right below a board is the place after it; below the last one is the end', () => {
  assert.equal(positionOf(STEPS, 's1'), 1);
  assert.equal(positionOf(STEPS, 's3'), 3);
  assert.equal(positionOf(STEPS, 's4'), null);
  assert.equal(positionOf(STEPS, 'gone'), null);
  assert.equal(positionOf(null, 's1'), null);
});

test('folded boards are kept as a small set', () => {
  const kept = fold(fold({}, 's2', true), 's4', true);
  assert.deepEqual(kept, { s2: 1, s4: 1 });
  assert.equal(foldedIn(kept, 's2'), true);
  assert.equal(foldedIn(kept, 's3'), false);
  assert.deepEqual(fold(kept, 's2', false), { s4: 1 });
  assert.equal(foldedIn(null, 's2'), false);
});
