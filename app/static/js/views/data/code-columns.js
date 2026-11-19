// What a code editor of a node completes besides the language's own words (owner: editor): the columns that come
// into the node, and for SQL the names it reads tables by. Asked only when the editor asks (a completion or a
// hover), so a Map of 200 cells sends nothing until one of them is typed in.
//
//   cellColumns(caseId, table, cellId) -> Promise<[{name, type}]>
//       a step: the table's columns just before it (GET C/nodes/{id}/columns?at=<the step before> | start);
//       the table's start: the columns of its inputs, as they are now (the store's tables), each name once
//   cellTables(table, cellId, tables) -> [name]
//       SQL: a step reads `input`; a table's start reads its inputs by their names
//
//   sheetColumns(tables) -> [{name, type}]
//       the SQL sheet: the columns of every table it can read, each name once ("orders · DECIMAL")
//
// Pure helpers (no DOM; tests/verification/js/data-code-complete.test.mjs):
//   stepBefore(table, stepId)     the id the columns are asked `at`: the step before it, or 'start'
//   inputColumns(table, nodes)    the columns of a table's inputs, each name once, in input order
//   tablesColumns(tables, nodes)  the columns of these tables, each name once, its type said with the table's name

import { api, casePath } from '../../api.js';
import { store } from '../../store.js';

export function stepBefore(table, stepId) {
  const steps = (table && table.steps) || [];
  const at = steps.findIndex((step) => step.id === stepId);
  return at > 0 ? steps[at - 1].id : 'start';
}

export function inputColumns(table, nodes) {
  const seen = new Set();
  const out = [];
  for (const id of (table && table.inputs) || []) {
    for (const column of ((nodes || {})[id] || {}).columns || []) {
      if (!column || seen.has(column.name)) continue;
      seen.add(column.name);
      out.push(column);
    }
  }
  return out;
}

export function cellColumns(caseId, table, cellId) {
  if (!table || !caseId) return Promise.resolve([]);
  if (cellId === 'base') return Promise.resolve(inputColumns(table, store.get().nodes));
  const path = casePath(caseId, `/nodes/${encodeURIComponent(table.id)}/columns`);
  return api.get(path, { query: { at: stepBefore(table, cellId) } }).then((answer) => (answer && answer.columns) || [], () => []);
}

export function cellTables(table, cellId, tables) {
  if (!table) return [];
  if (cellId !== 'base') return ['input'];
  const byId = new Map((tables || []).map((t) => [t.id, t]));
  return (table.inputs || []).map((id) => (byId.get(id) || {}).name).filter(Boolean);
}

export function tablesColumns(tables, nodes) {
  const seen = new Map();
  for (const table of tables || []) {
    for (const column of ((nodes || {})[table.id] || {}).columns || []) {
      if (!column || seen.has(column.name)) continue;
      const type = column.type || column.family || '';
      seen.set(column.name, { name: column.name, type: type ? `${table.name} · ${type}` : table.name });
    }
  }
  return [...seen.values()];
}

export const sheetColumns = (tables) => tablesColumns(tables, store.get().nodes);
