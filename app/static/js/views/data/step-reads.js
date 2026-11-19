// Reads of a table as it leaves one of its steps (SPEC 16.3 `at`, steps/preview `step_id`) while the steps can
// change under them. Owner: nodes.
//
//   whenStepIsThere(tableId, stepId, signal) -> Promise   waits while a change that may take a step away is on its way
//       (Undo, Redo, deleting a step: changingSteps), then resolves when the step is still one of the table's steps
//       ('start' always is); rejects with an AbortError when it is gone, the way a read replaced by a newer one
//       rejects, so that nothing is asked about a step the server no longer has (no 404).
//
//   readAtStep(tableId, stepId, signal, send) -> Promise   the same check, then send(signal2): the read itself, with a
//       signal that also aborts when a change that may take a step away is about to be sent while the read is on its
//       way (Undo, Redo, deleting a step: the server could get to the change first and answer 404); such a read is
//       asked again once the change is done, or rejects (AbortError) when its step is gone. `signal` aborts it too.
//   changingSteps(run) -> run()   wraps a change that may take a step away: Undo and Redo (wrapped here, store.js
//       actions) and actions.js removeStep. Reads at a step on their way are stopped (stopReadsAtSteps) and new ones
//       wait for it. Agent page: deleting tables is such a change too (actions.js removeTable(s)), and reads of a whole
//       table (stepId null) go through the same check: they wait for the change and are not sent about a table that
//       is gone; readAtStep stops and asks them again like the others.

import { actions, store } from '../../store.js';

const gone = () => new DOMException('The step is gone.', 'AbortError');

function stepsOf(tableId) {
  const recipe = store.get().recipe;
  const node = recipe && recipe.nodes ? recipe.nodes[tableId] : null;
  return node ? node.steps : null;
}

let risky = 0;                  // changes on their way that may take a step away (Undo, Redo, deleting a step)
const waiting = new Set();      // reads waiting for them to be done

/** Done when no change that may take a step away is on its way. */
function calm() {
  if (!risky) return Promise.resolve();
  return new Promise((resolve) => waiting.add(resolve));
}

/** Run a change that may take a step away (-> its promise): the reads at a step on their way are stopped first,
 *  and new ones wait until it is done. */
export function changingSteps(run) {
  stopReadsAtSteps();
  risky += 1;
  const done = () => {
    risky -= 1;
    if (risky) return;
    for (const resolve of waiting) resolve();
    waiting.clear();
  };
  let promise;
  try {
    promise = run();
  } catch (error) {
    done();
    throw error;
  }
  Promise.resolve(promise).then(done, done);
  return promise;
}

export async function whenStepIsThere(tableId, stepId, signal = null) {
  if (!stepId) {
    // a read of the whole table (agent page): it waits for a change on its way (deleting the table, Undo ...) and is
    // not sent about a table the recipe no longer holds (a 404 under load: .build/defects-finish.md 18, defects-crud 1)
    if (risky) await calm();
    if (signal && signal.aborted) throw gone();
    const recipe = store.get().recipe;
    if (recipe && recipe.nodes && !recipe.nodes[tableId]) throw gone();
    return;
  }
  await calm();
  if (signal && signal.aborted) throw gone();
  const steps = stepsOf(tableId);
  if (!steps) throw gone();
  if (stepId !== 'start' && !steps.some((step) => step.id === stepId)) throw gone();
}

const onTheirWay = new Set();   // AbortControllers of reads at a step that are on their way

/** Stop the reads at a step that are on their way: a change that may take a step away is about to be sent. */
export function stopReadsAtSteps() {
  for (const controller of onTheirWay) controller.abort();
}

// Undo and Redo may take a step away (store.js actions; the keys, the toasts and the palette all call them there).
for (const name of ['undo', 'redo']) {
  const plain = actions[name];
  actions[name] = (...args) => changingSteps(() => plain(...args));
}

export async function readAtStep(tableId, stepId, signal, send) {
  for (;;) {   // a read of the whole table (stepId null) too: stopped by a change on its way and asked again (agent page)
    // first, and again after a change that stopped it: once that is done, and only about a step that is still there
    await whenStepIsThere(tableId, stepId, signal);
    const controller = new AbortController();
    const follow = () => controller.abort();
    if (signal) signal.addEventListener('abort', follow, { once: true });
    onTheirWay.add(controller);
    try {
      return await send(controller.signal);
    } catch (error) {
      // stopped here because a change was about to be sent: ask again once it is done (if the step is still there)
      if (!(controller.signal.aborted && !(signal && signal.aborted))) throw error;
    } finally {
      onTheirWay.delete(controller);
      if (signal) signal.removeEventListener('abort', follow);
    }
  }
}
