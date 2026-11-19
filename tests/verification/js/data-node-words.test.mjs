// The words and icons of a node and of the list of tables (views/data/node-words.js). The expected lines are the
// server's sentences (app/steps.py, app/nodes.py) with the node's name taken off by hand.
import test from 'node:test';
import assert from 'node:assert/strict';
import { FORM_BY_HAND, commandList, hasForm, nodeSummary, repeatsRows, tableIcon, tableTree } from '../../../app/static/js/views/data/node-words.js';

test('a node says its settings under its name, not its name twice', () => {
  assert.equal(nodeSummary('Cast type: units to decimal', 'Cast type'), 'units to decimal');
  assert.equal(nodeSummary('Sort by units desc', 'Sort'), 'by units desc');
  assert.equal(nodeSummary('Filter: label = "a"', 'Filter'), 'label = "a"');
  assert.equal(nodeSummary('Filter: Remove label In ("a", "b")', 'Filter'), 'Remove label In ("a", "b")');
  assert.equal(nodeSummary('Computed columns: double = units * 2, half = units / 2', 'Computed column'), 'double = units * 2, half = units / 2');
  assert.equal(nodeSummary('Rolling mean of units over 2 rows', 'Rolling window'), 'Rolling mean of units over 2 rows');
  assert.equal(nodeSummary('Collapse whitespace in carrier, status', 'Trim / case'), 'Collapse whitespace in carrier, status');
  // a verb and a plural: the verb (and the noun) go before the settings
  assert.equal(nodeSummary('Drop column weight_uom', 'Drop columns'), 'weight_uom');
  assert.equal(nodeSummary('Select 2 columns (shipment_id, units)', 'Select columns'), '2 columns (shipment_id, units)');
  assert.equal(nodeSummary('Rename status to state', 'Rename columns'), 'status to state');
  assert.equal(nodeSummary('Insert 1 row', 'Insert rows'), '1 row');
  assert.equal(nodeSummary('Edit 1 cell', 'Edit cells'), '1 cell');
  assert.equal(nodeSummary('Reorder columns: units first', 'Reorder columns'), 'units first');
  assert.equal(nodeSummary('Fill nulls in status with "unknown"', 'Fill nulls'), 'in status with "unknown"');
  assert.equal(nodeSummary('Trim carrier', 'Trim / case'), 'Trim carrier');
  assert.equal(nodeSummary('Month of day as m', 'Date part'), 'Month of day as m');
  // a sentence of a file table
  assert.equal(nodeSummary('File shipments.csv', 'File'), 'shipments.csv');
  assert.equal(nodeSummary('Left join carriers on carrier = Carrier Name', 'Join'), 'Left join carriers on carrier = Carrier Name');
});

test('a sentence that says only the name gives way to the catalog sentence, without its full stop', () => {
  assert.equal(nodeSummary('Sort', 'Sort', 'Order rows by columns.'), 'Order rows by columns');
  assert.equal(nodeSummary('', 'Sort', 'Order rows by columns.'), 'Order rows by columns');
  assert.equal(nodeSummary(null, 'Chart'), '');
  assert.equal(nodeSummary('Dedupe this.', ''), 'Dedupe this');
});

test('a name with signs in it is matched as text', () => {
  assert.equal(nodeSummary('Lag / Lead: units by 1', 'Lag / Lead'), 'units by 1');
  assert.equal(nodeSummary('Trim / case: label', 'Trim / case'), 'label');
  assert.equal(nodeSummary('Encode / decode x', 'Encode (x)'), 'Encode / decode x');
});

test('typed rows keep a form; the other steps made by hand do not', () => {
  assert.deepEqual(FORM_BY_HAND, ['add_rows']);
  assert.equal(hasForm({ op: 'add_rows', by_hand: true }), true);
  assert.equal(hasForm({ op: 'edit_cells', by_hand: true }), false);
  assert.equal(hasForm({ op: 'delete_rows', by_hand: true }), false);
  assert.equal(hasForm({ op: 'sort' }), true);
  assert.equal(hasForm(null), false);
});

test('every kind of table has an icon of its own kind; a branch shows the filter it splits by', () => {
  assert.equal(tableIcon({ kind: 'branch', steps: [{ op: 'filter' }] }), 'filter');   // a branch of Split in two
  assert.equal(tableIcon({ kind: 'branch', steps: [] }), 'branch');   // a plain Branch (agent page)
  assert.equal(tableIcon({ kind: 'branch' }), 'branch');
  assert.equal(tableIcon({ kind: 'lookup' }), 'link');
  assert.equal(tableIcon({ kind: 'sequence' }), 'hash');
  assert.equal(tableIcon({ kind: 'python' }), 'sql');
  assert.equal(tableIcon({ kind: 'source' }), 'file');
  assert.equal(tableIcon({ kind: 'something new' }), 'table');
  assert.equal(tableIcon(null), 'table');
});

test('the list of tables: each file, then the tables made from it under the table they read first', () => {
  const t = (id, kind, inputs = []) => ({ id, kind, inputs, name: id });
  const tables = [
    t('orders', 'source'), t('carriers', 'source'),
    t('joined', 'join', ['orders', 'carriers']),
    t('orders_yes', 'branch', ['orders']), t('orders_no', 'branch', ['orders']),
    t('by_region', 'group', ['joined']),
    t('days', 'sequence'), t('code', 'python', ['carriers']), t('mapped', 'lookup', ['joined', 'carriers']),
  ];
  assert.deepEqual(tableTree(tables).map((row) => [row.table.id, row.depth]), [
    ['orders', 0], ['joined', 1], ['by_region', 2], ['mapped', 2], ['orders_yes', 1], ['orders_no', 1],
    ['carriers', 0], ['code', 1],
    ['days', 0],
  ]);
});

test('a table whose inputs read each other in a circle, or a deleted one, is still listed once', () => {
  const tables = [{ id: 'a', kind: 'sql', inputs: ['b'] }, { id: 'b', kind: 'sql', inputs: ['a'] }, { id: 'c', kind: 'join', inputs: ['gone'] }];
  const rows = tableTree(tables);
  assert.deepEqual(rows.map((row) => row.table.id).sort(), ['a', 'b', 'c']);
  assert.deepEqual(rows.find((row) => row.table.id === 'c').depth, 0);
});

test('the growth mark: a left or inner join that repeats rows of its first table, never a right, full or cross join', () => {
  const join = (how, grew = true) => ({ kind: 'join', grew, params: how ? { how } : {} });
  assert.equal(repeatsRows(join(null)), true);   // left is the default
  assert.equal(repeatsRows(join('left')), true);
  assert.equal(repeatsRows(join('inner')), true);
  for (const how of ['right', 'full', 'cross']) assert.equal(repeatsRows(join(how)), false, how);
  assert.equal(repeatsRows(join('left', false)), false);
  assert.equal(repeatsRows({ kind: 'group', grew: true, params: {} }), false);
  assert.equal(repeatsRows(null), false);
});

test('the palette offers the other view, fit, the tables and the facts, then what the selected node can do', () => {
  const views = [{ value: 'map', label: 'Map' }, { value: 'flow', label: 'Flow' }];
  const catalog = { steps: [{ op: 'filter', label: 'Filter' }, { op: 'sort', label: 'Sort' }, { op: 'add_rows', label: 'Insert rows', by_hand: true }, { op: 'edit_cells', label: 'Edit cells', by_hand: true }] };
  const table = { id: 't', steps: [
    { id: 'a', op: 'filter', params: { where: { col: 'x', op: '=', value: 1 } } },
    { id: 'b', op: 'sort', params: {}, enabled: false },
    { id: 'c', op: 'edit_cells', params: {} },
    { id: 'd', op: 'add_rows', params: {} },
  ] };
  const titles = (board, more = {}) => commandList({ views, view: 'flow', facts: false, table, board, catalog, ...more }).map((a) => a.title);
  assert.deepEqual(titles(null), ['Map view', 'Fit', 'Hide tables', 'Column facts']);
  assert.deepEqual(titles(null, { view: 'map', facts: true, tablesShown: false }), ['Flow view', 'Show tables', 'Hide column facts']);
  assert.deepEqual(titles('a').slice(4), ['Edit node', 'Turn off node', 'Move node later', 'Split in two', 'Delete node']);
  assert.deepEqual(titles('b').slice(4), ['Edit node', 'Turn on node', 'Move node earlier', 'Move node later', 'Delete node']);
  assert.deepEqual(titles('c').slice(4), ['Turn off node', 'Move node earlier', 'Move node later', 'Delete node']);   // cells typed in the grid: no form
  assert.deepEqual(titles('d').slice(4), ['Edit node', 'Turn off node', 'Move node earlier', 'Delete node']);       // typed rows: their form
  const picked = commandList({ views, view: 'flow', facts: false, table, board: 'b', catalog });
  assert.ok(picked.slice(4).every((action) => action.selection && action.hint === '2 · Sort'));
  assert.deepEqual(picked.find((action) => action.title === 'Move node earlier').arg, 0);
  assert.deepEqual(picked.find((action) => action.title === 'Turn on node').arg, true);
});
