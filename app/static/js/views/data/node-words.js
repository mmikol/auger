// The words and icons of the nodes of a pipeline, as pure functions (no DOM, no Preact): tested in
// tests/verification/js/data-node-words.test.mjs. Owner: nodes.
//
//   nodeSummary(sentence, label, fallback = '')   the one line under a node's name: the server's sentence (SPEC 22.4:
//                         the formal name and its settings) without the name the node already shows, and without
//                         a full stop. "Cast type: units to decimal" under "Cast type" -> "units to decimal";
//                         "Sort by units desc" under "Sort" -> "by units desc"; a sentence that says only the name
//                         -> the catalog's own sentence (`fallback`), which is also used when there is no sentence.
//   KIND_ICONS            the kit icon of each kind of table
//   tableIcon(table)      the icon of a table: its kind's (a branch of a split, which starts with its Filter: the filter's)
//   repeatsRows(table)    a join that repeats rows of its first table (the growth mark): left / inner joins only
//   commandList({views, view, facts, tablesShown, table, board, catalog}) -> [{id, title, keys?, hint?, selection?,
//                         synonyms?, act, arg?}]: what the command palette offers about the views and the selected
//                         node (node-commands.js runs `act`)
//   tableTree(tables)     [{table, depth}]: every file followed by the tables made from it, each made table right
//                         under the table it reads first (a split's two halves together), one level in per step
//                         away; then the made tables that read no table

import { PLAIN_HOWS } from './form-logic.js';
import { isCodeStep } from './code-lang.js';

/** Steps made by hand that still have a form of their own (rows typed in; SPEC 20.4): their node offers Edit. */
export const FORM_BY_HAND = ['add_rows'];
/** The catalog entry of a step has a form the editor can open. */
export const hasForm = (entry) => !!entry && (!entry.by_hand || FORM_BY_HAND.includes(entry.op));

/** A join whose rows of the first table come back more than once (the engine's `grew`): only a left or inner join
 *  says so by its count; a right, full or cross join has more rows by its nature (form-logic.js PLAIN_HOWS). */
export const repeatsRows = (table) => !!table && table.kind === 'join' && !!table.grew
  && !PLAIN_HOWS.includes((table.params && table.params.how) || 'left');

export const KIND_ICONS = {
  source: 'file', join: 'join', append: 'stack', group: 'summarize', pivot: 'pivot', unpivot: 'unpivot', sql: 'sql', python: 'sql',
  lookup: 'link', sequence: 'hash', blank: 'table', branch: 'branch', describe: 'chart-table', relate: 'chart-scatter',
  count_values: 'chart-hist', transpose: 'swap', explode: 'rows',
};

const escape = (text) => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
const tidy = (text) => String(text || '').trim().replace(/\.$/, '');

export function nodeSummary(sentence, label, fallback = '') {
  const said = tidy(sentence);
  const name = tidy(label);
  if (!said || said.toLowerCase() === name.toLowerCase()) return tidy(fallback);
  if (!name) return said;
  // the name, then a colon or a space: what follows is the settings. A name of a verb and a plural ("Drop columns",
  // "Insert rows", "Edit cells") also goes before its own count ("Drop column unit_code", "Insert 1 row").
  const words = name.split(/\s+/);
  const leads = [name];
  if (words.length === 2 && /s$/i.test(words[1])) leads.push(words[0]);
  for (const lead of leads) {
    const rest = said.replace(new RegExp(`^${escape(lead)}s?(?::\\s*|\\s+)`, 'i'), '');
    if (!rest || rest === said) continue;
    if (lead === name) return rest;
    const noun = words[1].replace(/s$/i, '');   // "Drop column unit_code": the noun of the name goes too
    return rest.replace(new RegExp(`^${escape(noun)}s?\\s+`, 'i'), '') || rest;
  }
  return said;
}

export function tableIcon(table) {
  if (!table) return 'table';
  // a branch of a Split in two starts with its Filter: the filter's icon; a plain Branch its own (agent page)
  if (table.kind === 'branch' && table.steps && table.steps[0] && table.steps[0].op === 'filter') return 'filter';
  return KIND_ICONS[table.kind] || 'table';
}

/** The tables in reading order: every file followed by the tables made from it, each made table right under the
 *  table it reads first (one level in per step away); then the made tables that read no table (a series, an empty
 *  table, SQL). -> [{table, depth}] */
export function tableTree(tables) {
  const list = tables || [];
  const ids = new Set(list.map((t) => t.id));
  const parent = (t) => (t.kind === 'source' ? null : (t.inputs || []).find((id) => ids.has(id) && id !== t.id) || null);
  const children = new Map();
  for (const t of list) {
    const p = parent(t);
    if (p) children.set(p, [...(children.get(p) || []), t]);
  }
  const out = [];
  const seen = new Set();
  const walk = (t, depth) => {
    if (seen.has(t.id)) return;
    seen.add(t.id);
    out.push({ table: t, depth });
    for (const child of children.get(t.id) || []) walk(child, depth + 1);
  };
  for (const t of list) if (t.kind === 'source') walk(t, 0);
  for (const t of list) if (!parent(t)) walk(t, 0);
  for (const t of list) walk(t, 0);   // a circle of inputs cannot be built, but is still listed
  return out;
}

/** The palette's actions for this state, as plain data: [{id, title, keys?, selection?, act, arg?}]. Pure. */
export function commandList({ views, view, facts, tablesShown = true, table, board, catalog }) {
  const out = [];
  for (const { value, label } of views || []) {
    if (value !== view) out.push({ id: `nodes.view.${value}`, title: `${label} view`, synonyms: [label.toLowerCase(), value === 'map' ? 'python' : 'point and click'], act: 'view', arg: value });
  }
  if (view === 'flow') out.push({ id: 'nodes.fit', title: 'Fit', keys: '0', synonyms: ['zoom to fit', 'whole graph'], act: 'fit' });
  out.push({ id: 'nodes.tables', title: tablesShown ? 'Hide tables' : 'Show tables', keys: 't', synonyms: ['tables pane', 'list of tables'], act: 'tables' });
  out.push({ id: 'nodes.facts', title: facts ? 'Hide column facts' : 'Column facts', keys: 'i', synonyms: ['column profile'], act: 'facts' });
  const steps = table ? table.steps : [];
  const index = steps.findIndex((step) => step.id === board);
  if (index < 0) return out;
  const step = steps[index];
  const shows = step.op === 'view';
  const entry = !shows && catalog ? catalog.steps.find((item) => item.op === step.op) : null;
  const name = shows ? (step.params && step.params.title) || 'View' : entry ? entry.label : step.op;
  const on = step.enabled !== false;
  const mine = (action) => out.push({ selection: true, hint: `${index + 1} · ${name}`, ...action });
  if (hasForm(entry) && !isCodeStep(step)) mine({ id: 'nodes.edit', title: 'Edit node', keys: 'enter', act: 'edit' });
  mine({ id: 'nodes.switch', title: on ? 'Turn off node' : 'Turn on node', synonyms: ['disable', 'enable', 'switch'], act: 'switch', arg: !on });
  if (index > 0) mine({ id: 'nodes.earlier', title: 'Move node earlier', keys: 'alt+left', act: 'move', arg: index - 1 });
  if (index < steps.length - 1) mine({ id: 'nodes.later', title: 'Move node later', keys: 'alt+right', act: 'move', arg: index + 1 });
  if (step.op === 'filter' && step.params && step.params.where) mine({ id: 'nodes.split', title: 'Split in two', synonyms: ['branch', 'fork'], act: 'split' });
  mine({ id: 'nodes.delete', title: 'Delete node', keys: 'delete', synonyms: ['remove step'], act: 'delete' });
  return out;
}
