// The Map view's editor rules (views/data/code-logic.js): colouring, Tab / Shift+Tab / Enter, the code of a Python
// table as its inputs change, the server's errors, drafts and cell sizes. Expected values are worked out by hand.
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  CELL, INDENT, applyEdit, argumentsFor, cellHeight, draftKey, draftOf, failure, highlight, indent, lineCount, newline,
  outdent, putDraft, readDrafts, starter, tokens, unsaved, visibleLines, withInputs,
} from '../../../app/static/js/views/data/code-logic.js';

const typed = (text) => tokens(text).filter((t) => t.type !== 't').map((t) => [t.type, t.text]);
const run = (text, edit) => ({ text: applyEdit(text, edit), start: edit.start, end: edit.end });

test('keywords, strings, comments and numbers are told apart; the pieces give the code back', () => {
  const code = 'def node(df):\n    # keep the big ones\n    x = df["amount"] > 1.5e3  # big\n    return sql("""SELECT 1 -- not a comment\nFROM df""", df=df)\n';
  assert.equal(tokens(code).map((t) => t.text).join(''), code);
  assert.deepEqual(typed(code), [
    ['k', 'def'], ['c', '# keep the big ones'], ['s', '"amount"'], ['n', '1.5e3'], ['c', '# big'], ['k', 'return'],
    ['s', '"""SELECT 1 -- not a comment\nFROM df"""'],
  ]);
});

test('a # inside a string is not a comment, an escaped quote does not end it, and prefixes belong to the string', () => {
  assert.deepEqual(typed("s = 'a # b \\' c'  # real\n"), [['s', "'a # b \\' c'"], ['c', '# real']]);
  assert.deepEqual(typed('f"{x}" rb\'\\d\' fr"""a"""'), [['s', 'f"{x}"'], ['s', "rb'\\d'"], ['s', 'fr"""a"""']]);
  // a single-quoted string that is not closed stops at the end of its line
  assert.deepEqual(typed('x = "open\ny = 2\n'), [['s', '"open'], ['n', '2']]);
});

test('numbers are not read inside names, and words that only start like keywords are names', () => {
  assert.deepEqual(typed('t1 = df2.x1 + 0x1F + .5 + 10_000 + 3j\nimported = classy or None\n'),
    [['n', '0x1F'], ['n', '.5'], ['n', '10_000'], ['n', '3j'], ['k', 'or'], ['k', 'None']]);
});

test('highlight escapes what html would read and wraps only the coloured pieces', () => {
  assert.equal(highlight('if a<b and c>"<&>":  # <x>'),
    '<span class="tk-k">if</span> a&lt;b <span class="tk-k">and</span> c&gt;<span class="tk-s">"&lt;&amp;&gt;"</span>:  <span class="tk-c"># &lt;x&gt;</span>');
  assert.equal(highlight(''), '');
  assert.equal(lineCount(''), 1);
  assert.equal(lineCount('a\nb\n'), 3);
});

test('Tab at the caret goes to the next stop of four; Shift+Tab takes up to four spaces off', () => {
  // caret after "ab" (column 2): two spaces reach column 4
  assert.deepEqual(run('ab', indent('ab', 2)), { text: 'ab  ', start: 4, end: 4 });
  assert.deepEqual(run('x', indent('x', 0)), { text: '    x', start: 4, end: 4 });
  // the caret at column 6 of "      y" (six spaces): four come off, the caret moves to column 2
  assert.deepEqual(run('      y', outdent('      y', 6)), { text: '  y', start: 2, end: 2 });
  assert.deepEqual(run('  y', outdent('  y', 3)), { text: 'y', start: 1, end: 1 });
  assert.deepEqual(run('\ty', outdent('\ty', 1)), { text: 'y', start: 0, end: 0 });
});

test('Tab and Shift+Tab with lines selected move every line touched, keeping the selection on them', () => {
  const text = 'a\n  b\n\nc\nd';
  // from inside "a" to inside "c": lines a, b, (empty), c; the empty line stays empty
  const tab = indent(text, 1, 9);
  assert.deepEqual(run(text, tab), { text: '    a\n      b\n\n    c\nd', start: 5, end: 21 });
  const back = outdent('    a\n      b\n\n    c\nd', 5, 21);
  assert.deepEqual(run('    a\n      b\n\n    c\nd', back), { text, start: 1, end: 9 });
  // a selection that ends at the very start of a line leaves that line alone
  assert.deepEqual(run('a\nb\nc', indent('a\nb\nc', 0, 2)).text, '    a\nb\nc');
});

test('Enter keeps the indent, adds a stop after a colon and takes one off after return', () => {
  assert.deepEqual(run('def node(df):', newline('def node(df):', 13)), { text: 'def node(df):\n    ', start: 18, end: 18 });
  assert.equal(run('    if x:  # when', newline('    if x:  # when', 17)).text, '    if x:  # when\n        ');
  assert.equal(run('    x = 1', newline('    x = 1', 9)).text, '    x = 1\n    ');
  assert.equal(run('        return df', newline('        return df', 17)).text, '        return df\n    ');
  assert.equal(run('    d = {"a:": 1}', newline('    d = {"a:": 1}', 17)).text, '    d = {"a:": 1}\n    ');
  // Enter with text selected replaces it
  assert.equal(run('ab:cd', newline('ab:cd', 2, 5)).text, 'ab\n');
});

test('a Python table: one argument per input, the starter follows the count, other code only has its arguments changed', () => {
  assert.deepEqual([0, 1, 2, 3, 7].map(argumentsFor), ['', 'df', 'left, right', '*tables', '*tables']);
  assert.equal(starter(1), 'def node(df):\n    return df\n');
  assert.equal(starter(2), 'def node(left, right):\n    return left\n');
  assert.equal(withInputs(starter(1), 2), starter(2));
  assert.equal(withInputs(starter(2), 3), 'def node(*tables):\n    return tables[0]\n');
  const mine = '# mine\ndef node(df):\n    return df.head(3)\n';
  assert.equal(withInputs(mine, 2), '# mine\ndef node(left, right):\n    return df.head(3)\n');
  assert.equal(withInputs('def node(orders, other):\n    return orders\n', 1), 'def node(orders, other):\n    return orders\n');
  assert.equal(withInputs('def node( left,right ):\n    return left\n', 1), 'def node(df):\n    return left\n');
});

test('the server\'s errors are one line, without "did not run", with the line of the code', () => {
  assert.deepEqual(failure({ ok: false, error: "The Python code did not run. Line 3: KeyError: 'x'", line: 3, printed: [] }),
    { message: "Line 3: KeyError: 'x'", line: 3 });
  assert.deepEqual(failure({ error: { code: 'python_error', message: 'The Python code did not run. Line 2: ZeroDivisionError: division by zero', line: 2 } }),
    { message: 'Line 2: ZeroDivisionError: division by zero', line: 2 });
  assert.deepEqual(failure({ error: { message: 'The Python code did not run. It ran longer than 2 seconds.' } }), { message: 'It ran longer than 2 seconds.', line: null });
  assert.deepEqual(failure("The Python code did not run. Line 4: NameError: name 'x' is not defined"), { message: "Line 4: NameError: name 'x' is not defined", line: 4 });
  assert.equal(failure(null), null);
});

test('drafts are kept per table and cell, read back safely, and are unsaved only when they differ', () => {
  assert.equal(draftKey('c_1'), 'auger.map.drafts.c_1');
  let drafts = putDraft({}, 'n1', 's2', { code: 'def node(df):\n    return df\n' });
  drafts = putDraft(drafts, 'n1', 'base', { code: 'x', inputs: ['n2', 'n3'] });
  assert.deepEqual(readDrafts(JSON.stringify(drafts)), drafts);
  assert.deepEqual(draftOf(drafts, 'n1', 'base'), { code: 'x', inputs: ['n2', 'n3'] });
  assert.equal(draftOf(drafts, 'n9', 'base'), null);
  drafts = putDraft(putDraft(drafts, 'n1', 's2', null), 'n1', 'base', null);
  assert.deepEqual(drafts, {});
  assert.deepEqual(readDrafts('not json'), {});
  assert.deepEqual(readDrafts('{"n1": {"s1": {"code": 5}, "s2": {"code": "y", "inputs": [1]}, "s3": {"code": "z"}}, "n2": []}'), { n1: { s3: { code: 'z' } } });
  assert.equal(unsaved(null, 'a'), false);
  assert.equal(unsaved({ code: 'a' }, 'a'), false);
  assert.equal(unsaved({ code: 'b' }, 'a'), true);
  assert.equal(unsaved({ code: 'a', inputs: ['n1', 'n2'] }, 'a', ['n1']), true);
  assert.equal(unsaved({ code: 'a', inputs: ['n1'] }, 'a', ['n1']), false);
});

test('a cell is as tall as its lines (3 to 16 shown), its printed lines (4 at most) and its error', () => {
  assert.equal(CELL.w, 480);
  assert.deepEqual([1, 3, 10, 16, 40].map(visibleLines), [3, 3, 10, 16, 16]);
  // 38 head + 3 x 18 + 12 + 8 = 112
  assert.equal(cellHeight({ lines: 2 }), 112);
  // 38 + 10 x 18 + 12 + (4 x 16 + 10) + 26 + 8 = 338
  assert.equal(cellHeight({ lines: 10, printed: 9, error: true }), 338);
  assert.equal(cellHeight({ lines: 2, inputs: true }), 146);
  assert.equal(cellHeight({ compact: true }), 60);
  assert.equal(INDENT, '    ');
});
