// The small pure rules of the tools around operations (no DOM, no requests): the function list of a formula
// box, named values, saved formulas, the Checks and Note boards, copying boards and saved steps. Tested in
// tests/verification/js/data-tools.test.mjs.
//
// FUNCTION LIST (GET C/functions: [{group, words, name, insert, example, result, args?, expr?, note?}])
//   findFunctions(list, text)         the entries that match every typed word, best first (all when nothing is typed)
//   groupFunctions(groups, list)      [[group, entries]] in the server's order of groups, empty groups left out
//   insertInto(text, from, to, insert, args?)   -> {text, from, to}: `insert` put in place of text[from:to], and
//                                     what to select afterwards: its first argument (a stand-in word such as
//                                     "text" or "value", or one of `args`), else the caret right behind it
//   columnWord(name)                  a column's name as a formula takes it: "units", or "unit price" in quotes
// NAMED VALUES (recipe.values: {name: {kind, value}})
//   valueRef(name) / refName(value)   "{name}" and back (null when the value is anything else)
//   valueList(values)                 [{name, kind, value}] by name
//   valueShown(entry)                 the value as one line of text
//   readValue(kind, text)             -> {value} as PUT C/values takes it, or {error}
//   goodName(name)                    letters, digits and _, at most 40
//   valuesFor(list, want)             the values a field can take: want 'number' | 'text' | 'date' | 'list' |
//                                     'column' | 'any'
// SAVED FORMULAS (recipe.functions: {name: {args, expr, note}})
//   formulaList(functions)            [{name, args, expr, note}] by name
//   readArgs(text)                    "a, b" -> ['a', 'b']
//   formulaCall(name, args)           "margin(a, b)"
// CHECKS (GET C/nodes/{id}/user-checks)
//   checkLine(result)                 -> {tone: 'pass' | 'fail' | 'error', text}: "Pass", "1,204 rows", "Fail", or why
//   checkParams(entry, check)         the settings of a check that its form holds (its fields only)
// NOTE
//   noteSummary(text)                 the first line, for a folded Note board
// COPYING BOARDS
//   pickBoards(picked, order, id, {meta, shift}, anchor)   the boards picked after a Cmd / Shift click on `id`
//   inOrder(picked, order)            the picked boards from top to bottom, the ones that are gone left out
//   copyReport(resp, total)           -> null when every board landed, else {kind, message, hint}
// SAVED STEPS
//   startMap(slots, columns)          {their column: the column here of the same name | null}
//   mapMissing(slots, map)            the slots that still need a column

import { joinList, numberFormat, printNumber, readList, readNumber } from '../../locale.js';

const WORD = /[A-Za-z_][A-Za-z0-9_]*/g;
// The words that stand where a column goes in a function's `insert` (app/functions.py).
export const STAND_INS = ['text', 'value', 'other', 'whole', 'category', 'day', 'moment', 'items', 'items2', 'pairs', 'record', 'json'];

const lower = (text) => String(text === null || text === undefined ? '' : text).toLowerCase();
const count = (n) => numberFormat().format(Number(n));

// ---- the function list ------------------------------------------------------------------------------------

function scoreOf(entry, word) {
  const words = lower(entry.words);
  const name = lower(entry.name);
  if (words === word || name === word) return 100;
  if (words.startsWith(word)) return 90;
  if (name.startsWith(word)) return 85;
  if (words.split(/[^a-z0-9]+/).some((part) => part.startsWith(word))) return 70;
  if (name.split('_').some((part) => part.startsWith(word))) return 60;
  if (words.includes(word) || name.includes(word)) return 50;
  if (lower(entry.note).includes(word) || lower(entry.insert).includes(word) || lower(entry.example).includes(word)) return 30;
  if (lower(entry.group).startsWith(word)) return 20;
  // "days" finds what says "day" ('days between' -> date_diff('day', ...))
  if (word.length > 3 && word.endsWith('s')) return scoreOf(entry, word.slice(0, -1)) * 0.9;
  return 0;
}

export function findFunctions(list, text) {
  const typed = lower(text).split(/\s+/).filter(Boolean);
  if (!typed.length) return list || [];
  const scored = [];
  (list || []).forEach((entry, index) => {
    const scores = typed.map((word) => scoreOf(entry, word));
    if (scores.every((score) => score > 0)) scored.push({ entry, index, score: Math.min(...scores) + Math.max(...scores) / 1000 });
  });
  return scored.sort((a, b) => b.score - a.score || a.index - b.index).map((row) => row.entry);
}

export function groupFunctions(groups, list) {
  const known = groups || [];
  const extra = [...new Set((list || []).map((entry) => entry.group))].filter((group) => !known.includes(group));
  return [...known, ...extra].map((group) => [group, (list || []).filter((entry) => entry.group === group)]).filter(([, entries]) => entries.length);
}

/** Where the first of `words` stands in `text` as a whole word outside quotes: [from, to] | null. */
function firstWord(text, words) {
  let quote = null;
  let i = 0;
  while (i < text.length) {
    const ch = text[i];
    if (quote) {
      if (ch === quote) quote = null;
      i += 1;
    } else if (ch === "'" || ch === '"') {
      quote = ch;
      i += 1;
    } else if (/[A-Za-z_]/.test(ch)) {
      WORD.lastIndex = i;
      const found = WORD.exec(text);
      if (words.includes(found[0])) return [i, i + found[0].length];
      i += found[0].length;
    } else {
      i += 1;
    }
  }
  return null;
}

export function insertInto(text, from, to, insert, args = []) {
  const before = String(text || '');
  const start = Math.max(0, Math.min(from === null || from === undefined ? before.length : from, before.length));
  const end = Math.max(start, Math.min(to === null || to === undefined ? start : to, before.length));
  const next = `${before.slice(0, start)}${insert}${before.slice(end)}`;
  const open = insert.indexOf('(');
  const inside = open < 0 ? null : firstWord(insert.slice(open + 1), [...(args || []), ...STAND_INS]);
  if (!inside) return { text: next, from: start + insert.length, to: start + insert.length };
  return { text: next, from: start + open + 1 + inside[0], to: start + open + 1 + inside[1] };
}

export const columnWord = (name) => (/^[a-z_][a-z0-9_]*$/.test(name) ? name : `"${String(name).replace(/"/g, '""')}"`);

// ---- named values -----------------------------------------------------------------------------------------

const REF = /^\{([A-Za-z0-9_]{1,40})\}$/;
const NAME = /^[A-Za-z0-9_]{1,40}$/;

export const valueRef = (name) => `{${name}}`;
export function refName(value) {
  const found = typeof value === 'string' ? REF.exec(value.trim()) : null;
  return found ? found[1] : null;
}
export const goodName = (name) => typeof name === 'string' && NAME.test(name);

const byName = (a, b) => a.name.localeCompare(b.name);
export const valueList = (values) => Object.entries(values || {}).map(([name, entry]) => ({ name, kind: entry.kind, value: entry.value })).sort(byName);

/** The value as its box shows it (and reads it back): numbers with the locale's decimal mark, lists quote-aware. */
export function valueShown(entry) {
  if (!entry || entry.value === null || entry.value === undefined) return '';
  if (Array.isArray(entry.value)) return joinList(entry.value);
  return typeof entry.value === 'number' ? printNumber(entry.value) : String(entry.value);
}

export function readValue(kind, text) {
  const typed = String(text === null || text === undefined ? '' : text).trim();
  if (!typed) return { error: 'Required' };
  if (kind === 'number') {
    // the locale's marks: "2,5" is 2.5 and never 25; text that reads two ways is refused with both readings
    const read = readNumber(typed);
    return read.error || read.value === null ? { error: read.error || 'Required' } : { value: read.value };
  }
  if (kind === 'date') return /^\d{4}-\d{2}-\d{2}$/.test(typed) ? { value: typed } : { error: 'Format: YYYY-MM-DD' };
  if (kind === 'list') {
    const read = readList(typed);
    if (read.error) return { error: read.error };
    return read.values.length ? { value: read.values } : { error: 'Required' };
  }
  return { value: typed };
}

export function valuesFor(list, want = 'any') {
  if (want === 'any') return list || [];
  return (list || []).filter((entry) => entry.kind === want);
}

// ---- saved formulas ---------------------------------------------------------------------------------------

export const formulaList = (functions) => Object.entries(functions || {})
  .map(([name, entry]) => ({ name, args: entry.args || [], expr: entry.expr || '', note: entry.note || '' })).sort(byName);
export const readArgs = (text) => String(text || '').split(/[,;\s]+/).map((arg) => arg.trim()).filter(Boolean);   // "a, b" or "a; b"
export const formulaCall = (name, args) => `${name}(${(args || []).join(', ')})`;

// ---- checks -----------------------------------------------------------------------------------------------

export function checkLine(result) {
  if (result.status === 'pass') return { tone: 'pass', text: 'Pass' };
  if (result.status === 'error') return { tone: 'error', text: result.error || 'Not read' };
  if (typeof result.failing !== 'number') return { tone: 'fail', text: 'Fail' };
  return { tone: 'fail', text: `${count(result.failing)} ${result.failing === 1 ? 'row' : 'rows'}` };
}

export function checkParams(entry, check) {
  const out = {};
  for (const field of entry.fields) if (check && check[field.name] !== undefined && check[field.name] !== null) out[field.name] = check[field.name];
  return out;
}

// ---- note -------------------------------------------------------------------------------------------------

export function noteSummary(text) {
  const line = String(text || '').split('\n').map((part) => part.trim()).find(Boolean) || '';
  return line.length <= 80 ? line : `${line.slice(0, 77).trimEnd()}...`;
}

// ---- copying boards ---------------------------------------------------------------------------------------

export const inOrder = (picked, order) => (order || []).filter((id) => (picked || []).includes(id));

export function pickBoards(picked, order, id, { meta = false, shift = false } = {}, anchor = null) {
  const now = inOrder(picked, order);
  if (shift) {
    const from = order.indexOf(anchor !== null && order.includes(anchor) ? anchor : now.length ? now[now.length - 1] : id);
    const to = order.indexOf(id);
    if (to < 0) return now;
    return order.slice(Math.min(from, to), Math.max(from, to) + 1);
  }
  if (meta) {
    // The first Cmd+click keeps the board that was selected and adds the clicked one.
    const base = now.length || anchor === null || anchor === id || !order.includes(anchor) ? now : [anchor];
    return inOrder(base.includes(id) ? base.filter((other) => other !== id) : [...base, id], order);
  }
  return [];
}

export function copyReport(resp, total) {
  const report = (resp && resp.report) || [];
  const failed = report.filter((line) => !line.ok);
  const copied = resp && typeof resp.copied === 'number' ? resp.copied : report.length - failed.length;
  const asked = total || report.length;
  if (!failed.length && copied >= asked) return null;
  const first = failed[0];
  return {
    kind: copied ? 'warn' : 'error',
    message: copied ? `${count(copied)} of ${count(asked)} pasted` : 'Nothing pasted',
    hint: first ? [first.sentence, first.error].filter(Boolean).join(': ') : null,
  };
}

// ---- saved steps ------------------------------------------------------------------------------------------

export function startMap(slots, columns) {
  const names = (columns || []).map((column) => (typeof column === 'string' ? column : column.name));
  const map = {};
  for (const slot of slots || []) {
    map[slot] = names.find((name) => name === slot) || names.find((name) => lower(name) === lower(slot)) || null;
  }
  return map;
}

export const mapMissing = (slots, map) => (slots || []).filter((slot) => !(map && map[slot]));
