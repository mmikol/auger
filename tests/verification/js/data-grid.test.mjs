// The grid's pure parts the Data view relies on (app/static/js/grid.js): cells pasted from a spreadsheet and
// how a "% of rows where" column of a summary reads.
// Run: .venv/lib/python3.12/site-packages/playwright/driver/node --test tests/verification/js/data-grid.test.mjs
import test from 'node:test';
import assert from 'node:assert/strict';
import { displayText, parseCells } from '../../../app/static/js/grid.js';

test('cells copied from a spreadsheet are read as rows of cells', () => {
  assert.deepEqual(parseCells('Reno NV'), [['Reno NV']]);
  assert.deepEqual(parseCells('a\tb\r\nc\td\r\n'), [['a', 'b'], ['c', 'd']]);
  assert.deepEqual(parseCells('a\tb\nc\td'), [['a', 'b'], ['c', 'd']]);
  // An empty cell stays a cell, also at the end of a line and as a whole line in the middle.
  assert.deepEqual(parseCells('a\t\tc\n\t\t\n'), [['a', '', 'c'], ['', '', '']]);
  assert.deepEqual(parseCells('a\n\nb\n'), [['a'], [''], ['b']]);
  // Old Mac line ends.
  assert.deepEqual(parseCells('a\rb'), [['a'], ['b']]);
});

test('a cell holding a line break, a tab or a quote arrives in one piece', () => {
  assert.deepEqual(parseCells('x\t"Two\nlines"\r\ny\t"say ""hi"""\r\n'), [['x', 'Two\nlines'], ['y', 'say "hi"']]);
  assert.deepEqual(parseCells('"a\tb"\tc'), [['a\tb', 'c']]);
  // A quote in the middle of a cell is just a character.
  assert.deepEqual(parseCells('5" pipe\t6'), [['5" pipe', '6']]);
});

test('a rate reads as a percentage only where the column says so', () => {
  assert.equal(displayText(0.05918106206014075, 'decimal', false, 'percent'), '5.9%');
  assert.equal(displayText(0.19158878504672897, 'decimal', false, 'percent'), '19.2%');
  assert.equal(displayText(0, 'decimal', false, 'percent'), '0.0%');
  assert.equal(displayText(1, 'decimal', false, 'percent'), '100.0%');
  assert.equal(displayText(0.05918106206014075, 'decimal'), '0.05918106206');
  assert.equal(displayText(24070, 'int'), '24,070');
});
