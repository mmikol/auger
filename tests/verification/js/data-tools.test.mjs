// The pure rules of the tools around operations (app/static/js/views/data/tools-logic.js): the function list of
// a formula box, named values, saved formulas, the Checks and Note boards, picking boards to copy, saved steps.
// Every expected value below is written out by hand.
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  checkLine, checkParams, columnWord, copyReport, findFunctions, formulaCall, formulaList, goodName, groupFunctions, inOrder, insertInto,
  mapMissing, noteSummary, pickBoards, readArgs, readValue, refName, startMap, valueList, valueRef, valueShown, valuesFor,
} from '../../../app/static/js/views/data/tools-logic.js';

const LIST = [
  { group: 'Text', words: 'Text before', name: 'split_part', insert: "split_part(text, '-', 1)", example: "split_part('a-b', '-', 1)", result: 'a' },
  { group: 'Text', words: 'Upper case', name: 'upper', insert: 'upper(text)', example: "upper('ab')", result: 'AB' },
  { group: 'Number', words: 'Round', name: 'round', insert: 'round(value, 2)', example: 'round(3.14159, 2)', result: '3.14' },
  { group: 'Number', words: 'Round down', name: 'floor', insert: 'floor(value)', example: 'floor(3.7)', result: '3' },
  { group: 'Date and time', words: 'Days between', name: 'date_diff', insert: "date_diff('day', day, other)", example: "date_diff('day', DATE '2026-01-01', DATE '2026-01-31')", result: '30' },
  { group: 'Saved', words: 'Margin', name: 'margin', insert: 'margin(price, cost)', example: 'margin(price, cost)', result: null, args: ['price', 'cost'], expr: '(price - cost) / price', note: 'Margin' },
];
const names = (list) => list.map((entry) => entry.name);

test('nothing typed lists every function as it came', () => {
  assert.deepEqual(names(findFunctions(LIST, '')), ['split_part', 'upper', 'round', 'floor', 'date_diff', 'margin']);
  assert.deepEqual(names(findFunctions(LIST, '   ')), ['split_part', 'upper', 'round', 'floor', 'date_diff', 'margin']);
});

test('typing narrows by the plain words and by the function name, best first', () => {
  assert.deepEqual(names(findFunctions(LIST, 'round')), ['round', 'floor']);          // "Round" exactly, then "Round down"
  assert.deepEqual(names(findFunctions(LIST, 'days')), ['date_diff']);
  assert.deepEqual(names(findFunctions(LIST, 'diff')), ['date_diff']);                // a part of the name
  assert.deepEqual(names(findFunctions(LIST, 'UPPER')), ['upper']);
  assert.deepEqual(names(findFunctions(LIST, 'marg')), ['margin']);                   // a saved formula
  assert.deepEqual(names(findFunctions(LIST, 'zzz')), []);
});

test('every typed word has to match', () => {
  assert.deepEqual(names(findFunctions(LIST, 'round down')), ['floor']);
  assert.deepEqual(names(findFunctions(LIST, 'text before')), ['split_part']);
  assert.deepEqual(names(findFunctions(LIST, 'round before')), []);
});

test('the groups come in the server\'s order and empty ones are left out', () => {
  const grouped = groupFunctions(['Text', 'Number', 'Date and time', 'Logic', 'Saved'], LIST);
  assert.deepEqual(grouped.map(([group, entries]) => [group, entries.length]), [['Text', 2], ['Number', 2], ['Date and time', 1], ['Saved', 1]]);
  assert.deepEqual(groupFunctions(['Number'], LIST).map(([group]) => group), ['Number', 'Text', 'Date and time', 'Saved']);
});

test('a function lands at the caret with its first argument selected', () => {
  // "units * " + "round(value, 2)": the word value is characters 14..19
  assert.deepEqual(insertInto('units * ', 8, 8, 'round(value, 2)'), { text: 'units * round(value, 2)', from: 14, to: 19 });
  // in the middle of a text, the rest stays behind it
  assert.deepEqual(insertInto('a + b', 2, 2, 'upper(text)'), { text: 'a upper(text)+ b', from: 8, to: 12 });
  // a selection is replaced
  assert.deepEqual(insertInto('a + bbb', 4, 7, 'floor(value)'), { text: 'a + floor(value)', from: 10, to: 15 });
});

test('a quoted first argument is skipped: the stand-in word behind it is selected', () => {
  // date_diff('day', day, other): 'day' in quotes is not the stand-in; the bare day at 17..20 is
  assert.deepEqual(insertInto('', 0, 0, "date_diff('day', day, other)"), { text: "date_diff('day', day, other)", from: 17, to: 20 });
});

test('a saved formula selects its own first argument; a call without one leaves the caret behind it', () => {
  assert.deepEqual(insertInto('', 0, 0, 'margin(price, cost)', ['price', 'cost']), { text: 'margin(price, cost)', from: 7, to: 12 });
  assert.deepEqual(insertInto('x = ', 4, 4, 'today()'), { text: 'x = today()', from: 11, to: 11 });
  assert.deepEqual(insertInto('', null, null, '{tax}'), { text: '{tax}', from: 5, to: 5 });
  assert.deepEqual(insertInto('ab', null, null, '"unit price"'), { text: 'ab"unit price"', from: 14, to: 14 });
});

test('a column goes into a formula bare when it can and in quotes when it must', () => {
  assert.equal(columnWord('units'), 'units');
  assert.equal(columnWord('unit price'), '"unit price"');
  assert.equal(columnWord('Units'), '"Units"');
  assert.equal(columnWord('a"b'), '"a""b"');
});

test('a named value is written {name} and read back only when it stands alone', () => {
  assert.equal(valueRef('tax_rate'), '{tax_rate}');
  assert.equal(refName('{tax_rate}'), 'tax_rate');
  assert.equal(refName(' {tax_rate} '), 'tax_rate');
  assert.equal(refName('price * {tax_rate}'), null);
  assert.equal(refName('{not a name}'), null);
  assert.equal(refName(12), null);
  assert.equal(refName(null), null);
});

test('names are letters, digits and _ of at most 40', () => {
  assert.equal(goodName('tax_rate2'), true);
  assert.equal(goodName('tax rate'), false);
  assert.equal(goodName(''), false);
  assert.equal(goodName('a'.repeat(40)), true);
  assert.equal(goodName('a'.repeat(41)), false);
});

test('the values of a case are listed by name and shown as one line', () => {
  const values = { tax: { kind: 'number', value: 0.2 }, big: { kind: 'list', value: ['East', 'West'] }, cut: { kind: 'date', value: '2026-03-15' } };
  assert.deepEqual(valueList(values), [
    { name: 'big', kind: 'list', value: ['East', 'West'] }, { name: 'cut', kind: 'date', value: '2026-03-15' }, { name: 'tax', kind: 'number', value: 0.2 },
  ]);
  assert.deepEqual(valueList(null), []);
  assert.equal(valueShown({ kind: 'list', value: ['East', 'West'] }), 'East, West');
  assert.equal(valueShown({ kind: 'number', value: 0.2 }), '0.2');
  assert.equal(valueShown(null), '');
});

test('what is typed for a value is read as its kind', () => {
  assert.deepEqual(readValue('number', ' 1,250.5 '), { value: 1250.5 });
  assert.deepEqual(readValue('number', '-3'), { value: -3 });
  assert.deepEqual(readValue('number', 'abc'), { error: 'Not a number' });
  assert.deepEqual(readValue('number', ''), { error: 'Required' });
  assert.deepEqual(readValue('text', ' East '), { value: 'East' });
  assert.deepEqual(readValue('date', '2026-03-15'), { value: '2026-03-15' });
  assert.deepEqual(readValue('date', '15/03/2026'), { error: 'Format: YYYY-MM-DD' });
  assert.deepEqual(readValue('list', 'East, West ,, North'), { value: ['East', 'West', 'North'] });
  assert.deepEqual(readValue('list', '1, 2.5, 30'), { value: [1, 2.5, 30] });       // all numbers: a list of numbers
  assert.deepEqual(readValue('list', '1, two'), { value: ['1', 'two'] });
  assert.deepEqual(readValue('column', 'units'), { value: 'units' });
});

test('a field offers only the values of its kind', () => {
  const list = [{ name: 'a', kind: 'number' }, { name: 'b', kind: 'text' }, { name: 'c', kind: 'number' }];
  assert.deepEqual(valuesFor(list, 'number').map((entry) => entry.name), ['a', 'c']);
  assert.deepEqual(valuesFor(list, 'date'), []);
  assert.deepEqual(valuesFor(list).map((entry) => entry.name), ['a', 'b', 'c']);
});

test('saved formulas: the list, the arguments as typed, the call', () => {
  assert.deepEqual(formulaList({ margin: { args: ['price', 'cost'], expr: '(price - cost) / price', note: 'Margin' }, half: { args: ['x'], expr: 'x / 2' } }), [
    { name: 'half', args: ['x'], expr: 'x / 2', note: '' }, { name: 'margin', args: ['price', 'cost'], expr: '(price - cost) / price', note: 'Margin' },
  ]);
  assert.deepEqual(readArgs('price, cost'), ['price', 'cost']);
  assert.deepEqual(readArgs(' price  cost,'), ['price', 'cost']);
  assert.deepEqual(readArgs(''), []);
  assert.equal(formulaCall('margin', ['price', 'cost']), 'margin(price, cost)');
  assert.equal(formulaCall('now_utc', []), 'now_utc()');
});

test('a check line says pass, or how many rows fail', () => {
  assert.deepEqual(checkLine({ status: 'pass', failing: 0 }), { tone: 'pass', text: 'Pass' });
  assert.deepEqual(checkLine({ status: 'fail', failing: 1204 }), { tone: 'fail', text: '1,204 rows' });
  assert.deepEqual(checkLine({ status: 'fail', failing: 1 }), { tone: 'fail', text: '1 row' });
  assert.deepEqual(checkLine({ status: 'fail', failing: null }), { tone: 'fail', text: 'Fail' });             // a row count has no failing rows
  assert.deepEqual(checkLine({ status: 'error', error: 'There is no column called qty.' }), { tone: 'error', text: 'There is no column called qty.' });
});

test('a check opens in its form with its own settings only', () => {
  const entry = { kind: 'between', fields: [{ name: 'col' }, { name: 'min' }, { name: 'max' }] };
  assert.deepEqual(checkParams(entry, { id: 'k1', kind: 'between', col: 'qty', min: 0, max: null }), { col: 'qty', min: 0 });
  assert.deepEqual(checkParams(entry, null), {});
});

test('a folded note shows its first line', () => {
  assert.equal(noteSummary('\n  Late shipments only \nsecond line'), 'Late shipments only');
  assert.equal(noteSummary(''), '');
  assert.equal(noteSummary(undefined), '');
  assert.equal(noteSummary('x'.repeat(100)), `${'x'.repeat(77)}...`);
});

const ORDER = ['s1', 's2', 's3', 's4', 's5'];

test('Cmd+click adds a board to the picked ones and takes it out again, in path order', () => {
  assert.deepEqual(pickBoards([], ORDER, 's4', { meta: true }), ['s4']);
  assert.deepEqual(pickBoards(['s4'], ORDER, 's2', { meta: true }), ['s2', 's4']);
  assert.deepEqual(pickBoards(['s2', 's4'], ORDER, 's4', { meta: true }), ['s2']);
});

test('the first Cmd+click keeps the board that was selected', () => {
  assert.deepEqual(pickBoards([], ORDER, 's4', { meta: true }, 's2'), ['s2', 's4']);
  assert.deepEqual(pickBoards([], ORDER, 's2', { meta: true }, 's2'), ['s2']);
  assert.deepEqual(pickBoards([], ORDER, 's4', { meta: true }, 'gone'), ['s4']);
});

test('Shift+click picks the run from the selected board, either way', () => {
  assert.deepEqual(pickBoards([], ORDER, 's4', { shift: true }, 's2'), ['s2', 's3', 's4']);
  assert.deepEqual(pickBoards([], ORDER, 's1', { shift: true }, 's3'), ['s1', 's2', 's3']);
  assert.deepEqual(pickBoards([], ORDER, 's3', { shift: true }), ['s3']);
  assert.deepEqual(pickBoards(['s2'], ORDER, 's5', { shift: true }), ['s2', 's3', 's4', 's5']);   // no selected board: from the last picked
});

test('a plain click lets go, and boards that are gone are not counted', () => {
  assert.deepEqual(pickBoards(['s2', 's4'], ORDER, 's3', {}), []);
  assert.deepEqual(inOrder(['s4', 'gone', 's1'], ORDER), ['s1', 's4']);
  assert.deepEqual(inOrder(null, ORDER), []);
});

test('a paste that put every board in says nothing more', () => {
  assert.equal(copyReport({ copied: 2, report: [{ ok: true }, { ok: true }] }, 2), null);
});

test('a paste that left boards out names how many landed and why the first did not', () => {
  const resp = { copied: 1, report: [{ ok: true, sentence: 'Sorted by units' }, { ok: false, sentence: 'Kept rows where carrier is Kestrel', error: 'There is no column called carrier.' }] };
  assert.deepEqual(copyReport(resp, 2), { kind: 'warn', message: '1 of 2 pasted', hint: 'Kept rows where carrier is Kestrel: There is no column called carrier.' });
  assert.deepEqual(copyReport({ copied: 0, report: [{ ok: false, sentence: 'A', error: 'B' }] }, 1), { kind: 'error', message: 'Nothing pasted', hint: 'A: B' });
});

test('saved steps start mapped to the columns of the same name', () => {
  const columns = [{ name: 'Units' }, { name: 'price' }, { name: 'day' }];
  assert.deepEqual(startMap(['units', 'price', 'carrier'], columns), { units: 'Units', price: 'price', carrier: null });
  assert.deepEqual(startMap(['a'], ['a', 'A']), { a: 'a' });        // the exact name wins over another spelling
  assert.deepEqual(mapMissing(['units', 'price', 'carrier'], { units: 'Units', price: 'price', carrier: null }), ['carrier']);
  assert.deepEqual(mapMissing(['units'], { units: 'Units' }), []);
  assert.deepEqual(mapMissing(['units'], null), ['units']);
});
