// The code editors' pure parts (agent editor): quoting a column for each language, where the caret is, what is
// completed and explained (views/data/code-complete.js), the grammars (code-grammar.js), the theme made from the
// app's colours (code-theme.js) and the columns a node's editor offers (code-columns.js). Every expected value is
// worked out by hand; the names come from several languages and scripts, none from a dataset the app was tried on.
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  caretContext, columnItems, completions, formulaItems, functionItems, functionsByName, hoverFor, keywordItems, memberItems,
  pyString, quoteColumn, quotedAt, signatureOf, sqlName, tableItems, toSnippet,
} from '../../../app/static/js/views/data/code-complete.js';
import { pythonGrammar, sqlGrammar, sqlKeywords } from '../../../app/static/js/views/data/code-grammar.js';
import { TOKEN_VARS, monacoTheme, toHex } from '../../../app/static/js/views/data/code-theme.js';
import { cellTables, inputColumns, stepBefore, tablesColumns } from '../../../app/static/js/views/data/code-columns.js';

// a small answer of GET /api/editor/words, in its shape (app/editor_words.py)
const WORDS = {
  python: { keywords: ['def', 'return', 'if', 'match'], builtins: ['len', 'print'] },
  pandas: {
    DataFrame: [
      { name: 'groupby', kind: 'method', signature: '(by=None, level=None)', doc: 'Group DataFrame using a mapper.' },
      { name: 'shape', kind: 'property', signature: '', doc: 'Return a tuple of the dimensions.' },
    ],
    Series: [
      { name: 'str', kind: 'property', signature: '', doc: 'Vectorized string functions.' },
      { name: 'groupby', kind: 'method', signature: '(by=None)', doc: 'Group Series.' },
    ],
  },
  duckdb: {
    keywords: [{ name: 'select', category: 'reserved' }, { name: 'join', category: 'type_function' }, { name: 'year', category: 'unreserved' },
      { name: 'between', category: 'column_name' }],
    types: ['VARCHAR', 'DATE'],
    functions: [
      { name: 'strftime', type: 'scalar', forms: ['strftime(data DATE, format VARCHAR) → VARCHAR', 'strftime(data TIMESTAMP, format VARCHAR) → VARCHAR'], description: 'Formats a date.', examples: ["strftime(DATE '1992-01-01', '%Y')"] },
      { name: 'sum', type: 'aggregate', forms: ['sum(arg DOUBLE) → DOUBLE'], description: 'Adds up.', examples: [] },
    ],
  },
};

// ---- quoting ---------------------------------------------------------------------------------------------------

test('a column is written the way each language reads it: a Python string literal, a DuckDB quoted name, or bare', () => {
  assert.equal(pyString('Straße'), '"Straße"');
  assert.equal(pyString('say "hi"'), '"say \\"hi\\""');
  assert.equal(pyString("O'Brien", "'"), "'O\\'Brien'");
  assert.equal(pyString('a\\b'), '"a\\\\b"');
  assert.equal(pyString('two\nlines\ttab'), '"two\\nlines\\ttab"');
  assert.equal(sqlName('Ümsatz "brutto"'), '"Ümsatz ""brutto"""');
  assert.equal(sqlName('日付'), '"日付"');
  assert.equal(quoteColumn('Ціна', 'pandas'), '"Ціна"');
  assert.equal(quoteColumn('Ціна', 'sql'), '"Ціна"');
  assert.equal(quoteColumn('Ціна', 'formula'), '"Ціна"');
  assert.equal(quoteColumn('x y', 'plain'), 'x y');
});

// ---- where the caret is ----------------------------------------------------------------------------------------

test('the caret: code, a string (pandas), a quoted name (SQL), a comment, and a member after a dot', () => {
  assert.deepEqual(caretContext('df["ord', 'pandas'), { state: 'string', quote: '"', start: 3, dot: false, word: 'ord' });
  assert.deepEqual(caretContext("df['x\\'y", 'pandas'), { state: 'string', quote: "'", start: 3, dot: false, word: "x\\'y" });
  assert.deepEqual(caretContext('df.gro', 'pandas'), { state: 'code', quote: null, start: -1, dot: true, word: 'gro' });
  assert.deepEqual(caretContext('x = 1.5', 'pandas'), { state: 'code', quote: null, start: -1, dot: false, word: '5' });
  assert.equal(caretContext('total = 3  # the s', 'pandas').state, 'comment');
  assert.equal(caretContext('s = """text "quoted', 'pandas').state, 'string');
  assert.equal(caretContext('s = """done""" + df', 'pandas').state, 'code');
  assert.deepEqual(caretContext('SELECT "a ""b"" c', 'sql'), { state: 'name', quote: '"', start: 7, dot: false, word: 'a ""b"" c' });
  assert.deepEqual(caretContext("WHERE x = 'it''s", 'sql'), { state: 'string', quote: "'", start: 10, dot: false, word: "it''s" });
  assert.equal(caretContext("WHERE x = 'done' AND y", 'sql').state, 'code');
  assert.equal(caretContext('SELECT 1 -- a note', 'sql').state, 'comment');
  assert.equal(caretContext('"price" * 1.1', 'formula').state, 'code');
});

// ---- items -----------------------------------------------------------------------------------------------------

test('columns: quoted for the language; inside an open quote, written to fit in it and replacing from the quote', () => {
  const columns = [{ name: 'Straße', type: 'VARCHAR' }, { name: "O'Brien", family: 'text' }, { name: 'α "β"', type: 'DOUBLE' }];
  assert.deepEqual(columnItems(columns, 'pandas', caretContext('df[', 'pandas')).map((i) => [i.label, i.insert, i.detail, i.from]),
    [['Straße', '"Straße"', 'VARCHAR', undefined], ["O'Brien", '"O\'Brien"', 'text', undefined], ['α "β"', '"α \\"β\\""', 'DOUBLE', undefined]]);
  assert.deepEqual(columnItems(columns, 'pandas', caretContext("df['O", 'pandas')).map((i) => [i.insert, i.from]),
    [["'Straße'", 3], ["'O\\'Brien'", 3], ["'α \"β\"'", 3]]);
  assert.deepEqual(columnItems(columns, 'sql', caretContext('SELECT "', 'sql')).map((i) => [i.insert, i.from]),
    [['"Straße"', 7], ['"O\'Brien"', 7], ['"α ""β"""', 7]]);
  assert.deepEqual(columnItems(columns, 'sql', caretContext("WHERE x = '", 'sql')), []);   // inside a string: a value, not a name
  assert.deepEqual(columnItems([{ name: 'rate', plain: true }], 'formula', caretContext('', 'formula')).map((i) => i.insert), ['rate']);
});

test('DuckDB functions: one item per name with every form; a raw list (one row per form) is gathered the same way', () => {
  const raw = [
    { name: 'left', type: 'scalar', parameters: ['string', 'count'], parameter_types: ['VARCHAR', 'BIGINT'], return_type: 'VARCHAR', description: 'Left-most characters.' },
    { name: 'left', type: 'scalar', parameters: ['string', 'count'], parameter_types: ['VARCHAR', 'BIGINT'], return_type: 'VARCHAR', description: '' },
    { name: 'coalesce', type: 'scalar', parameters: ['x'], parameter_types: ['ANY'], return_type: '', description: '' },
  ];
  assert.equal(signatureOf(raw[0]), 'left(string VARCHAR, count BIGINT) → VARCHAR');
  assert.equal(signatureOf(raw[2]), 'coalesce(x)');
  const byName = functionsByName(raw);
  assert.deepEqual([...byName.keys()], ['left', 'coalesce']);
  assert.deepEqual(byName.get('left').forms, ['left(string VARCHAR, count BIGINT) → VARCHAR']);
  assert.deepEqual(functionsByName(WORDS.duckdb.functions).get('strftime').forms.length, 2);
  const items = functionItems(WORDS.duckdb.functions);
  assert.deepEqual(items.map((i) => [i.label, i.insert, i.snippet, i.detail]),
    [['strftime', 'strftime($0)', true, 'strftime(data DATE, format VARCHAR) → VARCHAR'], ['sum', 'sum($0)', true, 'sum(arg DOUBLE) → DOUBLE']]);
  assert.ok(items[0].doc.includes('Formats a date.') && items[0].doc.includes('strftime(data TIMESTAMP, format VARCHAR) → VARCHAR'));
});

test('pandas members after a dot: methods open their brackets, properties do not', () => {
  assert.deepEqual(memberItems(WORDS.pandas.DataFrame).map((i) => [i.label, i.insert, i.kind, i.detail]),
    [['groupby', 'groupby($0)', 'method', 'groupby(by=None, level=None)'], ['shape', 'shape', 'property', 'property']]);
});

test('keywords: Python\'s with its builtins, DuckDB\'s in capitals', () => {
  assert.deepEqual(keywordItems(WORDS, 'pandas').map((i) => [i.label, i.kind]), [['def', 'keyword'], ['return', 'keyword'], ['if', 'keyword'], ['match', 'keyword'], ['len', 'function'], ['print', 'function']]);
  assert.deepEqual(keywordItems(WORDS, 'sql').map((i) => i.insert), ['SELECT', 'JOIN', 'YEAR', 'BETWEEN']);
  assert.deepEqual(keywordItems(null, 'sql'), []);
});

test('a catalog insert becomes a snippet: the arguments of its call are the tab stops, $ } and \\ escaped', () => {
  assert.equal(toSnippet('left(text, 3)'), 'left(${1:text}, ${2:3})');
  assert.equal(toSnippet("format('{:,.2f}', value)"), "format(${1:'{:,.2f\\}'}, ${2:value})");
  assert.equal(toSnippet("regexp_replace(trim(text), '\\s+', ' ', 'g')"), "regexp_replace(${1:trim(text)}, ${2:'\\\\s+'}, ${3:' '}, ${4:'g'})");
  assert.equal(toSnippet('text || text'), 'text || text');
  assert.equal(toSnippet('now()'), 'now()');
  assert.equal(toSnippet('price * 1.5 $'), 'price * 1.5 \\$');
});

test('formula functions from the catalog, and saved formulas with their arguments; operators are not items', () => {
  const entries = [
    { group: 'Text', name: 'left', words: 'First characters', insert: 'left(text, 3)', example: "left('hello', 3)", result: 'hel' },
    { group: 'Text', name: '||', words: 'Join', insert: 'text || text', example: "'a' || 'b'", result: 'ab' },
    { group: 'Saved', name: 'margin', args: ['price', 'cost'], expr: '(price - cost) / price', note: 'Share kept' },
  ];
  const items = formulaItems(entries);
  assert.deepEqual(items.map((i) => [i.label, i.insert, i.detail, i.doc]), [
    ['left', 'left(${1:text}, ${2:3})', 'First characters', "left('hello', 3) → hel"],
    ['margin', 'margin(${1:price}, ${2:cost})', 'Share kept', 'margin(price, cost) = (price - cost) / price'],
  ]);
});

test('table names for SQL: bare when they can be, quoted when not', () => {
  assert.deepEqual(tableItems(['orders', 'Kunden 2024', 'ventas"x', '']).map((i) => i.insert), ['orders', '"Kunden 2024"', '"ventas""x"']);
});

test('completions put together what fits the caret', () => {
  const columns = [{ name: 'Menge', type: 'BIGINT' }];
  const labels = (args) => completions(args).map((i) => i.label);
  assert.deepEqual(labels({ lang: 'pandas', before: 'df.', columns, words: WORDS }), ['groupby', 'shape', 'str']);
  assert.deepEqual(labels({ lang: 'pandas', before: 'df[', columns, words: WORDS }), ['Menge', 'def', 'return', 'if', 'match', 'len', 'print']);
  assert.deepEqual(labels({ lang: 'pandas', before: 'df["M', columns, words: WORDS }), ['Menge']);
  assert.deepEqual(labels({ lang: 'pandas', before: '# M', columns, words: WORDS }), []);
  assert.deepEqual(labels({ lang: 'sql', before: 'SELECT ', columns, words: WORDS, tables: ['input'] }),
    ['Menge', 'input', 'strftime', 'sum', 'SELECT', 'JOIN', 'YEAR', 'BETWEEN']);
  const formulas = [{ name: 'upper', words: 'Upper case', insert: 'upper(text)', example: "upper('a')", result: 'A' }];
  assert.deepEqual(labels({ lang: 'formula', before: '', columns, words: WORDS, formulas }),
    ['Menge', 'upper', 'strftime', 'sum', 'SELECT', 'JOIN', 'YEAR', 'BETWEEN']);
  assert.deepEqual(labels({ lang: 'sql', before: 'SELECT x.', columns, words: WORDS }), []);   // a table's column after its alias: not guessed
  assert.deepEqual(labels({ lang: 'sql', before: 'SELECT 1', columns: [], words: null }), []);
});

test('hover: a column says its type, a function its forms, a formula function its words and example', () => {
  const columns = [{ name: 'prix unitaire', type: 'DECIMAL(10,2)' }];
  assert.deepEqual(hoverFor({ word: 'prix unitaire', lang: 'sql', columns, words: WORDS }), { title: 'prix unitaire', lines: ['DECIMAL(10,2)'] });
  assert.deepEqual(hoverFor({ word: 'STRFTIME', lang: 'sql', columns, words: WORDS }),
    { title: 'strftime(data DATE, format VARCHAR) → VARCHAR', lines: ['strftime(data TIMESTAMP, format VARCHAR) → VARCHAR', 'Formats a date.'] });
  assert.deepEqual(hoverFor({ word: 'groupby', lang: 'pandas', words: WORDS }), { title: 'groupby(by=None, level=None)', lines: ['Group DataFrame using a mapper.'] });
  const formulas = [{ name: 'left', words: 'First characters', insert: 'left(text, 3)', example: "left('hello', 3)", result: 'hel' }];
  assert.deepEqual(hoverFor({ word: 'left', lang: 'formula', words: WORDS, formulas }), { title: 'First characters', lines: ["left('hello', 3) → hel"] });
  assert.equal(hoverFor({ word: 'nothing_here', lang: 'sql', words: WORDS }), null);
  assert.equal(hoverFor({ word: '', lang: 'sql', words: WORDS }), null);
});

test('the quoted piece under the caret, unquoted: a name with spaces is hovered whole', () => {
  assert.deepEqual(quotedAt('SELECT "a ""b""" FROM t', 9, 'sql'), { text: 'a "b"', start: 7, end: 16 });
  assert.deepEqual(quotedAt("df['naïve \\'x\\''] * 2", 6, 'pandas'), { text: "naïve 'x'", start: 3, end: 16 });
  assert.equal(quotedAt('SELECT x FROM t', 8, 'sql'), null);
  assert.equal(quotedAt('SELECT 1 -- "not a name"', 15, 'sql'), null);
});

// ---- grammars --------------------------------------------------------------------------------------------------

test('SQL keywords come from DuckDB: reserved ones in any case, unreserved ones and types only in capitals', () => {
  const { any, upper } = sqlKeywords(WORDS);
  assert.deepEqual(any, ['BETWEEN', 'Between', 'JOIN', 'Join', 'SELECT', 'Select', 'between', 'join', 'select']);
  assert.deepEqual(upper, ['DATE', 'VARCHAR', 'YEAR']);
  const grammar = sqlGrammar(WORDS, { formula: true });
  assert.deepEqual(grammar.keywords, any);
  assert.deepEqual(grammar.upperKeywords, upper);
  assert.ok(grammar.tokenizer.root.some((rule) => rule[1] === 'value'));             // {named values} in a formula
  assert.ok(!sqlGrammar(WORDS).tokenizer.root.some((rule) => rule[1] === 'value'));   // not in a query
  assert.deepEqual(sqlKeywords(null), { any: [], upper: [] });
});

test('Python keywords come from the Python that runs the code', () => {
  assert.deepEqual(pythonGrammar(WORDS).keywords, ['def', 'return', 'if', 'match']);
  assert.deepEqual(pythonGrammar(null).keywords, []);
});

// ---- theme -----------------------------------------------------------------------------------------------------

test('colours as Monaco takes them: hex, with an alpha when the colour has one', () => {
  assert.equal(toHex('#abc'), '#aabbcc');
  assert.equal(toHex('#067A84'), '#067a84');
  assert.equal(toHex('rgba(6, 122, 132, 0.22)'), '#067a8438');
  assert.equal(toHex('rgb(255 0 0 / 50%)'), '#ff000080');
  assert.equal(toHex('rgb(10, 20, 30)'), '#0a141e');
  assert.equal(toHex('rgba(10, 20, 30, 1)'), '#0a141e');
  assert.equal(toHex('transparent'), null);
  assert.equal(toHex(''), null);
});

test('the theme is the app\'s colours: background, ink, selection, and the colours of the token types', () => {
  const vars = { bg: '#f3f2ef', ink: '#0b0b0b', muted: '#898781', select: 'rgba(6, 122, 132, 0.22)', keyword: '#7a3e9d', string: '#2c6e2c', comment: '#6b6963', number: '#a4471a', name: '#24598f' };
  const theme = monacoTheme(vars, false);
  assert.equal(theme.base, 'vs');
  assert.equal(monacoTheme(vars, true).base, 'vs-dark');
  assert.equal(theme.colors['editor.background'], '#f3f2ef');
  assert.equal(theme.colors['editor.foreground'], '#0b0b0b');
  assert.equal(theme.colors['editor.selectionBackground'], '#067a8438');
  assert.equal(theme.colors['editorLineNumber.foreground'], '#898781');
  const rule = (token) => theme.rules.find((r) => r.token === token);
  assert.deepEqual([rule('keyword').foreground, rule('string').foreground, rule('number').foreground, rule('name').foreground], ['7a3e9d', '2c6e2c', 'a4471a', '24598f']);
  assert.equal(rule('comment').fontStyle, 'italic');
  assert.ok(Object.values(theme.colors).every((c) => /^#[0-9a-f]{6}([0-9a-f]{2})?$/.test(c)));   // nothing unread is passed on
  assert.ok(Object.values(TOKEN_VARS).every((name) => name.startsWith('--')));
});

// ---- the columns of a node -------------------------------------------------------------------------------------

test('a step completes the columns just before it; a table\'s start those of its inputs; SQL names its tables', () => {
  const table = { id: 't9', inputs: ['a', 'b'], steps: [{ id: 's1' }, { id: 's2' }, { id: 's3' }] };
  assert.equal(stepBefore(table, 's1'), 'start');
  assert.equal(stepBefore(table, 's3'), 's2');
  assert.equal(stepBefore(table, 'gone'), 'start');
  const nodes = { a: { columns: [{ name: 'Kunde', type: 'VARCHAR' }, { name: 'id', type: 'BIGINT' }] }, b: { columns: [{ name: 'id', type: 'BIGINT' }, { name: 'Région', type: 'VARCHAR' }] } };
  assert.deepEqual(inputColumns(table, nodes).map((c) => c.name), ['Kunde', 'id', 'Région']);
  assert.deepEqual(tablesColumns([{ id: 'a', name: 'Kunden' }, { id: 'b', name: 'zones' }], nodes),
    [{ name: 'Kunde', type: 'Kunden · VARCHAR' }, { name: 'id', type: 'Kunden · BIGINT' }, { name: 'Région', type: 'zones · VARCHAR' }]);
  assert.deepEqual(cellTables(table, 's2', []), ['input']);
  assert.deepEqual(cellTables(table, 'base', [{ id: 'a', name: 'Kunden' }, { id: 'b', name: 'zones' }]), ['Kunden', 'zones']);
  assert.deepEqual(cellTables(null, 'base', []), []);
});
