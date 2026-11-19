// The editor beside the graph of the Flow view: what the selected node holds.
//
//   <Editor caseId tableId style />   rendered with key = tableId inside the frame (index.js), only while there
//                                     is something to edit: useEditing() says so
//   useEditing()                      a node is selected, or a node is being added
//
//   a new node     the form of the step that is being added (step-form.js), or of a table made at that place
//                  (table-form.js: join, group by, union ...); state.stepForm with no stepId. The panel then
//                  has the class pb-draft.
//   a step         its name, its sentence, the rows leaving it, on / off, move, split (a filter), delete, and
//                  its form (state.stepForm.stepId = the step). A step made by hand in the grid has no form.
//                  A step that fails says why.
//   a view         the Body registered for its type (boards.js: chart, histogram, pivot, stats, table, checks,
//                  note) as tall as the panel; what is selected inside it is kept or removed by a filter node
//                  right after it. Its changes are saved 400 ms after the last one.
//   start          the file, or the tables this one is made from, and the way to its settings
//
// Selectors: aside.fe[data-id=<step id> | start | new][data-op]; .fe-head, .fe-title, .fe-sum, .fe-rows,
// .fe-tools (switch, [data-act="earlier" | "later" | "split" | "edit" | "delete" | "close"]), .fe-error,
// .pb-body (the form or the view's body).

import { html, cx, useEffect, useLayoutEffect, useMemo, useRef, useState } from '../../lib.js';
import { useStore } from '../../store.js';
import { formatCount } from '../../format.js';
import { Button, Icon, IconButton, Switch } from '../../ui/index.js';
import { closeStepForm, getData, openStepForm, selectTable, useData } from './state.js';
import { useCatalog, useEffects, useTable, useTables } from './queries.js';
import { beforeChange, removeStep, reorderSteps, saveView, showBoard, splitInTwo, switchStep } from './actions.js';
import { moved, stepSentence } from './panel-logic.js';
import { boardLabel, boardType, flowKey, isView, nodeIcon } from './boards.js';
import { NodeName } from './node-names.js';
import { flowRows } from './flow-layout.js';
import { viewPicks } from './view-picks.js';
import { StepForm } from './step-form.js';
import { TableForm } from './table-form.js';
import { hasSettings, openSettings } from './preview.js';
import { PythonTools } from './code-flow.js';
import { isCodeStep, tableCodeTitle } from './code-lang.js';
import { hasForm, nodeSummary, tableIcon } from './node-words.js';

const SAVE_AFTER = 400;

export const useEditing = () => useData((s) => !!s.board || !!s.stepForm);

/** A text that changes when what the table is built from changes: its kind and settings, and the tables and files under it.
 *  Exported for the Vertical layout's cards (flow-column.js). */
export function useBase(table) {
  const nodes = useStore((s) => s.nodes);
  const files = useStore((s) => s.files);
  return useMemo(() => {
    if (!table) return '';
    const under = table.kind === 'source' ? Object.values(files).map((file) => file.sha256) : table.inputs.map((id) => (nodes[id] || {}).hash);
    return JSON.stringify([table.id, table.kind, table.params, table.at || null, under]);
  }, [table && table.id, table && table.kind, table && table.params, table && table.at, table && table.inputs, nodes, files]);
}

/** A view's changes on their way to the server: merged per step, sent 400 ms after the last one, and at once
 *  before a node or a table is added and when the editor goes away. */
export function useViewSaver(tableId, steps) {
  const pending = useRef({});
  const live = useRef(steps);
  live.current = steps;
  const send = (stepId) => {
    const waiting = pending.current[stepId];
    if (!waiting) return;
    clearTimeout(waiting.timer);
    delete pending.current[stepId];
    const step = live.current.find((s) => s.id === stepId);
    if (step) saveView(tableId, stepId, { ...step.params, ...waiting.patch }).catch(() => {});
  };
  useEffect(() => {
    const sendAll = () => Object.keys(pending.current).forEach(send);
    beforeChange(sendAll);
    return () => { beforeChange(null); sendAll(); };
  }, []);
  return (stepId, patch) => {
    const waiting = pending.current[stepId];
    if (waiting) clearTimeout(waiting.timer);
    pending.current[stepId] = { patch: { ...(waiting ? waiting.patch : {}), ...patch }, timer: setTimeout(() => send(stepId), SAVE_AFTER) };
  };
}

/** The height of an element, as it is resized. */
function useHeight(ref) {
  const [height, setHeight] = useState(0);
  useLayoutEffect(() => {
    const el = ref.current;
    const measure = () => setHeight(Math.floor(el.clientHeight));
    const watcher = new ResizeObserver(measure);
    watcher.observe(el);
    measure();
    return () => watcher.disconnect();
  }, []);
  return height;
}

function ViewBody({ caseId, table, step, kind, flow, save }) {
  const host = useRef(null);
  const room = useHeight(host);
  const names = useRef(getData().columns).current;
  const height = Math.max(kind.minHeight || 160, room);
  const picks = viewPicks(table.id, step.id);   // view-picks.js: what a pick and Keep / Remove do, in one place
  return html`<div class="pb-body fe-body fe-view" ref=${host}>
    ${room > 0 && html`<${kind.Body} caseId=${caseId} tableId=${table.id} stepId=${step.id} at=${step.id} flow=${flow} params=${step.params} spec=${step.params.spec}
      height=${height} names=${names} onChange=${(patch) => save(step.id, patch)} ...${picks} />`}
  </div>`;
}

function Head({ icon, title, n = null, children, own = null }) {   // own: the node's name and formal name (node-names.js)
  return html`<header class="fe-head">
    <${Icon} name=${icon} size=${14} class="pb-icon" />
    ${own || html`<span class="fe-title" title=${title}>${title}</span>`}
    ${n !== null && html`<span class="fe-n">${n}</span>`}
    <div class="fe-tools">${children}</div>
  </header>`;
}

function StepEditor({ caseId, table, step, index, catalog, effect, rows, form, flow, save, dim }) {
  const view = isView(step);
  const kind = view ? boardType(step.params.type) : null;
  const entry = !view && catalog ? catalog.steps.find((item) => item.op === step.op) : null;
  const title = boardLabel(step, catalog);
  const on = step.enabled !== false;
  const broken = !!table.error && table.error.step_id === step.id;
  const order = table.steps.map((s) => s.id);
  const move = (to) => reorderSteps(table.id, moved(order, index, to)).catch(() => {});
  const remove = () => {
    if (form) closeStepForm();
    removeStep(table.id, step.id).catch(() => {});
  };
  const edit = () => (form ? closeStepForm() : openStepForm({ op: step.op, params: step.params, stepId: step.id }));
  const told = view ? '' : stepSentence(step, table, effect, catalog);
  const open = view && !!kind && on && !dim && !broken;

  return html`
    <${Head} icon=${nodeIcon(step)} title=${title} n=${index + 1}
      own=${html`<${NodeName} tableId=${table.id} stepId=${step.id} name=${step.name} formal=${title} kind=${view && kind ? kind.label : null} cls="fe-title" where="editor" />`}>
      <${Switch} size="sm" checked=${on} onChange=${(next) => switchStep(table.id, step.id, next).catch(() => {})} label=${`${title}: ${on ? 'on' : 'off'}`} />
      <${IconButton} size="sm" icon="chevron-left" label="Move earlier" keys="alt+left" data-act="earlier" disabled=${index === 0} onClick=${() => move(index - 1)} />
      <${IconButton} size="sm" icon="chevron-right" label="Move later" keys="alt+right" data-act="later" disabled=${index === order.length - 1} onClick=${() => move(index + 1)} />
      ${!view && step.op === 'filter' && step.params.where && html`<${IconButton} size="sm" icon="swap" label="Split in two" data-act="split"
        onClick=${() => splitInTwo(table.id, step.params.where, index > 0 ? table.steps[index - 1].id : 'start').catch(() => {})} />`}
      ${isCodeStep(step) ? html`<${PythonTools} table=${table} step=${step} />`
        : hasForm(entry) && html`<${IconButton} size="sm" icon="edit" label="Edit" data-act="edit" pressed=${!!form} onClick=${edit} />`}
      <${IconButton} size="sm" icon="trash" label="Delete" keys="delete" data-act="delete" onClick=${remove} />
    <//>
    ${!view && html`<div class="fe-sum">
      <span class="fe-sentence" title=${told}>${told === title ? '' : nodeSummary(told, title)}</span>
      ${rows != null && html`<span class="fe-rows">${formatCount(rows)} rows</span>`}
    </div>`}
    ${broken && html`<div class="fe-error" role="alert"><${Icon} name="error" size=${14} /><span>${table.error.message}</span></div>`}
    ${form && html`<div class="pb-body fe-body"><${StepForm} tableId=${table.id} form=${form} onClose=${closeStepForm} /></div>`}
    ${open && html`<${ViewBody} key=${step.id} caseId=${caseId} table=${table} step=${step} kind=${kind} flow=${flow} save=${save} />`}`;
}

function StartEditor({ table, catalog, rows }) {
  const tables = useTables();
  const kind = catalog && catalog.nodes.find((entry) => entry.kind === table.kind);
  const file = table.kind === 'source';
  const title = file ? 'File' : tableCodeTitle(table) || (kind ? kind.label : 'Table');
  const nameOf = (id) => (tables.find((t) => t.id === id) || { name: 'Deleted table' }).name;
  return html`
    <${Head} icon=${tableIcon(table)} title=${title}>
      ${table.kind === 'python' || tableCodeTitle(table) ? html`<${PythonTools} table=${table} />`
        : hasSettings(table) && html`<${Button} size="sm" icon=${file ? 'settings' : 'edit'} data-act="edit" onClick=${() => openSettings(table)}>${file ? 'Import settings' : 'Edit'}<//>`}
    <//>
    <div class="fe-sum">
      <span class="fe-sentence">${table.sentence || (file ? table.name : '')}</span>
      ${rows != null && html`<span class="fe-rows">${formatCount(rows)} rows</span>`}
    </div>
    ${table.error && !table.error.step_id && html`<div class="fe-error" role="alert"><${Icon} name="error" size=${14} /><span>${table.error.message}</span></div>`}
    ${!file && table.inputs.length > 0 && html`<ul class="fe-inputs" aria-label="Inputs">
      ${table.inputs.map((id, i) => html`<li key=${`${id}:${i}`}><button type="button" class="pb-link" data-table=${id} onClick=${() => selectTable(id)}>
        <${Icon} name="table" size=${12} />${nameOf(id)}</button></li>`)}
    </ul>`}`;
}

export function Editor({ caseId, tableId, style }) {
  const table = useTable(tableId);
  const effects = useEffects(tableId).data;
  const catalog = useCatalog().data;
  const board = useData((s) => s.board);
  const form = useData((s) => s.stepForm);
  const base = useBase(table);
  const steps = table ? table.steps : [];
  const save = useViewSaver(tableId, steps);
  const counts = useMemo(() => flowRows(table, effects), [table, effects]);
  if (!table) return null;
  const drafting = !!form && !form.stepId;
  // the step whose form is open is the one shown, also when it was opened from elsewhere (Fix in the preview)
  const shown = form && form.stepId ? form.stepId : board;
  const index = steps.findIndex((step) => step.id === shown);
  const step = index >= 0 ? steps[index] : null;
  let id = null;
  let body = null;
  if (drafting) {
    const entry = catalog ? (form.kind ? catalog.nodes.find((item) => item.kind === form.kind) : catalog.steps.find((item) => item.op === form.op)) : null;
    const at = Number.isInteger(form.at) && form.at < steps.length ? form.at : steps.length;
    id = 'new';
    body = html`
      <${Head} icon="plus" title=${entry ? entry.label : 'New'}>
        <${IconButton} size="sm" icon="close" label="Cancel" data-act="close" onClick=${closeStepForm} />
      <//>
      <div class="fe-body">
        ${form.kind
          ? html`<${TableForm} key=${`${form.kind}:${at}`} tableId=${tableId} form=${form} onClose=${closeStepForm} />`
          : html`<${StepForm} key=${`${form.op}:${at}`} tableId=${tableId} form=${form} onClose=${closeStepForm} />`}
      </div>`;
  } else if (step) {
    id = step.id;
    body = html`<${StepEditor} key=${step.id} caseId=${caseId} table=${table} step=${step} index=${index} catalog=${catalog}
      effect=${effects && effects.effects[step.id]} rows=${counts.after[step.id]} form=${form && form.stepId === step.id ? form : null}
      flow=${isView(step) ? flowKey(base, steps, index) : null} save=${save} dim=${counts.dim.includes(step.id)} />`;
  } else if (board === 'start') {
    id = 'start';
    body = html`<${StartEditor} table=${table} catalog=${catalog} rows=${counts.start} />`;
  }
  return html`<aside class=${cx('fe', drafting && 'pb-draft')} style=${style} data-id=${id} aria-label="Editor"
      data-op=${step && !drafting ? (isView(step) ? `view.${step.params.type}` : step.op) : undefined}>
    ${body}
  </aside>`;
}
