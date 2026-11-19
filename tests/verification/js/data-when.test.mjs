// A catalog field's "when" may name several choices: {field: [values]} (the step extract shows "Marker" for
// before, after and between). The form shows, asks for and sends such a field for any of them.
import test from 'node:test';
import assert from 'node:assert/strict';
import { missingField, sendParams, shownFields } from '../../../app/static/js/views/data/panel-logic.js';

const extract = { fields: [
  { name: 'col', kind: 'col', label: 'Column' },
  { name: 'part', kind: 'choice', label: 'Take', default: 'before' },
  { name: 'find', kind: 'text', label: 'Marker', when: { part: ['before', 'after', 'between'] } },
  { name: 'end', kind: 'text', label: 'End marker', when: { part: 'between' } },
  { name: 'n', kind: 'number', label: 'Characters', when: { part: ['first', 'last'] } },
] };
const shown = (params) => shownFields(extract, params).map((field) => field.name);

test('a field shows for any of the choices its "when" lists', () => {
  assert.deepEqual(shown({ part: 'before' }), ['col', 'part', 'find']);
  assert.deepEqual(shown({ part: 'between' }), ['col', 'part', 'find', 'end']);
  assert.deepEqual(shown({ part: 'last' }), ['col', 'part', 'n']);
  assert.deepEqual(shown({ part: 'pattern' }), ['col', 'part']);
  assert.deepEqual(shown({}), ['col', 'part']);
});

test('it is asked for and sent only while it shows', () => {
  assert.equal(missingField(extract, { col: 'a', part: 'after' }).name, 'find');
  assert.equal(missingField(extract, { col: 'a', part: 'first', find: 'x' }).name, 'n');
  assert.equal(missingField(extract, { col: 'a', part: 'first', n: 2 }), null);
  assert.deepEqual(sendParams(extract, { col: 'a', part: 'first', n: 2, find: 'x', end: 'y' }), { col: 'a', part: 'first', n: 2 });
  assert.deepEqual(sendParams(extract, { col: 'a', part: 'after', n: 2, find: 'x', end: 'y' }), { col: 'a', part: 'after', find: 'x' });
});
