// The Data view's shared reads (SPEC 4, 13, 14). Every builder uses these hooks, so the cache keys and the
// lanes are decided in one place. Each hook returns useQuery's {data, error, loading, stale, refetch, cancel}
// unless it says "plain value". Keys hold the table's hash, so nothing stale lands after a change.
//
// LANES (the server has five; a newer request on a lane stops the older one, whose hook then keeps waiting -
// so two things that are on screen together never share a lane)
//   grid      rowsFetcher only (the one grid on screen)
//   profile   useProfile when it is given a filter, a search text or a step; the whole-table profile has no lane
//   preview   useStepPreview and useTablePreview (a step form and a sheet are never open together: state.js)
//   join      useJoinPreview
//   explore   free for the SQL sheet's console (POST C/sql)
//   no lane   everything else (answers are remembered by the server per table hash)
//
// TABLES (plain values from the store, no request)
//   useTable(tableId)         {id, name, kind, inputs, params, steps, pos, note, status, rows, columns, hash, error,
//                             skipped_steps, grew} | null: the recipe entry and the status in one object
//   useTables()               [the same, for every table, in recipe order]
//   useColumns(tableId, at)   [{name, type, family, format?, currency?}] | undefined (format 'percent': a rate shown as a %;
//                             currency: the sign the column's Cast type names, money-columns.js). With `at` the columns as they were after that step
//                             (a step id), or before the first step ('start'); behind a step that fails, the
//                             columns just before it (GET nodes/{id}/columns?at=).
//   hashOf(tableId)           the table's hash right now (for keys of your own)
//   useStarred()              id | null: the default table of the case (opened when the URL names none)
//
// READS
//   useProfile(tableId, filter = null, {q, at} = {})   GET C/nodes/{id}/profile: {rows, total, columns: [...SPEC 5,
//                             + width], grain: {keys, sentence, repeats, exact_copies}, widths: {column: characters}}.
//                             Pass viewArgs() so that everyone on screen asks for the same thing.
//   useEffects(tableId)       {effects: {stepId: {sentence, rows_before, rows_after, cells?, lost?, not_applied?}}}
//   useCatalog()              {groups, steps: [{op, label, group, synonyms, sentence, fields, by_hand?}], nodes: [...]}
//   useValues(tableId, col, {filter, q, at, find, limit = 200})   {values: [{value, n}], distinct, blank}; `find`
//                             is the text typed in the value list's own search box
//   useAggregates(tableId, col, {filter, q, at})   {rows, filled, distinct, sum?, avg?, min?, max?} (the footer)
//   useStepPreview(tableId, op, params, stepId?)   POST steps/preview: {ok, error?, rows_before, rows_after, columns,
//                             sample, changed, examples, lost?}. op null = no request. The caller debounces params.
//                             With stepId it is a change to that step where it stands, measured against the
//                             table just before it.
//   fetchBands(tableId, col)  -> Promise<{col, edges}>: clean places to split a number column at (GET nodes/{id}/bins)
//   useTablePreview(kind, inputs, params)   POST C/nodes/preview: {ok, error?, columns, rows, total}
//   useJoinPreview(body)      POST C/join/preview, body {left, right, on, how, match, take?} (null = no request)
//   useJoinPairs(left, right) POST C/join/suggest: {pairs: [...]}: the key columns a new join starts with
//   useRawRows(fileId, sheet, encoding) GET C/files/{id}/raw: {sheet, rows, tail, n_rows, n_cols, letters, guess,
//                             encoding, encodings}; `encoding` (a label of "encodings") reads a text file in it
//   rowsFetcher(tableId, {filter, q, at})   -> ({offset, limit, sort, signal}) => Promise<{columns, rows, total,
//                             matched, edited, search}>: the grid's fetchRows
// Every read at a step (rows, columns, profile, values, aggregates with `at`; steps/preview of a step) is not sent
// about a step that is gone; the grid's pages at a step are also stopped when Undo, Redo or a delete is about to be
// sent while they are on their way, and asked again once it is done (step-reads.js: no 404 after an Undo).

import { useMemo } from '../../lib.js';
import { api, casePath } from '../../api.js';
import { useQuery } from '../../query.js';
import { store, useDoc, useStore } from '../../store.js';
import { readAtStep, whenStepIsThere } from './step-reads.js';
import { LIMITS } from '../../limits.js';
import { withCurrency } from './money-columns.js';   // the currency a number column's type names (agent infer)

const NONE = [];

export const hashOf = (tableId) => (store.get().nodes[tableId] || {}).hash || null;
const nodePath = (caseId, tableId, rest) => casePath(caseId, `/nodes/${encodeURIComponent(tableId)}${rest}`);
const blankToNull = (value) => (value === undefined || value === '' ? null : value);
const merge = (entry, status) => (entry ? { ...(status || {}), ...entry } : null);

export function useTable(tableId) {
  const entry = useStore((s) => (s.recipe && s.recipe.nodes[tableId]) || null);
  const status = useStore((s) => s.nodes[tableId] || null);
  return useMemo(() => merge(entry, status), [entry, status]);
}

export function useTables() {
  const recipe = useStore((s) => s.recipe);
  const nodes = useStore((s) => s.nodes);
  return useMemo(() => (recipe ? Object.values(recipe.nodes).map((entry) => merge(entry, nodes[entry.id])) : NONE), [recipe, nodes]);
}

/** A read of one table: the key holds the case, the table and its hash; nothing is asked until it is built. */
function useTableQuery(name, tableId, args, fetcher) {
  const caseId = useStore((s) => s.caseId);
  const hash = useStore((s) => (s.nodes[tableId] || {}).hash || null);
  const key = caseId && tableId && hash && args !== null ? [name, caseId, tableId, hash, args] : null;
  return useQuery(key, (signal) => fetcher(caseId, signal));
}

/** A read of the case as a whole: the key holds every table's hash. */
function useCaseQuery(name, args, fetcher) {
  const caseId = useStore((s) => s.caseId);
  const nodes = useStore((s) => s.nodes);
  const hashes = useMemo(() => Object.keys(nodes).map((id) => `${id}:${nodes[id].hash}`).join(' '), [nodes]);
  const key = caseId && args !== null ? [name, caseId, hashes, args] : null;
  return useQuery(key, (signal) => fetcher(caseId, signal));
}

export function useColumns(tableId, at = null) {
  const latest = useStore((s) => (s.nodes[tableId] || {}).columns || undefined);
  const entry = useStore((s) => (s.recipe && s.recipe.nodes[tableId]) || null);
  const then = useTableQuery('columns', tableId, at ? { at } : null,
    (caseId, signal) => readAtStep(tableId, at, signal, (asked) => api.get(nodePath(caseId, tableId, '/columns'), { query: { at }, signal: asked })));
  const columns = at ? then.data && then.data.columns : latest;
  return useMemo(() => withCurrency(withFormats(columns, entry), entry && entry.steps), [columns, entry]);  // currency: agent infer
}

/** A summary's "% of rows where" columns are rates between 0 and 1: they are marked so that they read as percentages. */
function withFormats(columns, entry) {
  const percents = entry && entry.kind === 'group' ? (entry.params.aggs || []).filter((agg) => agg.format === 'percent').map((agg) => agg.name) : NONE;
  if (!columns || !percents.length) return columns;
  return columns.map((column) => (percents.includes(column.name) ? { ...column, format: 'percent' } : column));
}

export function useStarred() {
  const ui = useDoc('ui');
  const nodes = useStore((s) => s.nodes);
  const id = ui && typeof ui.starred === 'string' ? ui.starred : null;
  return id && nodes[id] ? id : null;
}

export function useProfile(tableId, filter = null, { q = null, at = null } = {}) {
  const args = { filter: blankToNull(filter), q: blankToNull(q), at: blankToNull(at) };
  const whole = !args.filter && !args.q && !args.at;
  // a table that could not be built (or waits on one) has no rows to profile at its end: nothing is asked (agent page,
  // defects-words 7: a 400); at a step before the one that fails it has
  const unbuilt = useStore((s) => ['error', 'blocked'].includes((s.nodes[tableId] || {}).status));
  return useTableQuery('profile', tableId, unbuilt && !args.at ? null : args,
    (caseId, signal) => readAtStep(tableId, args.at, signal, (asked) => api.post(nodePath(caseId, tableId, '/profile'), args, { signal: asked, lane: whole ? undefined : 'profile' })));
}

export function useEffects(tableId) {
  return useTableQuery('effects', tableId, {}, (caseId, signal) => readAtStep(tableId, null, signal, (asked) => api.get(nodePath(caseId, tableId, '/steps/effects'), { signal: asked })));
}

export function useCatalog() {
  return useQuery('catalog', (signal) => api.get('/api/catalog', { signal }));
}

export function useValues(tableId, col, { filter = null, q = null, at = null, find = null, limit = LIMITS.VALUES_LISTED } = {}) {
  const both = [filter, find ? { col, op: 'contains', value: find } : null].filter(Boolean);
  const body = { col, filter: both.length > 1 ? { all: both } : both[0] || null, q: blankToNull(q), at: blankToNull(at), limit };
  return useTableQuery('values', tableId, col ? body : null,
    (caseId, signal) => readAtStep(tableId, body.at, signal, (asked) => api.post(nodePath(caseId, tableId, '/values'), body, { signal: asked })));
}

export function useAggregates(tableId, col, { filter = null, q = null, at = null } = {}) {
  const body = { col, filter: blankToNull(filter), q: blankToNull(q), at: blankToNull(at) };
  return useTableQuery('aggregates', tableId, col ? body : null,
    (caseId, signal) => readAtStep(tableId, body.at, signal, (asked) => api.post(nodePath(caseId, tableId, '/aggregates'), body, { signal: asked })));
}

export function useStepPreview(tableId, op, params, stepId = null) {
  const body = stepId ? { op, params: params || {}, step_id: stepId } : { op, params: params || {} };
  return useTableQuery('step-preview', tableId, op ? body : null,
    (caseId, signal) => whenStepIsThere(tableId, stepId, signal).then(() => api.post(nodePath(caseId, tableId, '/steps/preview'), body, { signal, lane: 'preview' })));
}

export function useTablePreview(kind, inputs, params) {
  const body = { kind, inputs: inputs || [], params: params || {} };
  return useCaseQuery('table-preview', kind ? body : null,
    (caseId, signal) => api.post(casePath(caseId, '/nodes/preview'), body, { signal, lane: 'preview' }));
}

export function useJoinPreview(body) {
  return useCaseQuery('join-preview', body || null,
    (caseId, signal) => api.post(casePath(caseId, '/join/preview'), body, { signal, lane: 'join' }));
}

export function useJoinPairs(left, right) {
  const body = { left, right };
  return useCaseQuery('join-pairs', left && right ? body : null,
    (caseId, signal) => api.post(casePath(caseId, '/join/suggest'), body, { signal }));
}

export function useRawRows(fileId, sheet = null, encoding = null) {
  const caseId = useStore((s) => s.caseId);
  const sha = useStore((s) => (s.files[fileId] || {}).sha256 || null);
  const key = caseId && fileId ? ['raw', caseId, fileId, sha, sheet, encoding] : null;
  const query = encoding ? { sheet, limit: 60, encoding } : { sheet, limit: 60 };
  return useQuery(key, (signal) => api.get(casePath(caseId, `/files/${encodeURIComponent(fileId)}/raw`), { query, signal }));
}

export function rowsFetcher(tableId, { filter = null, q = null, at = null } = {}) {
  const { caseId } = store.get();
  const fixed = { filter: blankToNull(filter), q: blankToNull(q), at: blankToNull(at) };
  // The grid asks for two pages at a time; on one lane the second would stop the first, so they go in turn.
  let turn = Promise.resolve();
  return ({ offset, limit, sort, signal }) => {
    const page = turn.then(() => readAtStep(tableId, fixed.at, signal, (asked) => {
      if (asked && asked.aborted) throw new DOMException('Superseded by a newer request.', 'AbortError');
      return api.post(nodePath(caseId, tableId, '/rows'),
        { offset, limit, sort: sort && sort.length ? sort : null, ...fixed }, { signal: asked, lane: 'grid' });
    }));
    turn = page.catch(() => {});
    return page;
  };
}

/** The paths found inside a column of JSON: {col, rows, keys: [{path, kind, rows, items?}]} (POST nodes/{id}/json_keys). */
export function useJsonKeys(tableId, col, at = null) {
  const body = at ? { col, at } : { col };
  return useTableQuery('json-keys', tableId, col ? body : null,
    (caseId, signal) => api.post(nodePath(caseId, tableId, '/json_keys'), body, { signal }));
}

export function fetchBands(tableId, col) {
  return api.get(nodePath(store.get().caseId, tableId, '/bins'), { query: { col } });
}
