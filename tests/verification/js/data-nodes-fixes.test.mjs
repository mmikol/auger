// Small fixes of the nodes agent in shared pure modules: the function list finds "days between" (tools-logic.js).
import test from 'node:test';
import assert from 'node:assert/strict';
import { findFunctions } from '../../../app/static/js/views/data/tools-logic.js';

const LIST = [
  { group: 'Date and time', words: 'Add days', name: '+', insert: 'CAST(day + INTERVAL 3 DAY AS DATE)', example: "CAST(DATE '2026-03-15' + INTERVAL 3 DAY AS DATE)" },
  { group: 'Date and time', words: 'Time between', name: 'date_diff', insert: "date_diff('hour', moment, moment + INTERVAL 5 HOUR)", example: "date_diff('day', DATE '2026-03-01', DATE '2026-03-15')" },
  { group: 'Logic', words: 'Is between', name: 'BETWEEN', insert: 'value BETWEEN 1 AND 10', example: '5 BETWEEN 1 AND 10' },
];

test('"days between" finds the time between two dates, by the words of its example', () => {
  assert.deepEqual(findFunctions(LIST, 'days between').map((entry) => entry.name), ['date_diff']);
  assert.deepEqual(findFunctions(LIST, 'days').map((entry) => entry.name), ['+', 'date_diff']);
  assert.deepEqual(findFunctions(LIST, 'between').map((entry) => entry.name), ['BETWEEN', 'date_diff']);  // its own name first
});
