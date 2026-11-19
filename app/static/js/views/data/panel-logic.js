// Pure helpers of the boards, the column facts and the step forms (no DOM, no requests; tests/verification/js/data-panel.test.mjs).
//
// WORDS
//   say(value)                       a value as it reads in a sentence: "text" in quotes, numbers and dates bare, blank
//   listing(items, limit = 4)        "a, b, c and 2 more"
//   describeFilter(filter, columns?) a Filter of SPEC 2.1 in plain words (the wording of app/filters.py). With the
//                                    table's columns a comparison of two columns reads "a is after b".
//   stepSentence(step, table, effect?, catalog?)   the server's sentence for a step: the one of GET steps/effects
//                                    (it counts what a duplicate removal took out), else state.nodes[id].sentences
//   previewLines(preview, columns, op)   {headline, notes: [text]} for a steps/preview answer that is ok
// FILTER BUILDER  (the `filter` field: a list of conditions and groups one level deep)
//   OPERATORS, operatorsFor(family)  [{op, label, needs: 'value' | 'pair' | 'list' | 'none', vsColumn}] in plain words
//   toBuilder(filter)                -> {join: 'all' | 'any', items: [row | {join, rows: [row]}]} | null when the
//                                    filter was written in a way the builder cannot show
//                                    row = {col, op, value, other}; other = the column compared with, else null
//   fromBuilder(model, columns)      -> Filter | null; rows that are not filled in yet are left out
//   blankRow()                       a new empty condition
//   columnPair / parsePair           the {"sql": '"a" > "b"'} form of a comparison between two columns
// FORMS (catalog entries of GET /api/catalog)
//   shownFields(entry, params)       the fields in use (a field's "when" holds)
//   startParams(entry, params)       params with the defaults of the entry filled in
//   sendParams(entry, params)        params without the fields that are not in use
//   missingField(entry, params)      the first field that still needs an answer, or null
//   readSet(expr) / writeSet(mode, text, family)   the `sets` field: a typed value, a formula, or blank
//   TYPE_FAMILIES, typeSpec(to, old?)   the types a column can be read as, and the TypeSpec a set_types step gets
// VALUES AND RANGES
//   valuesFilter(col, values, hide)  the view filter of a click in the value list: {filter, label}
//   rangeFilter(col, bins, from, to, family)   the view filter of a drag across the histogram: {filter, label}
//   moved(list, from, to)            a copy of the list with one item moved
// FORMS, LESS TEXT
//   briefField(field)                a catalog field with the bracket of its label taken out: {...field, label, note?}

import { formatCount, formatDate, formatNumber, plural } from '../../format.js';
import { filledCases, filledResult } from './form-logic.js';
import { printNumber, readNumber } from '../../locale.js';

const ISO_DATE = /^\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)?$/;
const NUMBERS = ['int', 'decimal'];
const DATES = ['date', 'datetime'];

export const isBlank = (value) => value === null || value === undefined || (typeof value === 'string' && !value.trim());
const isIsoDate = (value) => typeof value === 'string' && ISO_DATE.test(value);

export function say(value) {
  if (isBlank(value)) return 'blank';
  if (typeof value === 'boolean') return value ? 'yes' : 'no';
  if (typeof value === 'number') return String(value);
  return isIsoDate(value) ? value : `"${value}"`;
}

export function listing(items, limit = 4) {
  const list = [...items];
  return list.length <= limit ? list.join(', ') : `${list.slice(0, limit).join(', ')} and ${list.length - limit} more`;
}

export function shorten(text, width = 80) {
  const flat = String(text).split(/\s+/).filter(Boolean).join(' ');
  return flat.length <= width ? flat : `${flat.slice(0, width - 3).trimEnd()}...`;
}

const named = (names, limit = 4) => (names.length === 1 ? `the column ${names[0]}` : `${names.length} columns (${listing(names, limit)})`);
const familyOf = (columns, name) => ((columns || []).find((column) => column.name === name) || {}).family || 'text';
/** Numbers compare with numbers, dates with dates, everything else as text. */
export const familyGroup = (family) => (NUMBERS.includes(family) ? 'number' : DATES.includes(family) ? 'date' : family === 'bool' ? 'bool' : 'text');

// ---- two columns compared ---------------------------------------------------------------------------------

const quoted = (name) => `"${String(name).replace(/"/g, '""')}"`;
const PAIR = /^\s*"((?:[^"]|"")+)"\s*(=|<>|!=|>=|<=|>|<)\s*"((?:[^"]|"")+)"\s*$/;
const PAIR_OPS = ['=', '!=', '>', '>=', '<', '<='];

export function columnPair(col, op, other) {
  return { sql: `${quoted(col)} ${op === '!=' ? '<>' : op} ${quoted(other)}` };
}

export function parsePair(filter) {
  const found = filter && typeof filter.sql === 'string' ? PAIR.exec(filter.sql) : null;
  if (!found) return null;
  const plain = (name) => name.replace(/""/g, '"');
  return { col: plain(found[1]), op: found[2] === '<>' ? '!=' : found[2], other: plain(found[3]) };
}

// ---- filters in words -------------------------------------------------------------------------------------

// The formal operators, as the server (app/filters.py describe_filter), the Filter form and the chips write them.
const WORDS = {
  '=': '=', '!=': '≠', '>': '>', '>=': '≥', '<': '<', '<=': '≤', in: 'In', not_in: 'Not in',
  contains: 'Contains', not_contains: 'Not contains', starts_with: 'Starts with', ends_with: 'Ends with', matches: 'Regex',
};
const SHOWN_VALUES = 5;   // values of an In list written out; the rest are "+N" (app/filters.py SHOWN_VALUES)
const GRAIN_WORDS = { day: 'day of', week: 'week of', month: 'month of', quarter: 'quarter of', year: 'year of', dow: 'weekday of', hour: 'hour of' };
const formal = (value) => (isBlank(value) ? 'Null' : say(value));

function describeCondition(cond) {
  const { op, value } = cond;
  const subject = cond.grain ? `${GRAIN_WORDS[cond.grain] || cond.grain} ${cond.col}` : cond.bins ? `${cond.col} range` : String(cond.col);
  if (typeof cond.value_col === 'string') return `${subject} ${WORDS[op] || op} ${cond.value_col}`;
  if (op === 'is_blank' || (op === '=' && isBlank(value))) return `${subject} Is null`;
  if (op === 'not_blank' || (op === '!=' && isBlank(value))) return `${subject} Is not null`;
  if (op === 'in' || op === 'not_in') {
    const values = Array.isArray(value) ? value : [value];
    if (values.length === 1) return describeCondition({ ...cond, op: op === 'in' ? '=' : '!=', value: values[0] });
    const more = values.length > SHOWN_VALUES ? ` +${values.length - SHOWN_VALUES}` : '';
    return `${subject} ${WORDS[op]} (${values.slice(0, SHOWN_VALUES).map(formal).join(', ')}${more})`;
  }
  if (op === 'between' && Array.isArray(value) && value.length === 2) {
    const [low, high] = value;
    if (isBlank(low) || isBlank(high)) return isBlank(low) ? `${subject} ≤ ${formal(high)}` : `${subject} ≥ ${formal(low)}`;
    return `${subject} Between ${formal(low)} AND ${formal(high)}`;
  }
  return `${subject} ${WORDS[op] || op} ${formal(value)}`;
}

export function describeFilter(filter, columns = null, nested = false) {
  if (filter === null || filter === undefined) return 'every row';
  if (typeof filter !== 'object') return 'a condition that cannot be read';
  for (const [key, word, nothing] of [['all', ' AND ', 'every row'], ['any', ' OR ', 'no row']]) {
    if (key in filter) {
      const parts = (filter[key] || []).filter((part) => part !== null).map((part) => describeFilter(part, columns, true));
      const text = parts.length ? parts.join(word) : nothing;
      return nested && parts.length > 1 ? `(${text})` : text;
    }
  }
  if ('not' in filter) return `NOT (${describeFilter(filter.not, columns)})`;
  if ('sql' in filter) {
    const pair = parsePair(filter);
    if (!pair) return shorten(filter.sql);
    return `${pair.col} ${WORDS[pair.op]} ${pair.other}`;
  }
  return describeCondition(filter);
}

// ---- what a step did -------------------------------------------------------------------------------------

export function stepSentence(step, table, effect = null, catalog = null) {
  const told = (effect && effect.sentence) || ((table && table.sentences) || {})[step.id];
  if (told) return told;
  const entry = catalog && catalog.steps.find((item) => item.op === step.op);
  return entry ? entry.label : 'A step';
}

/** What a step that changes no cell and no count still does, by kind of step. */
const QUIET = {
  sort: () => 'Rows in this order',
  reorder_columns: () => 'Columns moved to the front',
  rename: (added) => `${plural(added.length, 'column')} renamed`,
  set_types: () => 'Type changed, values read the same',
};

export function previewLines(preview, columns = [], op = null) {
  const { rows_before: before, rows_after: after, changed } = preview;
  const was = new Set(columns.map((column) => column.name));
  const now = new Set((preview.columns || []).map((column) => column.name));
  const added = [...now].filter((name) => !was.has(name));
  const removed = [...was].filter((name) => !now.has(name));
  const adds = added.length === 1 ? `Adds ${added[0]}` : `Adds ${added.length} columns (${listing(added)})`;
  const notes = [];
  let headline;
  if (after < before) headline = `${formatCount(before - after)} of ${plural(before, 'row')} removed`;
  else if (after > before) headline = `${plural(after - before, 'row')} added to ${formatCount(before)}`;
  else if (changed) headline = `${formatCount(changed)} of ${plural(before, 'row')} change`;
  else if (QUIET[op]) headline = QUIET[op](added);
  else if (added.length) headline = adds;
  else if (removed.length) headline = `Removes ${named(removed)}`;
  else headline = 'No rows change';
  if (after !== before && changed) notes.push(`${plural(changed, 'row')} of those left change`);
  if ((after !== before || changed) && added.length) notes.push(adds);
  for (const [name, n] of Object.entries(preview.lost || {})) {
    if (n) notes.push(`${plural(n, 'cell')} in ${name} become blank`);
  }
  return { headline, notes };
}

// ---- the filter builder -----------------------------------------------------------------------------------

// The formal operators (SPEC 31): the comparison signs as the mathematical symbols (≠ ≥ ≤ for != >= <=, the same for
// numbers and dates), the rest by their SQL names. `op` is what the Filter model holds.
export const OPERATORS = [
  { op: '=', label: '=', needs: 'value', vsColumn: true, families: ['text', 'number', 'date', 'bool'] },
  { op: '!=', label: '≠', needs: 'value', vsColumn: true, families: ['text', 'number', 'date'] },
  { op: '>', label: '>', needs: 'value', vsColumn: true, families: ['number', 'date'] },
  { op: '>=', label: '≥', needs: 'value', vsColumn: true, families: ['number', 'date'] },
  { op: '<', label: '<', needs: 'value', vsColumn: true, families: ['number', 'date'] },
  { op: '<=', label: '≤', needs: 'value', vsColumn: true, families: ['number', 'date'] },
  { op: 'between', label: 'Between', needs: 'pair', families: ['number', 'date'] },
  { op: 'in', label: 'In', needs: 'list', families: ['text'] },
  { op: 'not_in', label: 'Not in', needs: 'list', families: ['text'] },
  { op: 'contains', label: 'Contains', needs: 'value', families: ['text'] },
  { op: 'not_contains', label: 'Not contains', needs: 'value', families: ['text'] },
  { op: 'starts_with', label: 'Starts with', needs: 'value', families: ['text'] },
  { op: 'ends_with', label: 'Ends with', needs: 'value', families: ['text'] },
  { op: 'matches', label: 'Regex', needs: 'value', families: ['text'] },
  { op: 'is_blank', label: 'Is null', needs: 'none', families: ['text', 'number', 'date', 'bool'] },
  { op: 'not_blank', label: 'Is not null', needs: 'none', families: ['text', 'number', 'date', 'bool'] },
];

export function operatorsFor(family) {
  const group = familyGroup(family);
  return OPERATORS.filter((entry) => entry.families.includes(group));
}

export const blankRow = () => ({ col: null, op: '=', value: null, other: null });
const operator = (op) => OPERATORS.find((entry) => entry.op === op);

function toRow(filter) {
  if (!filter || typeof filter !== 'object') return null;
  const pair = parsePair(filter);
  if (pair) return { ...pair, value: null };
  if (typeof filter.col !== 'string' || filter.grain || filter.bins || !operator(filter.op)) return null;
  // {col, op, value_col}: a column against a column, as the server holds it (SPEC 15.7)
  if (typeof filter.value_col === 'string') return PAIR_OPS.includes(filter.op) ? { col: filter.col, op: filter.op, value: null, other: filter.value_col } : null;
  return { col: filter.col, op: filter.op, value: filter.value === undefined ? null : filter.value, other: null };
}

const joinOf = (filter) => (filter && typeof filter === 'object' && Array.isArray(filter.all) ? 'all' : filter && typeof filter === 'object' && Array.isArray(filter.any) ? 'any' : null);

export function toBuilder(filter) {
  if (filter === null || filter === undefined) return { join: 'all', items: [blankRow()] };
  const join = joinOf(filter);
  if (!join) {
    const row = toRow(filter);
    return row ? { join: 'all', items: [row] } : null;
  }
  const items = [];
  for (const part of filter[join]) {
    const inner = joinOf(part);
    if (inner) {
      const rows = part[inner].map(toRow);
      if (rows.includes(null)) return null;
      items.push({ join: inner, rows });
    } else {
      const row = toRow(part);
      if (!row) return null;
      items.push(row);
    }
  }
  return { join, items: items.length ? items : [blankRow()] };
}

/** The value as the server wants it for this kind of column; undefined when it is not filled in yet, or when a
 *  number cannot be read one way in the page's locale (the box says why: locale.js readNumber, numberNote). */
function typed(value, group) {
  if (isBlank(value)) return undefined;
  if (group === 'number' && typeof value === 'string') {
    if (VALUE_REF.test(value.trim())) return value.trim();
    const read = readNumber(value);
    return read.error || read.value === null ? undefined : read.value;
  }
  return value;
}

const VALUE_REF = /^\{[A-Za-z0-9_]{1,40}\}$/;

/** Why a number typed into a condition is not used (null when it is, or is still empty). */
export function numberNote(value) {
  if (typeof value !== 'string' || isBlank(value) || VALUE_REF.test(value.trim())) return null;
  return readNumber(value).error || null;
}

function fromRow(row, columns) {
  const entry = operator(row.op);
  if (!row.col || !entry) return null;
  if (row.other) return PAIR_OPS.includes(row.op) ? columnPair(row.col, row.op, row.other) : null;
  const group = familyGroup(familyOf(columns, row.col));
  if (entry.needs === 'none') return { col: row.col, op: row.op, value: null };
  if (entry.needs === 'list') {
    const values = Array.isArray(row.value) ? row.value : [];
    return values.length ? { col: row.col, op: row.op, value: values } : null;
  }
  if (entry.needs === 'pair') {
    const [low, high] = Array.isArray(row.value) ? row.value.map((value) => typed(value, group)) : [];
    if (low === undefined && high === undefined) return null;
    return { col: row.col, op: 'between', value: [low === undefined ? null : low, high === undefined ? null : high] };
  }
  const value = typed(Array.isArray(row.value) ? null : row.value, group);
  return value === undefined ? null : { col: row.col, op: row.op, value };
}

const joined = (join, parts) => (parts.length === 0 ? null : parts.length === 1 ? parts[0] : { [join]: parts });

export function fromBuilder(model, columns = []) {
  if (!model) return null;
  const parts = model.items
    .map((item) => (item.rows ? joined(item.join, item.rows.map((row) => fromRow(row, columns)).filter(Boolean)) : fromRow(item, columns)))
    .filter(Boolean);
  return joined(model.join, parts);
}

// ---- forms from the catalog -------------------------------------------------------------------------------

// A field's "when" names the choice it goes with: {field: value}, or {field: [values]} for any of several.
const inUse = (field, params) => !field.when || Object.entries(field.when).every(([name, value]) => (Array.isArray(value) ? value.includes(params[name]) : params[name] === value));
export const shownFields = (entry, params) => entry.fields.filter((field) => inUse(field, params));

export function startParams(entry, params = {}) {
  const out = { ...params };
  for (const field of entry.fields) {
    if (out[field.name] === undefined && field.default !== undefined) out[field.name] = field.default;
  }
  return out;
}

export function sendParams(entry, params) {
  const out = { ...params };
  for (const field of entry.fields) if (!inUse(field, params)) delete out[field.name];
  return out;
}

const FILLED = {
  col: (value) => typeof value === 'string' && value !== '',
  cols: (value) => (Array.isArray(value) ? value.length > 0 : !!value && Array.isArray(value.families) && value.families.length > 0),
  text: (value) => typeof value === 'string' && value !== '',
  longtext: (value) => !isBlank(value),
  expr: (value) => !isBlank(value),
  number: (value) => (typeof value === 'number' && Number.isFinite(value)) || (typeof value === 'string' && /^\{[A-Za-z0-9_]{1,40}\}$/.test(value)),   // a number, or a named value: {name}
  bool: () => true,
  choice: (value) => value !== undefined && value !== null,
  filter: (value) => value !== undefined && value !== null,
  map: (value) => !!value && Object.keys(value).length > 0 && Object.values(value).every((to) => to !== undefined && to !== null),
  type: (value) => !!value && Object.keys(value).length > 0,
  list: (value) => Array.isArray(value) && value.length > 0,
  names: (value) => Array.isArray(value) && value.length > 0 && value.every((name) => !isBlank(name)),
  sort: (value) => Array.isArray(value) && value.length > 0 && value.every((by) => by && by.col),
  sets: (value) => Array.isArray(value) && value.length > 0 && value.every((item) => item && (item.col || !isBlank(item.name)) && !isBlank(item.expr)),
  cases: filledCases,
  result: filledResult,
  rows: (value) => Array.isArray(value) && value.length > 0,
};

export function missingField(entry, params) {
  for (const field of shownFields(entry, params)) {
    const value = params[field.name];
    const empty = value === undefined || value === null || value === '' || (Array.isArray(value) && !value.length)
      || (typeof value === 'object' && !Array.isArray(value) && !Object.keys(value).length);
    if (field.optional && empty) continue;
    const filled = FILLED[field.kind];
    if (filled && !filled(value)) return field;
  }
  return null;
}

const LABEL = /^\s*'((?:[^']|'')*)'\s*$/;

/** An expression of the `sets` field as the form shows it: {mode: 'value' | 'formula' | 'blank', text}. */
export function readSet(expr) {
  if (expr === undefined || expr === null || expr === '') return { mode: 'value', text: '' };
  if (/^\s*null\s*$/i.test(expr)) return { mode: 'blank', text: '' };
  const label = LABEL.exec(expr);
  if (label) return { mode: 'value', text: label[1].replace(/''/g, "'") };
  if (/^\s*-?\d+(\.\d+)?([eE][-+]?\d+)?\s*$/.test(expr)) return { mode: 'value', text: printNumber(Number(expr)) };   // shown with the locale's decimal mark
  return { mode: 'formula', text: expr };
}

export function writeSet(mode, text, family = 'text') {
  if (mode === 'blank') return 'NULL';
  if (mode === 'formula') return text;
  if (text === '') return '';
  const group = familyGroup(family);
  if (group === 'number') {
    // a number typed the locale's way ("2,5" in de-DE); text that cannot be read one way is not filled in (numberNote says why)
    const read = readNumber(text);
    if (read.error) return '';
    if (read.value !== null) return String(read.value);
  }
  if (group === 'bool' && /^\s*(yes|no|true|false)\s*$/i.test(text)) return /yes|true/i.test(text) ? 'TRUE' : 'FALSE';
  return `'${text.replace(/'/g, "''")}'`;
}

export const TYPE_FAMILIES = ['text', 'int', 'decimal', 'bool', 'date', 'datetime'];

/** The TypeSpec for reading a column as `to`: the old one when the type stays, else forgiving about how numbers are written. */
export function typeSpec(to, old = null) {
  if (old && (typeof old === 'string' ? old : old.to) === to) return typeof old === 'string' ? { to } : old;
  return to === 'int' || to === 'decimal' ? { to, clean: true, scripts: true } : { to };  // scripts: digits of any script (SPEC 48)
}

// ---- values and ranges ------------------------------------------------------------------------------------

export function valuesFilter(col, values, hide = false) {
  const filter = { col, op: hide ? 'not_in' : 'in', value: values.map((value) => (isBlank(value) ? null : value)) };
  return { filter, label: describeFilter(filter) };
}

const edge = (value, family) => (familyGroup(family) === 'date' ? formatDate(value) : formatNumber(value, { compact: false }));

export function rangeFilter(col, bins, from, to, family) {
  const first = Math.min(from, to);
  const last = Math.max(from, to);
  const low = bins[first].lo;
  const high = bins[last].hi;
  const closed = last === bins.length - 1;
  const filter = { all: [{ col, op: '>=', value: low }, { col, op: closed ? '<=' : '<', value: high }] };
  return { filter, label: `${col} from ${edge(low, family)} ${closed ? 'to' : 'up to'} ${edge(high, family)}` };
}

export function moved(list, from, to) {
  const out = [...list];
  if (from < 0 || from >= out.length) return out;
  const [item] = out.splice(from, 1);
  out.splice(Math.max(0, Math.min(out.length, to)), 0, item);
  return out;
}

// ---- labels --------------------------------------------------------------------------------------------------

/** A catalog label such as "In these columns (every text column when none is picked)": the words before the
 *  bracket are the label, the words inside it go into the empty control (column pickers) or the label's tooltip. */
export function briefField(field) {
  const cut = /^([^()]+) \(([^()]+)\)$/.exec(field.label || '');
  return cut ? { ...field, label: cut[1], note: cut[2][0].toUpperCase() + cut[2].slice(1) } : field;
}
