// The bottom dock (views/data/dock-logic.js, dock-store.js): the Table | Code tabs and the choice kept in this
// browser, what the Code tab holds for each kind of node, when the rows of a run go, drafts typed in the dock, the
// node's name in the head. Made-up tables of our own (a Finnish weather log, a Polish bakery); every expected value
// is worked out by hand.
// Run: .venv/lib/python3.12/site-packages/playwright/driver/node --test tests/verification/js/data-dock.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  DEFAULT_TAB, TABS, TAB_KEY, cellOf, codeShown, editDraft, nodeOf, readTab, stepName, tabAfter, titleOf, trialStale, withSpots,
} from '../../../app/static/js/views/data/dock-logic.js';

// a browser's storage, for the store's own module below
const kept = new Map();
globalThis.localStorage = {
  getItem: (key) => (kept.has(key) ? kept.get(key) : null),
  setItem: (key, value) => { kept.set(key, String(value)); },
  removeItem: (key) => { kept.delete(key); },
};

const CATALOG = {
  steps: [
    { op: 'filter', label: 'Filter' }, { op: 'sort', label: 'Sort' }, { op: 'python', label: 'Python' }, { op: 'sql', label: 'SQL' },
    { op: 'formula', label: 'Formula' },
  ],
  nodes: [
    { kind: 'source', label: 'File' }, { kind: 'join', label: 'Join' }, { kind: 'group', label: 'Group by' },
    { kind: 'python', label: 'Python table' }, { kind: 'sql', label: 'SQL table' },
  ],
};

// sää: a file's table with a filter, a pandas step written from a sort, an SQL step written from the start, a chart
const SAA = {
  id: 'n_saa', kind: 'source', inputs: [], params: {}, hash: 'h1',
  steps: [
    { id: 's1', op: 'filter', params: { where: { col: 'lämpötila', op: '<', value: -10 } } },
    { id: 's2', op: 'python', params: { code: 'def node(df):\n    return df\n' }, from: { op: 'sort', params: {} } },
    { id: 's3', op: 'sql', params: { sql: 'SELECT * FROM input' } },
    { id: 's4', op: 'view', params: { type: 'chart', title: 'Pakkaspäivät', spec: {}, height: null } },
  ],
};

test('two tabs, Table first and by default; anything kept that is not a tab reads as Table', () => {
  assert.deepEqual(TABS.map((tab) => [tab.id, tab.label]), [['table', 'Table'], ['code', 'Code']]);
  assert.equal(DEFAULT_TAB, 'table');
  assert.equal(TAB_KEY, 'auger.data.dock');
  assert.equal(readTab('code'), 'code');
  assert.equal(readTab('table'), 'table');
  for (const junk of [null, undefined, '', 'Code', 'map', '{"tab":"code"}', 'constructor']) assert.equal(readTab(junk), 'table', String(junk));
});

test('the tab after each event: a chosen tab, Open code, a run that gave rows; nothing else moves it', () => {
  assert.equal(tabAfter('table', 'code'), 'code');
  assert.equal(tabAfter('code', 'table'), 'table');
  assert.equal(tabAfter('table', 'open-code'), 'code');
  assert.equal(tabAfter('code', 'open-code'), 'code');
  assert.equal(tabAfter('code', 'ran'), 'table');   // Run: the rows show in the Table tab
  assert.equal(tabAfter('table', 'ran'), 'table');
  for (const other of ['save', 'reset', 'escape', '', null]) {
    assert.equal(tabAfter('code', other), 'code', String(other));
    assert.equal(tabAfter('table', other), 'table', String(other));
  }
  assert.equal(tabAfter('nonsense', 'save'), 'table');
  // a working session: open the code, run (rows), back to the code, save, run again
  let tab = DEFAULT_TAB;
  const seen = [];
  for (const event of ['open-code', 'ran', 'code', 'save', 'ran']) { tab = tabAfter(tab, event); seen.push(tab); }
  assert.deepEqual(seen, ['code', 'table', 'code', 'code', 'table']);
});

test('the selected node and its cell: start is the base, the end has no cell', () => {
  assert.equal(cellOf('start'), 'base');
  assert.equal(cellOf('s3'), 's3');
  assert.equal(cellOf(null), null);
  assert.equal(nodeOf('base'), 'start');
  assert.equal(nodeOf('s3'), 's3');
  assert.equal(nodeOf(null), 'end');
  for (const board of ['start', 's1', null]) assert.equal(cellOf(board) === null ? null : nodeOf(cellOf(board)), board === null ? null : board);
});

test('what the Code tab holds for each kind of node', () => {
  assert.deepEqual(codeShown(SAA, 'start'), { cell: 'base', show: 'file', own: null });
  assert.deepEqual(codeShown(SAA, 's1'), { cell: 's1', show: 'form', own: null });
  assert.deepEqual(codeShown(SAA, 's2'), { cell: 's2', show: 'code', own: 'pandas' });
  assert.deepEqual(codeShown(SAA, 's3'), { cell: 's3', show: 'code', own: 'sql' });
  assert.deepEqual(codeShown(SAA, 's4'), { cell: 's4', show: 'view', own: null });
  assert.deepEqual(codeShown(SAA, null), { cell: null, show: 'end', own: null });
  assert.deepEqual(codeShown(SAA, 's_gone'), { cell: null, show: 'end', own: null });   // Undo took it back a moment ago
  assert.deepEqual(codeShown(null, 's1'), { cell: null, show: 'end', own: null });
  // tables made by a form, and tables of code
  const made = (kind) => ({ id: 'n_t', kind, inputs: ['n_a', 'n_b'], params: {}, steps: [] });
  assert.deepEqual(codeShown(made('join'), 'start'), { cell: 'base', show: 'form', own: null });
  assert.deepEqual(codeShown(made('group'), 'start'), { cell: 'base', show: 'form', own: null });
  assert.deepEqual(codeShown(made('python'), 'start'), { cell: 'base', show: 'code', own: 'pandas' });
  assert.deepEqual(codeShown(made('sql'), 'start'), { cell: 'base', show: 'code', own: 'sql' });
  assert.deepEqual(codeShown(made('constructor'), 'start'), { cell: 'base', show: 'form', own: null });
  assert.deepEqual(codeShown({ ...SAA, steps: [{ id: 'x', op: 'toString', params: {} }] }, 'x'), { cell: 'x', show: 'form', own: null });
});

test('the rows of a run go when another node or table is selected, and stay on their own node', () => {
  const ran = { tableId: 'n_saa', cellId: 's2' };
  assert.equal(trialStale(null, 'n_saa', 's2'), false);
  assert.equal(trialStale(ran, 'n_saa', 's2'), false);
  assert.equal(trialStale(ran, 'n_saa', 's1'), true);
  assert.equal(trialStale(ran, 'n_saa', null), true);
  assert.equal(trialStale(ran, 'n_other', 's2'), true);
  const base = { tableId: 'n_t', cellId: 'base' };
  assert.equal(trialStale(base, 'n_t', 'start'), false);
  assert.equal(trialStale(base, 'n_t', null), true);
});

test('a draft typed in the dock: the same as the Map cell keeps (null once it is the server code again)', () => {
  const entry = { code: 'SELECT * FROM input\n' };
  assert.deepEqual(editDraft(entry, null, 'SELECT * FROM input WHERE määrä > 3\n'), { code: 'SELECT * FROM input WHERE määrä > 3\n' });
  assert.equal(editDraft(entry, { code: 'x' }, 'SELECT * FROM input\n'), null);
  assert.deepEqual(editDraft(null, null, 'y'), { code: 'y' });   // the server has not answered yet: kept as typed
  // a Python table's inputs changed in the Map cell stay with the draft while the code is typed in the dock
  const was = { code: 'def node(left, right):\n    return left\n', inputs: ['n_a', 'n_b'] };
  const pyEntry = { code: 'def node(df):\n    return df\n' };
  assert.deepEqual(editDraft(pyEntry, was, 'def node(left, right):\n    return right\n', ['n_a']),
    { code: 'def node(left, right):\n    return right\n', inputs: ['n_a', 'n_b'] });
  assert.deepEqual(editDraft(pyEntry, was, pyEntry.code, ['n_a']), { code: pyEntry.code, inputs: ['n_a', 'n_b'] });   // the inputs differ
  assert.equal(editDraft(pyEntry, { code: 'z', inputs: ['n_a'] }, pyEntry.code, ['n_a']), null);
});

test('inputs as the routes take them: one read at a step keeps its step', () => {
  const table = { inputs: ['n_a', 'n_b'], at: [null, 's7'] };
  assert.deepEqual(withSpots(table, ['n_a', 'n_b']), ['n_a', { table: 'n_b', at: 's7' }]);
  assert.deepEqual(withSpots(table, ['n_b', 'n_c']), [{ table: 'n_b', at: 's7' }, 'n_c']);
  assert.deepEqual(withSpots({ inputs: ['n_a'] }, ['n_a']), ['n_a']);
  assert.deepEqual(withSpots(table, null), []);
});

test("the node's name in the Code tab's head: the user's name, else the form's formal name, else the catalog's", () => {
  assert.equal(titleOf(SAA, 's1', CATALOG), 'Filter');
  assert.equal(titleOf(SAA, 's2', CATALOG), 'Sort');   // pandas written from a Sort: still named for its form
  assert.equal(titleOf(SAA, 's3', CATALOG), 'SQL');
  assert.equal(titleOf(SAA, 'start', CATALOG), 'File');
  assert.equal(titleOf(SAA, null, CATALOG), 'End');
  assert.equal(titleOf(SAA, 's_gone', CATALOG), 'End');
  assert.equal(titleOf({ kind: 'python', from: { kind: 'group', params: {} }, steps: [] }, 'start', CATALOG), 'Group by');
  assert.equal(titleOf({ kind: 'sql', steps: [] }, 'start', CATALOG), 'SQL table');
  assert.equal(titleOf({ ...SAA, steps: [{ id: 'q', op: 'mystery', params: {} }] }, 'q', CATALOG), 'mystery');
  assert.equal(titleOf({ ...SAA, steps: [{ id: 'q', op: 'filter', params: {} }] }, 'q', null), 'filter');
  const named = { ...SAA, steps: [{ ...SAA.steps[0], name: '  kovat pakkaset ' }] };
  assert.equal(stepName(named.steps[0]), 'kovat pakkaset');
  assert.equal(titleOf(named, 's1', CATALOG), 'kovat pakkaset');
  assert.equal(titleOf(named, 's1', CATALOG, false), 'Filter');   // the formal name, shown small beside the person's
  assert.equal(stepName({ name: '   ' }), null);
  assert.equal(stepName({ name: 7 }), null);
  assert.equal(stepName(null), null);
  assert.equal(titleOf(null, 's1', CATALOG), '');
});

test('the choice of tab is kept in this browser; events move it and keep it too', async () => {
  kept.set(TAB_KEY, 'code');
  const dock = await import('../../../app/static/js/views/data/dock-store.js');
  assert.equal(dock.getDockTab(), 'code');   // read at start from what this browser kept
  dock.setDockTab('table');
  assert.equal(dock.getDockTab(), 'table');
  assert.equal(kept.get(TAB_KEY), 'table');
  dock.dockEvent('open-code');
  assert.equal(dock.getDockTab(), 'code');
  assert.equal(kept.get(TAB_KEY), 'code');
  dock.dockEvent('ran');
  assert.equal(dock.getDockTab(), 'table');
  dock.setDockTab('sideways');
  assert.equal(dock.getDockTab(), 'table');
  assert.equal(kept.get(TAB_KEY), 'table');
  dock.openCode(null, null);   // the palette's Open code: the tab only, the selection stays
  assert.equal(dock.getDockTab(), 'code');
  // a browser that keeps nothing (private mode): the tab still changes
  const was = globalThis.localStorage;
  globalThis.localStorage = { getItem() { throw new Error('denied'); }, setItem() { throw new Error('denied'); }, removeItem() {} };
  dock.setDockTab('table');
  assert.equal(dock.getDockTab(), 'table');
  globalThis.localStorage = was;
});
