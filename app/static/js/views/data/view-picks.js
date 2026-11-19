// What a pick inside a view's body does (the bars of a chart or a histogram, the cells of a pivot table ...): ONE
// place for every view that is drawn, the editor beside the graph (editor.js) and the views inline in the Vertical
// layout's column (flow-column.js), so that the rule can be changed here alone.
//
//   viewPicks(tableId, stepId) -> {onSelect(), onKeep(where), onRemove(where)}   the props a kind's Body takes
//                                 (boards.js): onSelect when something is picked, onKeep / onRemove when Keep /
//                                 Remove is pressed on what is picked
//
// The rule (agent preview, SPEC 37; the owner, 2026-11-18 16:40: "make sure the filters applied in the table preview
// are only for the preview, there should be an option to save to transforms above, but that should NOT be automatic"):
// a pick selects the view's node (the table below shows the rows reaching it) and adds nothing; Keep / Remove add a
// PREVIEW FILTER CHIP (preview-filters.js) that narrows only the table below, with the view's node selected. Nothing in
// the pipeline, the recipe or the undo history changes; the chips' bar has "Save as step" for that.

import { showBoard } from './actions.js';
import { addPreviewFilter } from './preview-filters.js';

function chip(tableId, stepId, where, mode) {
  showBoard(tableId, stepId);
  return Promise.resolve(addPreviewFilter(tableId, where, mode));
}

export function viewPicks(tableId, stepId) {
  return {
    onSelect: () => showBoard(tableId, stepId),
    onKeep: (where) => chip(tableId, stepId, where, 'keep'),
    onRemove: (where) => chip(tableId, stepId, where, 'remove'),
  };
}
