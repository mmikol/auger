// Branch (agent page, SPEC 47), the pure part: tests tests/verification/js/data-branch.test.mjs.
//
//   BRANCH_WORDS                          other words for it (palette, add menu): branch from here, fork, ...
//   branchInput(tableId, nodeId)          the input a branch of that node reads: {table, at: step id | 'start'}, or the
//                                         table id alone for End (the whole table: later steps flow into the branch)
//   madeAt(tables, tableId, stepIds)      the tables that read table `tableId` at one of these steps (their `at`), in order
//   landing(table, stepIds)               where such a table reads once those steps are gone: the nearest step above the
//                                         first of them that stays, else 'start' (the server's rule: crud.delete_steps)
//   landingLabel(table, stepIds)          'Start' | 'step 2' (numbered among the steps that stay)
//   nodeLabel(table, nodeId, title)       'Start' | 'End' | 'step 3 · <title>' (title: the node's own or formal name)

export const BRANCH_WORDS = ['branch from here', 'fork', 'continue as a new table'];

const stepsOf = (table) => (table && table.steps) || [];

export function branchInput(tableId, nodeId) {
  if (!nodeId || nodeId === 'end') return tableId;
  return { table: tableId, at: nodeId };
}

export function madeAt(tables, tableId, stepIds) {
  const wanted = new Set(stepIds || []);
  return (tables || []).filter((other) => other.id !== tableId && Array.isArray(other.at)
    && (other.inputs || []).some((source, i) => source === tableId && wanted.has(other.at[i])));
}

export function landing(table, stepIds) {
  const gone = new Set(stepIds || []);
  const steps = stepsOf(table);
  const first = steps.findIndex((step) => gone.has(step.id));
  for (let i = first - 1; i >= 0; i -= 1) if (!gone.has(steps[i].id)) return steps[i].id;
  return 'start';
}

export function landingLabel(table, stepIds) {
  const to = landing(table, stepIds);
  if (to === 'start') return 'Start';
  const gone = new Set(stepIds || []);
  const staying = stepsOf(table).filter((step) => !gone.has(step.id));
  return `step ${staying.findIndex((step) => step.id === to) + 1}`;
}

export function nodeLabel(table, nodeId, title = '') {
  if (nodeId === 'start') return 'Start';
  const index = stepsOf(table).findIndex((step) => step.id === nodeId);
  if (!nodeId || nodeId === 'end' || index < 0) return 'End';
  return title ? `step ${index + 1} · ${title}` : `step ${index + 1}`;
}
