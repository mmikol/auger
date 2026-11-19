// Several things at once, the same way in every list (app/static/js/crud-logic.js, agent crud, SPEC 38).
// Every expected selection, order and count below is worked out by hand from the rules in the module's head.
import test from 'node:test';
import assert from 'node:assert/strict';
import { allState, counted, matches, namesShown, nextSort, pickAfter, picked, searchRows, sortRows, toggleAll } from '../../../app/static/js/crud-logic.js';

const ORDER = ['a', 'b', 'c', 'd', 'e'];
const ids = (set) => [...set].sort();

test('a click on a box ticks or unticks that row and becomes the anchor', () => {
  let { selected, anchor } = pickAfter(new Set(), ORDER, 'b');
  assert.deepEqual(ids(selected), ['b']);
  assert.equal(anchor, 'b');
  ({ selected, anchor } = pickAfter(selected, ORDER, 'd', { anchor }));
  assert.deepEqual(ids(selected), ['b', 'd']);
  ({ selected, anchor } = pickAfter(selected, ORDER, 'b', { anchor }));
  assert.deepEqual(ids(selected), ['d']);
  assert.equal(anchor, 'b');
});

test('Shift ticks every row from the anchor to the row, both ways, and keeps what was ticked', () => {
  const down = pickAfter(new Set(['a']), ORDER, 'd', { shift: true, anchor: 'b' });
  assert.deepEqual(ids(down.selected), ['a', 'b', 'c', 'd']);
  assert.equal(down.anchor, 'b');
  const up = pickAfter(new Set(), ORDER, 'a', { shift: true, anchor: 'c' });
  assert.deepEqual(ids(up.selected), ['a', 'b', 'c']);
  // no anchor yet (or one that left the list): a plain toggle
  assert.deepEqual(ids(pickAfter(new Set(), ORDER, 'c', { shift: true, anchor: 'zz' }).selected), ['c']);
  // a row that is not shown changes nothing
  assert.deepEqual(ids(pickAfter(new Set(['a']), ORDER, 'q').selected), ['a']);
});

test('ticked rows that are no longer shown do not count', () => {
  assert.deepEqual(picked(new Set(['e', 'x', 'a']), ORDER), ['a', 'e']);
  assert.deepEqual(picked(['x'], ORDER), []);
  assert.equal(allState(new Set(['x']), ORDER), 'none');
  assert.equal(allState(new Set(['a', 'x']), ORDER), 'some');
  assert.equal(allState(new Set(ORDER), ORDER), 'all');
  assert.equal(allState(new Set(), []), 'none');
});

test('select all ticks every row shown, and a second time none', () => {
  assert.deepEqual(ids(toggleAll(new Set(['b']), ORDER)), ORDER);
  assert.deepEqual(ids(toggleAll(new Set(ORDER), ORDER)), []);
  assert.deepEqual(ids(toggleAll(new Set(['x', ...ORDER]), ORDER)), []);
});

const EDAS = [
  { id: '1', name: 'Ösel Ernte', tables: 3, rows: 1200, updated: '2026-11-02T10:00:00Z' },
  { id: '2', name: 'oslo sykler', tables: 12, rows: 90, updated: '2026-11-18T08:00:00Z' },
  { id: '3', name: 'Zürich 2', tables: 3, rows: null, updated: '2025-12-31T23:59:59Z' },
  { id: '4', name: 'Zürich 10', tables: 0, rows: 5, updated: '2026-11-18T08:00:00Z' },
  { id: '5', name: 'äpfel', tables: 3, rows: 1200, updated: '2026-01-01T00:00:00Z' },
];
const KINDS = { name: 'text', tables: 'number', rows: 'number', updated: 'when' };
const order = (rows) => rows.map((row) => row.id);

test('names sort without case or accents, and digits as numbers', () => {
  assert.deepEqual(order(sortRows(EDAS, { key: 'name', dir: 'asc' }, KINDS)), ['5', '1', '2', '3', '4']);
  assert.deepEqual(order(sortRows(EDAS, { key: 'name', dir: 'desc' }, KINDS)), ['4', '3', '2', '1', '5']);
});

test('numbers and moments sort by value; ties keep the order they came in; blanks go last both ways', () => {
  assert.deepEqual(order(sortRows(EDAS, { key: 'tables', dir: 'desc' }, KINDS)), ['2', '1', '3', '5', '4']);
  assert.deepEqual(order(sortRows(EDAS, { key: 'tables', dir: 'asc' }, KINDS)), ['4', '1', '3', '5', '2']);
  assert.deepEqual(order(sortRows(EDAS, { key: 'rows', dir: 'asc' }, KINDS)), ['4', '2', '1', '5', '3']);
  assert.deepEqual(order(sortRows(EDAS, { key: 'rows', dir: 'desc' }, KINDS)), ['1', '5', '2', '4', '3']);
  assert.deepEqual(order(sortRows(EDAS, { key: 'updated', dir: 'desc' }, KINDS)), ['2', '4', '1', '5', '3']);
  assert.deepEqual(order(sortRows(EDAS, {}, KINDS)), ['1', '2', '3', '4', '5']);
  assert.notEqual(sortRows(EDAS, {}, KINDS), EDAS);   // a copy, never the list itself
});

test('a click on a column head sorts text a to z first, numbers and moments largest first, then the other way', () => {
  assert.deepEqual(nextSort(null, 'name', KINDS), { key: 'name', dir: 'asc' });
  assert.deepEqual(nextSort({ key: 'name', dir: 'asc' }, 'name', KINDS), { key: 'name', dir: 'desc' });
  assert.deepEqual(nextSort({ key: 'name', dir: 'desc' }, 'rows', KINDS), { key: 'rows', dir: 'desc' });
  assert.deepEqual(nextSort({ key: 'updated', dir: 'desc' }, 'updated', KINDS), { key: 'updated', dir: 'asc' });
});

test('the search finds every word anywhere in the name, without case or accents', () => {
  assert.equal(matches('Ösel Ernte', 'osel'), true);
  assert.equal(matches('Ösel Ernte', 'ernte ÖS'), true);
  assert.equal(matches('Ösel Ernte', 'ernte oslo'), false);
  assert.deepEqual(order(searchRows(EDAS, 'zur')), ['3', '4']);
  assert.deepEqual(order(searchRows(EDAS, 'APF')), ['5']);
  assert.deepEqual(order(searchRows(EDAS, '   ')), ['1', '2', '3', '4', '5']);
  assert.deepEqual(order(searchRows(EDAS, 'nothing')), []);
});

test('counts and the names a confirm lists', () => {
  assert.equal(counted(1, 'EDA'), '1 EDA');
  assert.equal(counted(3, 'EDA'), '3 EDAs');
  assert.equal(counted(0, 'table'), '0 tables');
  assert.match(counted(1204, 'node'), /^1.204 nodes$/);   // the locale's thousands mark
  assert.equal(counted(2, 'saved steps', 'saved steps'), '2 saved steps');
  const names = ['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h', 'i', 'j'];
  assert.deepEqual(namesShown(names), { shown: names.slice(0, 8), more: 2 });
  assert.deepEqual(namesShown(['x'], 8), { shown: ['x'], more: 0 });
  assert.deepEqual(namesShown([]), { shown: [], more: 0 });
});
