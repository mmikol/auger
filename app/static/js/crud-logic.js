// Several things at once, the same way in every list of the app (agent crud, SPEC 38). Pure: no DOM, no
// request, so node tests import it as it is (tests/verification/js/crud.test.mjs).
//
//   picked(selected, order)                          the ids of `selected` (a Set or an array) that are still in `order`, in its order
//   pickAfter(selected, order, id, {shift, meta, anchor})   the selection after a click on the box (or a Cmd / Shift click) of `id`:
//                                                    a plain box click or Cmd toggles `id`; Shift ticks every id from the anchor to `id`
//                                                    (both ends included) and keeps what was ticked before -> {selected: Set, anchor}
//   allState(selected, order) -> 'none' | 'some' | 'all'    for the select-all box (checked / indeterminate)
//   toggleAll(selected, order) -> Set                 all of `order` ticked, or none when all already were
//   sortRows(rows, {key, dir}, kinds)                 a copy sorted by one key; kinds[key] = 'text' | 'number' | 'when'; text compares
//                                                    without case or accents, ties keep the order they came in, blanks go last
//   matches(text, query)                              every word of the query is in the text, without case or accents
//   searchRows(rows, query, field = 'name')           the rows whose field matches
//   nextSort(sort, key, kinds)                        a click on a column's head: that key, its natural direction first (text a to z,
//                                                    numbers and moments largest / newest first), then the other way
//   counted(n, one, many)                             '1 EDA', '3 EDAs', '1,204 tables' (the locale's marks: format.js)
//   namesShown(names, limit = 8) -> {shown, more}    the first names a confirm lists and how many it leaves out

import { formatCount } from './format.js';

const asSet = (selected) => (selected instanceof Set ? selected : new Set(selected || []));

export function picked(selected, order) {
  const set = asSet(selected);
  return order.filter((id) => set.has(id));
}

export function pickAfter(selected, order, id, { shift = false, anchor = null } = {}) {
  const next = new Set(picked(selected, order));
  const from = anchor !== null ? order.indexOf(anchor) : -1;
  const to = order.indexOf(id);
  if (to < 0) return { selected: next, anchor };
  if (shift && from >= 0) {
    const [low, high] = from <= to ? [from, to] : [to, from];
    order.slice(low, high + 1).forEach((each) => next.add(each));
    return { selected: next, anchor };
  }
  if (next.has(id)) next.delete(id);
  else next.add(id);
  return { selected: next, anchor: id };
}

export function allState(selected, order) {
  const count = picked(selected, order).length;
  if (!count) return 'none';
  return count === order.length ? 'all' : 'some';
}

export const toggleAll = (selected, order) => (allState(selected, order) === 'all' ? new Set() : new Set(order));

const fold = (text) => String(text ?? '').normalize('NFD').replace(/\p{M}+/gu, '').toLocaleLowerCase();

export function matches(text, query) {
  const words = fold(query).split(/\s+/).filter(Boolean);
  const hay = fold(text);
  return words.every((word) => hay.includes(word));
}

export const searchRows = (rows, query, field = 'name') => (String(query || '').trim() ? rows.filter((row) => matches(row[field], query)) : rows);

const blank = (value) => value === null || value === undefined || value === '';
const collator = typeof Intl !== 'undefined' ? new Intl.Collator(undefined, { sensitivity: 'base', numeric: true }) : null;

function compare(a, b, kind) {
  if (kind === 'number') return Number(a) - Number(b);
  if (kind === 'when') return String(a) < String(b) ? -1 : String(a) > String(b) ? 1 : 0;   // ISO moments sort as text
  return collator ? collator.compare(fold(a), fold(b)) : fold(a).localeCompare(fold(b));
}

export function sortRows(rows, { key, dir = 'asc' } = {}, kinds = {}) {
  if (!key) return rows.slice();
  const sign = dir === 'desc' ? -1 : 1;
  const kind = kinds[key] || 'text';
  return rows.map((row, at) => ({ row, at })).sort((x, y) => {
    const a = x.row[key];
    const b = y.row[key];
    if (blank(a) || blank(b)) return blank(a) && blank(b) ? x.at - y.at : blank(a) ? 1 : -1;
    return sign * compare(a, b, kind) || x.at - y.at;
  }).map(({ row }) => row);
}

export function nextSort(sort, key, kinds = {}) {
  const first = (kinds[key] || 'text') === 'text' ? 'asc' : 'desc';
  if (!sort || sort.key !== key) return { key, dir: first };
  return { key, dir: sort.dir === 'asc' ? 'desc' : 'asc' };
}

export const counted = (n, one, many = `${one}s`) => `${formatCount(n || 0)} ${n === 1 ? one : many}`;

export function namesShown(names, limit = 8) {
  const list = names || [];
  return { shown: list.slice(0, limit), more: Math.max(0, list.length - limit) };
}
