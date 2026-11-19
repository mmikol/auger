// Keys typed into a cell whose row is still loading (js/grid-typeahead.js): kept, then typed in once the row is there.
import test from 'node:test';
import assert from 'node:assert/strict';
import { keyKind, typeAhead } from '../../../app/static/js/grid-typeahead.js';

const key = (k, more = {}) => ({ key: k, metaKey: false, ctrlKey: false, altKey: false, isComposing: false, ...more });

test('which keys count', () => {
  assert.deepEqual(['a', 'Z', '7', ' ', 'é', '😀'].map((k) => keyKind(key(k))), ['text', 'text', 'text', 'text', 'text', 'text']);
  assert.equal(keyKind(key('Enter')), 'enter');
  assert.equal(keyKind(key('Tab')), 'enter');
  assert.equal(keyKind(key('Escape')), 'cancel');
  assert.equal(keyKind(key('Backspace')), 'back');
  assert.equal(keyKind(key('ArrowDown')), null);
  assert.equal(keyKind(key('c', { metaKey: true })), null);
  assert.equal(keyKind(key('v', { ctrlKey: true })), null);
  assert.equal(keyKind(key('a', { isComposing: true })), null);
});

test('typed into a loading row: kept letter by letter, Backspace and Enter included', () => {
  const at = { rowIndex: 1, colId: 'c1', loading: true };
  let held = null;
  for (const k of 'Thymx') {
    const step = typeAhead(held, { ...at, kind: 'text', key: k });
    assert.equal(step.swallow, true);
    held = step.held;
  }
  held = typeAhead(held, { ...at, kind: 'back' }).held;
  held = typeAhead(held, { ...at, kind: 'text', key: 'e' }).held;
  assert.deepEqual(held, { rowIndex: 1, colId: 'c1', text: 'Thyme', commit: false });
  held = typeAhead(held, { ...at, kind: 'enter' }).held;
  assert.equal(held.commit, true);
  // after Enter, nothing more goes into it
  assert.equal(typeAhead(held, { ...at, kind: 'text', key: 'z' }).held.text, 'Thyme');
});

test('a row that is there is left to the grid; Escape and another cell let go', () => {
  assert.deepEqual(typeAhead(null, { kind: 'text', key: 'a', rowIndex: 0, colId: 'c0', loading: false }), { held: null, swallow: false });
  assert.deepEqual(typeAhead(null, { kind: 'enter', rowIndex: 0, colId: 'c0', loading: true }), { held: null, swallow: false });
  // a key the grid leaves to the page ('/' opens the add menu) is the page's as a first key, inside a kept text it is typed
  assert.deepEqual(typeAhead(null, { kind: 'text', key: '/', rowIndex: 0, colId: 'c0', loading: true, pass: ['/'] }), { held: null, swallow: false });
  assert.equal(typeAhead({ rowIndex: 0, colId: 'c0', text: 'n', commit: false }, { kind: 'text', key: '/', rowIndex: 0, colId: 'c0', loading: true, pass: ['/'] }).held.text, 'n/');
  const held = { rowIndex: 0, colId: 'c0', text: 'ab', commit: false };
  assert.deepEqual(typeAhead(held, { kind: 'cancel', rowIndex: 0, colId: 'c0', loading: true }), { held: null, swallow: true });
  // the focus moved to another cell (still loading): what was kept for the first one is let go, a new one starts
  assert.deepEqual(typeAhead(held, { kind: 'text', key: 'x', rowIndex: 2, colId: 'c0', loading: true }).held, { rowIndex: 2, colId: 'c0', text: 'x', commit: false });
  // the row arrived while keys were kept: they still go to the kept text until it is typed in
  assert.equal(typeAhead(held, { kind: 'text', key: 'c', rowIndex: 0, colId: 'c0', loading: false }).held.text, 'abc');
  assert.deepEqual(typeAhead(held, { kind: null, rowIndex: 0, colId: 'c0', loading: true }), { held, swallow: false });
});
