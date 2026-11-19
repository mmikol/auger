// The Map view's languages (views/data/code-lang.js): the pandas | SQL switch, a cell's own language and its badge,
// SQL colouring, Enter in SQL, drafts per language, the requests. Expected values are worked out by hand.
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  DEFAULT_LANG, LANGS, SQL_OP, badgeOf, cellLang, codeTitle, countUnsaved, draftKeyIn, highlightIn, isCodeStep, isLang,
  langKey, langLabel, newlineIn, readLang, runBody, saveTarget, scriptPath, sqlTokens, stepLang, tableCodeTitle, tableLang,
  tableRun,
} from '../../../app/static/js/views/data/code-lang.js';
import { draftKey, failure, highlight, newline } from '../../../app/static/js/views/data/code-logic.js';

const typed = (text) => sqlTokens(text).filter((t) => t.type !== 't').map((t) => [t.type, t.text]);

test('the switch: two languages, pandas first and by default; anything kept that is not one of them reads as pandas', () => {
  assert.deepEqual(LANGS.map((l) => [l.value, l.label]), [['pandas', 'pandas'], ['sql', 'SQL']]);
  assert.equal(DEFAULT_LANG, 'pandas');
  assert.equal(langKey('c_42'), 'auger.map.lang.c_42');
  assert.equal(readLang('sql'), 'sql');
  assert.equal(readLang('pandas'), 'pandas');
  for (const junk of [null, undefined, '', 'SQL', 'python', '{"x":1}']) assert.equal(readLang(junk), 'pandas');
  assert.equal(isLang('sql') && isLang('pandas') && !isLang('Python'), true);
  assert.equal(langLabel('sql'), 'SQL');
  assert.equal(langLabel('pandas'), 'pandas');
});

test('a step or table the user wrote keeps its own language; a form follows the switch', () => {
  assert.equal(stepLang({ op: 'python' }), 'pandas');
  assert.equal(stepLang({ op: SQL_OP }), 'sql');
  assert.equal(stepLang({ op: 'filter' }), null);
  assert.equal(stepLang({ op: 'constructor' }), null);   // a name every object has is no op of code
  assert.equal(stepLang(null), null);
  assert.equal(tableLang({ kind: 'python' }), 'pandas');
  assert.equal(tableLang({ kind: 'sql' }), 'sql');
  assert.equal(tableLang({ kind: 'join' }), null);
  assert.equal(isCodeStep({ op: 'python' }) && isCodeStep({ op: SQL_OP }) && !isCodeStep({ op: 'sort' }), true);
  // the server's word wins, then the cell's own, then the switch
  assert.equal(cellLang({ lang: 'pandas' }, 'sql', 'sql'), 'pandas');
  assert.equal(cellLang({ lang: 'sql' }, null, 'pandas'), 'sql');
  assert.equal(cellLang({}, 'pandas', 'sql'), 'pandas');
  assert.equal(cellLang(null, null, 'sql'), 'sql');
  assert.equal(cellLang(null, null, 'nonsense'), 'pandas');
});

test('the badge: only on code the user wrote, naming its language, marked when the switch shows the other one', () => {
  assert.equal(badgeOf({ edited: false, lang: 'sql' }, null, 'sql'), null);
  assert.equal(badgeOf(null, null, 'pandas'), null);
  assert.deepEqual(badgeOf({ edited: true, lang: 'pandas' }, 'pandas', 'pandas'), { lang: 'pandas', text: 'pandas', other: false });
  assert.deepEqual(badgeOf({ edited: true, lang: 'pandas' }, 'pandas', 'sql'), { lang: 'pandas', text: 'pandas', other: true });
  assert.deepEqual(badgeOf({ edited: true, lang: 'sql' }, 'sql', 'pandas'), { lang: 'sql', text: 'SQL', other: true });
  // before the server answered: the step's own language decides
  assert.deepEqual(badgeOf(null, 'sql', 'sql'), { lang: 'sql', text: 'SQL', other: false });
});

test("Flow's name of a node edited from a form is its language; code written from the start keeps the catalog's name", () => {
  assert.equal(codeTitle({ op: 'python', from: { op: 'filter', params: {} } }), 'pandas');
  assert.equal(codeTitle({ op: SQL_OP, from: { op: 'filter', params: {} } }), 'SQL');
  assert.equal(codeTitle({ op: 'python' }), null);
  assert.equal(codeTitle({ op: 'filter' }), null);
  assert.equal(tableCodeTitle({ kind: 'python', from: { kind: 'group', params: {} } }), 'pandas');
  assert.equal(tableCodeTitle({ kind: 'sql', from: { kind: 'join', params: {} } }), 'SQL');
  assert.equal(tableCodeTitle({ kind: 'sql' }), null);
  assert.equal(tableCodeTitle({ kind: 'join', from: null }), null);
});

test('SQL: keywords in any case, strings, quoted names, both comments and numbers are told apart; the pieces give the code back', () => {
  const code = '-- Filter\nselect "unit price", qty * 1.5e3 AS total\nFROM input /* the node\nbefore */ WHERE city = \'Saint-Étienne\' and n >= .5\n';
  assert.equal(sqlTokens(code).map((t) => t.text).join(''), code);
  assert.deepEqual(typed(code), [
    ['c', '-- Filter'], ['k', 'select'], ['q', '"unit price"'], ['n', '1.5e3'], ['k', 'AS'], ['k', 'FROM'],
    ['c', '/* the node\nbefore */'], ['k', 'WHERE'], ['s', "'Saint-Étienne'"], ['k', 'and'], ['n', '.5'],
  ]);
});

test('SQL: a doubled quote stays inside, -- inside a string is no comment, # is no comment, names are not numbers', () => {
  assert.deepEqual(typed("WHERE note = 'it''s -- fine' # x"), [['k', 'WHERE'], ['s', "'it''s -- fine'"]]);
  assert.deepEqual(typed('SELECT "say ""hi""" FROM t2 WHERE x1 > 0x1F + 10_000'),
    [['k', 'SELECT'], ['q', '"say ""hi"""'], ['k', 'FROM'], ['k', 'WHERE'], ['n', '0x1F'], ['n', '10_000']]);
  // a string or a comment that is not closed runs to the end
  assert.deepEqual(typed("SELECT 'open\nFROM t"), [['k', 'SELECT'], ['s', "'open\nFROM t"]]);
  assert.deepEqual(typed('SELECT 1 /* open'), [['k', 'SELECT'], ['n', '1'], ['c', '/* open']]);
  // an escape string keeps its backslash quote; a word that only starts like a keyword is a name
  assert.deepEqual(typed("SELECT E'a\\'b' AS selected, fromage"), [['k', 'SELECT'], ['s', "E'a\\'b'"], ['k', 'AS']]);
  // words of other scripts are names
  assert.deepEqual(typed('SELECT 数量 FROM 注文'), [['k', 'SELECT'], ['k', 'FROM']]);
});

test('highlightIn picks the rules of the language and escapes what html would read', () => {
  assert.equal(highlightIn('SELECT "a<b" FROM t WHERE x < 1 -- <y>', 'sql'),
    '<span class="tk-k">SELECT</span> <span class="tk-q">"a&lt;b"</span> <span class="tk-k">FROM</span> t <span class="tk-k">WHERE</span> x &lt; <span class="tk-n">1</span> <span class="tk-c">-- &lt;y&gt;</span>');
  const python = 'def node(df):\n    return df  # x';
  assert.equal(highlightIn(python, 'pandas'), highlight(python));
  assert.equal(highlightIn(python, undefined), highlight(python));
  // the same text coloured as SQL: "#" is no comment there, "return" no keyword
  assert.equal(highlightIn('return df  # x', 'sql'), 'return df  # x');
  assert.equal(highlightIn('', 'sql'), '');
});

test('Enter in SQL keeps the indent, one stop more after "("; in pandas it is Python\'s rule', () => {
  const text = 'SELECT a,\n    b';
  assert.deepEqual(newlineIn(text, text.length, text.length, 'sql'), { from: 15, to: 15, insert: '\n    ', start: 20, end: 20 });
  const open = 'WITH x AS (  -- the rows';
  assert.equal(newlineIn(open, open.length, open.length, 'sql').insert, '\n    ');
  const colon = 'CASE WHEN a THEN b ELSE c END:';   // a colon means nothing in SQL
  assert.equal(newlineIn(colon, colon.length, colon.length, 'sql').insert, '\n');
  const py = 'def node(df):';
  assert.deepEqual(newlineIn(py, py.length, py.length, 'pandas'), newline(py, py.length, py.length));
  assert.equal(newlineIn(py, py.length, py.length, 'pandas').insert, '\n    ');
});

test('drafts are kept per language: pandas keeps the key drafts had before, SQL a key of its own', () => {
  assert.equal(draftKeyIn('c_1', 'pandas'), draftKey('c_1'));
  assert.equal(draftKeyIn('c_1', 'pandas'), 'auger.map.drafts.c_1');
  assert.equal(draftKeyIn('c_1', 'sql'), 'auger.map.drafts.c_1.sql');
  assert.equal(countUnsaved([
    { draft: null, code: 'a' },                                 // nothing typed
    { draft: { code: 'a' }, code: 'a' },                        // typed back to what the server holds
    { draft: { code: 'b' }, code: 'a' },                        // 1
    { draft: { code: 'a', inputs: ['t1', 't2'] }, code: 'a', inputs: ['t1'] },   // 2: an input added
    { draft: { code: 'a', inputs: ['t1'] }, code: 'a', inputs: ['t1'] },
  ]), 2);
  assert.equal(countUnsaved([]), 0);
});

test('requests: the script of each language, the dry run in the cell\'s language, how a cell is saved and tried', () => {
  assert.equal(scriptPath('n 1', 'pandas'), '/nodes/n%201/script.py');
  assert.equal(scriptPath('n1', 'sql'), '/nodes/n1/script.sql');
  assert.deepEqual(runBody('SELECT 1', 'sql', 's3', 500), { code: 'SELECT 1', lang: 'sql', step_id: 's3', limit: 500 });
  assert.deepEqual(runBody('x', 'bogus', 's3', 500), { code: 'x', lang: 'pandas', step_id: 's3', limit: 500 });
  assert.equal(saveTarget('s1', { kind: 'source' }, 'sql'), 'step');
  assert.equal(saveTarget('base', { kind: 'source' }, 'pandas'), null);
  assert.equal(saveTarget('base', { kind: 'python' }, 'pandas'), 'python');
  assert.equal(saveTarget('base', { kind: 'sql' }, 'sql'), 'sql');
  assert.equal(saveTarget('base', { kind: 'group' }, 'sql'), 'table');
  assert.equal(saveTarget('base', { kind: 'join' }, 'pandas'), 'table');
  assert.deepEqual(tableRun({ kind: 'join' }, 'sql'), { kind: 'sql', field: 'sql' });
  assert.deepEqual(tableRun({ kind: 'python' }, 'pandas'), { kind: 'python', field: 'code' });
});

test('an SQL error reads like a Python one in its cell: the line, then why', () => {
  // the dry run's answer and a refused save (an ApiError's data), as sqlmode writes them (.build/code-contract.md 3)
  assert.deepEqual(failure({ ok: false, error: 'The SQL did not run. Line 3: there is no column called "x".', line: 3, printed: [] }),
    { message: 'Line 3: there is no column called "x".', line: 3 });
  assert.deepEqual(failure({ error: { code: 'sql_error', message: 'The SQL did not run. Line 2: syntax error at or near "FORM"', line: 2 } }),
    { message: 'Line 2: syntax error at or near "FORM"', line: 2 });
  // no line from DuckDB: none is marked
  assert.deepEqual(failure({ error: { code: 'sql_error', message: 'The SQL did not run. Division of text by a number.' } }),
    { message: 'Division of text by a number.', line: null });
});
