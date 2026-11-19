// The page's locale: numbers, dates and lists the way the browser's language writes them (navigator.language).
// Every Intl call of the page goes through numberFormat / dateFormat here. Pure: no DOM, no requests; tested in
// tests/verification/js/locale.test.mjs in several locales. Words on screen stay English: only how numbers, dates
// and lists are written follows the locale.
//
// LOCALE
//   pageLocale()                     the locale in use: setLocale's, else navigator.language, else en-US
//   setLocale(tag | null)            pin a locale (tests, a setting); null: the browser's again
//   marks(locale?)                   {decimal, group, minus} as Intl writes them there ("," "." "-" in de-DE)
//   numberFormat(options, locale?)   a cached Intl.NumberFormat       dateFormat(options, locale?) a cached Intl.DateTimeFormat
//   monthNames(width, locale?)       12 names, January first ('short' | 'long' | 'narrow'), from Intl
//   dayNames(width, locale?)         7 names, Monday first, from Intl
// NUMBERS TYPED INTO A BOX
//   readNumber(text, locale?)        -> {value: number} | {value: null} (blank) | {error: short text}
//       Both "2.5" and "2,5" are 2.5 wherever the text can be read one way only; "1.234,5" and "1,234.5" are 1234.5
//       anywhere; groups of three after a mark that could be either ("1,234", "1.234") follow the locale's marks,
//       and where the locale has neither mark (a "." in fr-FR) the text is refused: "Ambiguous: 1234 or 1,234".
//       Spaces, no-break spaces, ' and ’ are group marks; Indian groups (1,23,456.5); digits of any script;
//       a leading + - or −; 1.5e3. Nothing is ever dropped silently: what cannot be read is an error.
//   printNumber(n, locale?)          a number as a box shows it: no groups, the locale's decimal mark ("2,5" in de-DE)
//   localDigits(text, locale?)       "6.2" -> "6,2" where the decimal mark is ","
// LISTS TYPED INTO ONE BOX
//   listSeparator(locale?)           "; " where the decimal mark is ",", else ", "
//   splitList(text, {numbers}?, locale?)   -> [text]: "a, b" / "a; b" / one per line; "double quotes" keep a
//       separator inside a value ("Smith, John"); with numbers in a locale whose decimal mark is "," a comma
//       between two digits is that mark ("2,5; 3,5" and "2,5, 3,5" are two numbers)
//   readList(text, locale?)          -> {values: [number] | [text]} | {error}: numbers when every item reads as one
//   readNumbers(text, locale?)       -> {values: [number]} | {error}: every item must be a number
//   joinList(items, locale?)         the box text of a list, quoted where a value needs it (splitList reads it back)
// FILES AND THE CLIPBOARD
//   csvSeparator(locale?)            ";" where the decimal mark is "," (what a spreadsheet there expects), else ","
//   toCsvText(rows, {bom}?, locale?) rows of cells -> CSV text: the locale's separator, CRLF, quotes where needed,
//                                    numbers with the locale's decimal mark, a byte-order mark first (bom, default true)
//   fileName(text, fallback)         a file name that keeps letters of every script ("Größe 東京.png"); only what file
//                                    systems refuse (/ \ : * ? " < > | and control characters) becomes "_"
// DATES (ISO text from the server, never shifted by the browser's time zone)
//   isoParts(text)                   {y, mo, d, h?, mi?, s?, ms?} | null
//   formatIsoDate(text, {year, time, seconds}?, locale?)   "Mar 9, 2026", "9. März 2026, 14:05" ...
// MONEY
//   currencyText(value, text, currency, locale?)   `text` (an already formatted amount) with the currency's sign on
//       the side the locale puts it: an ISO code ("EUR") becomes its sign there (€), any other text is the sign
//       itself ("kr"); no currency: the amount alone, never a "$" by default

const FALLBACK = 'en-US';
let pinned = null;
const known = new Map();
const numberCache = new Map();
const dateCache = new Map();
const marksCache = new Map();

function usable(tag) {
  if (typeof tag !== 'string' || !tag) return false;
  if (!known.has(tag)) {
    let ok = false;
    try { ok = Intl.NumberFormat.supportedLocalesOf([tag]).length > 0; } catch { ok = false; }
    known.set(tag, ok);
  }
  return known.get(tag);
}

export function setLocale(tag) {
  pinned = usable(tag) ? tag : null;
}

export function pageLocale() {
  if (pinned) return pinned;
  const nav = typeof navigator === 'undefined' ? null : navigator;
  const tag = nav && (nav.language || (Array.isArray(nav.languages) && nav.languages[0]));
  return usable(tag) ? tag : FALLBACK;
}

export function numberFormat(options = {}, locale = pageLocale()) {
  const key = `${locale}|${JSON.stringify(options)}`;
  if (!numberCache.has(key)) numberCache.set(key, new Intl.NumberFormat(locale, options));
  return numberCache.get(key);
}

export function dateFormat(options = {}, locale = pageLocale()) {
  const key = `${locale}|${JSON.stringify(options)}`;
  if (!dateCache.has(key)) dateCache.set(key, new Intl.DateTimeFormat(locale, options));
  return dateCache.get(key);
}

export function marks(locale = pageLocale()) {
  if (!marksCache.has(locale)) {
    const parts = numberFormat({}, locale).formatToParts(-1234567.5);
    const of = (type, fallback) => (parts.find((part) => part.type === type) || { value: fallback }).value;
    marksCache.set(locale, { decimal: of('decimal', '.'), group: of('group', ','), minus: of('minusSign', '-') });
  }
  return marksCache.get(locale);
}

/** A date at noon UTC on that day (years below 100 kept as written). */
function utcDay(y, mo, d, h = 0, mi = 0, s = 0, ms = 0) {
  const date = new Date(Date.UTC(2000, 0, 1, h, mi, s, ms));
  date.setUTCFullYear(y, mo - 1, d);
  return date;
}

export function monthNames(width = 'short', locale = pageLocale()) {
  const format = dateFormat({ month: width, timeZone: 'UTC' }, locale);
  return Array.from({ length: 12 }, (_, i) => format.format(utcDay(2026, i + 1, 15, 12)));
}

export function dayNames(width = 'short', locale = pageLocale()) {
  const format = dateFormat({ weekday: width, timeZone: 'UTC' }, locale);
  return Array.from({ length: 7 }, (_, i) => format.format(utcDay(2026, 1, 5 + i, 12)));   // 5 January 2026 is a Monday
}

// ---- numbers typed into a box ----------------------------------------------------------------------------------

const DIGIT = /\p{Nd}/u;
const SURE_GROUP = /[\s'’٬]/u;   // white space (also no-break and narrow no-break), ' ’ and the Arabic group mark
const SURE_DECIMAL = '٫';        // the Arabic decimal mark
const MINUS = /^[-−‐‒–﹣－]/;
const PLUS = /^[+＋]/;
const WIDE = { '，': ',', '．': '.', '＇': "'", 'ｅ': 'e', 'Ｅ': 'E' };

/** Digits of any script as ASCII digits (a run of ten code points, zero first, as Unicode lays them out). */
function asciiDigits(text) {
  let out = '';
  for (const ch of text) {
    if (ch >= '0' && ch <= '9') { out += ch; continue; }
    if (WIDE[ch]) { out += WIDE[ch]; continue; }
    if (!DIGIT.test(ch)) { out += ch; continue; }
    let code = ch.codePointAt(0);
    let steps = 0;
    while (DIGIT.test(String.fromCodePoint(code - 1))) { code -= 1; steps += 1; }
    out += String(steps % 10);
  }
  return out;
}

const groupedRight = (groups) => groups.slice(1).every((group) => group.length === 3) && groups[0].length >= 1 && groups[0].length <= 3;
/** Indian grouping: 1,23,45,678 (twos, then the last three). */
const groupedIndian = (groups) => groups.length > 2 && groups[0].length >= 1 && groups[0].length <= 2
  && groups.slice(1, -1).every((group) => group.length === 2) && groups[groups.length - 1].length === 3;

/** The whole part written with group marks: its digits, or null when the groups are not groups. */
function wholeDigits(text) {
  const groups = text.split(/[.,\s'’٬]/u);
  if (groups.length === 1) return /^\d*$/.test(text) ? text : null;
  if (!groups.every((group) => /^\d+$/.test(group))) return null;
  const used = new Set(text.replace(/\d/g, '').split(''));
  if (used.size > 1 && !text.replace(/\d/g, '').split('').every((mark) => SURE_GROUP.test(mark))) return null;
  return groupedRight(groups) || groupedIndian(groups) ? groups.join('') : null;
}

const finish = (sign, whole, fraction) => {
  const value = Number(`${sign}${whole || '0'}.${fraction || '0'}`);
  return Number.isFinite(value) ? { value: Object.is(value, -0) ? 0 : value } : { error: 'Not a number' };
};

export function readNumber(text, locale = pageLocale()) {
  if (typeof text === 'number') return Number.isFinite(text) ? { value: text } : { error: 'Not a number' };
  let body = asciiDigits(String(text === null || text === undefined ? '' : text)).trim();
  if (body === '') return { value: null };
  let sign = '';
  if (MINUS.test(body)) { sign = '-'; body = body.slice(1).trim(); } else if (PLUS.test(body)) body = body.slice(1).trim();
  if (!/\d/.test(body)) return { error: 'Not a number' };
  // 1.5e3, 2,5E-2: one decimal mark at most before the exponent, no groups
  const power = /^(\d*)(?:([.,٫])(\d*))?[eE]([-+]?\d+)$/.exec(body);
  if (power) {
    const value = Number(`${sign}${power[1] || '0'}.${power[3] || '0'}e${power[4]}`);
    return Number.isFinite(value) ? { value } : { error: 'Not a number' };
  }
  if (/[^\d.,\s'’٫٬]/u.test(body)) return { error: 'Not a number' };
  const own = marks(locale);
  let point = -1;   // where the decimal mark is (-1: none)
  const sure = body.indexOf(SURE_DECIMAL);
  const dots = body.split('.').length - 1;
  const commas = body.split(',').length - 1;
  if (sure >= 0) point = body.lastIndexOf(SURE_DECIMAL) === sure ? sure : -2;
  else if (dots && commas) {
    const last = Math.max(body.lastIndexOf('.'), body.lastIndexOf(','));
    const mark = body[last];
    point = (mark === '.' ? dots : commas) === 1 ? last : -2;
  } else if (dots + commas === 1) {
    const mark = dots ? '.' : ',';
    const at = body.indexOf(mark);
    const before = body.slice(0, at);
    const after = body.slice(at + 1);
    const plainBefore = before.replace(/[\s'’٬]/gu, '');
    const couldGroup = after.length === 3 && /^\d{1,3}$/.test(plainBefore) && plainBefore !== '0' && before === plainBefore;
    if (!couldGroup) point = at;
    else if (own.decimal === mark) point = at;
    else if (own.group !== mark) {
      const whole = `${before}${after}`;
      const fraction = `${before}${own.decimal}${after}`;
      return { error: `Ambiguous: ${whole} or ${fraction}`, ambiguous: [Number(`${sign}${whole}`), Number(`${sign}${before}.${after}`)] };
    }
  }
  if (point === -2) return { error: 'Not a number' };
  const wholeText = point >= 0 ? body.slice(0, point) : body;
  const fraction = point >= 0 ? body.slice(point + 1) : '';
  if (!/^\d*$/.test(fraction)) return { error: 'Not a number' };
  const whole = wholeDigits(wholeText.trim());
  if (whole === null || (whole === '' && fraction === '')) return { error: 'Not a number' };
  return finish(sign, whole, fraction);
}

export function localDigits(text, locale = pageLocale()) {
  const { decimal } = marks(locale);
  return decimal === '.' ? String(text) : String(text).replace('.', decimal);
}

export function printNumber(n, locale = pageLocale()) {
  if (n === null || n === undefined || (typeof n === 'number' && !Number.isFinite(n))) return '';
  if (typeof n !== 'number') return String(n);
  return localDigits(String(n), locale);
}

// ---- lists typed into one box ----------------------------------------------------------------------------------

export const listSeparator = (locale = pageLocale()) => (marks(locale).decimal === ',' ? '; ' : ', ');

export function splitList(text, { numbers = false } = {}, locale = pageLocale()) {
  const source = String(text === null || text === undefined ? '' : text).replace(/\r\n?/g, '\n');
  // ";" (or a line per value) wins over ","; quotes keep either inside a value
  let quoted = false;
  let semicolon = false;
  for (const ch of source) {
    if (ch === '"') quoted = !quoted;
    else if (!quoted && ch === ';') semicolon = true;
  }
  const decimalComma = numbers && marks(locale).decimal === ',';
  const items = [];
  let cell = '';
  let wasQuoted = false;
  quoted = false;
  const push = () => {
    const item = wasQuoted ? cell : cell.trim();
    if (item !== '' || wasQuoted) items.push(item);
    cell = '';
    wasQuoted = false;
  };
  for (let i = 0; i < source.length; i += 1) {
    const ch = source[i];
    if (quoted) {
      if (ch !== '"') cell += ch;
      else if (source[i + 1] === '"') { cell += '"'; i += 1; } else quoted = false;
    } else if (ch === '"' && !cell.trim()) {
      quoted = true;
      wasQuoted = true;
      cell = '';
    } else if (ch === '\n' || ch === '\t' || ch === ';') push();
    else if (ch === ',' && !semicolon && !(decimalComma && /\d/.test(source[i - 1] || '') && /\d/.test(source[i + 1] || ''))) push();
    else if (!(wasQuoted && !quoted && /\s/.test(ch))) cell += ch;
  }
  push();
  return items;
}

export function readNumbers(text, locale = pageLocale()) {
  const items = splitList(text, { numbers: true }, locale);
  const values = [];
  for (const item of items) {
    const read = readNumber(item, locale);
    if (read.error) return { error: read.ambiguous ? read.error : `${read.error}: ${item}` };
    if (read.value !== null) values.push(read.value);
  }
  return { values };
}

export function readList(text, locale = pageLocale()) {
  const asNumbers = readNumbers(text, locale);
  if (!asNumbers.error && asNumbers.values.length) return asNumbers;
  return { values: splitList(text, {}, locale) };
}

export function joinList(items, locale = pageLocale()) {
  const separator = listSeparator(locale);
  const mark = separator.trim();
  return (items || []).map((item) => {
    if (typeof item === 'number') return printNumber(item, locale);   // a number's own decimal comma is read back as one (splitList numbers)
    const text = String(item === null || item === undefined ? '' : item);
    const needs = /[",;\n\t]/.test(text) || text.includes(mark) || text !== text.trim() || text === '';
    return needs ? `"${text.replace(/"/g, '""')}"` : text;
  }).join(separator);
}

// ---- files and the clipboard ----------------------------------------------------------------------------------

export const csvSeparator = (locale = pageLocale()) => (marks(locale).decimal === ',' ? ';' : ',');

export function toCsvText(rows, { bom = true } = {}, locale = pageLocale()) {
  const sep = csvSeparator(locale);
  const cell = (value) => {
    if (value === null || value === undefined) return '';
    const text = typeof value === 'number' ? localDigits(String(value), locale) : typeof value === 'object' ? JSON.stringify(value) : String(value);
    return text.includes(sep) || /["\n\r]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
  };
  return `${bom ? '﻿' : ''}${(rows || []).map((row) => row.map(cell).join(sep)).join('\r\n')}\r\n`;
}

export function fileName(text, fallback = 'file') {
  const name = String(text === null || text === undefined ? '' : text)
    .normalize('NFC')
    .replace(/[\u0000-\u001f\u007f/\\:*?"<>|]+/g, '_')
    .replace(/\s+/g, ' ')
    .trim()
    .replace(/^\.+/, '')
    .slice(0, 120)
    .trim();
  return name.replace(/_+/g, '_') || fallback;
}

// ---- dates ------------------------------------------------------------------------------------------------------

const ISO = /^(-?\d{4,})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2})(?:[.,](\d+))?)?)?/;

export function isoParts(text) {
  const m = ISO.exec(String(text === null || text === undefined ? '' : text));
  if (!m) return null;
  const [, y, mo, d, h, mi, s, frac] = m;
  if (Number(mo) < 1 || Number(mo) > 12 || Number(d) < 1 || Number(d) > 31) return null;
  const parts = { y: Number(y), mo: Number(mo), d: Number(d) };
  if (h !== undefined) Object.assign(parts, { h: Number(h), mi: Number(mi), s: s === undefined ? 0 : Number(s), ms: frac ? Number(`0.${frac}`) * 1000 : 0, digits: frac ? Math.min(3, frac.length) : 0 });
  return parts;
}

/** time: 'auto' (shown unless midnight) | true | false; seconds: 'auto' (shown when not :00) | true | false. */
export function formatIsoDate(text, { year = true, time = 'auto', seconds = 'auto', month = 'short', day = true } = {}, locale = pageLocale()) {
  const p = isoParts(text);
  if (!p) return text === null || text === undefined ? '' : String(text);
  const clock = p.h !== undefined && (time === true || (time === 'auto' && (p.h || p.mi || p.s || p.ms)));
  const options = day ? { month, day: 'numeric', timeZone: 'UTC' } : { month, timeZone: 'UTC' };
  if (year) options.year = 'numeric';
  if (clock && time !== false) {
    Object.assign(options, { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });
    if (seconds === true || (seconds === 'auto' && (p.s || p.ms))) {
      options.second = '2-digit';
      if (p.ms && p.digits) options.fractionalSecondDigits = p.digits;
    }
  }
  return dateFormat(options, locale).format(utcDay(p.y, p.mo, p.d, p.h || 0, p.mi || 0, p.s || 0, p.ms || 0));
}

// ---- money ------------------------------------------------------------------------------------------------------

const ISO_CODE = /^[A-Z]{3}$/;
const placement = new Map();

/** Where the locale writes a currency's sign: {before: bool, space: bool, sign}. */
function signOf(currency, locale) {
  const key = `${locale}|${currency}`;
  if (!placement.has(key)) {
    const code = ISO_CODE.test(currency) ? currency : 'EUR';
    let parts;
    try {
      parts = numberFormat({ style: 'currency', currency: code, currencyDisplay: 'narrowSymbol' }, locale).formatToParts(1);
    } catch {
      parts = numberFormat({ style: 'currency', currency: 'EUR' }, locale).formatToParts(1);
    }
    const at = parts.findIndex((part) => part.type === 'currency');
    const first = parts.findIndex((part) => part.type === 'integer');
    const before = at < first;
    const between = before ? parts.slice(at + 1, first) : parts.slice(parts.findIndex((part) => part.type === 'fraction') + 1, at);
    const space = between.some((part) => part.type === 'literal' && /\s/u.test(part.value));
    placement.set(key, { before, space, sign: ISO_CODE.test(currency) ? parts[at].value : currency });
  }
  return placement.get(key);
}

export function currencyText(value, text, currency, locale = pageLocale()) {
  if (!currency) return text;
  const { before, space, sign } = signOf(String(currency), locale);
  const negative = typeof value === 'number' && value < 0 && !String(text).startsWith('-');
  const gap = space ? ' ' : '';
  const body = before ? `${sign}${gap}${text}` : `${text}${gap}${sign}`;
  return negative ? `-${body}` : body;
}
