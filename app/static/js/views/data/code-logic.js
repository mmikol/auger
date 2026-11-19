// The Map view's rules, as pure functions: no DOM, no Preact, so they run under `node --test`
// (tests/verification/js/data-map.test.mjs).
//
// COLOURING (code-editor.js draws it under the text)
//   tokens(code) -> [{type, text}]      type 'k' keyword, 's' string, 'c' comment, 'n' number, 't' anything else;
//                                       the texts joined give the code back exactly
//   highlight(code) -> html             the tokens as escaped html, each coloured one in <span class="tk-<type>">
//   lineCount(code)                     lines of the text (an empty text is one line)
//
// TYPING (each answer is an edit {from, to, insert, start, end}: replace from..to by insert, then select start..end)
//   indent(text, start, end)            Tab: spaces to the next stop of 4 at the caret; with lines selected, 4 spaces
//                                       before each of them
//   outdent(text, start, end)           Shift+Tab: up to 4 spaces (or one tab) less before each line touched
//   newline(text, start, end)           Enter: the indent of the line, one stop more after a line ending in ":",
//                                       one less after return / pass / raise / break / continue
//   applyEdit(text, edit) -> text
//
// THE CODE OF A PYTHON TABLE (one argument per input, as app/codegen.py writes it)
//   argumentsFor(count)                 '' | 'df' | 'left, right' | '*tables'
//   starter(count)                      the code a new Python node starts with: its rows passed on
//   withInputs(code, count)             the code for that many inputs: a starter becomes the starter for the
//                                       count, else only the arguments of `def node(...)` change, and only when
//                                       they are one of the four above
//
// WHAT THE SERVER SAID
//   failure(answer)                     {message, line} from a dry run ({ok: false, error, line}) or from an
//                                       ApiError's data ({error: {message, line, detail}}): "Line 3: KeyError: 'x'"
//
// DRAFTS (edits not saved yet, kept in this browser per EDA: auger.map.drafts.<EDA id>)
//   draftKey(caseId)
//   readDrafts(text) -> {tableId: {cellId: {code, inputs?}}}   anything unreadable is left out
//   putDraft(drafts, tableId, cellId, draft | null) -> drafts  a new object; null removes, an empty table goes
//   draftOf(drafts, tableId, cellId) -> draft | null
//   unsaved(draft, code, inputs) -> boolean                   the draft differs from what the server holds
//
// SIZES (the graph places cells as large as their code: flow-layout.js place sizeOf)
//   CELL                                {w, line, head, pad, minLines, maxLines, printed, error}
//   cellHeight({lines, printed, error, compact}) -> px
//   visibleLines(lines)                 how many lines the editor shows before it scrolls

export const INDENT = '    ';
const STOP = INDENT.length;

const KEYWORDS = new Set([
  'False', 'None', 'True', 'and', 'as', 'assert', 'async', 'await', 'break', 'class', 'continue', 'def', 'del', 'elif', 'else',
  'except', 'finally', 'for', 'from', 'global', 'if', 'import', 'in', 'is', 'lambda', 'nonlocal', 'not', 'or', 'pass', 'raise',
  'return', 'try', 'while', 'with', 'yield',
]);
const PREFIX = /^[rRbBuUfF]{1,2}$/;
const NUMBER = /^(?:0[xX][0-9a-fA-F_]+|0[bB][01_]+|0[oO][0-7_]+|(?:\d[\d_]*\.?[\d_]*|\.\d[\d_]*)(?:[eE][+-]?\d+)?[jJ]?)/;
const WORD = /^[A-Za-z_À-￿][\wÀ-￿]*/;

/** The end of a string that opens at `at` with `quote` (one or three characters): the index after it. */
function stringEnd(code, at, quote) {
  let i = at + quote.length;
  while (i < code.length) {
    const c = code[i];
    if (c === '\\') { i += 2; continue; }
    if (quote.length === 1 && c === '\n') return i;   // a single-quoted string ends with its line
    if (code.startsWith(quote, i)) return i + quote.length;
    i += 1;
  }
  return code.length;
}

export function tokens(code) {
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
    if (c === '#') {
      const end = text.indexOf('\n', i);
      const stop = end < 0 ? text.length : end;
      push('c', text.slice(i, stop));
      i = stop;
      continue;
    }
    if (c === '"' || c === "'") {
      const quote = text.startsWith(c.repeat(3), i) ? c.repeat(3) : c;
      const end = stringEnd(text, i, quote);
      push('s', text.slice(i, end));
      i = end;
      continue;
    }
    const word = WORD.exec(text.slice(i, i + 200));
    if (word) {
      const name = word[0];
      const next = text[i + name.length];
      if (PREFIX.test(name) && (next === '"' || next === "'")) {   // r"...", f'...', rb"""..."""
        const at = i + name.length;
        const quote = text.startsWith(next.repeat(3), at) ? next.repeat(3) : next;
        const end = stringEnd(text, at, quote);
        push('s', text.slice(i, end));
        i = end;
        continue;
      }
      push(KEYWORDS.has(name) ? 'k' : 't', name);
      i += name.length;
      continue;
    }
    if (/[0-9.]/.test(c)) {
      const number = NUMBER.exec(text.slice(i, i + 100));
      if (number && number[0] !== '.' && number[0] !== '') {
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

export function highlight(code) {
  return tokens(code).map(({ type, text }) => (type === 't' ? escape(text) : `<span class="tk-${type}">${escape(text)}</span>`)).join('');
}

export const lineCount = (code) => String(code ?? '').split('\n').length;

// ---- typing ----------------------------------------------------------------------------------------------

const lineStart = (text, at) => text.lastIndexOf('\n', at - 1) + 1;
function lineEnd(text, at) {
  const end = text.indexOf('\n', at);
  return end < 0 ? text.length : end;
}
/** The lines a selection touches: from the start of the first to the end of the last (a selection that ends
 *  at the very start of a line leaves that line out). */
function touched(text, start, end) {
  const from = lineStart(text, start);
  const last = end > start && text[end - 1] === '\n' ? end - 1 : end;
  return { from, to: lineEnd(text, Math.max(last, from)) };
}

export function applyEdit(text, edit) {
  return text.slice(0, edit.from) + edit.insert + text.slice(edit.to);
}

export function indent(text, start, end = start) {
  const multi = text.slice(start, end).includes('\n');
  if (!multi) {
    const column = start - lineStart(text, start);
    const spaces = ' '.repeat(STOP - (column % STOP));
    return { from: start, to: end, insert: spaces, start: start + spaces.length, end: start + spaces.length };
  }
  const { from, to } = touched(text, start, end);
  const lines = text.slice(from, to).split('\n');
  const insert = lines.map((line) => (line.length ? INDENT + line : line)).join('\n');
  const firstMoves = lines[0].length ? STOP : 0;
  return { from, to, insert, start: start + firstMoves, end: end + (insert.length - (to - from)) };
}

export function outdent(text, start, end = start) {
  const { from, to } = touched(text, start, end);
  const lines = text.slice(from, to).split('\n');
  const cut = lines.map((line) => (line.startsWith('\t') ? 1 : (/^ */.exec(line)[0].length >= STOP ? STOP : /^ */.exec(line)[0].length)));
  const insert = lines.map((line, i) => line.slice(cut[i])).join('\n');
  const startCol = start - from;
  const begin = from + Math.max(0, startCol - Math.min(cut[0], startCol));
  return { from, to, insert, start: begin, end: Math.max(begin, end - (to - from - insert.length)) };
}

const ENDS_BLOCK = /^\s*(return|pass|raise|break|continue)\b/;

export function newline(text, start, end = start) {
  const from = lineStart(text, start);
  const line = text.slice(from, start);
  let lead = /^[ \t]*/.exec(line)[0];
  const code = line.replace(/#.*$/, '').trimEnd();   // a comment at the end of the line does not count
  if (code.endsWith(':')) lead += INDENT;
  else if (ENDS_BLOCK.test(line) && lead.length >= STOP) lead = lead.slice(0, lead.length - STOP);
  const insert = `\n${lead}`;
  return { from: start, to: end, insert, start: start + insert.length, end: start + insert.length };
}

// ---- the code of a python table ------------------------------------------------------------------------

const ARGS = ['', 'df', 'left, right', '*tables'];
const KNOWN = new Set(ARGS.map((args) => args.replace(/\s+/g, '')));

export const argumentsFor = (count) => ARGS[Math.min(Math.max(count, 0), 3)];

const BODY = ['pd.DataFrame()', 'df', 'left', 'tables[0]'];
export function starter(count) {
  const n = Math.min(Math.max(count, 0), 3);
  return `def node(${ARGS[n]}):\n${INDENT}return ${BODY[n]}\n`;
}
const STARTERS = new Set([0, 1, 2, 3].map((n) => starter(n).trim()));

const DEF = /^(def[ \t]+node[ \t]*\()([^)]*)(\)[ \t]*:)/m;

export function withInputs(code, count) {
  const text = String(code ?? '');
  if (STARTERS.has(text.trim())) return starter(count);
  const found = DEF.exec(text);
  if (!found || !KNOWN.has(found[2].replace(/\s+/g, ''))) return text;
  return text.slice(0, found.index) + found[1] + argumentsFor(count) + found[3] + text.slice(found.index + found[0].length);
}

// ---- what the server said ------------------------------------------------------------------------------

const RAN_NOT = /^The (?:Python code|SQL) did not run\.\s*/;   // the cell says where; its error says why

export function failure(answer) {
  if (!answer) return null;
  if (typeof answer === 'string') return failure({ error: answer });
  const error = answer.error && typeof answer.error === 'object' ? answer.error : answer;
  const text = typeof answer.error === 'string' ? answer.error : error.message || '';
  const said = String(text).replace(RAN_NOT, '').trim();
  const told = /^Line (\d+):/.exec(said);   // a sentence the table's status carries has the line only in its words
  const line = Number.isInteger(error.line) ? error.line : Number.isInteger(answer.line) ? answer.line : told ? Number(told[1]) : null;
  return { message: said || 'Error', line };
}

// ---- drafts ---------------------------------------------------------------------------------------------

export const draftKey = (caseId) => `auger.map.drafts.${caseId}`;

const isDraft = (value) => !!value && typeof value === 'object' && typeof value.code === 'string'
  && (value.inputs === undefined || (Array.isArray(value.inputs) && value.inputs.every((id) => typeof id === 'string')));

export function readDrafts(text) {
  let raw;
  try { raw = JSON.parse(text || '{}'); } catch { return {}; }
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return {};
  const out = {};
  for (const [tableId, cells] of Object.entries(raw)) {
    if (!cells || typeof cells !== 'object' || Array.isArray(cells)) continue;
    const kept = Object.fromEntries(Object.entries(cells).filter(([, value]) => isDraft(value))
      .map(([cell, value]) => [cell, value.inputs ? { code: value.code, inputs: [...value.inputs] } : { code: value.code }]));
    if (Object.keys(kept).length) out[tableId] = kept;
  }
  return out;
}

export function putDraft(drafts, tableId, cellId, draft) {
  const cells = { ...((drafts || {})[tableId] || {}) };
  if (draft) cells[cellId] = draft.inputs ? { code: draft.code, inputs: [...draft.inputs] } : { code: draft.code };
  else delete cells[cellId];
  const out = { ...(drafts || {}) };
  if (Object.keys(cells).length) out[tableId] = cells;
  else delete out[tableId];
  return out;
}

export const draftOf = (drafts, tableId, cellId) => ((drafts || {})[tableId] || {})[cellId] || null;

export function unsaved(draft, code, inputs = null) {
  if (!draft) return false;
  if (draft.code !== code) return true;
  return !!draft.inputs && !!inputs && draft.inputs.join('\n') !== inputs.join('\n');
}

// ---- sizes ----------------------------------------------------------------------------------------------

export const CELL = { w: 480, line: 18, head: 38, pad: 12, minLines: 3, maxLines: 16, printed: 4, printedLine: 16, error: 26, inputs: 34 };

export const visibleLines = (lines) => Math.min(Math.max(lines, CELL.minLines), CELL.maxLines);

export function cellHeight({ lines = 1, printed = 0, error = false, inputs = false, compact = false } = {}) {
  if (compact) return 60;
  const out = printed ? Math.min(printed, CELL.printed) * CELL.printedLine + 10 : 0;
  return CELL.head + (inputs ? CELL.inputs : 0) + visibleLines(lines) * CELL.line + CELL.pad + out + (error ? CELL.error : 0) + 8;
}
