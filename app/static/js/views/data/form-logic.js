// Pure helpers of the newer field kinds of the forms (no DOM, no requests; tests/verification/js/data-form-logic.test.mjs).
//
// COLUMNS BY KIND   (a `cols` value of a step may be {families: [...]} in place of a list of names)
//   KIND_SETS, kindSetsFor(field)    the "All number / text / date columns" entries a column picker offers
//   kindSetOf(value)                 the key of the set a value stands for ('number' | 'text' | 'date'), or null
// IF / ELSE         (field kinds `cases` and `result`)
//   upgradeIfElse(params)            an older step (where1, then1 ... where3, then3) as {cases, otherwise}
//   readResult(value) / writeResult(mode, text)   a result as the form holds it: {mode: 'value' | 'col' | 'expr', text}
//   filledResult(value), filledCases(value)
// AGGREGATIONS      (an AggPart of SPEC 2.3 with the extra keys of the catalog's `numbers` options)
//   aggNeeds(agg, numbers)           {column, numbers, where, fields}: what that calculation asks for
//   aggPart(row, numbers)            the AggPart of a form row, or null while something is missing
//   aggRowOf(part)                   a stored AggPart as a form row
//   moveAgg(row, agg, numbers, isNumber)   the row after another calculation was picked
// JOIN
//   pairOp(pair), joinParams(form)   {on, how, match, take, one, prefix} | null while something is to be picked
//   PLAIN_HOWS                       the ways of joining whose row count the engine does not mark as growth
// TYPED ROWS        (field kind `rows`)
//   rowsValue(grid)                  [[cell | null]] without the lines left empty
// LISTS
//   parseList(text)                  "a, b, c" -> ['a', 'b', 'c']
//   jsonFields(picked)               {path: name | ''} of the ticked paths

import { printNumber, readNumber, splitList } from '../../locale.js';

export const KIND_SETS = [
  { key: 'number', label: 'All number columns', families: ['int', 'decimal'] },
  { key: 'text', label: 'All text columns', families: ['text'] },
  { key: 'date', label: 'All date columns', families: ['date', 'datetime'] },
];

export function kindSetsFor(field) {
  const allowed = field && field.families;
  return KIND_SETS.filter((set) => !allowed || set.families.every((family) => allowed.includes(family)));
}

export function kindSetOf(value) {
  if (!value || Array.isArray(value) || !Array.isArray(value.families)) return null;
  const wanted = [...value.families].sort().join(' ');
  const found = KIND_SETS.find((set) => [...set.families].sort().join(' ') === wanted);
  return found ? found.key : null;
}

// ---- if / else --------------------------------------------------------------------------------------------

const OLD_SLOTS = [1, 2, 3];

export function upgradeIfElse(params = {}) {
  if (Array.isArray(params.cases) || !params.where1) return params;
  const rest = { ...params };
  const cases = [];
  for (const slot of OLD_SLOTS) {
    const where = params[`where${slot}`];
    if (where && typeof where === 'object') cases.push({ where, then: params[`then${slot}`] === undefined ? null : params[`then${slot}`] });
    delete rest[`where${slot}`];
    delete rest[`then${slot}`];
  }
  return { ...rest, cases };
}

export function readResult(value) {
  if (value && typeof value === 'object' && !Array.isArray(value)) {
    if ('col' in value) return { mode: 'col', text: value.col || '' };
    if ('expr' in value) return { mode: 'expr', text: value.expr || '' };
  }
  if (value === null || value === undefined) return { mode: 'value', text: '' };
  if (typeof value === 'boolean') return { mode: 'value', text: value ? 'true' : 'false' };
  return { mode: 'value', text: typeof value === 'number' ? printNumber(value) : String(value) };   // "12,5" where the decimal mark is ","
}

/** A typed value: a number when it reads as one in the page's locale ("2,5" in de-DE), else the text as typed
 *  (a text that could be two numbers, "1.234" in fr-FR, stays text: it is not guessed). */
export function writeResult(mode, text) {
  if (mode === 'col') return { col: text || '' };
  if (mode === 'expr') return { expr: text || '' };
  if (text === '' || text === null || text === undefined) return null;
  const read = /\d/.test(text) && !/[eE]/.test(text) ? readNumber(text) : { error: 'text' };   // "12E4" stays a code
  return read.error || read.value === null ? text : read.value;
}

export function filledResult(value) {
  if (value && typeof value === 'object') {
    if (Array.isArray(value)) return false;
    if ('col' in value) return typeof value.col === 'string' && value.col !== '';
    if ('expr' in value) return typeof value.expr === 'string' && value.expr.trim() !== '';
    return false;
  }
  return true;
}

export const filledCases = (value) => Array.isArray(value) && value.length > 0
  && value.every((item) => item && item.where && typeof item.where === 'object' && filledResult(item.then));

// ---- aggregations -----------------------------------------------------------------------------------------

export const EXTRA_KEYS = ['p', 'weight', 'by', 'with', 'sep'];

export function aggNeeds(agg, numbers = []) {
  if (agg === 'count') return { column: false, numbers: false, where: false, fields: [] };
  if (agg === 'share') return { column: false, numbers: false, where: true, fields: [] };
  const option = numbers.find((item) => item.value === agg) || {};
  return { column: true, numbers: Array.isArray(option.families), where: false, fields: option.fields || [] };
}

export function aggPart(row, numbers = []) {
  const needs = aggNeeds(row.agg, numbers);
  if (needs.column && !row.col) return null;
  if ((needs.where || row.filtered) && !row.where) return null;
  const out = needs.where ? { kind: 'share', where: row.where } : { agg: row.agg };
  if (needs.column) out.col = row.col;
  if (!needs.where && row.where) out.where = row.where;
  for (const field of needs.fields) {
    const value = row[field.name];
    if (field.kind === 'number') {
      if (typeof value !== 'number' || !Number.isFinite(value)) return null;
      out[field.name] = value;
    } else if (field.kind === 'col') {
      if (!value) return null;
      out[field.name] = value;
    } else if (value !== undefined && value !== null) out[field.name] = value;
    else if (field.default !== undefined) out[field.name] = field.default;
  }
  const name = row.name ? String(row.name).trim() : '';
  return name ? { name, ...out } : out;
}

export function aggRowOf(part = {}) {
  const row = { agg: part.kind === 'share' ? 'share' : part.agg || 'count', col: part.col || null, where: part.where || null, filtered: !!part.where, name: part.name || '' };
  for (const key of EXTRA_KEYS) if (part[key] !== undefined) row[key] = part[key];
  return row;
}

export function moveAgg(row, agg, numbers = [], isNumber = () => true) {
  const was = aggNeeds(row.agg, numbers);
  const needs = aggNeeds(agg, numbers);
  const next = { ...row, agg, col: !needs.column || (needs.numbers && !isNumber(row.col)) ? null : row.col, filtered: was.where ? !!row.where : !!row.filtered };
  for (const key of EXTRA_KEYS) if (!needs.fields.some((field) => field.name === key)) delete next[key];
  for (const field of needs.fields) if (next[field.name] === undefined && field.default !== undefined) next[field.name] = field.default;
  return next;
}

// ---- join -------------------------------------------------------------------------------------------------

export const PLAIN_HOWS = ['cross', 'right', 'full'];
export const pairOp = (pair) => (pair && pair.op) || '=';

export function joinParams({ pairs = [], how = 'left', match = 'exact', take = null, one = 'all', prefix = '' } = {}) {
  const cross = how === 'cross';
  const full = pairs.filter((pair) => pair.left && pair.right);
  if (!cross && (!full.length || full.length !== pairs.length)) return null;
  const on = full.map((pair) => (pairOp(pair) === '=' ? { left: pair.left, right: pair.right } : { left: pair.left, right: pair.right, op: pair.op }));
  const text = typeof prefix === 'string' ? prefix : '';
  return { on, how, match, take: how === 'left_only' || how === 'left_match' ? null : take, one: one || 'all', prefix: text === '' ? null : text };
}

// ---- typed rows -------------------------------------------------------------------------------------------

export function rowsValue(grid) {
  return (grid || [])
    .map((row) => row.map((cell) => (cell === null || cell === undefined || cell === '' ? null : String(cell))))
    .filter((row) => row.some((cell) => cell !== null));
}

// ---- lists ------------------------------------------------------------------------------------------------

/** Quote-aware (locale.js splitList): "a, b", "a; b", one per line; "Smith, John" in double quotes is one value. */
export const parseList = (text) => splitList(text);

export function jsonFields(picked) {
  const out = {};
  for (const [path, name] of Object.entries(picked || {})) if (name !== undefined && name !== null) out[path] = String(name).trim();
  return out;
}
