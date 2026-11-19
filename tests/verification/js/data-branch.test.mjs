// Branch, the pure part (branch-logic.js, agent page): what a branch of a node reads, which tables read at steps that
// are about to go, and where they read once the steps are gone. Made-up Greek tables.
import test from 'node:test';
import assert from 'node:assert/strict';

import { BRANCH_WORDS, branchInput, landing, landingLabel, madeAt, nodeLabel } from '../../../app/static/js/views/data/branch-logic.js';

const PARAGGELIES = { id: 'n1', name: 'παραγγελίες', steps: [{ id: 's1', op: 'filter' }, { id: 's2', op: 'sort' }, { id: 's3', op: 'view' }, { id: 's4', op: 'filter' }] };
const TABLES = [
  PARAGGELIES,
  { id: 'n2', name: 'πελάτες', inputs: [] },
  { id: 'n3', name: 'παραγγελίες_branch', kind: 'branch', inputs: ['n1'], at: ['s2'] },
  { id: 'n4', name: 'παραγγελίες_branch_2', kind: 'branch', inputs: ['n1'], at: ['start'] },
  { id: 'n5', name: 'ανά_πόλη', kind: 'join', inputs: ['n2', 'n1'], at: [null, 's2'] },
  { id: 'n6', name: 'όλες', kind: 'branch', inputs: ['n1'] },
  { id: 'n7', name: 'άλλη', kind: 'branch', inputs: ['n2'], at: ['s2'] },   // another table's step of the same id
];

test('a branch of a step, of the start or of End', () => {
  assert.deepEqual(branchInput('n1', 's2'), { table: 'n1', at: 's2' });
  assert.deepEqual(branchInput('n1', 'start'), { table: 'n1', at: 'start' });
  assert.equal(branchInput('n1', null), 'n1');   // End: the whole table
  assert.equal(branchInput('n1', 'end'), 'n1');
  assert.ok(BRANCH_WORDS.includes('fork') && BRANCH_WORDS.includes('branch from here') && BRANCH_WORDS.includes('continue as a new table'));
});

test('the tables read at the steps that go: branches and any other kind, of this table only', () => {
  assert.deepEqual(madeAt(TABLES, 'n1', ['s2']).map((t) => t.id), ['n3', 'n5']);
  assert.deepEqual(madeAt(TABLES, 'n1', ['s1']).map((t) => t.id), []);
  assert.deepEqual(madeAt(TABLES, 'n1', ['s1', 's2']).map((t) => t.id), ['n3', 'n5']);
  assert.deepEqual(madeAt(TABLES, 'n2', ['s2']).map((t) => t.id), ['n7']);
  assert.deepEqual(madeAt([], 'n1', ['s2']), []);
  assert.deepEqual(madeAt(TABLES, 'n1', []), []);
});

test('where they read once the steps are gone: the nearest step above that stays, else the start', () => {
  assert.equal(landing(PARAGGELIES, ['s2']), 's1');
  assert.equal(landingLabel(PARAGGELIES, ['s2']), 'step 1');
  assert.equal(landing(PARAGGELIES, ['s1', 's2']), 'start');
  assert.equal(landingLabel(PARAGGELIES, ['s1', 's2']), 'Start');
  assert.equal(landing(PARAGGELIES, ['s4']), 's3');   // a view stays a step: the server hangs it there too
  assert.equal(landingLabel(PARAGGELIES, ['s2', 's4']), 'step 1');
  assert.equal(landingLabel(PARAGGELIES, ['s3', 's4']), 'step 2');
  assert.equal(landing({ steps: [] }, ['x']), 'start');
});

test('a node said in the question: Start, End, or its number and title', () => {
  assert.equal(nodeLabel(PARAGGELIES, 'start'), 'Start');
  assert.equal(nodeLabel(PARAGGELIES, null), 'End');
  assert.equal(nodeLabel(PARAGGELIES, 'end'), 'End');
  assert.equal(nodeLabel(PARAGGELIES, 's2', 'Ταξινόμηση'), 'step 2 · Ταξινόμηση');
  assert.equal(nodeLabel(PARAGGELIES, 's4'), 'step 4');
});
