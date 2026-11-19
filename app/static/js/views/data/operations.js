// What can be added to a path, as lists (no state, no requests): tested in tests/verification/js/data-operations.test.mjs.
//
//   operationList(catalog)          -> every board of GET /api/catalog that is started from the add menu:
//                                      [{id, label, group, synonyms, op | kind | view}]
//                                      (op: a step of this table; kind: a new table; view: a display board). Steps made in the
//                                      grid itself (by_hand), the table read from a file, and the two kinds of
//                                      table a display board shows in place (pivot, describe) are left out; the
//                                      display board is found by their words. Branch (by_hand in the catalog) is
//                                      offered: made at once, reading the rows at the +'s place (agent page).
//   findOperations(list, text)      -> the entries whose label or other words match the typed text, best first;
//                                      the whole list for an empty text
//   groupOperations(catalog, list)  -> [[group, entries]] in the menu's order (MENU_GROUPS, then any other group
//                                      of the catalog), empty groups left out
//   menuGroups(catalog, list)       -> the same, with the long groups cut: Text under Columns, Dates and Across
//                                      rows under Calculate
//   remember(ids, id)               -> the recently used ids with `id` first (five at most)
//   recentOperations(list, ids)     -> the entries of those ids, most recent first
//   columnOperations(catalog, column)   -> [{id, label, op, params} | {id, label, view, spec}]: the boards that fit
//                                      the column's type, filled in for it ({name, family})
//   ONE_CLICK                       the kinds of table that need nothing asked: made at once
//   IN_PATH                         the kinds of table whose form is a board of the path (table-form.js)
//   tableStart(kind, tableId, {column})   -> ['form', kind, {}] | ['sheet', name, props] | ['make', kind, params]:
//                                      how a kind of table is started from this table (from a column's menu:
//                                      from that column).

import { fuzzyScore } from '../../palette.js';

const NUMBERS = ['int', 'decimal'];
const DATES = ['date', 'datetime'];

export const MENU_GROUPS = ['Show', 'Rows', 'Columns', 'Clean', 'Calculate', 'Reshape', 'Combine', 'Code'];
// The kind of table each display board shows in place: left out of the menu, its words find the board.
const SHOWN_BY = { pivot: 'pivot', describe: 'stats' };
// Steps made in the grid itself that also have a form of their own: rows typed by hand.
const TYPED = ['add_rows'];
// Kinds of table the catalog marks by_hand that the menu still offers: Branch, made at once at the +'s place (agent page).
const MADE_HERE = ['branch'];
const RECENT = 5;

export function operationList(catalog) {
  if (!catalog) return [];
  const entry = (item, key) => ({ id: `${key}.${item[key]}`, label: item.label, group: item.group, synonyms: item.synonyms || [], [key]: item[key] });
  const wordsFor = (type) => catalog.nodes.filter((node) => SHOWN_BY[node.kind] === type).flatMap((node) => [node.kind, node.label, ...(node.synonyms || [])]);
  return [
    ...catalog.steps.filter((step) => !step.by_hand || TYPED.includes(step.op)).map((step) => entry(step, 'op')),
    ...catalog.nodes.filter((node) => node.kind !== 'source' && (!node.by_hand || MADE_HERE.includes(node.kind)) && !SHOWN_BY[node.kind]).map((node) => entry(node, 'kind')),
    ...(catalog.views || []).map((view) => ({
      id: `view.${view.params.type}`, label: view.label, group: view.group, synonyms: [...(view.synonyms || []), ...wordsFor(view.params.type)], view: view.params.type,
    })),
  ];
}

function score(entry, text) {
  const words = [entry.op || entry.kind || entry.view, ...entry.synonyms].map((word) => fuzzyScore(text, word) * 0.9);
  // "% of total" is also found by "percent"
  return Math.max(fuzzyScore(text, entry.label), fuzzyScore(text, entry.label.replace('%', 'percent')), ...words);
}

export function findOperations(list, text) {
  const typed = String(text || '').trim();
  if (!typed) return list;
  const scored = list.map((entry, index) => ({ entry, index, score: score(entry, typed) })).filter((row) => row.score > 0);
  // Letters that merely appear in order ("lag" in "Calculated column") count only when nothing matches a word.
  const words = scored.filter((row) => row.score >= 50);
  return (words.length ? words : scored).sort((a, b) => b.score - a.score || a.index - b.index).map((row) => row.entry);
}

export function groupOperations(catalog, list) {
  if (!catalog) return [];
  const groups = [...MENU_GROUPS.filter((group) => catalog.groups.includes(group)), ...catalog.groups.filter((group) => !MENU_GROUPS.includes(group))];
  return groups.map((group) => [group, list.filter((entry) => entry.group === group)]).filter(([, entries]) => entries.length);
}

// The long groups of the catalog are cut in the menu: these steps go under a heading of their own, right below
// the group they come from.
const CUT = [
  ['Columns', 'Text', ['split', 'merge_columns', 'extract', 'text_flag', 'text_length', 'pad', 'encode', 'similar', 'number_text', 'json_fields']],
  ['Calculate', 'Dates', ['date_part', 'date_diff', 'date_add', 'date_text', 'time_zone']],
  ['Calculate', 'Across rows', ['running', 'number_rows', 'moving', 'shift', 'change', 'rank', 'share']],
];

/** The groups as the add menu shows them: groupOperations with Text, Dates and Across rows under headings of their own. */
export function menuGroups(catalog, list) {
  const out = [];
  for (const [group, entries] of groupOperations(catalog, list)) {
    const cuts = CUT.filter(([from]) => from === group).map(([, name, ops]) => [name, entries.filter((entry) => ops.includes(entry.op))]);
    const moved = cuts.flatMap(([, part]) => part);
    out.push([group, entries.filter((entry) => !moved.includes(entry))], ...cuts);
  }
  return out.filter(([, entries]) => entries.length);
}

export const remember = (ids, id) => [id, ...(ids || []).filter((other) => other !== id)].slice(0, RECENT);
export const recentOperations = (list, ids) => (ids || []).map((id) => list.find((entry) => entry.id === id)).filter(Boolean);

// What a column's menu offers, by the column's type: a step of the catalog by its op, or a display board
// ({view, label}). A step may go under a label of its own.
const FITS = {
  number: [{ view: 'histogram' }, { view: 'chart' }, 'bands', 'rank', 'running', 'share', 'round'],
  date: [{ view: 'histogram' }, 'date_part', 'date_diff', { view: 'chart' }],   // Histogram: by day / week / month (agent page, defects-filters 4)
  text: [{ view: 'histogram' }, { view: 'chart' }, 'map_values', 'replace', 'split', 'extract'],
  other: [{ view: 'histogram' }],
};
const ANY = ['filter', 'rename', 'set_types', 'fill'];
const PREFILL = {
  rename: (column) => ({ map: { [column.name]: column.name } }),
  set_types: (column) => ({ columns: { [column.name]: column.family } }),
  filter: (column) => ({ where: { col: column.name, op: '=', value: null }, mode: 'keep' }),
  replace: (column) => ({ cols: [column.name] }),
};
const SPECS = {
  histogram: (column) => ({ col: column.name }),
  chart: () => null,   // a chart starts from the selected column (chart/state.js firstChart)
};

export function columnOperations(catalog, column) {
  if (!catalog || !column) return [];
  const family = NUMBERS.includes(column.family) ? 'number' : DATES.includes(column.family) ? 'date' : column.family === 'text' ? 'text' : 'other';
  return [...FITS[family], ...ANY].map((fit) => {
    if (fit.view) {
      const view = (catalog.views || []).find((item) => item.params.type === fit.view);
      return view ? { id: `view.${fit.view}`, label: fit.label || view.label, view: fit.view, spec: SPECS[fit.view](column) } : null;
    }
    const op = fit.op || fit;
    const step = catalog.steps.find((item) => item.op === op);
    // a step that takes several columns ("cols") starts with this one picked
    const one = (col) => (step.fields.some((field) => field.name === 'col') ? { col: col.name } : { cols: [col.name] });
    return step ? { id: `op.${op}`, op, label: fit.label || step.label, params: (PREFILL[op] || one)(column) } : null;
  }).filter(Boolean);
}

export const ONE_CLICK = ['relate', 'transpose', 'branch'];
export const IN_PATH = ['join', 'group', 'append', 'lookup', 'sequence', 'blank'];

export function tableStart(kind, tableId, { column = null } = {}) {
  if (IN_PATH.includes(kind)) return ['form', kind, {}];
  if (kind === 'sql') return ['sheet', 'sql', {}];
  if (kind === 'unpivot') return ['sheet', 'unpivot', { input: tableId }];
  if (kind === 'count_values' && column) return ['make', kind, { columns: [column] }];
  if (ONE_CLICK.includes(kind)) return ['make', kind, {}];
  return ['sheet', 'kind', column ? { kind, input: tableId, params: { col: column } } : { kind, input: tableId }];
}
