// Behaviour of the pure logic of the Data view's sheets (app/static/js/views/data/sheets.js) against SPEC 12.2, 7, 14.
// Run: .venv/lib/python3.12/site-packages/playwright/driver/node --test tests/verification/js/data-sheets.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  pairsOf, joinBody, swapJoin, takeFor, joinFacts, joinResult,
  sameName, stackSlots, pointAt, cleanMapping, parseEdges, summaryPlan, dimRow, dimOf, pivotForm, pivotPlan,
  layoutOf, rowRole, pickRow, layoutWords, sqlName,
} from '../../../app/static/js/views/data/sheets.js';

const cols = (...names) => ({columns: names.map((name) => ({name}))});
const side = (name, rows, matched, extra = {}) => ({name, rows, matched_rows: matched, unmatched_rows: rows - matched, key_blank: 0, repeated_keys: 0, unmatched: [], ...extra});

test('join: a suggestion is one pair or a two-column key', () => {
  assert.deepEqual(pairsOf({left: 'carrier', right: 'Carrier Name'}), [{left: 'carrier', right: 'Carrier Name'}]);
  assert.deepEqual(pairsOf({pairs: [['a', 'b'], ['c', 'd']]}), [{left: 'a', right: 'b'}, {left: 'c', right: 'd'}]);
  assert.deepEqual(pairsOf(undefined), []);
});

test('join: nothing is asked until both tables and every pair are picked', () => {
  const form = {left: 'n1', right: 'n2', pairs: [{left: 'a', right: 'b'}], how: 'left', match: 'exact', take: null};
  assert.deepEqual(joinBody(form), {left: 'n1', right: 'n2', on: [{left: 'a', right: 'b'}], how: 'left', match: 'exact', take: null});
  assert.equal(joinBody({...form, right: null}), null);
  assert.equal(joinBody({...form, right: 'n1'}), null);
  assert.equal(joinBody({...form, pairs: []}), null);
  assert.equal(joinBody({...form, pairs: [{left: 'a', right: 'b'}, {left: 'c', right: null}]}), null);
  assert.equal(joinBody({...form, how: 'left_only', take: ['x']}).take, null);
});

test('join: swap turns the tables and the pairs around and forgets the picked columns', () => {
  const swapped = swapJoin({left: 'n1', right: 'n2', pairs: [{left: 'a', right: 'b'}], how: 'inner', match: 'loose', take: ['x']});
  assert.deepEqual(swapped, {left: 'n2', right: 'n1', pairs: [{left: 'b', right: 'a'}], how: 'inner', match: 'loose', take: null});
});

test('join: every column ticked is sent as "all"', () => {
  assert.equal(takeFor(['a', 'b'], ['b', 'a']), null);
  assert.deepEqual(takeFor(['a', 'b'], ['b']), ['b']);
  assert.deepEqual(takeFor(['a', 'b'], []), []);
});

test('join: the match report is numbers for each side, and the size of the result', () => {
  const preview = {
    left: side('shipments', 24070, 16783, {key_blank: 12, repeated_keys: 3}), right: side('lanes', 21, 16, {repeated_keys: 0}),
    relationship: 'many-to-many', result_rows: 26262, result_columns: new Array(17),
  };
  assert.deepEqual(joinFacts(preview), [
    {label: 'Rows', left: 24070, right: 21},
    {label: 'Matched', left: 16783, right: 16},
    {label: 'Unmatched', left: 7287, right: 5},
    {label: 'Null keys', left: 12, right: 0},
    {label: 'Duplicate keys', left: 3, right: 0},
  ]);
  assert.deepEqual(joinResult(preview), {rows: 26262, columns: 17, change: 2192});
  assert.equal(joinResult({...preview, result_rows: 24070}).change, 0);
  assert.equal(joinResult({...preview, result_rows: 24000}).change, -70);
});

test('stack: columns line up by name ignoring capitals, gaps stay empty', () => {
  assert.ok(sameName('Origin_DC', 'origin_dc'));
  const slots = stackSlots([cols('dc', 'Units', 'cost'), cols('units', 'origin', 'DC')]);
  assert.deepEqual(slots, [
    {name: 'dc', members: ['dc', 'DC']}, {name: 'Units', members: ['Units', 'units']},
    {name: 'cost', members: ['cost', null]}, {name: 'origin', members: [null, 'origin']},
  ]);
});

test('stack: by position ignores the names; extra columns come last', () => {
  const slots = stackSlots([cols('a', 'b'), cols('x', 'y', 'z')], 'position');
  assert.deepEqual(slots, [{name: 'a', members: ['a', 'x']}, {name: 'b', members: ['b', 'y']}, {name: 'z', members: [null, 'z']}]);
});

const A = {id: 'n1', name: 'shipments', columns: [{name: 'origin_dc'}, {name: 'units'}, {name: 'ship_date'}, {name: 'delivered_date'}]};
const B = {id: 'n4', name: 'dc_daily', columns: [{name: 'dc'}, {name: 'units'}, {name: 'delivered_date'}, {name: 'ship_date'}]};

test('stack: filling a gap is kept in the stacked table, not in the tables that go in', () => {
  const mapping = pointAt([A, B], 'name', null, 'origin_dc', 1, 'dc');
  assert.deepEqual(mapping, {origin_dc: {n4: 'dc'}});
  assert.deepEqual(stackSlots([A, B], 'name', mapping), [
    {name: 'origin_dc', members: ['origin_dc', 'dc']}, {name: 'units', members: ['units', 'units']},
    {name: 'ship_date', members: ['ship_date', 'ship_date']}, {name: 'delivered_date', members: ['delivered_date', 'delivered_date']},
  ]);
  // Taking it back: the column returns to a place of its own and nothing is lined up by hand any more.
  assert.equal(pointAt([A, B], 'name', mapping, 'origin_dc', 1, null), null);
  // Picking what is there already changes nothing.
  assert.equal(pointAt([A, B], 'name', mapping, 'origin_dc', 1, 'dc'), mapping);
});

test('stack: re-pointing a column that other tables fill too swaps the two', () => {
  const mapping = pointAt([A, B], 'name', null, 'ship_date', 1, 'delivered_date');
  assert.deepEqual(mapping, {ship_date: {n4: 'delivered_date'}, delivered_date: {n4: 'ship_date'}});
  const slots = stackSlots([A, B], 'name', mapping);
  assert.deepEqual(slots.find((slot) => slot.name === 'ship_date').members, ['ship_date', 'delivered_date']);
  assert.deepEqual(slots.find((slot) => slot.name === 'delivered_date').members, ['delivered_date', 'ship_date']);
  assert.equal(slots.length, 5);
});

test('stack: a column pushed out of its place, or set to blank, gets a column of its own', () => {
  // dc takes the place of units in dc_daily: its units are not dropped.
  const pushed = pointAt([A, B], 'name', null, 'units', 1, 'dc');
  assert.deepEqual(pushed, {units: {n4: 'dc'}, 'units (dc_daily)': {n4: 'units'}});
  const slots = stackSlots([A, B], 'name', pushed);
  assert.deepEqual(slots.find((slot) => slot.name === 'units').members, ['units', 'dc']);
  assert.deepEqual(slots.find((slot) => slot.name === 'units (dc_daily)').members, [null, 'units']);
  // "blank for rows from dc_daily" on a column both tables have.
  const blanked = pointAt([A, B], 'name', null, 'units', 1, null);
  assert.deepEqual(blanked, {'units (dc_daily)': {n4: 'units'}});
  assert.deepEqual(stackSlots([A, B], 'name', blanked).find((slot) => slot.name === 'units').members, ['units', null]);
  // The first table can be re-pointed as well.
  const first = pointAt([A, B], 'name', null, 'dc', 0, 'origin_dc');
  assert.deepEqual(first, {dc: {n1: 'origin_dc'}});
  assert.deepEqual(stackSlots([A, B], 'name', first)[0], {name: 'dc', members: ['origin_dc', 'dc']});
});

test('stack: by position, a column lined up by hand leaves its position to nobody', () => {
  const X = {id: 'a', name: 'jan', columns: [{name: 'dc'}, {name: 'units'}]};
  const Y = {id: 'b', name: 'feb', columns: [{name: 'qty'}, {name: 'site'}]};
  assert.deepEqual(stackSlots([X, Y], 'position'), [{name: 'dc', members: ['dc', 'qty']}, {name: 'units', members: ['units', 'site']}]);
  const mapping = pointAt([X, Y], 'position', null, 'dc', 1, 'site');
  assert.deepEqual(mapping, {dc: {b: 'site'}, units: {b: 'qty'}});
  assert.deepEqual(stackSlots([X, Y], 'position', mapping), [{name: 'dc', members: ['dc', 'site']}, {name: 'units', members: ['units', 'qty']}]);
});

test('stack: a mapping only keeps what the stacked tables can use', () => {
  assert.equal(cleanMapping({a: {}}), null);
  assert.equal(cleanMapping(null), null);
  assert.deepEqual(cleanMapping({a: {n1: 'x', n9: 'y'}, b: {n9: 'z'}}, [A]), {a: {n1: 'x'}});
  // A column the table no longer has is not placed (the server says so in its own words).
  assert.deepEqual(stackSlots([{id: 't', name: 't', columns: [{name: 'a'}]}, {id: 'u', name: 'u', columns: [{name: 'b'}]}], 'name', {a: {u: 'gone'}}),
    [{name: 'a', members: ['a', null]}, {name: 'b', members: [null, 'b']}]);
});

test('summarize: split points are typed as plain numbers', () => {
  assert.deepEqual(parseEdges('10, 5; 20 5'), [5, 10, 20]);
  assert.equal(parseEdges('5, ten'), null);
  assert.equal(parseEdges(''), null);
});

test('summarize: a plain summary', () => {
  const plan = summaryPlan({by: [{col: 'carrier'}, {col: 'ship_date', grain: 'week'}, {col: null}], aggs: [{agg: 'sum', col: 'units', name: ' Units ', where: null}, {agg: 'count', where: null}]});
  assert.equal(plan.problem, null);
  assert.deepEqual(plan.params, {by: [{col: 'carrier'}, {col: 'ship_date', grain: 'week'}], aggs: [{name: 'Units', agg: 'sum', col: 'units'}, {agg: 'count'}]});
  assert.deepEqual(plan.percents, []);
});

test('summarize: what is missing is said, and nothing is asked', () => {
  assert.match(summaryPlan({by: [], aggs: []}).problem, /Required: Aggregation/);
  assert.match(summaryPlan({by: [], aggs: [{agg: 'sum', col: null}]}).problem, /Required: Column/);
  assert.equal(summaryPlan({by: [], aggs: [{agg: 'sum', col: null}]}).params, null);
  // A % needs its condition; an "only rows where" that was opened needs one too.
  assert.match(summaryPlan({by: [], aggs: [{agg: 'share', where: null}]}).problem, /Required: Where/);
  assert.equal(summaryPlan({by: [], aggs: [{agg: 'count', where: null, filtered: true}]}).params, null);
  assert.notEqual(summaryPlan({by: [], aggs: [{agg: 'count', where: null, filtered: false}]}).params, null);
});

test('summarize: "% of rows where" is a real number of the summary, with any condition the builder can write', () => {
  const late = {sql: '"delivered_date" > "promised_date"'};
  const plan = summaryPlan({by: [{col: 'carrier'}], aggs: [{agg: 'count', where: null, name: ''}, {agg: 'share', where: late, name: ''}]});
  assert.deepEqual(plan.params, {by: [{col: 'carrier'}], aggs: [{agg: 'count'}, {kind: 'share', where: late}]});
  // Where the percent sits among the result's columns (after the group), so the preview can show it as a %.
  assert.deepEqual(plan.percents, [2]);
  const named = summaryPlan({by: [], aggs: [{agg: 'share', where: {col: 'a', op: 'is_blank', value: null}, name: 'Late %'}]});
  assert.deepEqual(named.params.aggs, [{name: 'Late %', kind: 'share', where: {col: 'a', op: 'is_blank', value: null}}]);
  assert.deepEqual(named.percents, [0]);
});

test('summarize: a summary saved as two counts and a formula keeps its numbers and their names', () => {
  const stored = [{name: 'Rows where status is Late', agg: 'count', where: {col: 'status', op: '=', value: 'Late'}}, {name: 'Rows', agg: 'count'}];
  const plan = summaryPlan({by: [{col: 'carrier'}], aggs: stored.map((part) => ({...part, where: part.where || null, filtered: !!part.where}))});
  assert.deepEqual(plan.params.aggs, stored);
});

test('summarize: a condition on a number', () => {
  const some = {any: [{col: 'a', op: '=', value: 1}, {col: 'b', op: '=', value: 2}]};
  const plan = summaryPlan({by: [], aggs: [{agg: 'sum', col: 'units', where: some, filtered: true}]});
  assert.deepEqual(plan.params.aggs, [{agg: 'sum', col: 'units', where: some}]);
});

test('pivot: a column that groups rows, as a row of the sheet and back', () => {
  assert.deepEqual(dimRow('carrier'), {col: 'carrier', grain: null, edges: null});
  assert.deepEqual(dimRow({col: 'ship_date', grain: 'week'}), {col: 'ship_date', grain: 'week', edges: null});
  assert.deepEqual(dimRow({col: 'units', bins: [5, 10]}), {col: 'units', grain: null, edges: '5, 10'});
  assert.deepEqual(dimOf({col: 'units', grain: null, edges: '10 5'}), {col: 'units', bins: [5, 10]});
  assert.deepEqual(dimOf({col: 'ship_date', grain: 'month', edges: null}), {col: 'ship_date', grain: 'month'});
  assert.equal(dimOf({col: null, grain: null, edges: null}), null);
});

test('pivot: a new sheet, and what is still missing', () => {
  const blank = pivotForm();
  assert.deepEqual(blank, {rows: [], across: {col: null, grain: null, edges: null}, values: [{agg: 'count', col: null}], show: 'value', totalRow: false, totalCol: false});
  assert.deepEqual(pivotPlan(blank), {params: null, problem: 'Pick Across'});
  assert.deepEqual(pivotForm({rows: ['carrier']}).rows, [{col: 'carrier', grain: null, edges: null}]);
  const across = {...blank, across: {col: 'status', grain: null, edges: null}};
  assert.deepEqual(pivotPlan(across).params, {rows: [], columns: {col: 'status'}, value: {agg: 'count'}, show: 'value', total_row: false, total_col: false});
  assert.equal(pivotPlan({...across, values: [{agg: 'sum', col: null}]}).problem, 'Pick a column');
  assert.equal(pivotPlan({...across, across: {col: 'units', grain: null, edges: 'a, b'}}).params, null);
});

test('pivot: several rows and values, totals and percentages, and a stored table read back unchanged', () => {
  const stored = {
    rows: [{col: 'carrier'}, {col: 'ship_date', grain: 'month'}], columns: {col: 'units', bins: [10, 20]},
    value: {agg: 'sum', col: 'units'}, more: [{agg: 'count'}, {name: 'Late', agg: 'count', where: {col: 'status', op: '=', value: 'Late'}}],
    show: 'row', total_row: true, total_col: false,
  };
  const form = pivotForm(stored);
  assert.equal(form.values.length, 3);
  assert.equal(form.across.edges, '10, 20');
  assert.deepEqual(pivotPlan(form), {params: stored, problem: null});
  // the count of rows needs no column, and loses the one a total had
  const counted = pivotPlan({...form, values: [{agg: 'count', col: 'units'}]}).params;
  assert.deepEqual(counted.value, {agg: 'count'});
  assert.equal('more' in counted, false);
});

test('import: what each row of the file is under a layout', () => {
  const layout = layoutOf({sheet: 0, header_row: 4, first_row: 5, last_row: null});
  assert.deepEqual([1, 4, 5, 900].map((n) => rowRole(n, layout)), ['skipped', 'header', 'data', 'data']);
  assert.equal(rowRole(9, {...layout, last_row: 8}), 'skipped');
  assert.deepEqual(layoutOf({header_row: null}), {sheet: 0, header_row: null, first_row: 1, last_row: null});
  assert.deepEqual(layoutOf({header_row: 3}), {sheet: 0, header_row: 3, first_row: 4, last_row: null});
});

test('import: clicking rows', () => {
  const layout = {sheet: 0, header_row: 4, first_row: 5, last_row: 8};
  assert.deepEqual(pickRow(layout, 'header', 1), {sheet: 0, header_row: 1, first_row: 2, last_row: 8});
  assert.deepEqual(pickRow(layout, 'header', 8), {sheet: 0, header_row: 8, first_row: 9, last_row: null});
  assert.deepEqual(pickRow(layout, 'first', 2), {sheet: 0, header_row: null, first_row: 2, last_row: 8});
  assert.deepEqual(pickRow(layout, 'first', 6), {sheet: 0, header_row: 4, first_row: 6, last_row: 8});
  assert.deepEqual(pickRow(layout, 'last', 7), {...layout, last_row: 7});
  assert.equal(pickRow(layout, 'last', 3), layout);
  assert.equal(layoutWords(layout), 'Header: row 4 · data: rows 5 to 8');
  assert.match(layoutWords({header_row: null, first_row: 1, last_row: null}), /^No header · data: row 1 to the end$/);
});

test('sql: table names are quoted only when they need it', () => {
  assert.equal(sqlName('shipments'), 'shipments');
  assert.equal(sqlName('carriers Notes'), '"carriers Notes"');
  assert.equal(sqlName('a"b'), '"a""b"');
});
