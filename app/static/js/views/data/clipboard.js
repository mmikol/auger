// Copying boards (SPEC 19.5): several boards of a path picked at once, copied, and pasted below the selected
// board of any table of the case as ONE undo step (POST C/nodes/{id}/steps/copy).
//
//   Cmd/Ctrl+click a board     adds it to the picked boards (or takes it out); the selected board comes along
//   Shift+click a board        picks every board from the selected one to it
//   a plain click              lets go of the picked boards
//   Cmd/Ctrl+C                 copies the picked boards, or the selected board when none is picked
//   Cmd/Ctrl+V                 pastes them right below the selected board (at the end when none is selected);
//                              a board that does not fit there is left out and named in the toast
// The keys are the path's: they work while the keyboard is on the page or on a board's own line, never inside a
// form, a grid or a text box.
//
//   pickBoard(event, tableId, stepId) -> true when the click was a pick (board.js then does not select)
//   useBoardPicked(stepId)            the board is one of the picked ones
//   usePicks(tableId)                 [step ids] picked in this table, top to bottom
//   chosenSteps(tableId)              what Copy and "Save steps" take: the picked boards, else the selected one
//   copyBoards(tableId) / pasteBoards(tableId)   -> what was copied / the server's answer (null: nothing to do)
//   useCopied()                       {caseId, from, steps} | null: what Paste would put in
//   useClipKeys(tableId)              the two keys, for as long as the caller is mounted (path-tools.js)

import { createStore, store, useStore } from '../../store.js';
import { useShortcut } from '../../shortcuts.js';
import { toast } from '../../ui/index.js';
import { getData } from './state.js';
import { showBoard } from './actions.js';
import { positionOf } from './boards.js';
import { copyReport, inOrder, pickBoards } from './tools-logic.js';
import { copySteps } from './tools-actions.js';

const NONE = [];
const clip = createStore({ tableId: null, picked: NONE, copied: null });

const stepsOf = (tableId) => ((store.get().recipe && store.get().recipe.nodes[tableId]) || { steps: NONE }).steps;
const orderOf = (tableId) => stepsOf(tableId).map((step) => step.id);
const picksOf = (tableId) => (clip.get().tableId === tableId ? inOrder(clip.get().picked, orderOf(tableId)) : NONE);

export function pickBoard(event, tableId, stepId) {
  const meta = event.metaKey || event.ctrlKey;
  const shift = event.shiftKey;
  if (!meta && !shift) {
    if (clip.get().picked.length) clip.set({ picked: NONE });
    return false;
  }
  const picked = pickBoards(picksOf(tableId), orderOf(tableId), stepId, { meta, shift }, getData().board);
  clip.set({ tableId, picked: picked.length ? picked : NONE });
  // A shift click must not select the text between the two boards.
  if (shift && window.getSelection) window.getSelection().removeAllRanges();
  return true;
}

export const useBoardPicked = (stepId) => useStore((s) => s.picked.includes(stepId), clip);
export function usePicks(tableId) {
  const owner = useStore((s) => s.tableId, clip);
  const picked = useStore((s) => s.picked, clip);
  useStore((s) => s.recipe);   // boards that are gone are not counted
  return owner === tableId ? inOrder(picked, orderOf(tableId)) : NONE;
}
export const useCopied = () => useStore((s) => s.copied, clip);
export const clearPicks = () => { if (clip.get().picked.length) clip.set({ picked: NONE }); };
/** Agent crud (node-ticks.js, actions.js removeStep): the picked nodes of a table, top to bottom; pick these. */
export const pickedOf = (tableId) => picksOf(tableId);
export const setPicks = (tableId, ids) => clip.set({ tableId, picked: ids && ids.length ? ids : NONE });

export function chosenSteps(tableId) {
  const picked = picksOf(tableId);
  if (picked.length) return picked;
  const { board } = getData();
  return board && orderOf(tableId).includes(board) ? [board] : NONE;
}

const boards = (n) => `${n} ${n === 1 ? 'node' : 'nodes'}`;

export function copyBoards(tableId) {
  const steps = chosenSteps(tableId);
  if (!steps.length) return null;
  const copied = { caseId: store.get().caseId, from: tableId, steps };
  clip.set({ copied });
  toast(`Copied ${boards(steps.length)}`);
  return copied;
}

export async function pasteBoards(tableId) {
  const { copied } = clip.get();
  if (!copied || copied.caseId !== store.get().caseId) return null;
  const at = positionOf(stepsOf(tableId), getData().board);
  let resp;
  try {
    resp = await copySteps(tableId, { from: copied.from, steps: copied.steps, at });
  } catch {
    return null;   // the store has said why
  }
  const report = copyReport(resp, copied.steps.length);
  if (report) toast(report.message, { kind: report.kind, hint: report.hint });
  const made = resp.step_ids || [];
  if (made.length) {
    clip.set({ tableId, picked: made.length > 1 ? made : NONE });
    showBoard(tableId, made[made.length - 1]);
  }
  return resp;
}

/** The keyboard is on the page or on a board's own line, and no text is selected. */
function onPath() {
  if (getData().sheet) return false;
  const el = document.activeElement;
  const free = !el || el === document.body || (!!el.closest('.pp') && !el.closest('.pb-body'));
  return free && !String(window.getSelection ? window.getSelection() : '');
}

export function useClipKeys(tableId) {
  useShortcut('mod+c', () => { copyBoards(tableId); }, { label: 'Copy nodes', group: 'Nodes', whileTyping: false, when: () => onPath() && chosenSteps(tableId).length > 0 });
  useShortcut('mod+v', () => { pasteBoards(tableId); }, { label: 'Paste nodes', group: 'Nodes', whileTyping: false, when: () => onPath() && !!clip.get().copied });
}
