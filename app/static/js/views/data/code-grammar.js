// The code editors' grammars (Monaco's Monarch tokenizers) for pandas (Python), DuckDB SQL and the formula boxes, as
// pure functions: no DOM, no Monaco, so they run under `node --test` (tests/verification/js/data-code-complete.test.mjs).
// The keywords come from the server (GET /api/editor/words: Python's `keyword` module, DuckDB's duckdb_keywords()),
// never from a list kept here. Token types: keyword, string, comment, number, name (a "quoted name"), value (a
// {named value} of a formula), delimiter, operator, identifier (code-theme.js colours them).
//
//   pythonGrammar(words)            Python: # comments, strings ('', "", ''' ''', """ """, with r b u f prefixes),
//                                   numbers, the keywords of the Python that runs the code
//   sqlGrammar(words, {formula})    DuckDB SQL: -- and /* */ comments, 'strings' ('' inside, E'\n'), "quoted names"
//                                   ("" inside), numbers; DuckDB's reserved keywords (and those that name types and
//                                   functions) in any case, its unreserved ones only in capitals (OVER, PARTITION,
//                                   ROWS, NULLS ...), since unreserved words are also names of columns (year,
//                                   name, value). A formula also knows {named values}.
//   sqlKeywords(words) -> {any, upper}   the two lists above, each word in the cases it is coloured in

const IDENT_START = '[A-Za-z_\\u00C0-\\uFFFF]';
const IDENT_REST = '[\\w$\\u00C0-\\uFFFF]*';
const forms = (word) => [...new Set([word.toLowerCase(), word.toUpperCase(), word[0].toUpperCase() + word.slice(1).toLowerCase()])];

export function sqlKeywords(words) {
  const duck = (words && words.duckdb) || {};
  const any = new Set(), upper = new Set();
  for (const entry of duck.keywords || []) {
    const name = typeof entry === 'string' ? entry : entry && entry.name;
    if (!name) continue;
    if (entry.category === 'unreserved') upper.add(name.toUpperCase());
    else for (const form of forms(name)) any.add(form);
  }
  for (const type of duck.types || []) if (/^[A-Za-z_][A-Za-z0-9_]*$/.test(type)) upper.add(type.toUpperCase());
  return { any: [...any].sort(), upper: [...upper].filter((word) => !any.has(word)).sort() };
}

export function sqlGrammar(words, { formula = false } = {}) {
  const { any, upper } = sqlKeywords(words);
  return {
    defaultToken: '',
    tokenPostfix: '',
    keywords: any,
    upperKeywords: upper,
    brackets: [
      { open: '(', close: ')', token: 'delimiter.parenthesis' },
      { open: '[', close: ']', token: 'delimiter.square' },
      { open: '{', close: '}', token: 'delimiter.curly' },
    ],
    tokenizer: {
      root: [
        [/--.*$/, 'comment'],
        [/\/\*/, 'comment', '@block'],
        [/[eE]'/, 'string', '@escaped'],
        [/'/, 'string', '@text'],
        [/"/, 'name', '@quoted'],
        ...(formula ? [[/\{[A-Za-z0-9_]{1,40}\}/, 'value']] : []),
        [/0[xX][0-9a-fA-F_]+/, 'number'],
        [/(?:\d[\d_]*(?:\.[\d_]*)?|\.\d[\d_]*)(?:[eE][+-]?\d+)?/, 'number'],
        [new RegExp(`${IDENT_START}${IDENT_REST}`), { cases: { '@keywords': 'keyword', '@upperKeywords': 'keyword', '@default': 'identifier' } }],
        [/[()[\]{}]/, '@brackets'],
        [/[,;.]/, 'delimiter'],
        [/[+\-*/%<>=!|&~^:@#]+/, 'operator'],
        [/\s+/, 'white'],
      ],
      block: [[/[^*]+/, 'comment'], [/\*\//, 'comment', '@pop'], [/\*/, 'comment']],
      text: [[/[^']+/, 'string'], [/''/, 'string'], [/'/, 'string', '@pop']],
      escaped: [[/[^\\']+/, 'string'], [/\\./, 'string'], [/'/, 'string', '@pop']],
      quoted: [[/[^"]+/, 'name'], [/""/, 'name'], [/"/, 'name', '@pop']],
    },
  };
}

export function pythonGrammar(words) {
  const py = (words && words.python) || {};
  return {
    defaultToken: '',
    tokenPostfix: '',
    keywords: [...(py.keywords || [])],
    brackets: [
      { open: '(', close: ')', token: 'delimiter.parenthesis' },
      { open: '[', close: ']', token: 'delimiter.square' },
      { open: '{', close: '}', token: 'delimiter.curly' },
    ],
    tokenizer: {
      root: [
        [/#.*$/, 'comment'],
        [/[rRbBuUfF]{0,2}"""/, 'string', '@double3'],
        [/[rRbBuUfF]{0,2}'''/, 'string', '@single3'],
        [/[rRbBuUfF]{0,2}"$/, 'string'],
        [/[rRbBuUfF]{0,2}'$/, 'string'],
        [/[rRbBuUfF]{0,2}"/, 'string', '@double'],
        [/[rRbBuUfF]{0,2}'/, 'string', '@single'],
        [/0[xX][0-9a-fA-F_]+|0[bB][01_]+|0[oO][0-7_]+/, 'number'],
        [/(?:\d[\d_]*\.?[\d_]*|\.\d[\d_]*)(?:[eE][+-]?\d+)?[jJ]?/, 'number'],
        [new RegExp(`${IDENT_START}[\\w\\u00C0-\\uFFFF]*`), { cases: { '@keywords': 'keyword', '@default': 'identifier' } }],
        [/[()[\]{}]/, '@brackets'],
        [/[,:;.]/, 'delimiter'],
        [/[+\-*/%<>=!&|^~@]+/, 'operator'],
        [/\s+/, 'white'],
      ],
      double3: [[/[^\\"]+/, 'string'], [/\\./, 'string'], [/"""/, 'string', '@pop'], [/"/, 'string']],
      single3: [[/[^\\']+/, 'string'], [/\\./, 'string'], [/'''/, 'string', '@pop'], [/'/, 'string']],
      double: [[/[^\\"]+$/, 'string', '@pop'], [/[^\\"]+/, 'string'], [/\\./, 'string'], [/\\$/, 'string'], [/"/, 'string', '@pop']],
      single: [[/[^\\']+$/, 'string', '@pop'], [/[^\\']+/, 'string'], [/\\./, 'string'], [/\\$/, 'string'], [/'/, 'string', '@pop']],
    },
  };
}
