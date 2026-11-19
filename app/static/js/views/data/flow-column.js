// The Flow view in the Vertical layout (layout.js): the selected table's pipeline read top to bottom, as a column of
// cards as wide as the room (COLUMN.flow.max at most) with a "+" on the link between two cards. The Horizontal
// layout is flow.js; this module registers the Flow view as whichever of the two the layout says.
//
//   <FlowColumn caseId tableId />   rendered with key = tableId inside .dv-graph, on graph.js (dir 'down')
//
//   start      File, or the kind of table (Join, Union ...), its settings in one line and the rows; the tables it
//              reads as chips (a click selects that table); Import settings / Edit
//   a step     number, icon, formal name, rows leaving it, on / off; its settings in one line (or its error); the
//              tables made from it as chips. Edit (or Enter, or a double click) opens its form INLINE, under the
//              card's line (step-form.js); Apply or Cancel / Escape closes it. A step of code offers Reset to form
//              and Open in Map (code-flow.js). Selecting a card does not open its form: the column stays still while
//              it is walked. There is no editor beside the column (index.js shows it in the Horizontal layout only).
//   a view     Chart, Histogram, Pivot table, Stats, Table, Checks, Note (boards.js registry): its body INLINE, as
//              tall as params.height (else the kind's height), drawn once the card comes near the screen. The grip
//              under it drags the height (Up / Down on the grip: 16 px, with Shift 64 px), saved as params.height
//              (the server keeps it without an undo step). Keep / Remove on what is picked inside add a preview
//              filter chip to the table below (view-picks.js, SPEC 37); its Save as step adds the Filter card.
//   end        the table as it stands; the tables made from the whole table as chips
//   a new node the dashed card at its place, with its form inline (step-form.js, or table-form.js for a Join ...)
//
// A card is as tall as what it holds: each card is measured (ResizeObserver) and the column placed again, so a form
// that grows pushes the cards under it down.
//
// Keys (the keyboard on the column or on nothing): Up / Down the previous / next card; Right / Left walk the chips
// of the selected card (Enter opens that table); Enter edits (on the start: its settings; on a view: into its body);
// Delete / Backspace removes the step; Alt+Up / Alt+Down move it; / or A adds after it; Escape cancels a node being
// added, else selects End; 0 fits. Cmd/Ctrl+click and Shift+click pick several cards (clipboard.js).
//
// Selectors: .pp.fv; li.fv-card.fg-node[data-id][data-op] (.pb for start and steps, .is-selected .is-off .is-broken
// .is-dim .is-view .is-editing .is-picked); .pb-title .pb-sum .pb-rows .pb-tools [data-act=edit | delete | earlier |
// later]; .fv-body (a view's body) and .fv-grip (its height); .fv-form (a form inline); .fv-chips
// button.fv-chip[data-table][data-side=in | out]; li.pb-source[data-id=start]; li.pp-end[data-id=end];
// li.fg-ghost[data-id=new]; button.pp-add[data-at].

import { html, cx, clamp, Component, useEffect, useLayoutEffect, useMemo, useRef, useState } from '../../lib.js';
import { useShortcut } from '../../shortcuts.js';
import { formatCount } from '../../format.js';
import { Icon, IconButton, Switch } from '../../ui/index.js';
import { closeStepForm, getData, openStepForm, selectTable, useData } from './state.js';
import { useCatalog, useEffects, useTable, useTables } from './queries.js';
import { removeStep, reorderSteps, showBoard, switchStep } from './actions.js';
import { viewPicks } from './view-picks.js';
import { moved, stepSentence } from './panel-logic.js';
import { boardLabel, boardType, flowKey, isView, nodeIcon } from './boards.js';
import { AddMenu } from './add-menu.js';
import { hasSettings, openSettings } from './preview.js';
import { pickBoard, useBoardPicked } from './clipboard.js';
import { flowRows, pipeline, place } from './flow-layout.js';
import { Graph, plusBox } from './graph.js';
import { Flow } from './flow.js';
import { registerView } from './views.js';
import { StepForm } from './step-form.js';
import { TableForm } from './table-form.js';
import { PythonTools } from './code-flow.js';
import { isCodeStep, tableCodeTitle } from './code-lang.js';
import { useBase, useViewSaver } from './editor.js';
import { hasForm, nodeSummary, repeatsRows, tableIcon } from './node-words.js';
import { TableChips, useLayout, useRoom, walkChips } from './layout.js';
import { NodeName } from './node-names.js';
import { CARD, COLUMN, VIEW, cardHeight, columnWidth, viewHeight } from './layout-logic.js';


const ARROWS = { up: 'Previous node', down: 'Next node', left: 'Previous table', right: 'Next table' };

function sizeOf(table) {
  if (!table) return '';
  if (table.status === 'error') return 'Not built';
  if (table.status === 'blocked') return 'Waiting';
  if (table.rows == null || !table.columns) return '…';
  return `${formatCount(table.rows)} × ${formatCount(table.columns.length)}`;
}

const cardBox = (n) => ({ 'data-id': n.id, style: { transform: `translate(${n.x}px, ${n.y}px)`, width: `${n.w}px` } });

/** A card drawn again only when one of its own props changes: 200 cards stay quick to select. */
class Pure extends Component {
  shouldComponentUpdate(next) {
    return Object.keys(next).some((key) => next[key] !== this.props[key]);
  }

  render({ is: Card, ...props }) {
    return html`<${Card} ...${props} />`;
  }
}

/** Called for a view card while it is far from the screen: its body is drawn once it comes within a screen of it. */
function useNear(ref) {
  const [near, setNear] = useState(false);
  useEffect(() => {
    const el = ref.current;
    if (near || !el) return undefined;
    if (typeof IntersectionObserver === 'undefined') { setNear(true); return undefined; }
    const view = el.closest('.fg-view');
    const watch = new IntersectionObserver((entries) => {
      if (entries.some((entry) => entry.isIntersecting)) { setNear(true); watch.disconnect(); }
    }, { root: view, rootMargin: '600px 0px 600px 0px' });
    watch.observe(el);
    return () => watch.disconnect();
  }, [near]);
  return near;
}

function InlineView({ caseId, table, step, kind, flow, act }) {
  const host = useRef(null);
  const near = useNear(host);
  const [dragged, setDragged] = useState(null);
  const saved = step.params.height;
  useEffect(() => { setDragged(null); }, [saved]);
  const height = viewHeight(step.params, kind, dragged);
  const names = useRef(getData().columns).current;
  const picks = viewPicks(table.id, step.id);   // view-picks.js: what a pick and Keep / Remove do, in one place

  const grip = (event) => {
    if (event.button !== 0) return;
    event.preventDefault();   // the press goes on to the canvas (graph.js), which ends its first open and does not pan
    const el = event.currentTarget;
    const from = event.clientY;
    const was = height;
    const zoom = act.current.zoom();
    let now = was;
    el.setPointerCapture(event.pointerId);
    const move = (e) => { now = viewHeight(step.params, kind, was + (e.clientY - from) / zoom); setDragged(now); };
    const up = () => {
      el.removeEventListener('pointermove', move);
      el.removeEventListener('pointerup', up);
      el.removeEventListener('pointercancel', up);
      if (now !== was) act.current.save(step.id, { height: now });
    };
    el.addEventListener('pointermove', move);
    el.addEventListener('pointerup', up);
    el.addEventListener('pointercancel', up);
  };
  const gripKey = (event) => {
    const by = { ArrowUp: -1, ArrowDown: 1 }[event.key];
    if (!by) return;
    event.preventDefault();   // prevented: the column's arrow keys (shortcuts.js) leave it alone; the canvas settles
    const now = viewHeight(step.params, kind, height + by * (event.shiftKey ? 4 * VIEW.step : VIEW.step));
    setDragged(now);
    act.current.save(step.id, { height: now });
  };

  return html`<div class="fv-body pb-body" ref=${host} style=${{ height: `${height}px` }}>
      ${near && html`<${kind.Body} caseId=${caseId} tableId=${table.id} stepId=${step.id} at=${step.id} flow=${flow} params=${step.params}
        spec=${step.params.spec} height=${height} names=${names} onChange=${(patch) => act.current.save(step.id, patch)} ...${picks} />`}
    </div>
    <div class="fv-grip" role="separator" aria-orientation="horizontal" aria-label="Height" aria-valuenow=${height}
      aria-valuemin=${(kind && kind.minHeight) || VIEW.least} aria-valuemax=${VIEW.most} tabIndex=${0} data-tip="Height"
      onPointerDown=${grip} onKeyDown=${gripKey} onClick=${(event) => event.stopPropagation()}></div>`;
}

function StepCard({ caseId, n, table, catalog, effect, rows, on, broken, dim, selected, form, flow, act, byId }) {
  const { step } = n;
  const view = isView(step);
  const picked = useBoardPicked(step.id);
  const kind = view ? boardType(step.params.type) : null;
  const title = boardLabel(step, catalog);
  const entry = !view && catalog ? catalog.steps.find((item) => item.op === step.op) : null;
  const summary = view ? nodeSummary(kind && kind.summary ? kind.summary(step.params) : '', title)
    : nodeSummary(stepSentence(step, table, effect, catalog), title, entry ? entry.sentence : '');
  const code = isCodeStep(step) || !!step.from;   // pandas or SQL (code-lang.js): its code is Map's
  const editable = !view && !code && hasForm(entry);
  const open = view && !!kind && on && !dim && !broken;
  const last = table.steps.length - 1;
  return html`<li class=${cx('fv-card pb fg-node', selected && 'is-selected', !on && 'is-off', broken && 'is-broken', dim && 'is-dim', view && 'is-view',
      picked && 'is-picked', form && 'is-editing')} ...${cardBox(n)} data-op=${view ? `view.${step.params.type}` : step.op}
      tabIndex=${selected ? 0 : -1} aria-current=${selected ? 'true' : undefined}
      onClick=${(event) => { if (event.target.closest('.fv-form, .fv-body, .fv-grip')) return; if (!pickBoard(event, table.id, step.id)) act.current.select(step.id); }}
      onDblClick=${(event) => { if (!event.target.closest('.fv-form, .fv-body, .fv-grip, button')) act.current.edit(step.id); }}>
    <div class="pb-head">
      <span class="pb-n">${n.index + 1}</span>
      <${Icon} name=${nodeIcon(step)} size=${14} class="pb-icon" />
      <${NodeName} tableId=${table.id} stepId=${step.id} name=${step.name} formal=${title} kind=${view ? (kind ? kind.label : null) : null} />
      <div class="pb-tools" onClick=${(event) => event.stopPropagation()}>
        ${code && html`<${PythonTools} table=${table} step=${step} />`}
        ${editable && html`<${IconButton} size="sm" icon="edit" label="Edit" data-act="edit" pressed=${!!form} tabIndex=${-1} onClick=${() => act.current.edit(step.id)} />`}
        <${IconButton} size="sm" icon="chevron-up" label="Move earlier" data-act="earlier" class="fv-more" tabIndex=${-1} disabled=${n.index === 0}
          onClick=${() => act.current.move(n.index, n.index - 1)} />
        <${IconButton} size="sm" icon="chevron-down" label="Move later" data-act="later" class="fv-more" tabIndex=${-1} disabled=${n.index === last}
          onClick=${() => act.current.move(n.index, n.index + 1)} />
        <${IconButton} size="sm" icon="trash" label="Delete" data-act="delete" class="fv-more" tabIndex=${-1} onClick=${() => act.current.remove(step.id)} />
        <${Switch} size="sm" checked=${on} onChange=${(next) => act.current.flip(step, next)} label=${`${title}, step ${n.index + 1}: ${on ? 'on' : 'off'}`} tabIndex=${-1} />
      </div>
    </div>
    <div class="pb-line">
      ${broken
        ? html`<span class="pb-sum pb-error" role="alert" title=${table.error.message}><${Icon} name="error" size=${12} />${table.error.message}</span>`
        : html`<span class="pb-sum" title=${summary}>${summary}</span>`}
      ${rows != null && html`<span class="pb-rows">${formatCount(rows)} rows</span>`}
    </div>
    ${form && html`<div class="fv-form pb-body"><${StepForm} key=${step.id} tableId=${table.id} form=${form} onClose=${closeStepForm} /></div>`}
    ${open && html`<${InlineView} key=${step.id} caseId=${caseId} table=${table} step=${step} kind=${kind} flow=${flow} act=${act} />`}
    <${TableChips} items=${n.outputs} side="out" byId=${byId} />
  </li>`;
}

function StartCard({ n, table, catalog, rows, selected, act, byId }) {
  const kind = catalog && catalog.nodes.find((entry) => entry.kind === table.kind);
  const file = table.kind === 'source';
  const title = file ? 'File' : tableCodeTitle(table) || (kind ? kind.label : 'Table');   // a form table rewritten as code: "pandas" / "SQL"
  const told = nodeSummary(table.sentence, title, file ? table.name : kind ? kind.sentence : '');
  const failed = table.error && !table.error.step_id;
  return html`<li class=${cx('fv-card pb pb-source fg-node', selected && 'is-selected', failed && 'is-broken')} ...${cardBox(n)} data-op=${table.kind}
      tabIndex=${selected ? 0 : -1} aria-current=${selected ? 'true' : undefined} onClick=${() => act.current.select('start')}
      onDblClick=${(event) => { if (!event.target.closest('button')) openSettings(table); }}>
    <div class="pb-head">
      <${Icon} name=${tableIcon(table)} size=${14} class="pb-icon" />
      <span class="pb-title" title=${title}>${title}</span>
      <div class="pb-tools" onClick=${(event) => event.stopPropagation()}>
        ${table.kind === 'python' || tableCodeTitle(table) ? html`<${PythonTools} table=${table} />`
          : hasSettings(table) && html`<${IconButton} size="sm" icon=${file ? 'settings' : 'edit'} label=${file ? 'Import settings' : 'Edit'} data-act="edit" tabIndex=${-1} onClick=${() => openSettings(table)} />`}
      </div>
    </div>
    <div class="pb-line">
      ${failed
        ? html`<span class="pb-sum pb-error" role="alert" title=${table.error.message}><${Icon} name="error" size=${12} />${table.error.message}</span>`
        : html`<span class="pb-sum" title=${told}>${told}</span>`}
      ${repeatsRows(table) && html`<span class="pb-grew" role="img" aria-label="Repeated rows" data-tip="Repeated rows"><${Icon} name="copy" size=${12} /></span>`}
      ${rows != null && html`<span class="pb-rows">${formatCount(rows)} rows</span>`}
    </div>
    <${TableChips} items=${n.inputs} side="in" byId=${byId} />
    <${TableChips} items=${n.outputs} side="out" byId=${byId} />
  </li>`;
}

function EndCard({ n, table, selected, act, byId }) {
  return html`<li class=${cx('fv-card pp-end fg-node', selected && 'is-selected', n.outputs && n.outputs.length && 'has-next')} ...${cardBox(n)}
      tabIndex=${selected ? 0 : -1} aria-current=${selected ? 'true' : undefined} onClick=${() => act.current.select('end')}>
    <div class="pb-head"><${Icon} name="table" size=${14} class="pb-icon" /><span class="pb-title">End</span></div>
    <div class="pb-line"><span class="pb-sum"></span><span class="pb-rows">${sizeOf(table)}</span></div>
    <${TableChips} items=${n.outputs} side="out" byId=${byId} />
  </li>`;
}

function DraftCard({ n, table, catalog, form }) {
  const entry = catalog ? (form.kind ? catalog.nodes.find((item) => item.kind === form.kind) : catalog.steps.find((item) => item.op === form.op)) : null;
  const at = Number.isInteger(form.at) && form.at < table.steps.length ? form.at : table.steps.length;
  return html`<li class="fv-card pb fg-node fg-ghost is-editing" ...${cardBox(n)} data-op=${form.kind || form.op} tabIndex=${-1}>
    <div class="pb-head">
      <${Icon} name="plus" size=${14} class="pb-icon" /><span class="pb-title">${entry ? entry.label : 'New'}</span>
      <div class="pb-tools"><${IconButton} size="sm" icon="close" label="Cancel" data-act="close" onClick=${closeStepForm} /></div>
    </div>
    <div class="fv-form pb-body">
      ${form.kind
        ? html`<${TableForm} key=${`${form.kind}:${at}`} tableId=${table.id} form=${form} onClose=${closeStepForm} />`
        : html`<${StepForm} key=${`${form.op}:${at}`} tableId=${table.id} form=${form} onClose=${closeStepForm} />`}
    </div>
  </li>`;
}

/** The heights of the cards as drawn: one ResizeObserver for the column; a change places the column again. */
function useHeights(root) {
  const [tall, setTall] = useState({});
  const watch = useRef(null);
  const seen = useRef(new WeakSet());
  useEffect(() => {
    if (typeof ResizeObserver === 'undefined') return undefined;
    watch.current = new ResizeObserver((entries) => {
      const next = {};
      for (const entry of entries) {
        const el = entry.target;
        if (!el.isConnected || !el.dataset.id) continue;
        const box = entry.borderBoxSize && entry.borderBoxSize[0];
        next[el.dataset.id] = Math.ceil(box ? box.blockSize : el.offsetHeight);
      }
      setTall((old) => (Object.keys(next).some((id) => old[id] !== next[id]) ? { ...old, ...next } : old));
    });
    return () => watch.current.disconnect();
  }, []);
  // every card drawn is watched once
  useLayoutEffect(() => {
    if (!watch.current || !root.current) return;
    for (const el of root.current.querySelectorAll('li.fv-card')) {
      if (!seen.current.has(el)) { seen.current.add(el); watch.current.observe(el); }
    }
  });
  return tall;
}

export function FlowColumn({ caseId, tableId }) {
  const table = useTable(tableId);
  const tables = useTables();
  const effects = useEffects(tableId).data;
  const catalog = useCatalog().data;
  const board = useData((s) => s.board);
  const form = useData((s) => s.stepForm);
  const base = useBase(table);
  const root = useRef(null);
  const graphApi = useRef(null);
  const act = useRef({});
  const [flips, setFlips] = useState({});
  const [adding, setAdding] = useState({ at: 'end', n: 0 });
  const room = useRoom(root, !!table);
  const tall = useHeights(root);

  const steps = table ? table.steps : [];
  const save = useViewSaver(tableId, steps);
  const order = steps.map((step) => step.id);
  const orderKey = order.join(' ');
  const failing = table && table.error ? table.error.step_id : null;
  const skipped = (table && table.skipped_steps) || [];
  const draft = form && !form.stepId ? (Number.isInteger(form.at) && form.at < steps.length ? form.at : steps.length) : -1;
  const graph = useMemo(() => pipeline(table, tables, { draft, chips: true }), [table, tables, draft]);
  const width = columnWidth(room, COLUMN.flow);
  const geo = useMemo(() => place(graph, {
    dir: 'down', w: width, h: CARD, gapX: 0, gapY: COLUMN.gapY,
    sizeOf: (n) => ({ w: width, h: tall[n.id] || cardHeight(n, boardType) }),
  }), [graph, width, tall]);
  const counts = useMemo(() => flowRows(table, effects), [table, effects]);
  const byId = useMemo(() => new Map(tables.map((t) => [t.id, t])), [tables]);
  const live = useRef(null);
  live.current = { steps, order, board, form, geo, table, catalog };

  // The selection follows the pipeline (as in flow.js): a step that is gone lets go; steps added after the selected
  // last one show the end.
  const before = useRef(order);
  useEffect(() => {
    const was = before.current;
    before.current = order;
    const now = getData().board;
    const added = !!now && was[was.length - 1] === now && order.length > was.length && order[was.length - 1] === now;
    showBoard(tableId, added ? null : now);
  }, [orderKey, failing, skipped.join(' ')]);
  // A form opened quietly by selecting a node in the Horizontal layout is a selection here, not an open form.
  useEffect(() => {
    const open = getData().stepForm;
    if (open && open.quiet && open.stepId) closeStepForm();
  }, []);
  // Selected from elsewhere (Keep, a node just added, Undo): a form open for another step closes.
  useEffect(() => {
    const open = getData().stepForm;
    if (open && open.stepId && open.stepId !== getData().board) closeStepForm();
  }, [board]);
  // A form that closes gives the keyboard back to its card.
  const formOf = form && form.stepId ? form.stepId : null;
  const wasForm = useRef(formOf);
  useEffect(() => {
    const was = wasForm.current;
    wasForm.current = formOf;
    if (was && !formOf && getData().board === was && (!document.activeElement || document.activeElement === document.body)) focusCard(was);
  }, [formOf]);

  const cardEl = (id) => root.current && root.current.querySelector(`li.fv-card[data-id="${CSS.escape(id)}"]`);
  function focusCard(id) {
    const el = cardEl(id);
    if (!el) return;
    el.focus({ preventScroll: true });
    el.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  }
  const select = (id) => {
    const stepId = id === 'end' ? null : id;
    showBoard(tableId, stepId);
    const open = getData().stepForm;
    if (open && open.stepId && open.stepId !== stepId) closeStepForm();
    focusCard(id || 'end');
  };
  const edit = (stepId) => {
    const step = live.current.steps.find((s) => s.id === stepId);
    if (!step) return;
    if (getData().board !== stepId) showBoard(tableId, stepId);
    if (isView(step)) {
      const into = () => { const el = cardEl(stepId); const first = el && el.querySelector('.fv-body button, .fv-body input, .fv-body select, .fv-body [tabindex="0"]'); if (first) first.focus(); };
      requestAnimationFrame(into);
      return;
    }
    const entry = live.current.catalog ? live.current.catalog.steps.find((item) => item.op === step.op) : null;
    if (isCodeStep(step) || step.from || !hasForm(entry)) return;
    const open = getData().stepForm;
    if (open && open.stepId === stepId && !open.quiet) { closeStepForm(); return; }
    openStepForm({ op: step.op, params: step.params, stepId });
  };
  const flip = async (step, on) => {
    setFlips((old) => ({ ...old, [step.id]: on }));
    try {
      await switchStep(tableId, step.id, on);
    } catch {
      // The store has shown the reason; the switch goes back to what the server holds.
    }
    setFlips(({ [step.id]: done, ...rest }) => rest);
  };
  const move = (from, to) => {
    const now = live.current.order;
    if (from === to || from < 0 || to < 0 || to >= now.length) return;
    reorderSteps(tableId, moved(now, from, to)).catch(() => {});
  };
  const remove = (stepId) => {
    const open = getData().stepForm;
    if (open && open.stepId === stepId) closeStepForm();
    removeStep(tableId, stepId).catch(() => {});
  };
  act.current = { select, edit, flip, move, remove, save, zoom: () => (graphApi.current ? graphApi.current.zoom() : 1) };

  // ---- the add menu: one menu, carried by the + that was asked for
  const openAdd = (at) => setAdding((old) => ({ at: String(at), n: old.n + 1 }));
  useEffect(() => {
    if (!adding.n) return;
    const button = root.current && root.current.querySelector(`.pp-add[data-at="${adding.at}"]`);
    if (button) button.click();
  }, [adding.n]);

  // ---- keys: only while the keyboard is on the column (not in a form or a view's body) or on nothing
  const onColumn = () => {
    const el = document.activeElement;
    if (!table || getData().sheet) return false;
    if (!el || el === document.body) return true;
    return !!root.current && root.current.contains(el) && !el.closest('.fv-form, .fv-body, input, textarea, select, [contenteditable]');
  };
  const here = () => {
    const el = document.activeElement && document.activeElement.closest ? document.activeElement.closest('li.fv-card') : null;
    return el && root.current.contains(el) ? el.dataset.id : live.current.board || 'end';
  };
  const chainIds = () => live.current.geo.nodes.map((n) => n.id).filter((id) => id !== 'new');
  const along = (by) => {
    const chain = chainIds();
    const at = chain.indexOf(here());
    const next = chain[clamp((at < 0 ? chain.length - 1 : at) + by, 0, chain.length - 1)];
    if (next) select(next);
  };
  const across = (by) => {
    const card = cardEl(here());
    if (card) walkChips([...card.querySelectorAll('.fv-chip')], by, card);
  };
  const enter = () => {
    const el = document.activeElement;
    if (el && el.classList && el.classList.contains('fv-chip') && root.current.contains(el)) { el.click(); return; }
    const id = here();
    if (id === 'start') { openSettings(live.current.table); return; }
    if (id === 'end') return;
    edit(id);
  };
  const index = () => live.current.order.indexOf(live.current.board);
  const selected = () => live.current.steps[index()] || null;
  const add = () => {
    const now = index();
    const at = live.current.board;
    openAdd(at === 'start' && order.length ? 0 : now < 0 || now === order.length - 1 ? 'end' : now + 1);
  };
  const group = 'Nodes';
  useShortcut('up', () => along(-1), { label: ARROWS.up, group, when: onColumn });
  useShortcut('down', () => along(1), { label: ARROWS.down, group, when: onColumn });
  useShortcut('left', () => across(-1), { label: ARROWS.left, group, when: onColumn });
  useShortcut('right', () => across(1), { label: ARROWS.right, group, when: onColumn });
  useShortcut('enter', enter, { label: 'Edit node', group, when: onColumn });
  useShortcut(['backspace', 'delete'], () => remove(selected().id), { label: 'Delete node', group, when: () => onColumn() && !!selected() });
  useShortcut(['alt+up', 'alt+left'], () => move(index(), index() - 1), { label: 'Move node earlier', group, when: () => onColumn() && !!selected() });
  useShortcut(['alt+down', 'alt+right'], () => move(index(), index() + 1), { label: 'Move node later', group, when: () => onColumn() && !!selected() });
  useShortcut(['/', 'a'], add, { label: 'Add', group, when: () => !!table && !getData().sheet && onColumn() });
  const drafting = () => !!live.current.form && !live.current.form.stepId;
  useShortcut('escape', () => (drafting() ? closeStepForm() : select('end')), {
    label: 'Last node', group, when: () => onColumn() && (drafting() || !!live.current.board),
  });

  if (!table) return null;
  const node = (n) => {
    if (n.type === 'start') return html`<${Pure} key="start" is=${StartCard} n=${n} table=${table} catalog=${catalog} rows=${counts.start} selected=${board === 'start'} act=${act} byId=${byId} />`;
    if (n.type === 'end') return html`<${Pure} key="end" is=${EndCard} n=${n} table=${table} selected=${!board} act=${act} byId=${byId} />`;
    if (n.type === 'draft') return html`<${Pure} key="new" is=${DraftCard} n=${n} table=${table} catalog=${catalog} form=${form} />`;
    const { step } = n;
    const on = flips[step.id] === undefined ? step.enabled !== false : flips[step.id];
    return html`<${Pure} key=${step.id} is=${StepCard} caseId=${caseId} n=${n} table=${table} catalog=${catalog} effect=${effects && effects.effects[step.id]}
      rows=${counts.after[step.id]} on=${on} broken=${step.id === failing} dim=${counts.dim.includes(step.id)} selected=${board === step.id}
      form=${form && form.stepId === step.id ? form : null} flow=${isView(step) ? flowKey(base, steps, n.index) : null} act=${act} byId=${byId} />`;
  };
  const plus = (edge) => {
    const at = String(edge.add);
    const attrs = { class: 'pp-add', 'data-at': at, 'aria-label': 'Add', 'data-tip': 'Add', 'data-tip-keys': '/', ...plusBox(edge) };
    if (at !== adding.at) return html`<button key=${`add:${at}`} type="button" ...${attrs} onClick=${() => openAdd(at)}><${Icon} name="plus" size=${12} /></button>`;
    return html`<${AddMenu} key=${`add:${at}`} tableId=${tableId} at=${at === 'end' ? null : Number(at)}
      trigger=${(props) => html`<button type="button" ...${attrs} ...${props}><${Icon} name="plus" size=${12} /></button>`} />`;
  };

  return html`<div class="pp fv" ref=${root}>
    <${Graph} geo=${geo} node=${node} plus=${plus} reveal=${form && !form.stepId ? 'new' : board || 'end'} home="end" label="Nodes"
      dir="down" fitLeast=${1} follow=${false} apiRef=${graphApi} onBackground=${() => { if (draft < 0) select('end'); }} />
  </div>`;
}

/** The Flow view: the graph left to right, or this column, as the layout says. */
function FlowByLayout(props) {
  const layout = useLayout();
  return layout === 'vertical' ? html`<${FlowColumn} ...${props} />` : html`<${Flow} ...${props} />`;
}

registerView('flow', { label: 'Flow', View: FlowByLayout });
