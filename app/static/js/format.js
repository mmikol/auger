// How values read on screen: numbers, percentages, money, dates, durations. Pure functions, plain words; digits,
// marks and month names follow the page's locale (locale.js: navigator.language), the words stay English.
//
//   formatNumber(v, {format: 'auto'|'number'|'percent'|'currency', compact: 'auto'|true|false, sign, versus})
//       plain numbers keep every whole digit ("151,220", "6.31") and compact themselves from a million up
//       ("1.2M"); compact: true is for tight spots ("9.6k of 20.1k").
//   formatPercent(fraction, {versus, sign})   whole percentages ("47%"), one decimal under 10 ("6.2%") or when
//       the value it is compared with (versus, also a fraction) is under 1 point away ("47.2%" next to "46.8%").
//   formatPoints(fractionDelta, {sign = true})   a difference of two percentages: "+41 points", "-0.8 points"
//   formatMoney(v, {currency})                2-3 significant figures: "$1.2M", "1,2 Mio"... with the column's currency
//       (an ISO code or a sign, placed the locale's way); no currency: the amount alone, never a default "$"
//   formatCount(n)                            "24,070"        plural(n, 'row') -> "24,070 rows"
//   formatDate(iso, {year = true, time = 'auto'})   "Mar 9, 2026", "Mar 9, 2026, 14:05" (de-DE "9. März 2026"); from the ISO text,
//       a date-only string is never given to Date (new Date('2026-03-01') is Feb 28 in US time zones).
//   formatDateRange(a, b)                     "Feb 2 - Mar 29, 2026"
//   formatDuration(ms, {style: 'clock'|'words'})   "12:40", "1:02:05" | "350 ms", "45 s", "12 min", "1 h 5 min"
//   formatTime(ms)                            "10:42:07" local       formatWhen(ts) -> "today 10:42", "Nov 12"
//   formatValue(v, family)                    one cell as text       familyName(family) -> "Whole number"
//   caseNameNow()                             "Case Nov 16, 19:05"
//
// Blank in (null, undefined, NaN) is '' out; callers decide how a blank looks.

import { currencyText, dateFormat, formatIsoDate, isoParts as readIso, localDigits, numberFormat } from './locale.js';

const UNITS = [[1e12, 'T'], [1e9, 'B'], [1e6, 'M'], [1e3, 'k']];
const FAMILY_NAMES = {
  text: 'Text', int: 'Whole number', decimal: 'Decimal', bool: 'Yes/No', date: 'Date', datetime: 'Date & time', other: 'Other',
};
const ISO = /^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2}))?)?/;

const fixed = (value, decimals) => numberFormat({ maximumFractionDigits: decimals }).format(value);

const isBlank = (v) => v === null || v === undefined || v === '' || (typeof v === 'number' && Number.isNaN(v));
const trimZeros = (text) => (text.includes('.') ? text.replace(/\.?0+$/, '') : text);
const pad2 = (n) => String(n).padStart(2, '0');
const withSign = (text, value, sign) => (sign && value > 0 ? `+${text}` : text);

/** Decimals that keep three significant digits without ever dropping a whole digit. */
function decimalsFor(abs) {
  if (abs === 0 || abs >= 100) return 0;
  if (abs >= 10) return 1;
  if (abs >= 1) return 2;
  return Math.min(6, 2 - Math.floor(Math.log10(abs)));
}

/** "9.6k", "20.1k", "151k", "1.2M"; coarse keeps one decimal only under 10 (money). Null under 1,000. */
function compactText(abs, coarse) {
  for (let i = 0; i < UNITS.length; i++) {
    const [size, unit] = UNITS[i];
    if (abs < size) continue;
    const mantissa = abs / size;
    const decimals = mantissa < (coarse ? 10 : 100) ? 1 : 0;
    const rounded = Number(mantissa.toFixed(decimals));
    if (rounded >= 1000 && i > 0) return `1${UNITS[i - 1][1]}`;
    return `${localDigits(trimZeros(rounded.toFixed(decimals)))}${unit}`;
  }
  return null;
}

export function formatCount(n) {
  if (isBlank(n)) return '';
  if (typeof n === 'string') return /^-?\d+$/.test(n) ? fixed(n, 0) : n;   // digits too many for a JS number: Intl prints them one by one
  return fixed(Math.round(n), 0);
}

export function plural(n, one, many = `${one}s`) {
  return `${formatCount(n)} ${Number(n) === 1 ? one : many}`;
}

export function formatPercent(fraction, { versus = null, sign = false } = {}) {
  if (isBlank(fraction)) return '';
  const pct = Number(fraction) * 100;
  if (pct === 0) return '0%';
  const abs = Math.abs(pct);
  const close = versus !== null && Math.abs(pct - Number(versus) * 100) < 1;
  let text;
  if (abs < 0.005) text = pct < 0 ? '>-0.01' : '<0.01';
  else if (abs < 0.1) text = pct.toFixed(2);
  else if (abs < 10 || close) text = pct.toFixed(1);
  else text = pct.toFixed(0);
  if (!close && abs < 10 && Math.abs(Number(text)) >= 10) text = pct.toFixed(0);
  return withSign(`${localDigits(text)}%`, pct, sign);
}

export function formatPoints(fractionDelta, { sign = true } = {}) {
  if (isBlank(fractionDelta)) return '';
  const points = Number(fractionDelta) * 100;
  const text = trimZeros(points.toFixed(Math.abs(points) < 10 ? 1 : 0));
  const shown = Number(text) === 0 ? '0' : text;
  return `${withSign(localDigits(shown), Number(shown), sign)} ${Math.abs(Number(shown)) === 1 ? 'point' : 'points'}`;
}

export function formatMoney(value, { currency = null, sign = false } = {}) {
  if (isBlank(value)) return '';
  const v = Number(value);
  const abs = Math.abs(v);
  let text = compactText(abs, true);
  if (text === null) text = abs === 0 ? '0' : abs >= 100 ? fixed(abs, 0) : localDigits(abs.toFixed(2));
  return `${v < 0 ? '-' : sign && v > 0 ? '+' : ''}${currencyText(abs, text, currency)}`;
}

export function formatNumber(value, { format = 'auto', compact = 'auto', sign = false, versus = null, currency = null } = {}) {
  if (isBlank(value)) return '';
  if (format === 'percent') return formatPercent(value, { versus, sign });
  if (format === 'currency') return formatMoney(value, { sign, currency });
  if (typeof value === 'string' && /^-?\d{16,}$/.test(value)) return formatCount(value);
  const v = Number(value);
  if (!Number.isFinite(v)) return '';
  const abs = Math.abs(v);
  const short = compact === true || (compact === 'auto' && abs >= 1e6) ? compactText(abs, false) : null;
  const text = short !== null ? `${v < 0 ? '-' : ''}${short}` : fixed(v, Number.isInteger(v) ? 0 : decimalsFor(abs));
  return withSign(text, v, sign);
}

const isoParts = (iso) => (ISO.test(String(iso)) ? readIso(iso) : null);

export function formatDate(iso, { year = true, time = 'auto' } = {}) {
  if (isBlank(iso)) return '';
  if (!isoParts(iso)) return String(iso);
  return formatIsoDate(iso, { year, time, seconds: false });
}

export function formatDateRange(a, b) {
  const pa = isoParts(a);
  const pb = isoParts(b);
  if (!pa || !pb) return [a, b].filter((v) => !isBlank(v)).map((v) => formatDate(v)).join(' - ');
  if (pa.y === pb.y && pa.mo === pb.mo && pa.d === pb.d) return formatDate(a, { time: false });
  return `${formatDate(a, { year: pa.y !== pb.y, time: false })} - ${formatDate(b, { time: false })}`;
}

export function formatDuration(ms, { style = 'clock' } = {}) {
  if (isBlank(ms)) return '';
  const abs = Math.abs(Number(ms));
  if (style === 'clock') {
    const total = Math.floor(abs / 1000);
    const h = Math.floor(total / 3600);
    const m = Math.floor((total % 3600) / 60);
    const clock = h ? `${h}:${pad2(m)}:${pad2(total % 60)}` : `${m}:${pad2(total % 60)}`;
    return ms < 0 ? `-${clock}` : clock;
  }
  if (abs < 1000) return `${Math.round(abs)} ms`;
  const seconds = abs / 1000;
  if (seconds < 10) return `${localDigits(trimZeros(seconds.toFixed(1)))} s`;
  if (seconds < 60) return `${Math.round(seconds)} s`;
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} min`;
  if (minutes < 24 * 60) return minutes % 60 ? `${Math.floor(minutes / 60)} h ${minutes % 60} min` : `${minutes / 60} h`;
  return `${localDigits(trimZeros((minutes / 1440).toFixed(1)))} days`;
}

/** Milliseconds since 1970 from a server time: seconds, milliseconds or an ISO date-time. Null if unreadable. */
export function toMillis(ts) {
  if (isBlank(ts)) return null;
  if (typeof ts === 'number' || /^\d+(\.\d+)?$/.test(ts)) {
    const n = Number(ts);
    return n < 1e11 ? n * 1000 : n;
  }
  const text = String(ts);
  if (!/^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}/.test(text)) return null;
  const ms = Date.parse(text.replace(' ', 'T'));
  return Number.isNaN(ms) ? null : ms;
}

export function formatTime(ms) {
  if (isBlank(ms)) return '';
  const d = new Date(ms);
  return `${pad2(d.getHours())}:${pad2(d.getMinutes())}:${pad2(d.getSeconds())}`;
}

export function formatWhen(ts, now = Date.now()) {
  const ms = toMillis(ts);
  if (ms === null) return '';
  const then = new Date(ms);
  const today = new Date(now);
  const clock = `${pad2(then.getHours())}:${pad2(then.getMinutes())}`;
  const dayStart = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const daysAgo = Math.round((dayStart(today) - dayStart(then)) / 86_400_000);
  if (daysAgo === 0) return `today ${clock}`;
  if (daysAgo === 1) return `yesterday ${clock}`;
  const sameYear = then.getFullYear() === today.getFullYear();
  return dateFormat(sameYear ? { month: 'short', day: 'numeric' } : { month: 'short', day: 'numeric', year: 'numeric' }).format(then);
}

export function formatValue(value, family) {
  if (isBlank(value)) return '';
  if (family === 'bool' || typeof value === 'boolean') return value ? 'Yes' : 'No';
  if (family === 'int') return formatCount(value);
  if (family === 'decimal') return formatNumber(value, { compact: false });
  if (family === 'date' || family === 'datetime') return formatDate(value);
  return String(value);
}

export const familyName = (family) => FAMILY_NAMES[family] || FAMILY_NAMES.other;

export function caseNameNow(now = new Date()) {
  return `EDA ${dateFormat({ month: 'short', day: 'numeric' }).format(now)}, ${pad2(now.getHours())}:${pad2(now.getMinutes())}`;
}
