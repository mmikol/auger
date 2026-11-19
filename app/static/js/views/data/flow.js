// The Flow view: the selected table's pipeline as a graph, left to right.
//
//   <Flow caseId tableId />      rendered with key = tableId inside .dv-path
//
//   inputs    the tables this one reads (a join shows two lines coming together); a click goes to that table
//   start     where the rows come from: a file, or the kind of table (Join, Group by ...)
//   steps     one node per step: icon, name, one line of its settings, the rows leaving it, on / off; a node
//             that fails is red and says why in place of its settings, the nodes after it are dimmed
//   end       the table as it stands
//   outputs   the tables made from this one, hanging from the step they read (a split shows two going apart)
//   +         on every link of the chain and before the end: the add menu (add-menu.js), opened next to it
//
// A click on a node selects it: the table preview below shows the rows as they leave it and the editor beside
// the graph (editor.js) opens its form, chart or view. The layout is automatic (flow-layout.js) until the person drags
// a node: then every node stands where it was put, kept per table (arrange.js, agent drag); Auto arrange (L) puts it
// back. The canvas pans, zooms and fits (graph.js).
//
// Keys (while the keyboard is on the graph or on nothing): arrows move along the graph, Enter edits (the
// keyboard goes into the editor; on a table node it opens that table), Delete or Backspace removes the step,
// Alt+Left / Alt+Right move it, / or A adds a node after it, Escape goes back to the end, 0 fits. Cmd/Ctrl+C,
// Cmd/Ctrl+V copy and paste steps (clipboard.js), Cmd/Ctrl+Z and Shift+Cmd/Ctrl+Z undo and redo (the shell).
//
// Selectors: li.pb[data-id=<step id>][data-op] with .is-selected / .is-off / .is-broken / .is-dim / .is-view;
// .pb-title, .pb-sum, .pb-rows, .pb-error, .pb-tools (the switch); li.pb.pb-source[data-id=start];
// li.pp-end[data-id=end]; li.fg-ghost[data-id=new] (the node being added); li.fg-table[data-table=<table id>]
// (.fg-in / .fg-out); button.pp-add[data-at=<index> | end].
//
//   <TableNode n table kind onOpen />   an input or output table as a node, for any view on the same graph
//   nodeIcon(step)                      the kit icon of a step (boards.js)

import { html, cx, useEffect, useMemo, useRef, useState } from '../../lib.js';
import { nearestInDirection } from '../../canvas-layout.js';
import { useShortcut } from '../../shortcuts.js';
import { formatCount } from '../../format.js';
import { Icon, IconButton, Switch } from '../../ui/index.js';
import { closeStepForm, getData, openStepForm, selectTable, useData } from './state.js';
import { useCatalog, useEffects, useTable, useTables } from './queries.js';
import { removeStep, reorderSteps, showBoard, switchStep } from './actions.js';
import { moved, stepSentence } from './panel-logic.js';
import { boardLabel, boardType, isView, nodeIcon } from './boards.js';
import { AddMenu } from './add-menu.js';
import { hasSettings, openSettings } from './preview.js';
import { pickBoard, useBoardPicked } from './clipboard.js';
import { flowRows, pipeline, place } from './flow-layout.js';
import { Graph, nodeBox, plusBox } from './graph.js';
import { useArrange } from './arrange.js';
import { registerView } from './views.js';
import { resetStepCode } from './code-actions.js';
import { isCodeStep, tableCodeTitle } from './code-lang.js';
import { hasForm, nodeSummary, repeatsRows, tableIcon } from './node-words.js';
import { NodeName } from './node-names.js';

const ARROWS = [['left', 'Previous node'], ['right', 'Next node'], ['up', 'Node above'], ['down', 'Node below']];

export { nodeIcon };

function sizeOf(table) {
  if (!table) return '';
  if (table.status === 'error') return 'Not built';
  if (table.status === 'blocked') return 'Waiting';
  if (table.rows == null || !table.columns) return '…';
  return `${formatCount(table.rows)} × ${formatCount(table.columns.length)}`;
}

export function TableNode({ n, table, onOpen }) {
  const name = table ? table.name : 'Deleted table';
  return html`<li class=${cx('fg-node fg-table', n.type === 'input' ? 'fg-in' : 'fg-out', table && table.status === 'error' && 'is-broken')} ...${nodeBox(n)}
      data-table=${n.table} role="button" tabIndex=${-1} title=${name} aria-label=${`Table ${name}`}
      onClick=${() => table && onOpen(n.table)}
      onKeyDown=${(event) => { if ((event.key === 'Enter' || event.key === ' ') && table) { event.preventDefault(); onOpen(n.table); } }}>
    <div class="pb-head"><${Icon} name=${tableIcon(table)} size=${14} class="pb-icon" /><span class="pb-title">${name}</span></div>
    <div class="pb-line"><span class="pb-sum"></span><span class="pb-rows">${sizeOf(table)}</span></div>
  </li>`;
}

function StepNode({ n, table, catalog, effect, rows, on, broken, dim, selected, onSelect, onFlip }) {
  const { step } = n;
  const view = isView(step);
  const picked = useBoardPicked(step.id);   // one of several steps picked to copy (clipboard.js)
  const kind = view ? boardType(step.params.type) : null;
  const title = boardLabel(step, catalog);
  const entry = !view && catalog ? catalog.steps.find((item) => item.op === step.op) : null;
  // the server's formal sentence without the name above it (node-words.js); the catalog's sentence when it says no more
  const summary = view ? nodeSummary(kind && kind.summary ? kind.summary(step.params) : '', title)
    : nodeSummary(stepSentence(step, table, effect, catalog), entry ? entry.label : title, entry ? entry.sentence : '');   // "Python: From Filter ..." under "pandas"
  return html`<li class=${cx('pb fg-node', selected && 'is-selected', !on && 'is-off', broken && 'is-broken', dim && 'is-dim', view && 'is-view', picked && 'is-picked')}
      ...${nodeBox(n)} data-op=${view ? `view.${step.params.type}` : step.op} tabIndex=${selected ? 0 : -1} aria-current=${selected ? 'true' : undefined}
      onClick=${(event) => { if (!pickBoard(event, table.id, step.id)) onSelect(); }}>
    <div class="pb-head">
      <span class="pb-n">${n.index + 1}</span>
      <${Icon} name=${nodeIcon(step)} size=${14} class="pb-icon" />
      <${NodeName} tableId=${table.id} stepId=${step.id} name=${step.name} formal=${title} kind=${view ? (kind ? kind.label : null) : null} />
      <div class="pb-tools" onClick=${(event) => event.stopPropagation()}>
        ${isCodeStep(step) && step.from && html`<${IconButton} size="sm" icon="undo" label="Reset to form" data-act="reset" tabIndex=${-1}
          onClick=${() => resetStepCode(table.id, step.id).catch(() => {})} />`}
        <${Switch} size="sm" checked=${on} onChange=${onFlip} label=${`${title}, step ${n.index + 1}: ${on ? 'on' : 'off'}`} tabIndex=${-1} />
      </div>
    </div>
    <div class="pb-line">
      ${broken
        ? html`<span class="pb-sum pb-error" role="alert" title=${table.error.message}><${Icon} name="error" size=${12} />${table.error.message}</span>`
        : html`<span class="pb-sum" title=${summary}>${summary}</span>`}
      ${rows != null && html`<span class="pb-rows">${formatCount(rows)} rows</span>`}
    </div>
  </li>`;
}

function StartNode({ n, table, catalog, rows, selected, onSelect }) {
  const kind = catalog && catalog.nodes.find((entry) => entry.kind === table.kind);
  const file = table.kind === 'source';
  const title = file ? 'File' : tableCodeTitle(table) || (kind ? kind.label : 'Table');   // a form table rewritten as code: "pandas" / "SQL"
  // where the rows come from, in the formal words of the server (state nodes[id].sentence): "orders.csv", "stores on store_id"
  const told = nodeSummary(table.sentence, kind && !file ? kind.label : title, file ? table.name : kind ? kind.sentence : '');
  return html`<li class=${cx('pb pb-source fg-node', selected && 'is-selected', table.error && !table.error.step_id && 'is-broken')} ...${nodeBox(n)}
      tabIndex=${selected ? 0 : -1} aria-current=${selected ? 'true' : undefined} onClick=${onSelect}>
    <div class="pb-head">
      <${Icon} name=${tableIcon(table)} size=${14} class="pb-icon" />
      <span class="pb-title" title=${title}>${title}</span>
      <div class="pb-tools" onClick=${(event) => event.stopPropagation()}>
        ${hasSettings(table) && html`<${IconButton} size="sm" icon=${file ? 'settings' : 'edit'} label=${file ? 'Import settings' : 'Edit'} data-act="edit" tabIndex=${-1} onClick=${() => openSettings(table)} />`}
      </div>
    </div>
    <div class="pb-line">
      ${table.error && !table.error.step_id
        ? html`<span class="pb-sum pb-error" role="alert" title=${table.error.message}><${Icon} name="error" size=${12} />${table.error.message}</span>`
        : html`<span class="pb-sum" title=${told}>${told}</span>`}
      ${repeatsRows(table) && html`<span class="pb-grew" role="img" aria-label="Repeated rows" data-tip="Repeated rows"><${Icon} name="copy" size=${12} /></span>`}
      ${rows != null && html`<span class="pb-rows">${formatCount(rows)} rows</span>`}
    </div>
  </li>`;
}

export function Flow({ tableId }) {
  const table = useTable(tableId);
  const tables = useTables();
  const effects = useEffects(tableId).data;
  const catalog = useCatalog().data;
  const board = useData((s) => s.board);
  const form = useData((s) => s.stepForm);
  const root = useRef(null);
  const [flips, setFlips] = useState({});
  const [adding, setAdding] = useState({ at: 'end', n: 0 });   // the + that carries the add menu; n counts requests to open it

  const steps = table ? table.steps : [];
  const order = steps.map((step) => step.id);
  const orderKey = order.join(' ');
  const failing = table && table.error ? table.error.step_id : null;
  const skipped = (table && table.skipped_steps) || [];
  const draft = form && !form.stepId ? (Number.isInteger(form.at) && form.at < steps.length ? form.at : steps.length) : -1;
  const graph = useMemo(() => pipeline(table, tables, { draft }), [table, tables, draft]);
  const auto = useMemo(() => place(graph), [graph]);
  const { geo, drag, arrange } = useArrange({ tableId, view: 'flow', geo: auto });   // where the person put the nodes (agent drag)
  const counts = useMemo(() => flowRows(table, effects), [table, effects]);
  const byId = useMemo(() => new Map(tables.map((t) => [t.id, t])), [tables]);
  const live = useRef(null);
  live.current = { steps, order, board, form, geo, table };

  // The selection follows the pipeline: a step that is gone lets go, one that is no longer the last is read at
  // its place. When steps were added after the selected last one (a hand edit in the preview), the end is shown.
  const before = useRef(order);
  useEffect(() => {
    const was = before.current;
    before.current = order;
    const now = getData().board;
    const added = !!now && was[was.length - 1] === now && order.length > was.length && order[was.length - 1] === now;
    showBoard(tableId, added ? null : now);
  }, [orderKey, failing, skipped.join(' ')]);

  const nodeEl = (id) => root.current && root.current.querySelector(`.fg-node[data-id="${CSS.escape(id)}"]`);
  const focusNode = (id) => {
    const el = nodeEl(id);
    if (!el) return;
    el.focus({ preventScroll: true });
    el.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  };
  /** Open the form of the selected step beside the graph, or close the one that is open when it has none. */
  const formFor = (stepId) => {
    const step = live.current.steps.find((s) => s.id === stepId) || null;
    const entry = step && !isView(step) && catalog ? catalog.steps.find((item) => item.op === step.op) : null;
    const open = getData().stepForm;
    if (hasForm(entry) && !isCodeStep(step)) {   // a pandas or SQL node has no form here: its code is Map's
      // quiet: the form does not take the keyboard, the arrow keys keep walking the graph
      if (!open || open.stepId !== step.id) openStepForm({ op: step.op, params: step.params, stepId: step.id, quiet: true });
    } else if (open) closeStepForm();
  };
  /** Select a node of the chain: the preview reads it, the editor opens what it holds. */
  const select = (id) => {
    const stepId = id === 'end' ? null : id;
    showBoard(tableId, stepId);
    formFor(stepId);
    focusNode(id || 'end');
  };
  // Selected from elsewhere (Keep or Remove in a view, a node just added, Undo): the editor shows that node, and a
  // form open for another step closes; its own form opens from its Edit button (or a click on the node). A node that
  // is being added keeps its form until it is applied or cancelled.
  useEffect(() => {
    const open = getData().stepForm;
    // the live selection, not this render's: keys may have selected (and opened) the next node already
    if (open && open.stepId && open.stepId !== getData().board) closeStepForm();
  }, [board]);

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
    if (from === to || from < 0 || to < 0 || to >= order.length) return;
    reorderSteps(tableId, moved(order, from, to)).catch(() => {});
  };
  const remove = (step) => {
    if (form && form.stepId === step.id) closeStepForm();
    removeStep(tableId, step.id).catch(() => {});
  };

  // ---- the add menu: one menu, carried by the + that was asked for
  const openAdd = (at) => setAdding((old) => ({ at: String(at), n: old.n + 1 }));
  useEffect(() => {
    if (!adding.n) return;
    const button = root.current && root.current.querySelector(`.pp-add[data-at="${adding.at}"]`);
    if (button) button.click();
  }, [adding.n]);

  // ---- keys: only while the keyboard is on the graph or on nothing, never inside the editor, a form or the grid
  const onGraph = () => {
    const el = document.activeElement;
    return !!table && !getData().sheet && (!el || el === document.body || (!!root.current && root.current.contains(el)));
  };
  const index = () => live.current.order.indexOf(live.current.board);
  const selected = () => live.current.steps[index()] || null;
  const here = () => {
    const el = document.activeElement && document.activeElement.closest ? document.activeElement.closest('.fg-node') : null;
    return el && root.current.contains(el) ? el.dataset.id : live.current.board || 'end';
  };
  const walk = (dir) => {
    const { positions, nodes } = live.current.geo;
    const from = here();
    const aside = { up: 'left', down: 'right' }[dir];
    const next = nearestInDirection(positions, from, dir) || (aside && nearestInDirection(positions, from, aside));
    const node = next && nodes.find((n) => n.id === next);
    if (!node) return;
    if (node.type === 'input' || node.type === 'output' || node.type === 'draft') focusNode(next);
    else select(next);
  };
  const enter = () => {
    const id = here();
    const node = live.current.geo.nodes.find((n) => n.id === id);
    if (!node) return;
    if (node.type === 'input' || node.type === 'output') { selectTable(node.table); return; }
    if (node.type === 'start') { openSettings(live.current.table); return; }
    if (node.type !== 'step') return;
    if (getData().board !== id || !getData().stepForm) select(id);
    const into = () => {
      const first = document.querySelector('.fe .dp-form-fields input, .fe .dp-form-fields select, .fe .dp-form-fields textarea, .fe .pb-body input, .fe .pb-body button, .fe .pb-body [tabindex="0"]');
      if (first) first.focus();
    };
    requestAnimationFrame(() => requestAnimationFrame(into));
  };
  const add = () => {
    const now = index();
    const { board: at } = live.current;
    openAdd(at === 'start' && order.length ? 0 : now < 0 || now === order.length - 1 ? 'end' : now + 1);
  };
  const group = 'Nodes';
  for (const [dir, label] of ARROWS) useShortcut(dir, () => walk(dir), { label, group, when: onGraph });
  useShortcut('enter', enter, { label: 'Edit node', group, when: onGraph });
  useShortcut(['backspace', 'delete'], () => remove(selected()), { label: 'Delete node', group, when: () => onGraph() && !!selected() });
  useShortcut(['alt+left', 'alt+up'], () => move(index(), index() - 1), { label: 'Move node earlier', group, when: () => onGraph() && !!selected() });
  useShortcut(['alt+right', 'alt+down'], () => move(index(), index() + 1), { label: 'Move node later', group, when: () => onGraph() && !!selected() });
  useShortcut(['/', 'a'], add, { label: 'Add', group, when: () => !!table && !getData().sheet });
  // a form that opened with its node (quiet) has not taken the keyboard: Escape on the graph still lets go. Escape
  // inside the editor (a chart's options, a view's own list) is the editor's.
  // A node being added whose form has not taken the keyboard yet is cancelled by it.
  const quietForm = () => !live.current.form || (live.current.form.quiet && !!live.current.form.stepId);
  const drafting = () => !!live.current.form && !live.current.form.stepId;
  const letGo = () => (drafting() ? closeStepForm() : select('end'));
  useShortcut('escape', letGo, { label: 'Last node', group, when: () => onGraph() && (drafting() || (quietForm() && !!live.current.board)) });
  // Escape on the graph lets go at once, also while the selected step's form is open beside it.
  const keyDown = (event) => {
    if (event.key !== 'Escape' || event.defaultPrevented || !live.current.board || !event.target.closest('.fg-node')) return;
    event.preventDefault();
    event.stopPropagation();
    select('end');
  };

  if (!table) return null;
  const node = (n) => {
    if (n.type === 'input' || n.type === 'output') return html`<${TableNode} key=${n.id} n=${n} table=${byId.get(n.table)} onOpen=${selectTable} />`;
    if (n.type === 'start') {
      return html`<${StartNode} key="start" n=${n} table=${table} catalog=${catalog} rows=${counts.start} selected=${board === 'start'} onSelect=${() => select('start')} />`;
    }
    if (n.type === 'end') {
      return html`<li key="end" class=${cx('pp-end fg-node', !board && 'is-selected', graph.nodes.some((other) => other.from === 'end') && 'has-next')} ...${nodeBox(n)} tabIndex=${!board ? 0 : -1}
          aria-current=${!board ? 'true' : undefined} onClick=${() => select('end')}>
        <div class="pb-head"><${Icon} name="table" size=${14} class="pb-icon" /><span class="pb-title">End</span></div>
        <div class="pb-line"><span class="pb-sum"></span><span class="pb-rows">${sizeOf(table)}</span></div>
      </li>`;
    }
    if (n.type === 'draft') {
      const entry = catalog ? (form.kind ? catalog.nodes.find((item) => item.kind === form.kind) : catalog.steps.find((item) => item.op === form.op)) : null;
      return html`<li key="new" class="pb fg-node fg-ghost" ...${nodeBox(n)} tabIndex=${-1}>
        <div class="pb-head"><${Icon} name="plus" size=${14} class="pb-icon" /><span class="pb-title">${entry ? entry.label : 'New'}</span></div>
      </li>`;
    }
    const { step } = n;
    const on = flips[step.id] === undefined ? step.enabled !== false : flips[step.id];
    return html`<${StepNode} key=${step.id} n=${n} table=${table} catalog=${catalog} effect=${effects && effects.effects[step.id]}
      rows=${counts.after[step.id]} on=${on} broken=${step.id === failing} dim=${counts.dim.includes(step.id)} selected=${board === step.id}
      onSelect=${() => select(step.id)} onFlip=${(next) => flip(step, next)} />`;
  };
  const plus = (edge) => {
    const at = String(edge.add);
    const attrs = { class: 'pp-add', 'data-at': at, 'aria-label': 'Add', 'data-tip': 'Add', 'data-tip-keys': '/', ...plusBox(edge) };
    if (at !== adding.at) return html`<button key=${`add:${at}`} type="button" ...${attrs} onClick=${() => openAdd(at)}><${Icon} name="plus" size=${12} /></button>`;
    return html`<${AddMenu} key=${`add:${at}`} tableId=${tableId} at=${at === 'end' ? null : Number(at)}
      trigger=${(props) => html`<button type="button" ...${attrs} ...${props}><${Icon} name="plus" size=${12} /></button>`} />`;
  };

  return html`<div class="pp" ref=${root} onKeyDown=${keyDown}>
    <${Graph} geo=${geo} node=${node} plus=${plus} reveal=${form && !form.stepId ? 'new' : board || 'end'} home="end" label="Nodes"
      drag=${drag} arrange=${arrange} onBackground=${() => { if (draft < 0) select('end'); }} />
  </div>`;
}

registerView('flow', { label: 'Flow', View: Flow });
