// Pure helpers of the Standardize units step (SPEC 15.8; no DOM, no requests; tests/verification/js/data-units.test.mjs).
// `found` is the answer of POST C/nodes/{id}/units (app/api/units.py): {families, spellings, listed, distinct, looks, ...}.
//
//   unitsBody(params, at)          the body of that read for a form's params: {col, units_from?, unit_col?, map?, at?}
//   unitOptions(found, current)    the target units, family by family, the ones found first: [{value, label, hint}];
//                                  `current` stays pickable when the answer has not got it
//   mapRows(found, map)            the spellings to map: the unknown and the ambiguous ones (and those already mapped),
//                                  most common first: [{token, rows, shown, hint, choices}]; "" is a cell with no unit
//   withMapped(map, token, text)   the map after a row was typed into (an empty text takes the row out)
//   menuEntry(found, col)          what the column menu starts: {id, op, params} when the column looks like numbers with
//                                  units (decided by the server from the values), else null

import { formatCount } from '../../format.js';

export function unitsBody(params, at = null) {
  const p = params || {};
  const body = { col: p.col };
  if (p.units_from === 'column' && p.unit_col) Object.assign(body, { units_from: 'column', unit_col: p.unit_col });
  if (p.map && Object.keys(p.map).length) body.map = p.map;
  if (at) body.at = at;
  return body;
}

const plural = (n, one, many) => `${formatCount(n)} ${n === 1 ? one : many}`;

export function unitOptions(found, current = null) {
  const options = [];
  for (const family of (found && found.families) || []) {
    for (const unit of family.units) {
      const label = unit.name && unit.name !== unit.label ? `${unit.label} · ${unit.name}` : unit.label;
      const hint = unit.rows ? `${family.label} · ${plural(unit.rows, 'row', 'rows')}` : family.label;
      options.push({ value: unit.value, label, hint });
    }
  }
  if (current && !options.some((option) => option.value === current)) options.push({ value: current, label: current });
  return options;
}

export function mapRows(found, map = {}) {
  const rows = [];
  const listed = new Set();
  for (const entry of (found && found.spellings) || []) {
    const unknown = !entry.families.length && (entry.token !== '' || entry.numbers > 0);
    if (!(unknown || entry.candidates || entry.mapped || entry.token in map)) continue;
    listed.add(entry.token);
    const choices = (entry.candidates || []).map((unit) => unit.value);
    rows.push({
      token: entry.token, rows: entry.rows, shown: entry.token === '' ? '(none)' : entry.token,
      hint: choices.length ? (entry.candidates || []).map((unit) => unit.label).join(' / ') : 'unit or rate', choices,
    });
  }
  for (const token of Object.keys(map)) {
    if (!listed.has(token)) rows.push({ token, rows: null, shown: token === '' ? '(none)' : token, hint: 'unit or rate', choices: [] });
  }
  return rows;
}

export function withMapped(map, token, text) {
  const next = { ...(map || {}) };
  if (text === undefined || text === null || String(text).trim() === '') delete next[token];
  else next[token] = text;
  return next;
}

export function menuEntry(found, col) {
  if (!found || !found.looks || !col) return null;
  const family = found.families[0];
  const top = family && family.units.find((unit) => unit.rows);
  return { id: 'op.units', op: 'units', params: top ? { col, to: top.value } : { col } };
}
