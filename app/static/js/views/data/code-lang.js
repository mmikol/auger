// The Map view's two languages, pandas and SQL, as pure functions: no DOM, no Preact, so they run under
// `node --test` (tests/verification/js/data-map-lang.test.mjs). The shapes the server answers: .build/code-contract.md
// and SPEC 24.6.
//
// THE SWITCH (one per EDA, kept in this browser)
//   LANGS                          [{value: 'pandas', label: 'pandas'}, {value: 'sql', label: 'SQL'}]
//   DEFAULT_LANG                   'pandas'
//   isLang(value)                  'pandas' or 'sql'
//   langLabel(lang)                'pandas' | 'SQL'
//   langKey(caseId)                localStorage key auger.map.lang.<EDA id>
//   readLang(text)                 what was kept; anything else is the default
//
// A CELL'S LANGUAGE
//   SQL_OP                         the op of a step the user wrote in SQL (the server's catalog has it)
//   stepLang(step)                 'pandas' for a step of op python, 'sql' for the SQL op, null for a form step
//   tableLang(table)               'pandas' for a table of kind python, 'sql' for kind sql, null for any other kind
//   isCodeStep(step)               a step the user wrote (either language): Flow opens no form for it
//   cellLang(entry, own, chosen)   the language a cell's code is in: what the server said (entry.lang), else the
//                                  cell's own (stepLang / tableLang), else the switch
//   badgeOf(entry, own, chosen)    {text, other} for a cell the user wrote ("pandas" / "SQL"; other: it is not
//                                  the switch's language), else null
//   codeTitle(step)                Flow's name of a node the user edited from a form: 'pandas' | 'SQL' | null
//   tableCodeTitle(table)          the same for a table's start
//
// COLOURING (code-editor.js draws it under the text; Python's own rules are code-logic.js tokens)
//   sqlTokens(code) -> [{type, text}]   'k' keyword, 's' string, 'c' comment, 'n' number, 'q' quoted name,
//                                       't' anything else; the texts joined give the code back exactly
//   highlightIn(code, lang) -> html     the tokens of that language as escaped html, coloured pieces in
//                                       <span class="tk-<type>">
//   newlineIn(text, start, end, lang)   Enter: Python's rules (code-logic.js newline), or SQL's: the indent of the
//                                       line, one stop more after a line that ends in "("
//
// DRAFTS (kept per language: a draft typed in SQL stays while pandas is shown, and the other way round)
//   draftKeyIn(caseId, lang)       pandas: auger.map.drafts.<EDA id> (the key drafts had before SQL), sql: the
//                                  same key + ".sql"
//   countUnsaved(cells)            [{draft, code, inputs?}] -> how many of them differ from the server
//
// REQUESTS
//   scriptPath(tableId, lang)      '/nodes/<id>/script.py' | '/nodes/<id>/script.sql' (under the EDA's path)
//   runBody(code, lang, stepId, limit)  the body of POST C/nodes/{id}/code/run
//   saveTarget(cellId, table, lang) how a cell is saved: 'step' (PUT steps/{sid}/code with lang), 'python' (PATCH
//                                  the Python table's params.code), 'sql' (PATCH the SQL table's params.sql),
//                                  'table' (PUT C/nodes/{id}/code with lang), null (a file: read only)
//   tableRun(table, lang)          how a table's start is tried out: {kind, field} for POST C/nodes/preview

import { INDENT, highlight, newline } from './code-logic.js';

export const LANGS = [{ value: 'pandas', label: 'pandas' }, { value: 'sql', label: 'SQL' }];
export const DEFAULT_LANG = 'pandas';
export const isLang = (value) => value === 'pandas' || value === 'sql';
export const langLabel = (lang) => (lang === 'sql' ? 'SQL' : 'pandas');
export const langKey = (caseId) => `auger.map.lang.${caseId}`;
export const readLang = (text) => (isLang(text) ? text : DEFAULT_LANG);

// ---- a cell's language -----------------------------------------------------------------------------------

export const SQL_OP = 'sql';
const STEP_LANGS = { python: 'pandas', [SQL_OP]: 'sql' };
const TABLE_LANGS = { python: 'pandas', sql: 'sql' };

export const stepLang = (step) => (step && Object.hasOwn(STEP_LANGS, step.op) ? STEP_LANGS[step.op] : null);
export const tableLang = (table) => (table && Object.hasOwn(TABLE_LANGS, table.kind) ? TABLE_LANGS[table.kind] : null);
export const isCodeStep = (step) => !!stepLang(step);

export function cellLang(entry, own, chosen) {
  if (entry && isLang(entry.lang)) return entry.lang;
  if (isLang(own)) return own;
  return isLang(chosen) ? chosen : DEFAULT_LANG;
}

export function badgeOf(entry, own, chosen) {
  const written = entry ? !!entry.edited : !!own;
  if (!written) return null;
  const lang = cellLang(entry, own, chosen);
  return { lang, text: langLabel(lang), other: lang !== (isLang(chosen) ? chosen : DEFAULT_LANG) };
}

export const codeTitle = (step) => (step && step.from && stepLang(step) ? langLabel(stepLang(step)) : null);
export const tableCodeTitle = (table) => (table && table.from && tableLang(table) ? langLabel(tableLang(table)) : null);

// ---- SQL colouring -----------------------------------------------------------------------------------------

const SQL_KEYWORDS = new Set(`
  ALL ALTER ANALYZE AND ANTI ANY ARRAY AS ASC ASOF AT BETWEEN BIGINT BLOB BOOLEAN BOTH BY CASE CAST CHECK COLLATE COLUMN
  COLUMNS CREATE CROSS CUBE CURRENT CURRENT_DATE CURRENT_TIME CURRENT_TIMESTAMP DATE DECIMAL DEFAULT DELETE DESC DESCRIBE
  DISTINCT DOUBLE ELSE END ESCAPE EXCEPT EXCLUDE EXISTS EXPLAIN EXTRACT FALSE FILTER FIRST FLOAT FOLLOWING FOR FROM FULL
  GLOB GROUP GROUPING HAVING HUGEINT ILIKE IN INNER INSERT INTEGER INTERSECT INTERVAL INTO IS ISNULL JOIN LAST LATERAL
  LEADING LEFT LIKE LIMIT LIST MACRO MAP NATURAL NOT NOTNULL NULL NULLS OFFSET ON OR ORDER OUTER OVER PARTITION PIVOT
  POSITIONAL PRECEDING QUALIFY RANGE RECURSIVE REPLACE RIGHT ROLLUP ROW ROWS SAMPLE SELECT SEMI SET SIMILAR SMALLINT SOME
  STRUCT TABLE THEN TIES TIME TIMESTAMP TIMESTAMPTZ TINYINT TO TRAILING TRUE TRY_CAST UBIGINT UINTEGER UNBOUNDED UNION
  UNIQUE UNNEST UNPIVOT UPDATE USING UUID VALUES VARCHAR VIEW WHEN WHERE WINDOW WITH WITHIN
`.trim().split(/\s+/));
const SQL_NUMBER = /^(?:0[xX][0-9a-fA-F_]+|(?:\d[\d_]*(?:\.[\d_]*)?|\.\d[\d_]*)(?:[eE][+-]?\d+)?)/;
const SQL_WORD = /^[A-Za-z_À-￿][\w$À-￿]*/;

/** The index after a piece quoted by `quote` that opens at `at`; a doubled quote stays inside. */
function quotedEnd(text, at, quote) {
  let i = at + 1;
  while (i < text.length) {
    if (text[i] === quote) {
      if (text[i + 1] === quote) { i += 2; continue; }
      return i + 1;
    }
    i += 1;
  }
  return text.length;
}

export function sqlTokens(code) {
  const text = String(code ?? '');
  const out = [];
  const push = (type, piece) => {
    const last = out[out.length - 1];
    if (last && last.type === type && type === 't') last.text += piece;
    else out.push({ type, text: piece });
  };
  let i = 0;
  while (i < text.length) {
    const c = text[i];
    if (c === '-' && text[i + 1] === '-') {
      const end = text.indexOf('\n', i);
      const stop = end < 0 ? text.length : end;
      push('c', text.slice(i, stop));
      i = stop;
      continue;
    }
    if (c === '/' && text[i + 1] === '*') {
      const end = text.indexOf('*/', i + 2);
      const stop = end < 0 ? text.length : end + 2;
      push('c', text.slice(i, stop));
      i = stop;
      continue;
    }
    if (c === "'") {
      const end = quotedEnd(text, i, "'");
      push('s', text.slice(i, end));
      i = end;
      continue;
    }
    if (c === '"') {
      const end = quotedEnd(text, i, '"');
      push('q', text.slice(i, end));
      i = end;
      continue;
    }
    const word = SQL_WORD.exec(text.slice(i, i + 200));
    if (word) {
      const name = word[0];
      if ((name === 'E' || name === 'e') && text[i + 1] === "'") {   // E'a\'b': an escape string
        let j = i + 2;
        while (j < text.length && text[j] !== "'") j += text[j] === '\\' ? 2 : 1;
        const end = Math.min(j + 1, text.length);
        push('s', text.slice(i, end));
        i = end;
        continue;
      }
      push(SQL_KEYWORDS.has(name.toUpperCase()) ? 'k' : 't', name);
      i += name.length;
      continue;
    }
    if (/[0-9.]/.test(c)) {
      const number = SQL_NUMBER.exec(text.slice(i, i + 100));
      if (number && number[0] && number[0] !== '.') {
        push('n', number[0]);
        i += number[0].length;
        continue;
      }
    }
    push('t', c);
    i += 1;
  }
  return out;
}

const escape = (text) => text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');

export function highlightIn(code, lang) {
  if (lang !== 'sql') return highlight(code);
  return sqlTokens(code).map(({ type, text }) => (type === 't' ? escape(text) : `<span class="tk-${type}">${escape(text)}</span>`)).join('');
}

export function newlineIn(text, start, end = start, lang = DEFAULT_LANG) {
  if (lang !== 'sql') return newline(text, start, end);
  const from = text.lastIndexOf('\n', start - 1) + 1;
  const line = text.slice(from, start);
  let lead = /^[ \t]*/.exec(line)[0];
  if (line.replace(/--.*$/, '').trimEnd().endsWith('(')) lead += INDENT;
  const insert = `\n${lead}`;
  return { from: start, to: end, insert, start: start + insert.length, end: start + insert.length };
}


// ---- drafts -----------------------------------------------------------------------------------------------

export const draftKeyIn = (caseId, lang) => `auger.map.drafts.${caseId}${lang === 'sql' ? '.sql' : ''}`;

export function countUnsaved(cells) {
  let n = 0;
  for (const { draft, code, inputs } of cells || []) {
    if (!draft) continue;
    if (draft.code !== code || (!!draft.inputs && !!inputs && draft.inputs.join('\n') !== inputs.join('\n'))) n += 1;
  }
  return n;
}

// ---- requests ---------------------------------------------------------------------------------------------

export const scriptPath = (tableId, lang) => `/nodes/${encodeURIComponent(tableId)}/script.${lang === 'sql' ? 'sql' : 'py'}`;

export function runBody(code, lang, stepId, limit) {
  return { code, lang: isLang(lang) ? lang : DEFAULT_LANG, step_id: stepId, limit };
}

export function saveTarget(cellId, table, lang) {
  if (cellId !== 'base') return 'step';
  if (!table || table.kind === 'source') return null;
  if (table.kind === 'python' && lang !== 'sql') return 'python';
  if (table.kind === 'sql' && lang === 'sql') return 'sql';
  return 'table';
}

export function tableRun(table, lang) {
  return lang === 'sql' ? { kind: 'sql', field: 'sql' } : { kind: 'python', field: 'code' };
}
