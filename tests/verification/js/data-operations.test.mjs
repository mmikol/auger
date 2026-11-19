// The lists of operations of the Data view (app/static/js/views/data/operations.js) against the real catalog.
// Run: .venv/lib/python3.12/site-packages/playwright/driver/node --test tests/verification/js/data-operations.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import {
  IN_PATH, MENU_GROUPS, ONE_CLICK, columnOperations, findOperations, groupOperations, menuGroups, operationList, recentOperations, remember, tableStart,
} from '../../../app/static/js/views/data/operations.js';

const root = fileURLToPath(new URL('../../../', import.meta.url));
const catalog = JSON.parse(execFileSync(`${root}.venv/bin/python`, ['-c', 'import json; from app import catalog; print(json.dumps(catalog.catalog()))'], { cwd: root, encoding: 'utf8', maxBuffer: 1 << 24 }));
const list = operationList(catalog);
const first = (text) => findOperations(list, text)[0].id;

const SHOWN = ['pivot', 'describe'];   // the kinds of table a display board shows in place

test('every step, every display board and every kind of table of the catalog is offered once, except what is done by hand', () => {
  assert.deepEqual(operationList(null), []);
  const steps = catalog.steps.filter((step) => !step.by_hand || step.op === 'add_rows');   // rows typed by hand have a form too
  assert.equal(list.filter((entry) => entry.op).length, steps.length);
  assert.deepEqual(list.filter((entry) => entry.kind).map((entry) => entry.kind).sort(),
    catalog.nodes.filter((node) => !node.by_hand || node.kind === 'branch').map((node) => node.kind).filter((kind) => kind !== 'source' && !SHOWN.includes(kind)).sort());
  // Branch is offered though the catalog marks it by hand: made at once where the + stands (agent page, SPEC 47)
  assert.deepEqual(list.filter((entry) => entry.kind === 'branch').map((entry) => [entry.label, entry.group]), [['Branch', 'Combine']]);
  assert.deepEqual(tableStart('branch', 't1'), ['make', 'branch', {}]);
  assert.ok(ONE_CLICK.includes('branch'));
  assert.deepEqual(list.filter((entry) => entry.view).map((entry) => entry.view), ['chart', 'histogram', 'pivot', 'stats', 'table', 'checks', 'text', 'metric']);
  assert.equal(new Set(list.map((entry) => entry.id)).size, list.length);
  assert.equal(new Set(list.map((entry) => entry.label)).size, list.length, 'no two entries read alike');
  assert.equal(list.some((entry) => entry.op === 'edit_cells' || entry.op === 'delete_rows' || entry.kind === 'source'), false);
  const groups = groupOperations(catalog, list);
  assert.deepEqual(groups.map(([group]) => group), ['Show', 'Rows', 'Columns', 'Clean', 'Calculate', 'Reshape', 'Combine', 'Code']);
  assert.deepEqual(groups.map(([group]) => group), MENU_GROUPS);
  assert.deepEqual([...catalog.groups].sort(), [...MENU_GROUPS].sort(), 'every group of the catalog has its place');
  assert.deepEqual(groups[0][1].map((entry) => entry.label), ['Chart', 'Histogram', 'Pivot table', 'Stats', 'Table', 'Checks', 'Note', 'Metric']);
  assert.equal(groups.reduce((n, [, entries]) => n + entries.length, 0), list.length);
  // the menu cuts the long groups: every entry still once, the cut ones right below the group they come from
  const menu = menuGroups(catalog, list);
  assert.deepEqual(menu.map(([group]) => group), ['Show', 'Rows', 'Columns', 'Text', 'Clean', 'Calculate', 'Dates', 'Across rows', 'Reshape', 'Combine', 'Code']);
  assert.equal(menu.reduce((n, [, entries]) => n + entries.length, 0), list.length);
  assert.deepEqual(menu.find(([group]) => group === 'Dates')[1].map((entry) => entry.op).sort(), ['date_add', 'date_diff', 'date_part', 'date_text', 'time_zone']);
  assert.ok(menu.find(([group]) => group === 'Across rows')[1].some((entry) => entry.op === 'moving'));
  assert.ok(menu.find(([group]) => group === 'Text')[1].some((entry) => entry.op === 'extract'));
  assert.ok(menu.every(([, entries]) => entries.length <= 16), 'no group is longer than a screen');
});

test('typing finds the board by its label or by another word for it', () => {
  assert.equal(findOperations(list, '  '), list);
  const found = {
    rank: 'op.rank', lag: 'op.shift', lead: 'op.shift', percent: 'op.share', bin: 'op.bands', bucket: 'op.bands', zscore: 'op.scale',
    dedupe: 'op.dedupe', cumsum: 'op.running', 'moving average': 'op.moving', pivot: 'view.pivot', crosstab: 'view.pivot',
    vlookup: 'kind.join', 'group by': 'kind.group', countif: 'kind.group', 'value counts': 'kind.count_values', correlation: 'kind.relate',
    describe: 'view.stats', melt: 'kind.unpivot', 'if': 'op.if_else', month: 'op.date_part', trim: 'op.text', round: 'op.round',
    transpose: 'kind.transpose', explode: 'kind.explode', union: 'kind.append', sql: 'op.sql', 'sql table': 'kind.sql', chart: 'view.chart', plot: 'view.chart',
    histogram: 'view.histogram', distribution: 'view.histogram', stats: 'view.stats', table: 'view.table', filter: 'op.filter', sort: 'op.sort',
    join: 'kind.join', summarize: 'kind.group', stack: 'kind.append',
  };
  for (const [text, id] of Object.entries(found)) assert.equal(first(text), id, text);
  assert.deepEqual(findOperations(list, 'qqqq'), []);
  // a word match is never drowned by letters that merely appear in order
  assert.equal(findOperations(list, 'lag').some((entry) => entry.op === 'formula'), false);
});

test('the boards used last come first, five at most, each once', () => {
  let ids = [];
  for (const id of ['op.filter', 'view.chart', 'op.rank', 'op.filter', 'kind.join', 'op.bands', 'op.sort']) ids = remember(ids, id);
  assert.deepEqual(ids, ['op.sort', 'op.bands', 'kind.join', 'op.filter', 'op.rank']);
  assert.deepEqual(recentOperations(list, [...ids, 'op.gone']).map((entry) => entry.label), ['Sort', 'Bin', 'Join', 'Filter', 'Rank']);
  assert.deepEqual(recentOperations(list, null), []);
});

test('a column is offered the boards that fit its type, filled in for it', () => {
  const ids = (family) => columnOperations(catalog, { name: 'c', family }).map((item) => item.id);
  const all = ['op.filter', 'op.rename', 'op.set_types', 'op.fill'];
  assert.deepEqual(ids('bool'), ['view.histogram', ...all]);
  assert.deepEqual(ids('int'), ['view.histogram', 'view.chart', 'op.bands', 'op.rank', 'op.running', 'op.share', 'op.round', ...all]);
  assert.deepEqual(ids('decimal'), ids('int'));
  assert.deepEqual(ids('date'), ['view.histogram', 'op.date_part', 'op.date_diff', 'view.chart', ...all]);   // agent page: dates get the Histogram too
  assert.deepEqual(ids('datetime'), ids('date'));
  assert.deepEqual(ids('text'), ['view.histogram', 'view.chart', 'op.map_values', 'op.replace', 'op.split', 'op.extract', ...all]);
  assert.deepEqual(columnOperations(null, { name: 'c', family: 'int' }), []);
  const labels = (family) => columnOperations(catalog, { name: 'c', family }).map((item) => item.label);
  assert.deepEqual(labels('text').slice(0, 6), ['Histogram', 'Chart', 'Map values', 'Replace', 'Split column', 'Substring']);
  assert.deepEqual(labels('date').slice(0, 4), ['Histogram', 'Date part', 'Date difference', 'Chart']);
  assert.deepEqual(labels('int').slice(0, 7), ['Histogram', 'Chart', 'Bin', 'Rank', 'Cumulative sum', 'Percent of total', 'Round']);
  // every step offered is a step of the catalog, and names the column in a field the step has
  for (const family of ['text', 'int', 'date', 'bool']) {
    for (const item of columnOperations(catalog, { name: 'c', family })) {
      if (item.view) {
        assert.ok(catalog.views.some((view) => view.params.type === item.view), item.view);
        continue;
      }
      const step = catalog.steps.find((entry) => entry.op === item.op);
      for (const name of Object.keys(item.params)) assert.ok(step.fields.some((field) => field.name === name), `${item.op}.${name}`);
      assert.match(JSON.stringify(item.params), /"c"/);
      const picker = step.fields.find((field) => field.name === 'col');
      if (picker && picker.families) assert.ok(picker.families.includes(family), `${item.op} takes ${family}`);
    }
  }
  assert.deepEqual(columnOperations(catalog, { name: 'units', family: 'int' })[0], { id: 'view.histogram', label: 'Histogram', view: 'histogram', spec: { col: 'units' } });
  assert.deepEqual(columnOperations(catalog, { name: 'units', family: 'int' }).find((item) => item.op === 'bands').params, { col: 'units' });
  assert.deepEqual(columnOperations(catalog, { name: 'units', family: 'int' }).find((item) => item.op === 'set_types').params, { columns: { units: 'int' } });
});

test('how each kind of table is started', () => {
  for (const kind of IN_PATH) assert.deepEqual(tableStart(kind, 'n1'), ['form', kind, {}]);
  assert.deepEqual(IN_PATH, ['join', 'group', 'append', 'lookup', 'sequence', 'blank']);
  assert.deepEqual(tableStart('unpivot', 'n1'), ['sheet', 'unpivot', { input: 'n1' }]);
  assert.deepEqual(tableStart('sql', 'n1'), ['sheet', 'sql', {}]);
  for (const kind of ONE_CLICK) assert.deepEqual(tableStart(kind, 'n1'), ['make', kind, {}]);
  assert.deepEqual(tableStart('count_values', 'n1'), ['sheet', 'kind', { kind: 'count_values', input: 'n1' }]);
  assert.deepEqual(tableStart('count_values', 'n1', { column: 'carrier' }), ['make', 'count_values', { columns: ['carrier'] }]);
  assert.deepEqual(tableStart('explode', 'n1', { column: 'notes' }), ['sheet', 'kind', { kind: 'explode', input: 'n1', params: { col: 'notes' } }]);
  // every kind of the catalog that needs nothing asked has only optional fields
  for (const kind of ONE_CLICK) assert.ok(catalog.nodes.find((node) => node.kind === kind).fields.every((field) => field.optional), kind);
  // and every kind offered has a way to be started
  for (const entry of list.filter((item) => item.kind)) assert.ok(tableStart(entry.kind, 'n1').length === 3, entry.kind);
});
