// What the code editors offer while typing and on hover, as pure functions: no DOM, no Monaco, so they run under
// `node --test` (tests/verification/js/data-code-complete.test.mjs). code-monaco.js turns the answers into
// Monaco's completion items and hovers. Nothing here is a list of words: the words come from the server
// (GET /api/editor/words: Python's keywords and builtins, pandas' DataFrame / Series members, DuckDB's
// keywords and functions, read from the libraries themselves), from the app's catalog of formula functions
// (GET C/functions) and from the input table's own columns.
//
// QUOTING
//   pyString(text, quote = '"')     a Python string literal: "a \"b\"" (backslash, the quote, line breaks escaped)
//   sqlName(text)                   a DuckDB quoted identifier: "a ""b""" (a double quote doubled)
//   quoteColumn(name, lang)         how a column is written in that language: pandas -> a Python string
//                                   literal (df["x"]), sql / formula -> a quoted identifier, plain -> as it is
//
// WHERE THE CARET IS
//   caretContext(before, lang) -> {state, quote, start, dot, word}
//       before   the text of the line before the caret
//       state    'code' | 'string' (a string literal) | 'name' (inside a "quoted name" of SQL) | 'comment'
//       quote    the quote that opened the string or name; start: its index in `before`
//       dot      the word follows a "." (a member: df.me|)
//       word     the word typed so far
//
// ITEMS: {label, insert, filter?, detail, doc?, kind, sort, snippet?, from?}
//       kind     'column' | 'function' | 'method' | 'property' | 'keyword' | 'formula' | 'table' | 'value'
//       insert   the text put in (a snippet when `snippet`); filter: what typing is matched against
//       from     an index into the line: the item replaces from there to the caret (a quote typed before it)
//   columnItems(columns, lang, ctx)        the input table's columns, quoted for the language (or, inside an open
//                                          quote, written to fit in it and closed)
//   functionItems(functions)               DuckDB's functions, one item per name, its forms in `doc`
//   memberItems(members)                   pandas' members after a dot
//   keywordItems(words, lang)              the language's keywords (and Python's builtins)
//   formulaItems(entries)                  the catalog of formula functions: the catalog's own insert, its words,
//                                          example and result; saved formulas with their arguments
//   tableItems(names)                      table names for a SQL query, quoted when they need it
//   completions({lang, before, columns, words, formulas, tables}) -> items   all of the above that fit the caret
//   toSnippet(insert, args)                a catalog insert as a snippet: the arguments of its call become tab stops
//   signatureOf(fn)                        'left(string VARCHAR, count BIGINT) → VARCHAR'
//   functionsByName(list) -> Map           DuckDB's functions with their forms gathered under one name
//   hoverFor({word, lang, columns, words, formulas}) -> {title, lines} | null

const SORT = { column: '1', formula: '2', function: '3', method: '2', property: '2', table: '1', value: '2', keyword: '4' };

// ---- quoting ------------------------------------------------------------------------------------------------

export function pyString(text, quote = '"') {
  const body = String(text)
    .replace(/\\/g, '\\\\')
    .replace(quote === "'" ? /'/g : /"/g, `\\${quote}`)
    .replace(/\n/g, '\\n').replace(/\r/g, '\\r').replace(/\t/g, '\\t');
  return `${quote}${body}${quote}`;
}

export const sqlName = (text) => `"${String(text).replace(/"/g, '""')}"`;

export function quoteColumn(name, lang) {
  if (lang === 'pandas') return pyString(name);
  if (lang === 'plain') return String(name);
  return sqlName(name);
}

/** A name written as it stands inside an open quote of that language, the closing quote added. */
function insideQuote(name, lang, quote) {
  return lang === 'pandas' ? pyString(name, quote) : sqlName(name);
}

// ---- where the caret is -------------------------------------------------------------------------------------

const WORD_AT_END = /[\p{L}\p{N}_$]*$/u;

export function caretContext(before, lang) {
  const text = String(before ?? '');
  let state = 'code', quote = null, start = -1;
  for (let i = 0; i < text.length; i += 1) {
    const c = text[i];
    if (state === 'code') {
      if (lang === 'pandas' && c === '#') return { state: 'comment', quote: null, start: i, dot: false, word: '' };
      if (lang !== 'pandas' && c === '-' && text[i + 1] === '-') return { state: 'comment', quote: null, start: i, dot: false, word: '' };
      if (c === '"' || c === "'") {
        if (lang === 'pandas' && text.startsWith(c.repeat(3), i)) {
          const end = text.indexOf(c.repeat(3), i + 3);
          if (end < 0) return { state: 'string', quote: c.repeat(3), start: i, dot: false, word: '' };
          i = end + 2;
          continue;
        }
        state = lang !== 'pandas' && c === '"' ? 'name' : 'string';
        quote = c;
        start = i;
      }
    } else if (lang === 'pandas' && c === '\\') {
      i += 1;
    } else if (c === quote) {
      if (lang !== 'pandas' && text[i + 1] === quote) { i += 1; continue; }   // '' or "" inside SQL
      state = 'code'; quote = null; start = -1;
    }
  }
  if (state !== 'code') {
    return { state, quote, start, dot: false, word: text.slice(start + 1) };
  }
  const word = WORD_AT_END.exec(text)[0];
  const head = text.slice(0, text.length - word.length);
  return { state, quote: null, start: -1, dot: /\.\s*$/.test(head) && !/\d\.\s*$/.test(head), word };
}

// ---- items --------------------------------------------------------------------------------------------------

const typeOf = (column) => column.type || column.family || '';

export function columnItems(columns, lang, ctx = { state: 'code' }) {
  const list = Array.isArray(columns) ? columns : [];
  if (ctx.state === 'string' && lang !== 'pandas') return [];
  if (ctx.state === 'comment') return [];
  return list.filter((column) => column && typeof column.name === 'string').map((column) => {
    const open = ctx.state === 'string' || ctx.state === 'name';
    const quote = open ? ctx.quote : null;
    if (open && quote && quote.length > 1) return null;   // a triple-quoted string is text, not a column
    if (column.plain && open) return null;                // an argument of a saved formula is a bare name
    const insert = column.plain ? column.name : open ? insideQuote(column.name, lang, quote) : quoteColumn(column.name, lang);
    return {
      label: column.name, insert, filter: insert, detail: typeOf(column), kind: 'column', sort: SORT.column,
      ...(open ? { from: ctx.start } : {}),
    };
  }).filter(Boolean);
}

export function signatureOf(fn) {
  const params = (fn.parameters || []).map((name, i) => {
    const type = (fn.parameter_types || [])[i];
    return type && type !== 'ANY' ? `${name} ${type}` : name;
  });
  const out = fn.return_type ? ` → ${fn.return_type}` : '';
  return `${fn.name}(${params.join(', ')})${out}`;
}

const gathered = new WeakMap();   // a list of the server's answer -> its functions by name (asked on every hover)

/** DuckDB lists a function once per form; the editors show one entry per name with every form. */
export function functionsByName(list) {
  if (Array.isArray(list) && gathered.has(list)) return gathered.get(list);
  const out = new Map();
  if (Array.isArray(list)) gathered.set(list, out);
  for (const fn of Array.isArray(list) ? list : []) {
    if (!fn || typeof fn.name !== 'string') continue;
    const forms = Array.isArray(fn.forms) ? fn.forms : [signatureOf(fn)];   // the server gathers them already
    const was = out.get(fn.name);
    if (was) {
      for (const form of forms) if (!was.forms.includes(form)) was.forms.push(form);
      if (!was.description && fn.description) was.description = fn.description;
      continue;
    }
    out.set(fn.name, { name: fn.name, type: fn.type || '', description: fn.description || '', examples: fn.examples || [], forms: [...forms] });
  }
  return out;
}

export function functionItems(functions) {
  const byName = functions instanceof Map ? functions : functionsByName(functions);
  return [...byName.values()].map((fn) => ({
    label: fn.name, insert: `${fn.name}($0)`, snippet: true, detail: fn.forms[0], kind: 'function', sort: SORT.function,
    doc: [...fn.forms, fn.description, ...fn.examples.slice(0, 1)].filter(Boolean).join('\n'),
  }));
}

export function memberItems(members) {
  return (Array.isArray(members) ? members : []).filter((m) => m && typeof m.name === 'string').map((m) => {
    const method = m.kind === 'method';
    return {
      label: m.name, insert: method ? `${m.name}($0)` : m.name, snippet: method,
      detail: m.signature ? `${m.name}${m.signature}` : m.kind, doc: m.doc || '', kind: method ? 'method' : 'property', sort: SORT.method,
    };
  });
}

export function keywordItems(words, lang) {
  if (!words) return [];
  if (lang === 'pandas') {
    const py = words.python || {};
    return [
      ...(py.keywords || []).map((word) => ({ label: word, insert: word, detail: 'keyword', kind: 'keyword', sort: SORT.keyword })),
      ...(py.builtins || []).map((word) => ({ label: word, insert: word, detail: 'builtin', kind: 'function', sort: SORT.function })),
    ];
  }
  return ((words.duckdb || {}).keywords || []).map((entry) => {
    const word = typeof entry === 'string' ? entry : entry.name;
    return { label: word.toUpperCase(), insert: word.toUpperCase(), detail: 'keyword', kind: 'keyword', sort: SORT.keyword };
  });
}

const escapeSnippet = (text) => String(text).replace(/[\\$}]/g, (c) => `\\${c}`);

/** The arguments of the first call in `insert`, split at the commas of its own level: [start, end] pairs. */
function callArguments(insert) {
  const open = insert.indexOf('(');
  if (open < 0) return [];
  const parts = [];
  let depth = 0, from = open + 1, quote = null;
  for (let i = open + 1; i < insert.length; i += 1) {
    const c = insert[i];
    if (quote) { if (c === quote) quote = null; continue; }
    if (c === "'" || c === '"') { quote = c; continue; }
    if (c === '(' || c === '[' || c === '{') depth += 1;
    else if (c === ')' || c === ']' || c === '}') {
      if (depth === 0) { parts.push([from, i]); return parts.filter(([a, b]) => insert.slice(a, b).trim() !== ''); }
      depth -= 1;
    } else if (c === ',' && depth === 0) { parts.push([from, i]); from = i + 1; }
  }
  return [];
}

export function toSnippet(insert) {
  const text = String(insert ?? '');
  const args = callArguments(text);
  if (!args.length) return escapeSnippet(text);
  let out = '', at = 0;
  args.forEach(([from, to], i) => {
    const lead = /^\s*/.exec(text.slice(from, to))[0].length;
    out += escapeSnippet(text.slice(at, from + lead));
    out += `\${${i + 1}:${escapeSnippet(text.slice(from + lead, to).trimEnd())}}`;
    at = from + lead + text.slice(from + lead, to).trimEnd().length;
  });
  return out + escapeSnippet(text.slice(at));
}

export function formulaItems(entries) {
  return (Array.isArray(entries) ? entries : []).filter((e) => e && typeof e.name === 'string' && /^[A-Za-z_]/.test(e.name)).map((e) => {
    const saved = Array.isArray(e.args) && typeof e.expr === 'string';
    const insert = saved ? `${e.name}(${e.args.join(', ')})` : e.insert || `${e.name}()`;
    const result = e.result !== null && e.result !== undefined ? ` → ${e.result}` : '';
    return {
      label: e.name, insert: toSnippet(insert), snippet: true, detail: e.words || e.note || '', kind: 'formula', sort: SORT.formula,
      doc: saved ? `${e.name}(${e.args.join(', ')}) = ${e.expr}` : `${e.example || insert}${result}`, description: e.words || e.note || '',
    };
  });
}

export function tableItems(names) {
  return (Array.isArray(names) ? names : []).filter((n) => typeof n === 'string' && n).map((name) => {
    const insert = /^[A-Za-z_][A-Za-z0-9_]*$/.test(name) ? name : sqlName(name);   // as the SQL sheet writes them (sheets.js sqlName)
    return { label: name, insert, filter: insert, detail: 'table', kind: 'table', sort: SORT.table };
  });
}

/** Everything that fits where the caret is, for one editor. */
export function completions({ lang, before, columns = [], words = null, formulas = [], tables = [] }) {
  const ctx = caretContext(before, lang);
  if (ctx.state === 'comment') return [];
  if (ctx.state !== 'code') return columnItems(columns, lang, ctx);
  if (lang === 'pandas') {
    const pandas = (words && words.pandas) || {};
    if (ctx.dot) return memberItems([...(pandas.DataFrame || []), ...(pandas.Series || []).filter((m) => !(pandas.DataFrame || []).some((d) => d.name === m.name))]);
    return [...columnItems(columns, lang, ctx), ...keywordItems(words, lang)];
  }
  if (ctx.dot) return [];
  const duck = (words && words.duckdb) || {};
  return [
    ...columnItems(columns, lang, ctx),
    ...tableItems(tables),
    ...(lang === 'formula' ? formulaItems(formulas) : []),
    ...functionItems(duck.functions || []),
    ...keywordItems(words, lang),
  ];
}

// ---- hover --------------------------------------------------------------------------------------------------

/** The quoted piece of a line that holds `index`: {text (unquoted), start, end} or null. SQL: "names" and
 *  'strings' ("" and '' inside); pandas: '…' and "…" (a backslash escapes). */
export function quotedAt(line, index, lang) {
  const text = String(line ?? '');
  let i = 0;
  while (i < text.length) {
    const c = text[i];
    if ((lang === 'pandas' && c === '#') || (lang !== 'pandas' && c === '-' && text[i + 1] === '-')) return null;
    if (c === '"' || c === "'") {
      let j = i + 1, body = '';
      while (j < text.length) {
        if (lang === 'pandas' && text[j] === '\\' && j + 1 < text.length) { body += text[j + 1]; j += 2; continue; }
        if (text[j] === c) {
          if (lang !== 'pandas' && text[j + 1] === c) { body += c; j += 2; continue; }
          break;
        }
        body += text[j];
        j += 1;
      }
      if (index >= i && index <= j) return { text: body, start: i, end: Math.min(j + 1, text.length) };
      i = j + 1;
      continue;
    }
    i += 1;
  }
  return null;
}

export function hoverFor({ word, lang, columns = [], words = null, formulas = [] }) {
  const name = String(word ?? '');
  if (!name) return null;
  const column = (columns || []).find((c) => c && c.name === name);
  if (column) return { title: name, lines: [typeOf(column)].filter(Boolean) };
  if (lang === 'pandas') {
    const pandas = (words && words.pandas) || {};
    const member = [...(pandas.DataFrame || []), ...(pandas.Series || [])].find((m) => m.name === name);
    return member ? { title: `${member.name}${member.signature || ''}`, lines: [member.doc].filter(Boolean) } : null;
  }
  if (lang === 'formula') {
    const entry = (formulas || []).find((e) => e && e.name === name);
    if (entry) {
      const saved = Array.isArray(entry.args) && typeof entry.expr === 'string';
      const result = entry.result !== null && entry.result !== undefined ? ` → ${entry.result}` : '';
      return saved ? { title: `${entry.name}(${entry.args.join(', ')})`, lines: [entry.expr, entry.note].filter(Boolean) }
        : { title: entry.words || entry.name, lines: [`${entry.example || entry.insert || ''}${result}`].filter(Boolean) };
    }
  }
  const byName = functionsByName(((words && words.duckdb) || {}).functions || []);
  const fn = byName.get(name) || byName.get(name.toLowerCase());
  return fn ? { title: fn.forms[0], lines: [...fn.forms.slice(1, 6), fn.description].filter(Boolean) } : null;
}
