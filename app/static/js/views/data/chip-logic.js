// The filters of the table preview, the pure part (no DOM, no requests; tests/verification/js/data-chips.test.mjs).
// The owner (2026-11-18 16:40): "make sure the filters applied in the table preview are only for the preview, there
// should be an option to save to transforms above, but that should NOT be automatic". So what is picked in the data
// (the column filter of a header, the bars of a header's chart, cells, the cell menu, the column facts, a pick inside
// a view) becomes a CHIP: a condition that narrows only the rows of the bottom table, never a step. "Save as step"
// turns the chips that apply into ONE Filter step (SPEC 2.1 params {where, mode}); nothing else writes them anywhere.
//
// CHIP     {id, where, mode: 'keep' | 'remove', cols: [names] | null, groups: {name: 'number' | 'date' | 'bool' | 'text'}}
//          where: the rows picked, as a Filter of SPEC 2.1 (what the Filter form writes); mode 'remove' keeps the other
//          rows. cols: the columns it reads (null: it cannot be told, an SQL condition); groups: their kind where the
//          chip was made (filled in later when it was made where the columns were not known: a view's pick)
//
//   makeChip(id, where, mode, columns?)     -> CHIP | null   columns: [{name, family}] where it was made; neighbouring
//                                           bars of one column become one band (mergeBands: the same rows)
//   mergeBands(where)                       {any: [[a, b), [b, c), [d, e)]} of one column -> {any: [[a, c), [d, e)]}
//   chipsOfPick(id, where, mode, columns?)  -> [CHIP]   a Keep of an AND across columns (picked cells) is one chip per
//                                           column, each removable alone; a Remove stays one chip (NOT (a AND b) is
//                                           not NOT a AND NOT b)
//   negate(where)                           the other rows, exactly (every condition of SPEC 2.1 is true or false, never
//                                           null): In <-> Not in, = <-> ≠, Is null <-> Is not null, Contains <-> Not
//                                           contains, else {not: where}
//   conditionOf(chip)                       the rows the chip keeps, as one Filter
//   chipState(chip, columns)                -> {active, missing: [names], changed: [names], pending}: a chip applies where
//                                           every column it reads is there with the same kind; columns undefined: not
//                                           known yet (pending)
//   composeFilter(chips, columns)           -> Filter | null: the chips that apply there, ANDed (what the rows read sends)
//   stepParams(chips)                       -> {where, mode} | null: the Filter step "Save as step" adds: every chip a
//                                           Remove -> {where: one or any of their wheres, mode: 'remove'}; else
//                                           {where: AND of their conditions (nested ANDs flattened), mode: 'keep'}
//   chipWords(chip, say?)                   -> {col, text}: the formal words of the chip: col when it reads one column
//                                           (said once, in front), text the operator and the values ('In (a, b +3)',
//                                           '≥ 10 AND < 20', 'Is null', 'NOT (...)'); say(value, col) prints a value
//   chipTitle(chip, say?)                   the whole condition in one line (every value), for a tooltip
//   withChip(chips, chip)                   the list with the chip added (an equal chip is not added twice)
//   withChips(chips, list)                  the same for several
//   without(chips, ids)                     the list without those chips
//   columnChip(chips, col, family)          -> {chip, model} | null: the last chip on that column alone that the column
//                                           filter can show (filter-logic.js readPiece), which the popover then edits
//   filledGroups(chip, columns)             -> CHIP | null: the chip with the kinds of its columns filled in where they
//                                           were not known (null: nothing to fill)
//   activeColumns(chips, columns)           the names of the columns read by chips that apply (their header's filter
//                                           button shows filled)

import { columnsOf, groupOf, isBlank, readPiece } from './filter-logic.js';

const isObject = (value) => !!value && typeof value === 'object' && !Array.isArray(value);
const leaf = (filter) => isObject(filter) && typeof filter.col === 'string';
const SWAP = { in: 'not_in', not_in: 'in', '=': '!=', '!=': '=', is_blank: 'not_blank', not_blank: 'is_blank', contains: 'not_contains', not_contains: 'contains' };
const SHOWN_VALUES = 3;   // values written out in a chip; the rest are counted ("+4") and all of them are in its tooltip

/** The columns a Filter reads, as a list, or null when it holds SQL. */
function colsOf(where) {
  const set = columnsOf(where);
  return set ? [...set] : null;
}

function groupsOf(cols, columns) {
  const groups = {};
  for (const name of cols || []) {
    const column = (columns || []).find((item) => item.name === name);
    if (column) groups[name] = groupOf(column.family);
  }
  return groups;
}

/** The [lo, hi) band of one column a bar of a histogram is ({all: [>= lo, < hi]}, or <= hi for a last bar), or null. */
function bandOf(part) {
  if (!isObject(part) || !Array.isArray(part.all) || part.all.length !== 2 || Object.keys(part).length !== 1) return null;
  const [low, high] = part.all;
  const plainLeaf = (cond) => leaf(cond) && !cond.grain && !cond.bins && typeof cond.value_col !== 'string' && !isBlank(cond.value);
  if (!plainLeaf(low) || !plainLeaf(high) || low.col !== high.col || low.op !== '>=' || (high.op !== '<' && high.op !== '<=')) return null;
  return { col: low.col, lo: low.value, hi: high.value, op: high.op };
}

const before = (a, b) => (typeof a === 'number' && typeof b === 'number' ? a - b : String(a) < String(b) ? -1 : String(a) > String(b) ? 1 : 0);

/** Neighbouring bars of one column picked together ({any: [band, band ...]}) as one band: the same rows, fewer words
 *  ("≥ 10 AND < 40" in place of three bands). Anything else is given back as it is. */
export function mergeBands(where) {
  if (!isObject(where) || !Array.isArray(where.any) || where.any.length < 2 || Object.keys(where).length !== 1) return where;
  const bands = where.any.map(bandOf);
  if (bands.some((band) => !band) || new Set(bands.map((band) => band.col)).size !== 1) return where;
  const sorted = [...bands].sort((a, b) => before(a.lo, b.lo));
  const runs = [];
  for (const band of sorted) {
    const last = runs[runs.length - 1];
    if (last && last.op === '<' && before(last.hi, band.lo) === 0) runs[runs.length - 1] = { ...last, hi: band.hi, op: band.op };
    else runs.push({ ...band });
  }
  if (runs.length === bands.length) return where;
  const parts = runs.map((run) => ({ all: [{ col: run.col, op: '>=', value: run.lo }, { col: run.col, op: run.op, value: run.hi }] }));
  return parts.length > 1 ? { any: parts } : parts[0];
}

export function makeChip(id, given, mode, columns = null) {
  if (!isObject(given)) return null;
  const where = mergeBands(given);
  const cols = colsOf(where);
  return { id, where, mode: mode === 'remove' ? 'remove' : 'keep', cols, groups: groupsOf(cols, columns) };
}

export function chipsOfPick(id, where, mode, columns = null) {
  if (!isObject(where)) return [];
  const parts = Array.isArray(where.all) ? where.all : null;
  const single = (part) => { const cols = colsOf(part); return !!cols && cols.length === 1; };
  if (mode !== 'remove' && parts && parts.length > 1 && parts.every(single)) {
    // one chip per column: the parts of one column stay together
    const byCol = new Map();
    for (const part of parts) {
      const col = colsOf(part)[0];
      byCol.set(col, [...(byCol.get(col) || []), part]);
    }
    if (byCol.size > 1) {
      return [...byCol.values()].map((list, i) => makeChip(`${id}.${i + 1}`, list.length > 1 ? { all: list } : list[0], 'keep', columns));
    }
  }
  const chip = makeChip(id, where, mode, columns);
  return chip ? [chip] : [];
}

export function negate(where) {
  if (leaf(where) && SWAP[where.op]) return { ...where, op: SWAP[where.op] };
  if (isObject(where) && 'not' in where && Object.keys(where).length === 1) return where.not;
  return { not: where };
}

export const conditionOf = (chip) => (chip.mode === 'remove' ? negate(chip.where) : chip.where);

export function chipState(chip, columns) {
  if (!columns) return { active: false, missing: [], changed: [], pending: true };
  if (!chip.cols) return { active: true, missing: [], changed: [], pending: false };
  const missing = [];
  const changed = [];
  for (const name of chip.cols) {
    const column = columns.find((item) => item.name === name);
    if (!column) missing.push(name);
    else if (chip.groups && chip.groups[name] && chip.groups[name] !== groupOf(column.family)) changed.push(name);
  }
  return { active: !missing.length && !changed.length, missing, changed, pending: false };
}

/** AND of conditions, nested ANDs flattened (the same rows; the Filter form shows them as one list). */
function allOf(conditions) {
  const flat = [];
  for (const condition of conditions) {
    if (isObject(condition) && Array.isArray(condition.all) && Object.keys(condition).length === 1) flat.push(...condition.all);
    else flat.push(condition);
  }
  return flat.length > 1 ? { all: flat } : flat[0] || null;
}

export function composeFilter(chips, columns) {
  const on = (chips || []).filter((chip) => chipState(chip, columns).active);
  return on.length ? allOf(on.map(conditionOf)) : null;
}

export function stepParams(chips) {
  const list = chips || [];
  if (!list.length) return null;
  if (list.every((chip) => chip.mode === 'remove')) {
    const wheres = list.map((chip) => chip.where);
    return { where: wheres.length > 1 ? { any: wheres } : wheres[0], mode: 'remove' };
  }
  return { where: allOf(list.map(conditionOf)), mode: 'keep' };
}

// ---- words ---------------------------------------------------------------------------------------------------------

const OPS = {
  '=': '=', '!=': '≠', '>': '>', '>=': '≥', '<': '<', '<=': '≤', between: 'Between', in: 'In', not_in: 'Not in',
  contains: 'Contains', not_contains: 'Not contains', starts_with: 'Starts with', ends_with: 'Ends with', matches: 'Regex',
  is_blank: 'Is null', not_blank: 'Is not null',
};
const GRAINS = { day: 'Day', week: 'Week', month: 'Month', quarter: 'Quarter', year: 'Year' };

/** A value as plain text: Null for a blank; text in single quotes, as SQL writes it ('' inside), when a comma, a quote,
 *  a bracket or an edge space would mislead. */
export function plainSay(value) {
  if (isBlank(value)) return 'Null';
  if (typeof value === 'string') return /[,'"()]|^\s|\s$/.test(value) ? `'${value.replace(/'/g, "''")}'` : value;
  return String(value);
}

function columnLabel(cond) {
  if (cond.grain) return `${cond.col} (${GRAINS[cond.grain] || cond.grain})`;
  if (cond.bins) return `${cond.col} (Bin)`;
  return cond.col;
}

function listText(values, say, col, all) {
  const list = Array.isArray(values) ? values : [values];
  const shown = all ? list : list.slice(0, SHOWN_VALUES);
  const more = list.length - shown.length;
  return `(${shown.map((value) => say(value, col)).join(', ')}${more > 0 ? ` +${more}` : ''})`;
}

function leafText(cond, say, withCol, all) {
  const head = withCol ? `${columnLabel(cond)} ` : '';
  const { op, value } = cond;
  if (typeof cond.value_col === 'string') return `${head}${OPS[op] || op} ${cond.value_col}`;
  if (op === 'is_blank' || op === 'not_blank') return `${head}${OPS[op]}`;
  if ((op === '=' || op === '!=') && isBlank(value)) return `${head}${op === '=' ? 'Is null' : 'Is not null'}`;
  if (op === 'in' || op === 'not_in') return `${head}${OPS[op]} ${listText(value, say, cond.col, all)}`;
  if (op === 'between') {
    const [lo, hi] = Array.isArray(value) ? value : [null, null];
    if (isBlank(lo) && isBlank(hi)) return `${head}Between`;
    if (isBlank(hi)) return `${head}≥ ${say(lo, cond.col)}`;
    if (isBlank(lo)) return `${head}≤ ${say(hi, cond.col)}`;
    return `${head}Between ${say(lo, cond.col)} AND ${say(hi, cond.col)}`;
  }
  return `${head}${OPS[op] || op} ${say(value, cond.col)}`;
}

function describe(filter, say, withCol, all, nested) {
  if (!isObject(filter)) return '';
  for (const [key, word] of [['all', ' AND '], ['any', ' OR ']]) {
    if (Array.isArray(filter[key])) {
      const parts = filter[key].filter((part) => part !== null && part !== undefined).map((part) => describe(part, say, withCol, all, true));
      const text = parts.join(word);
      return nested && parts.length > 1 ? `(${text})` : text;
    }
  }
  if ('not' in filter) return `NOT (${describe(filter.not, say, withCol, all, false)})`;
  if (typeof filter.sql === 'string') return filter.sql;
  return leaf(filter) ? leafText(filter, say, withCol, all) : '';
}

export function chipWords(chip, say = plainSay) {
  const condition = conditionOf(chip);
  const cols = colsOf(condition);
  const one = cols && cols.length === 1 ? cols[0] : null;
  return { col: one, text: describe(condition, say, !one, false, false) };
}

export function chipTitle(chip, say = plainSay) {
  const condition = conditionOf(chip);
  const cols = colsOf(condition);
  const one = cols && cols.length === 1 ? cols[0] : null;
  const text = describe(condition, say, !one, true, false);
  return one ? `${one} ${text}` : text;
}

// ---- lists ---------------------------------------------------------------------------------------------------------

const sameChip = (a, b) => a.mode === b.mode && JSON.stringify(a.where) === JSON.stringify(b.where);

export const withChip = (chips, chip) => (!chip || (chips || []).some((other) => sameChip(other, chip)) ? chips || [] : [...(chips || []), chip]);
export const withChips = (chips, list) => (list || []).reduce(withChip, chips || []);
export const without = (chips, ids) => (chips || []).filter((chip) => !ids.includes(chip.id));

export function columnChip(chips, col, family) {
  const list = chips || [];
  for (let i = list.length - 1; i >= 0; i -= 1) {
    const chip = list[i];
    if (!chip.cols || chip.cols.length !== 1 || chip.cols[0] !== col) continue;
    const model = readPiece(chip.where, col, family);
    if (model) return { chip, model };
  }
  return null;
}

export function filledGroups(chip, columns) {
  if (!chip.cols || !columns) return null;
  const add = {};
  for (const name of chip.cols) {
    if (chip.groups && chip.groups[name]) continue;
    const column = columns.find((item) => item.name === name);
    if (column) add[name] = groupOf(column.family);
  }
  return Object.keys(add).length ? { ...chip, groups: { ...(chip.groups || {}), ...add } } : null;
}

export function activeColumns(chips, columns) {
  const names = new Set();
  for (const chip of chips || []) {
    if (chip.cols && chipState(chip, columns).active) chip.cols.forEach((name) => names.add(name));
  }
  return [...names];
}
