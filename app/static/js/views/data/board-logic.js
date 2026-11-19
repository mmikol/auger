// The small pure rules of the display boards (no DOM, no requests): tested in
// tests/verification/js/data-board-logic.test.mjs.
//
// SELECTIONS AS FILTERS (SPEC 16.5)
//   anyOf(filters)                    one Filter for several selections: the only one, or {any: [...]}
//   histBars(data)                    the bars of a histogram answer, the blank rows as a last bar of their own
//   barsFilter(data, bars)            the rows of the selected bars: values of one column as one "in" (blank
//                                     included), bands and dates as {any: [...]}
//   mergeable(data, bars)             the selected bars are two or more plain values of a text column
//   mergeMap(bars, into)              the `map` of a change-values board that writes them all as `into`
//   tableCellsFilter(cells)           [{col, value}] -> rows that hold one of the picked values in each column
// PIVOT
//   pivotRequest(spec)                the spec as POST nodes/{id}/pivot takes it (the page's own keys left out)
//   pivotHeaders(data)                [{label, role, total}] one per column of the answer
//   pivotCellFilter(data, row, i)     the rows behind the cell of column i (0 = first column) in `row`
//                                     ([rid, value, ...]); null for a cell that holds every row
//   pivotSorted(data, sort)           the rows in the order of sort {name, dir}; the total row stays last
//   nextSort(sort, name)              a click on a header: largest first, smallest first, as it came
//   heatOf(data)                      (rowIndex, i) -> 0..1: how strong the cell's shade is, per number
//   pivotSummary(spec)                the one line of a folded pivot board
// TEXT
//   toTsv(header, rows) / toCsv(header, rows)   a grid as text for the clipboard and for a file (locale's marks, BOM)
//   cutNote(shown, total)             "First 1,000 of 12,345 rows" when a grid holds only part of the rows, else ''

import { localDigits, numberFormat, toCsvText } from '../../locale.js';

const blank = (value) => value === null || value === undefined || value === '';

export const anyOf = (filters) => (filters.length === 1 ? filters[0] : { any: filters });

export function histBars(data) {
  if (!data) return [];
  const bars = data.bars.map((bar) => ({ ...bar }));
  if (data.blank) bars.push({ label: 'Blank', n: data.blank, blank: true, filter: { col: data.col, op: 'is_blank' } });
  return bars;
}

const plainValue = (data, bar) => data.kind === 'values' && !bar.other;

export function barsFilter(data, bars) {
  if (!bars.length) return null;
  if (bars.length === 1) return bars[0].filter;
  if (bars.every((bar) => plainValue(data, bar))) return { col: data.col, op: 'in', value: bars.map((bar) => (bar.blank ? null : bar.key)) };
  return anyOf(bars.map((bar) => bar.filter));
}

export const mergeable = (data, bars) => !!data && data.family === 'text' && bars.length > 1 && bars.every((bar) => plainValue(data, bar) && !bar.blank);

export function mergeMap(bars, into) {
  return Object.fromEntries(bars.map((bar) => String(bar.key)).filter((key) => key !== into).map((key) => [key, into]));
}

export function tableCellsFilter(cells) {
  const columns = [...new Set(cells.map((cell) => cell.col))];
  const parts = columns.map((col) => {
    const values = cells.filter((cell) => cell.col === col).map((cell) => (blank(cell.value) ? null : cell.value));
    if (values.length > 1) return { col, op: 'in', value: values };
    return values[0] === null ? { col, op: 'is_blank' } : { col, op: '=', value: values[0] };
  });
  return parts.length > 1 ? { all: parts } : parts[0] || null;
}

// ---- pivot ------------------------------------------------------------------------------------------------

export function pivotRequest(spec) {
  const values = (spec.values || []).filter((part) => part.agg === 'count' || part.col).map((part) => (part.agg === 'count' ? { agg: 'count' } : { agg: part.agg, col: part.col }));
  return {
    rows: (spec.rows || []).filter((dim) => dim && dim.col), across: spec.across && spec.across.col ? spec.across : null, values,
    show: spec.show || 'value', total_row: !!spec.total_row, total_col: !!spec.total_col,
  };
}

export function pivotHeaders(data) {
  const numbers = new Set(data.fields.filter((field) => field.role === 'value').map((field) => field.value));
  return data.fields.map((field) => {
    if (field.role === 'row') return { label: field.name, role: 'row', total: false };
    const over = field.total ? 'Total' : field.across;
    const label = !data.across ? field.value : numbers.size > 1 ? `${blank(over) ? 'Blank' : over} · ${field.value}` : blank(over) ? 'Blank' : String(over);
    return { label, role: 'value', total: !!field.total };
  });
}

function acrossKey(data, field) {
  const at = data.across.labels.indexOf(field.across);
  return at >= 0 ? data.across.keys[at] : field.across;
}

export function pivotCellFilter(data, row, i) {
  const field = data.fields[i];
  const total = row[0] === 'total';
  const along = total ? [] : data.fields.map((dim, at) => (dim.role === 'row' ? { ...dim.dim, op: '=', value: blank(row[at + 1]) ? null : row[at + 1] } : null)).filter(Boolean);
  const over = field.role === 'value' && data.across && !field.total ? [{ ...data.across.dim, op: '=', value: blank(acrossKey(data, field)) ? null : acrossKey(data, field) }] : [];
  const parts = [...along, ...over];
  return parts.length > 1 ? { all: parts } : parts[0] || null;
}

export function pivotSorted(data, sort) {
  const at = sort ? data.columns.findIndex((column) => column.name === sort.name) : -1;
  if (at < 0) return data.rows;
  const body = data.rows.filter((row) => row[0] !== 'total');
  const last = data.rows.filter((row) => row[0] === 'total');
  const sign = sort.dir === 'asc' ? 1 : -1;
  const order = (a, b) => {
    const [x, y] = [a[at + 1], b[at + 1]];
    if (blank(x) || blank(y)) return blank(x) - blank(y);   // blanks last, whichever way
    return (typeof x === 'number' && typeof y === 'number' ? x - y : String(x).localeCompare(String(y))) * sign;
  };
  return [...[...body].sort(order), ...last];
}

export function nextSort(sort, name) {
  if (!sort || sort.name !== name) return { name, dir: 'desc' };
  return sort.dir === 'desc' ? { name, dir: 'asc' } : null;
}

export function heatOf(data) {
  const top = {};
  const counted = (field) => field.role === 'value' && !field.total;
  data.rows.forEach((row) => {
    if (row[0] === 'total') return;
    data.fields.forEach((field, i) => {
      const value = row[i + 1];
      if (counted(field) && typeof value === 'number') top[field.value] = Math.max(top[field.value] || 0, Math.abs(value));
    });
  });
  return (row, i) => {
    const field = data.fields[i];
    const value = row[i + 1];
    if (row[0] === 'total' || !counted(field) || typeof value !== 'number' || !top[field.value]) return 0;
    return Math.abs(value) / top[field.value];
  };
}

export function pivotSummary(spec) {
  const names = (spec.rows || []).map((dim) => dim.col).filter(Boolean).join(', ');
  const over = spec.across && spec.across.col;
  return [names, over].filter(Boolean).join(' × ');
}

// ---- text -------------------------------------------------------------------------------------------------

// Numbers carry the locale's decimal mark, and a CSV the separator a spreadsheet of that locale expects (";" where the
// decimal mark is ",") and a byte-order mark, so that Excel reads the letters of every script (locale.js, H39).
const cellText = (value) => (blank(value) ? '' : typeof value === 'number' ? localDigits(String(value)) : String(value));

export const toTsv = (header, rows) => [header, ...rows].map((row) => row.map((value) => cellText(value).replace(/[\t\n\r]+/g, ' ')).join('\t')).join('\n');
export const toCsv = (header, rows) => toCsvText([header, ...rows].map((row) => row.map((value) => (blank(value) ? null : value))));

/** What a Copy / CSV of a board's grid holds: "" when it holds every row, else how many of how many (H46). */
export function cutNote(shown, total) {
  return Number.isFinite(total) && total > shown ? `First ${numberFormat().format(shown)} of ${numberFormat().format(total)} rows` : '';
}
