// The forms' rules that depend on the user's own data and locale, never on one dataset (no DOM, no requests;
// tests/verification/js/locale.test.mjs).
//
// CAST TYPE DEFAULTS (H38)
//   castHints(steps, col, locale?)   {day_first, decimal_comma, from}: how a Cast type of `col` reads dates and
//       numbers when nobody says otherwise. From the table's own Cast type steps (the import's inference first):
//       the column's own spec, else the other columns of the table when they agree; else the page's locale
//       (day before month in its dates: day first; decimal mark ",": decimal comma). from: 'column' | 'table' | 'locale'
//   castSpec(to, old?, hints?)       the TypeSpec a Cast type to `to` starts with: the old one when the type stays,
//       numbers forgiving about signs and group marks (clean), reading digits of any script (scripts: ٣ ３ ३, SPEC 48)
//       and with the hinted decimal mark, dates in the hinted order
//   localeDayFirst(locale?)          true where the locale writes the day before the month
// MONEY (H35)
//   columnCurrency(steps, columns, col)   the currency detected for a column: `currency` of its Cast type spec or of
//       the column itself (an ISO code or the sign as written), else null; never a default "$"
// PLACEHOLDERS FROM THE USER'S OWN COLUMNS (H06, H07)
//   formulaHint(columns, col?)       a formula placeholder made of the table's own columns ("amount * qty"), or ''
//   columnWord(name)                 a column as a formula takes it: amount, or "unit price" in quotes
// CELLS OF THE GRID (H36)
//   cellEdit(text, family, locale?) -> {text} | {error}: a number typed into a cell, read the locale's way
// DATES IN A CONDITION (H40)
//   dateInput(family)                {type: 'date' | 'datetime-local', step?} for a date / date-time column
//   dateValue(value, family)         the stored value as that box shows it ("2026-03-09T14:05:30")
//   dateSent(text, family)           the box's text as the server takes it ("2026-03-09 14:05:30"), or null

import { dateFormat, marks, pageLocale, readNumber } from '../../locale.js';

const NUMBERS = ['int', 'decimal'];
const DATES = ['date', 'datetime'];
const specOf = (spec) => (typeof spec === 'string' ? { to: spec } : spec && typeof spec === 'object' ? spec : null);

/** Every column spec of the table's Cast type steps, latest last: [{name, spec}]. */
function castSpecs(steps) {
  const out = [];
  for (const step of steps || []) {
    const columns = step && step.op === 'set_types' && step.params && step.params.columns;
    if (!columns || typeof columns !== 'object') continue;
    for (const [name, spec] of Object.entries(columns)) {
      const read = specOf(spec);
      if (read) out.push({ name, spec: read });
    }
  }
  return out;
}

export function localeDayFirst(locale = pageLocale()) {
  const parts = dateFormat({ timeZone: 'UTC' }, locale).formatToParts(new Date(Date.UTC(2026, 2, 4, 12)));
  const day = parts.findIndex((part) => part.type === 'day');
  const month = parts.findIndex((part) => part.type === 'month');
  return day >= 0 && month >= 0 && day < month;
}

/** What the specs say about one setting: true / false when they agree, null when they disagree, undefined when silent. */
function agreed(said) {
  if (!said.length) return undefined;
  return said.every((value) => value === said[0]) ? said[0] : null;
}

const daySaid = (specs) => specs.filter((spec) => DATES.includes(spec.to) && typeof spec.day_first === 'boolean').map((spec) => spec.day_first);
// a decimal column read without a decimal comma says "." as plainly as one read with it says ","
const commaSaid = (specs) => specs
  .filter((spec) => NUMBERS.includes(spec.to) && (spec.decimal_comma === true || spec.to === 'decimal' || typeof spec.decimal_comma === 'boolean'))
  .map((spec) => spec.decimal_comma === true);

export function castHints(steps, col, locale = pageLocale()) {
  const all = castSpecs(steps);
  const own = all.filter((item) => item.name === col).map((item) => item.spec);
  const others = all.filter((item) => item.name !== col).map((item) => item.spec);
  let from = 'locale';
  let dayFirst = agreed(daySaid(own));
  let decimalComma = agreed(commaSaid(own));
  if (dayFirst !== undefined || decimalComma !== undefined) from = 'column';
  if (dayFirst === undefined) {
    dayFirst = agreed(daySaid(others));
    if (dayFirst !== undefined && from === 'locale') from = 'table';
  }
  if (decimalComma === undefined) {
    decimalComma = agreed(commaSaid(others));
    if (decimalComma !== undefined && from === 'locale') from = 'table';
  }
  return {
    day_first: dayFirst === undefined ? (localeDayFirst(locale) ? true : undefined) : dayFirst === null ? undefined : dayFirst,
    decimal_comma: decimalComma === undefined ? marks(locale).decimal === ',' : decimalComma === true,
    from,
  };
}

// How a column's text is read, kept when the type changes within its group (SPEC 30): a German month column moved
// from Date to Date & time keeps its month names, a money column moved from whole to decimal numbers its currencies.
const KEPT = {
  number: ['clean', 'decimal_comma', 'percent', 'currencies', 'currency', 'scripts', 'blanks'],
  date: ['formats', 'day_first', 'month_names', 'day_names', 'zones', 'unix', 'scripts', 'blanks'],
};
const groupOf = (to) => (NUMBERS.includes(to) ? 'number' : DATES.includes(to) ? 'date' : null);

export function castSpec(to, old = null, hints = null) {
  const was = specOf(old);
  if (was && was.to === to) return typeof old === 'string' ? { to } : was;
  const group = groupOf(to);
  if (was && group && groupOf(was.to) === group) {
    const kept = Object.fromEntries(KEPT[group].filter((key) => was[key] !== undefined).map((key) => [key, was[key]]));
    if (Object.keys(kept).length) return { to, ...kept };
  }
  if (NUMBERS.includes(to)) return hints && hints.decimal_comma ? { to, clean: true, decimal_comma: true, scripts: true } : { to, clean: true, scripts: true };
  if (DATES.includes(to) && hints && typeof hints.day_first === 'boolean') return { to, day_first: hints.day_first };
  return { to };
}

// ---- money --------------------------------------------------------------------------------------------------------

export function columnCurrency(steps, columns, col) {
  if (!col) return null;
  const column = (columns || []).find((item) => item && item.name === col);
  if (column && typeof column.currency === 'string' && column.currency.trim()) return column.currency.trim();
  const said = castSpecs(steps).filter((item) => item.name === col && typeof item.spec.currency === 'string' && item.spec.currency.trim());
  return said.length ? said[said.length - 1].spec.currency.trim() : null;
}

// ---- placeholders ---------------------------------------------------------------------------------------------------

export const columnWord = (name) => (/^[A-Za-z_][A-Za-z0-9_]*$/.test(name) ? name : `"${String(name).replace(/"/g, '""')}"`);

export function formulaHint(columns, col = null) {
  const list = (columns || []).filter((column) => column && typeof column.name === 'string');
  const numbers = list.filter((column) => NUMBERS.includes(column.family));
  const picked = list.find((column) => column.name === col);
  if (picked && NUMBERS.includes(picked.family)) {
    const other = numbers.find((column) => column.name !== picked.name);
    return other ? `${columnWord(picked.name)} * ${columnWord(other.name)}` : `${columnWord(picked.name)} * 2`;
  }
  if (picked) return columnWord(picked.name);
  if (numbers.length >= 2) return `${columnWord(numbers[0].name)} * ${columnWord(numbers[1].name)}`;
  if (numbers.length === 1) return `${columnWord(numbers[0].name)} * 2`;
  return list.length ? columnWord(list[0].name) : '';
}

// ---- a number typed into a cell of the grid --------------------------------------------------------------------------

const PLAIN_NUMBER = /^[-+−]?[\d.,\s'’٫٬]+$/u;

/** What a typed cell sends: a number of a number column read the locale's way and sent as plain digits ("2,5" in
 *  de-DE -> "2.5"), or {error} when it reads two ways; anything else ("$12", "45%", "(5)", text) as typed, for the
 *  server's own rules. -> {text} | {error} */
export function cellEdit(text, family, locale = pageLocale()) {
  if (!NUMBERS.includes(family) || text === null || text === undefined) return { text };
  const typed = String(text).trim();
  if (!PLAIN_NUMBER.test(typed)) return { text };
  const read = readNumber(typed, locale);
  if (read.error) return { error: read.error };
  return { text: read.value === null ? null : String(read.value) };
}

// ---- dates in a condition --------------------------------------------------------------------------------------------

const ISO = /^(\d{4}-\d{2}-\d{2})(?:[T ](\d{2}:\d{2})(?::(\d{2})(?:\.(\d+))?)?)?/;

export const dateInput = (family) => (family === 'datetime' ? { type: 'datetime-local', step: 1 } : { type: 'date' });

export function dateValue(value, family) {
  const m = ISO.exec(String(value === null || value === undefined ? '' : value));
  if (!m) return '';
  if (family !== 'datetime') return m[1];
  const seconds = m[3] && (m[3] !== '00' || m[4]) ? `:${m[3]}${m[4] ? `.${m[4].slice(0, 3)}` : ''}` : '';
  return `${m[1]}T${m[2] || '00:00'}${seconds}`;
}

export function dateSent(text, family) {
  const m = ISO.exec(String(text === null || text === undefined ? '' : text).trim());
  if (!m) return null;
  if (family !== 'datetime') return m[1];
  return `${m[1]} ${m[2] || '00:00'}:${m[3] || '00'}${m[4] ? `.${m[4]}` : ''}`;
}
