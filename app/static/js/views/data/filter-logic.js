// Filtering from the data, the pure part (no DOM, no requests; tests/verification/js/data-filters.test.mjs).
// Every way of picking rows from the data - the column filter of a header, the bars of a header's small chart, cells
// of the table below, a Histogram view, the column facts, the cell menu - ends in ONE Filter node (SPEC 2.1, 32): its
// params are those the Filter form writes, {where, mode: 'keep' | 'remove'}, with In / Not in lists (a null in a list
// is the blank cells), Between, >= / < for the bars of a histogram, Is null and Not null.
//
// SELECTIONS
//   values  {how: 'values', op: 'in' | 'not_in', values: [value | null]}   the ticked values ('in'), or every value but
//           the listed ones ('not_in'); null stands for the blank cells
//   range   {how: 'range', ranges: [{lo, hi, hiOpen}], nulls: null | 'null' | 'not_null'}   lo <= value and value <= hi
//           (value < hi when hiOpen: the bars of a histogram hold lo <= value < hi); either end may be null (open);
//           nulls 'null' adds the blank cells, 'not_null' is every filled cell
//
//   groupOf(family)                       'number' | 'date' | 'bool' | 'text' (anything else filters as text)
//   isBlank(value) / valueKey(value)      a blank cell (null, empty or only spaces) / a key that tells values apart
//   valuesPiece(col, model)               -> Filter | null (null: nothing picked, or everything)
//   rangePiece(col, model)                -> Filter | null
//   pieceOf(col, model)                   either of the two
//   readPiece(piece, col, family)         -> a selection the column filter can show, or null
//   isEverything(model) / isNothing(model)
//   ticked(model, value) / toggled(model, value) / withAll(model, on, listed?) / allState(model, listed, searching)
//
// WHERE OF A NODE
//   columnsOf(filter)                     the columns a Filter reads (a Set), null when it holds SQL
//   partsOf(where)                        -> Map(col -> piece): the where as one piece per column, ANDed; null when it
//                                         cannot be split that way (an OR across columns, SQL ...)
//   whereWith(where, col, piece)          the where with that column's piece put in (or taken out: piece null)
//   candidates(steps, board)              the indices of the steps a column filter may edit: the step whose rows the
//                                         table below shows (the last one for End) and the step right after it
//   filterTarget(steps, board, col, family)   -> {step, index, at, model} | null: the enabled filter node among those
//                                         whose piece for the column can be shown; `at` reads the rows going into it
//   filteredColumns(steps, board, columns)    the names of the columns such a node filters (a filled filter icon)
//   inputAt(steps, index)                 the `at` that reads the rows going into steps[index]
//
// PICKS
//   cellsPiece(cells)                     [{col, value}] -> one In list per column, ANDed across columns
//   barsPiece(col, family, bars, picked)  the bars of a header's small chart (grid.js miniBars) -> Filter
//   runs(picked)                          sorted indices -> [[first, last]] of neighbouring ones
//   rangeOfPick(picked, anchor, index, how)   the bars a click picks: 'one' | 'toggle' | 'span' (Shift: anchor..index)
//   nextPeriod(key, grain)                the first day after the day / week / month / quarter / year starting at key
//   histRanges(data, picked)              the bars of POST histogram (kind bands | dates) -> ranges
//   barsIn(data, ranges)                  the indices of the bars those ranges cover (drawn as picked)
//   tidy(number)                          a bar's edge without floating-point dust (0.30000000000000004 -> 0.3)

const NUMBERS = ['int', 'decimal'];
const DATES = ['date', 'datetime'];
const BOUNDS = ['>=', '<', '<='];
const GRAINS = ['day', 'week', 'month', 'quarter', 'year'];

export const groupOf = (family) => (NUMBERS.includes(family) ? 'number' : DATES.includes(family) ? 'date' : family === 'bool' ? 'bool' : 'text');
export const isBlank = (value) => value === null || value === undefined || (typeof value === 'string' && !value.trim());
export const valueKey = (value) => (isBlank(value) ? '\u0000' : `${typeof value}:${String(value)}`);
const plain = (value) => (isBlank(value) ? null : value);
const isObject = (value) => !!value && typeof value === 'object' && !Array.isArray(value);
const leaf = (filter) => isObject(filter) && typeof filter.col === 'string';

/** Distinct values, the first spelling kept, blanks as one null. */
function distinct(values) {
  const seen = new Map();
  for (const value of values) {
    const key = valueKey(value);
    if (!seen.has(key)) seen.set(key, plain(value));
  }
  return [...seen.values()];
}

// ---- selections -> Filter ------------------------------------------------------------------------------------

export function valuesPiece(col, model) {
  if (!model || !model.values.length) return null;
  return { col, op: model.op === 'not_in' ? 'not_in' : 'in', value: distinct(model.values) };
}

function onePiece(col, range) {
  const lo = plain(range.lo);
  const hi = plain(range.hi);
  if (lo === null && hi === null) return null;
  if (range.hiOpen && hi !== null) {
    const parts = [lo !== null && { col, op: '>=', value: lo }, { col, op: '<', value: hi }].filter(Boolean);
    return parts.length > 1 ? { all: parts } : parts[0];
  }
  return { col, op: 'between', value: [lo, hi] };
}

export function rangePiece(col, model) {
  if (!model) return null;
  if (model.nulls === 'not_null') return { col, op: 'not_blank' };
  const parts = (model.ranges || []).map((range) => onePiece(col, range)).filter(Boolean);
  if (model.nulls === 'null') parts.push({ col, op: 'is_blank' });
  return parts.length > 1 ? { any: parts } : parts[0] || null;
}

export const pieceOf = (col, model) => (!model ? null : model.how === 'range' ? rangePiece(col, model) : valuesPiece(col, model));

export const isNothing = (model) => !model || (model.how === 'range' ? !rangePiece('x', model) : model.op !== 'not_in' && !model.values.length);
export const isEverything = (model) => !!model && model.how === 'values' && model.op === 'not_in' && !model.values.length;

// ---- Filter -> selections ------------------------------------------------------------------------------------

function readValues(piece, col) {
  if (!leaf(piece) || piece.col !== col || piece.grain || piece.bins || typeof piece.value_col === 'string') {
    // the "Other" bar of a Histogram view: not one of the values listed, and not blank
    if (isObject(piece) && Array.isArray(piece.all) && piece.all.length === 2) {
      const [list, filled] = piece.all;
      if (leaf(list) && leaf(filled) && list.col === col && filled.col === col && list.op === 'not_in' && filled.op === 'not_blank' && Array.isArray(list.value)) {
        return { how: 'values', op: 'not_in', values: distinct([...list.value, null]) };
      }
    }
    return null;
  }
  const { op, value } = piece;
  if ((op === 'in' || op === 'not_in') && Array.isArray(value)) return { how: 'values', op, values: distinct(value) };
  if (op === '=' || op === '!=') return { how: 'values', op: op === '=' ? 'in' : 'not_in', values: [plain(value)] };
  if (op === 'is_blank' || op === 'not_blank') return { how: 'values', op: op === 'is_blank' ? 'in' : 'not_in', values: [null] };
  return null;
}

/** One range of a column: Between, the bounds >=, <, <= alone or two of them ANDed, or a period of a date bar. */
function readRange(piece, col) {
  if (leaf(piece)) {
    if (piece.col !== col || piece.bins || typeof piece.value_col === 'string') return null;
    if (piece.grain) {
      if (!GRAINS.includes(piece.grain) || piece.op !== '=' || isBlank(piece.value)) return null;
      const lo = String(piece.value).slice(0, 10);
      return { lo, hi: nextPeriod(lo, piece.grain), hiOpen: true };
    }
    if (piece.op === 'between' && Array.isArray(piece.value) && piece.value.length === 2) return { lo: plain(piece.value[0]), hi: plain(piece.value[1]), hiOpen: false };
    if (piece.op === '=' && !isBlank(piece.value)) return { lo: piece.value, hi: piece.value, hiOpen: false };
    if (!BOUNDS.includes(piece.op) || isBlank(piece.value)) return null;
    return piece.op === '>=' ? { lo: piece.value, hi: null, hiOpen: false } : { lo: null, hi: piece.value, hiOpen: piece.op === '<' };
  }
  if (isObject(piece) && Array.isArray(piece.all) && piece.all.length === 2 && piece.all.every((part) => leaf(part) && part.col === col && !part.grain && !part.bins)) {
    const low = piece.all.find((part) => part.op === '>=');
    const high = piece.all.find((part) => part.op === '<' || part.op === '<=');
    if (!low || !high || isBlank(low.value) || isBlank(high.value)) return null;
    return { lo: low.value, hi: high.value, hiOpen: high.op === '<' };
  }
  return null;
}

function readRanges(piece, col) {
  if (leaf(piece) && piece.col === col && !piece.grain && (piece.op === 'is_blank' || piece.op === 'not_blank')) {
    return { how: 'range', ranges: [], nulls: piece.op === 'is_blank' ? 'null' : 'not_null' };
  }
  const one = readRange(piece, col);
  if (one) return { how: 'range', ranges: [one], nulls: null };
  if (!isObject(piece) || !Array.isArray(piece.any) || !piece.any.length) return null;
  const ranges = [];
  let nulls = null;
  for (const part of piece.any) {
    if (leaf(part) && part.col === col && part.op === 'is_blank' && !part.grain && nulls === null) {
      nulls = 'null';
      continue;
    }
    const range = readRange(part, col);
    if (!range) return null;
    ranges.push(range);
  }
  return { how: 'range', ranges, nulls };
}

export function readPiece(piece, col, family) {
  if (!piece) return null;
  const group = groupOf(family);
  if (group === 'number' || group === 'date') {
    // In / Not in lists of a number or a date (picked cells) read as values; anything else as a range
    if (leaf(piece) && (piece.op === 'in' || piece.op === 'not_in' || piece.op === '!=')) return readValues(piece, col);
    return readRanges(piece, col);
  }
  return readValues(piece, col);
}

// ---- ticks of a value list ------------------------------------------------------------------------------------

export function ticked(model, value) {
  const listed = model.values.some((other) => valueKey(other) === valueKey(value));
  return model.op === 'not_in' ? !listed : listed;
}

export function toggled(model, value) {
  const key = valueKey(value);
  const listed = model.values.some((other) => valueKey(other) === key);
  return { ...model, values: listed ? model.values.filter((other) => valueKey(other) !== key) : [...model.values, plain(value)] };
}

/** Tick (on) or untick every value: all of them, or only `listed` (the ones a search found). */
export function withAll(model, on, listed = null) {
  if (!listed) return { how: 'values', op: on ? 'not_in' : 'in', values: [] };
  const keys = new Set(listed.map(valueKey));
  const rest = model.values.filter((value) => !keys.has(valueKey(value)));
  const add = model.op === 'not_in' ? !on : on;
  return { ...model, values: add ? [...rest, ...distinct(listed)] : rest };
}

/** The "All" box: true, false or 'some', over every value, or over `listed` while a search is on. */
export function allState(model, listed, searching = false) {
  if (!searching) {
    if (isEverything(model)) return true;
    if (model.op === 'in' && !model.values.length) return false;
    return 'some';
  }
  if (!listed.length) return false;
  const on = listed.filter((value) => ticked(model, value)).length;
  return on === listed.length ? true : on === 0 ? false : 'some';
}

// ---- the where of a node, one piece per column ------------------------------------------------------------------

export function columnsOf(filter, into = new Set()) {
  if (filter === null || filter === undefined) return into;
  if (!isObject(filter) || 'sql' in filter) return null;
  for (const key of ['all', 'any']) {
    if (Array.isArray(filter[key])) {
      for (const part of filter[key]) if (columnsOf(part, into) === null) return null;
      return into;
    }
  }
  if ('not' in filter) return columnsOf(filter.not, into);
  if (typeof filter.col !== 'string') return null;
  into.add(filter.col);
  if (typeof filter.value_col === 'string') into.add(filter.value_col);
  return into;
}

export function partsOf(where) {
  const parts = new Map();
  if (where === null || where === undefined) return parts;
  const cols = columnsOf(where);
  if (!cols || !cols.size) return null;
  if (cols.size === 1) return parts.set([...cols][0], where);
  if (!isObject(where) || !Array.isArray(where.all)) return null;
  const grouped = new Map();
  for (const part of where.all) {
    const own = columnsOf(part);
    if (!own || own.size !== 1) return null;
    const col = [...own][0];
    grouped.set(col, [...(grouped.get(col) || []), part]);
  }
  for (const [col, list] of grouped) parts.set(col, list.length > 1 ? { all: list } : list[0]);
  return parts;
}

export function whereWith(where, col, piece) {
  const parts = partsOf(where) || new Map();
  if (piece) parts.set(col, piece);
  else parts.delete(col);
  const list = [...parts.values()];
  return list.length > 1 ? { all: list } : list[0] || null;
}

export const inputAt = (steps, index) => (index > 0 ? steps[index - 1].id : 'start');

export function candidates(steps, board) {
  const list = steps || [];
  if (!list.length) return [];
  if (board === 'start') return [0];
  const shown = board ? list.findIndex((step) => step.id === board) : list.length - 1;
  if (shown < 0) return [list.length - 1];
  return [shown, shown + 1].filter((index) => index < list.length);
}

const isFilter = (step) => !!step && step.op === 'filter' && step.enabled !== false && !!step.params && !!step.params.where;

export function filterTarget(steps, board, col, family) {
  for (const index of candidates(steps, board)) {
    const step = steps[index];
    if (!isFilter(step)) continue;
    const parts = partsOf(step.params.where);
    const model = parts && parts.has(col) ? readPiece(parts.get(col), col, family) : null;
    if (model) return { step, index, at: inputAt(steps, index), model };
  }
  return null;
}

export function filteredColumns(steps, board, columns) {
  const names = [];
  for (const column of columns || []) {
    if (filterTarget(steps, board, column.name, column.family)) names.push(column.name);
  }
  return names;
}

// ---- picks ----------------------------------------------------------------------------------------------------

export function cellsPiece(cells) {
  const byColumn = new Map();
  for (const cell of cells || []) byColumn.set(cell.col, [...(byColumn.get(cell.col) || []), cell.value]);
  const parts = [...byColumn].map(([col, values]) => ({ col, op: 'in', value: distinct(values) }));
  return parts.length > 1 ? { all: parts } : parts[0] || null;
}

export function runs(picked) {
  const sorted = [...new Set(picked)].sort((a, b) => a - b);
  const out = [];
  for (const i of sorted) {
    const last = out[out.length - 1];
    if (last && i === last[1] + 1) last[1] = i;
    else out.push([i, i]);
  }
  return out;
}

export function rangeOfPick(picked, anchor, index, how) {
  if (how === 'toggle') return picked.includes(index) ? picked.filter((i) => i !== index) : [...picked, index];
  if (how === 'span' && anchor !== null && anchor !== undefined) {
    const out = [];
    for (let i = Math.min(anchor, index); i <= Math.max(anchor, index); i += 1) out.push(i);
    return out;
  }
  return [index];
}

export function barsPiece(col, family, bars, picked) {
  const chosen = [...new Set(picked)].filter((i) => bars[i]).sort((a, b) => a - b);
  if (!chosen.length) return null;
  const group = groupOf(family);
  if ((group === 'number' || group === 'date') && bars.every((bar) => bar.lo !== undefined && bar.hi !== undefined)) {
    const ranges = runs(chosen).map(([a, b]) => ({ lo: bars[a].lo, hi: bars[b].hi, hiOpen: true }));
    return rangePiece(col, { how: 'range', ranges, nulls: null });
  }
  const values = bars.filter((bar) => !bar.rest && bar.value !== undefined);
  if (chosen.some((i) => bars[i].rest)) {
    // the rest of the values: every filled cell but the values of the bars left unpicked
    const left = bars.filter((bar, i) => !bar.rest && bar.value !== undefined && !chosen.includes(i)).map((bar) => bar.value);
    return { col, op: 'not_in', value: distinct([...left, null]) };
  }
  return values.length ? { col, op: 'in', value: distinct(chosen.map((i) => bars[i].value)) } : null;
}

// ---- dates and histograms ---------------------------------------------------------------------------------------

const pad = (n, width = 2) => String(n).padStart(width, '0');

export function nextPeriod(key, grain) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(key));
  if (!m) return null;
  const day = new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3])));
  day.setUTCFullYear(Number(m[1]));   // years before 100 stay themselves
  if (grain === 'day') day.setUTCDate(day.getUTCDate() + 1);
  else if (grain === 'week') day.setUTCDate(day.getUTCDate() + 7);
  else if (grain === 'month') day.setUTCMonth(day.getUTCMonth() + 1);
  else if (grain === 'quarter') day.setUTCMonth(day.getUTCMonth() + 3);
  else if (grain === 'year') day.setUTCFullYear(day.getUTCFullYear() + 1);
  else return null;
  return `${pad(day.getUTCFullYear(), 4)}-${pad(day.getUTCMonth() + 1)}-${pad(day.getUTCDate())}`;
}

export const tidy = (number) => (typeof number === 'number' && Number.isFinite(number) ? Number(number.toPrecision(12)) : number);

function edgesOf(data, bar) {
  if (data.kind === 'dates') {
    const lo = String(bar.key).slice(0, 10);
    return { lo, hi: nextPeriod(lo, data.grain) };
  }
  return { lo: tidy(bar.lo), hi: tidy(bar.hi) };
}

export function histRanges(data, picked) {
  if (!data || !data.bars) return [];
  const bars = data.bars;
  return runs(picked.filter((i) => bars[i] && !bars[i].other)).map(([a, b]) => ({ lo: edgesOf(data, bars[a]).lo, hi: edgesOf(data, bars[b]).hi, hiOpen: true }));
}

function compare(a, b) {
  if (typeof a === 'number' && typeof b === 'number') return a - b;
  const x = String(a);
  const y = String(b);
  return x < y ? -1 : x > y ? 1 : 0;
}

export function barsIn(data, ranges) {
  const out = [];
  if (!data || !data.bars) return out;
  data.bars.forEach((bar, i) => {
    if (bar.other) return;
    const { lo, hi } = edgesOf(data, bar);
    const covered = (ranges || []).some((range) => (isBlank(range.lo) || compare(hi, range.lo) > 0)
      && (isBlank(range.hi) || (range.hiOpen ? compare(lo, range.hi) < 0 : compare(lo, range.hi) <= 0)));
    if (covered) out.push(i);
  });
  return out;
}
