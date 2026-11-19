// The boards of a path: what a display board is, and the small pure rules the path is drawn with. No DOM.
//
// A table's steps ARE its boards, in order. A transform board is any step of the catalog. A display board is a
// step of op "view" that leaves the rows untouched:
//   {op: 'view', params: {type, title, spec, height}}     height: px of the board's body, or null
//
// DISPLAY BOARDS are registered by type, once, when their module loads (index.js imports the modules):
//   registerBoard('chart', {
//     label: 'Chart',                 the board's title when it has none of its own
//     icon: 'chart-column',           a kit icon name
//     height: 340, minHeight: 200,    px of the body when params.height is null; the least a drag leaves
//     start({columns, names}) -> spec   the spec of a new board (columns: the table's columns where it is
//                                     put; names: the columns selected in the preview)
//     summary(params) -> text         the one line of a folded board ('' when there is nothing to say)
//     Body,                           the component drawn inside an open board
//   })
// A Body gets:
//   caseId, tableId, stepId   the board's step
//   at          what to send as "at" for every read (the step id of this board)
//   flow        a text that changes only when the rows flowing into the board change: put it in query keys
//               in place of the table's hash, so the board redraws only then
//   params      the step's params ({type, title, spec, height})
//   spec        params.spec
//   height      px for the body (the board owns the drag handle under it and saves the height)
//   names       the columns selected in the preview when the board was opened
//   onChange(patch)   merge `patch` into params and save it ({spec} or {title}; saved 400 ms after the last
//               call, one undo step, no toast)
//   onKeep(filter, label) / onRemove(filter, label)   the rows the user selected inside the board, as a Filter
//               of SPEC 2.1: a preview filter chip on the table below, the board's node selected (view-picks.js,
//               SPEC 37); no step until the chips' Save as step
//   onSelect()  select this board (the preview then shows the table at this point)
//
// The add menu offers a display board of the catalog (GET /api/catalog "views") once its type is registered.
//
//   boardType(type) -> the registered entry | null
//   isView(step)                       the step is a display board
//   viewParams(type, spec)             the params of a new display board
//   flowKey(base, steps, index)        the `flow` of the board at `index`: `base` (what the table is built
//                                      from) and every step above and at it that changes the rows
//   boardLabel(step, catalog)          the short title: the board's own title, else its kind's label; a step the
//                                      user rewrote as code from a form is named by its language, "pandas" or "SQL"
//                                      (code-lang.js codeTitle)
//   atOf(steps, index, cannot)         what the preview sends as `at` for the board at index: its step id,
//                                      or null for the last board and for one whose id is in `cannot`
//   positionOf(steps, stepId)          where a new board goes "right below" that one (an index); null = end
//   foldedIn(kept, stepId) / fold(kept, stepId, folded)   the set of folded boards, as kept in the browser

import { codeTitle } from './code-lang.js';

const TYPES = new Map();

export function registerBoard(type, entry) {
  TYPES.set(type, entry);
}

export const boardType = (type) => TYPES.get(type) || null;

const ICONS = {
  filter: 'filter', sort: 'sort', formula: 'plus', edit_cells: 'edit', delete_rows: 'trash', add_rows: 'rows', rename: 'text',
  set_types: 'hash', drop_columns: 'columns', keep_columns: 'columns', reorder_columns: 'columns', dedupe: 'copy', python: 'sql', sql: 'sql',
};
/** The kit icon of a step: its view type's, its operation's, else the plain one. */
export const nodeIcon = (step) => (step.op === 'view' ? (boardType(step.params.type) || { icon: 'eye' }).icon : ICONS[step.op] || 'bolt');
export const isView = (step) => !!step && step.op === 'view';
export const viewParams = (type, spec) => ({ type, title: '', spec: spec || {}, height: null });

export function flowKey(base, steps, index) {
  const above = (steps || []).slice(0, index + 1).filter((step) => !isView(step) && step.enabled !== false);
  return JSON.stringify([base, above.map((step) => [step.op, step.params])]);
}

export function boardLabel(step, catalog) {
  if (isView(step)) {
    const kind = boardType(step.params.type);
    return (step.params.title || '').trim() || (kind ? kind.label : 'View');
  }
  const code = codeTitle(step);
  if (code) return code;
  const entry = catalog && catalog.steps.find((item) => item.op === step.op);
  return entry ? entry.label : step.op;
}

export function atOf(steps, index, cannot = []) {
  const step = steps[index];
  if (!step || index === steps.length - 1 || cannot.includes(step.id)) return null;
  return step.id;
}

export function positionOf(steps, stepId) {
  if (stepId === 'start') return (steps || []).length ? 0 : null;   // right after where the rows come from
  const index = (steps || []).findIndex((step) => step.id === stepId);
  return index < 0 || index === steps.length - 1 ? null : index + 1;
}

export const foldedIn = (kept, stepId) => !!kept && kept[stepId] === 1;
export function fold(kept, stepId, folded) {
  const { [stepId]: was, ...rest } = kept || {};
  return folded ? { ...rest, [stepId]: 1 } : rest;
}
