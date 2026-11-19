// What Flow shows for a node that is code, pandas or SQL (it never shows the code: that is the Map view's).
//
//   <PythonTools table step? />   for a pandas or SQL step (step given) or a code table's start (no step), in the
//                                 editor's head: Reset to form (when it came from a form), Open code (the bottom
//                                 dock's Code tab, the node selected: dock.js) and Open in Map (the cell selected
//                                 there), as icon buttons with those names
//
// Selectors: [data-act=reset-form], [data-act=open-code], [data-act=open-map].

import { html } from '../../lib.js';
import { IconButton } from '../../ui/index.js';
import { openInMap, resetStepCode, resetTableCode } from './code-actions.js';
import { openCode } from './dock-store.js';

export function PythonTools({ table, step = null }) {
  const from = step ? step.from : table.from;
  const reset = () => (step ? resetStepCode(table.id, step.id) : resetTableCode(table.id)).catch(() => {});
  return html`
    ${from && html`<${IconButton} size="sm" icon="undo" label="Reset to form" data-act="reset-form" onClick=${reset} />`}
    <${IconButton} size="sm" icon="code" label="Open code" data-act="open-code" onClick=${() => openCode(table.id, step ? step.id : 'start')} />
    <${IconButton} size="sm" icon="sql" label="Open in Map" data-act="open-map" onClick=${() => openInMap(table.id, step ? step.id : 'start')} />`;
}
