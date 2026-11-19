// Pipeline canvas (SPEC 11.6): the graph of a case's tables, driven only by props.
//
//   <PipelineCanvas nodes selected onSelect onOpen onMove onRename onAction onTidy />
//
//   nodes       [{id, name, kind, inputs: [ids], pos: {x, y} | null, rows, cols, status, error}]
//               kind: source | join | append | group | pivot | unpivot | sql      status: ok | error | blocked | pending
//               error: a sentence, or {message}
//   selected    id | null
//   onSelect(id)   click, arrow keys, an edge                  onOpen(id)   Enter, or double-click off the name
//   onMove(id, {x, y})   a card was dropped, or Alt+arrow moved it   onRename(id, name)   F2 or double-click the name
//   onTidy()             clear every saved position
//   onAction(id, 'fix')                              the Fix button of a broken table
//   onAction(id, 'delete', {cascade, dependents})    Delete / Backspace; asked first only when tables depend on it
//
//   <ConfirmDelete name dependents onCancel onConfirm />   the question asked before a delete that takes other
//               tables with it (dependents: their names), for hosts that offer Delete in a menu of their own
//
// Edges come from each node's inputs. Pan, zoom and card drags write to the DOM directly and commit on
// release, so nothing re-renders while the pointer moves. The component fills its parent's height.
import {html, useState, useEffect, useLayoutEffect, useRef, useMemo, cx, uid, isTyping} from './lib.js';
import {numberFormat} from './locale.js';
import {LIMITS} from './limits.js';
import {
  CARD_W, CARD_H, ZOOM_MIN, ZOOM_MAX,
  layout, edgesOf, edgePath, ancestorsOf, descendantsOf, blockerOf,
  nearestInDirection, boundsOf, fitView, zoomAbout, clampView, revealView,
} from './canvas-layout.js';

const DRAG_START = 4;       // pixels the pointer travels before a press becomes a drag
const NUDGE = 24;           // world px a card moves per Alt+arrow press
const READABLE = 0.75;      // the first view never shrinks cards below this; Fit may
const ZOOM_STEP = 1.25;

/** kind -> [type shown in the legend, word read out]. Pivot and Unpivot are drawn as summaries. */
const KIND = {
  source: ['file', 'File'], join: ['join', 'Join'], append: ['stack', 'Stack'], group: ['summary', 'Summary'],
  pivot: ['summary', 'Pivot'], unpivot: ['summary', 'Unpivot'], sql: ['sql', 'SQL'],
};
const LEGEND = [['file', 'File'], ['join', 'Join'], ['stack', 'Stack'], ['summary', 'Summary'], ['sql', 'SQL']];
const ARROWS = {ArrowLeft: 'left', ArrowRight: 'right', ArrowUp: 'up', ArrowDown: 'down'};

const GLYPHS = {
  file: () => html`<rect x="2.5" y="3" width="11" height="10" rx="1.5" /><path d="M2.5 6.5h11M6.5 6.5V13" />`,
  join: () => html`<circle cx="6" cy="8" r="3.75" /><circle cx="10" cy="8" r="3.75" />`,
  stack: () => html`<rect x="2.5" y="2.5" width="11" height="4.5" rx="1.25" /><rect x="2.5" y="9" width="11" height="4.5" rx="1.25" />`,
  summary: () => html`<path d="M12 5V3.5H4.5L8.5 8l-4 4.5H12V11" />`,
  sql: () => html`<path d="M5.5 5l-3 3 3 3M10.5 5l3 3-3 3M9 3.5l-2 9" />`,
  alert: () => html`<path d="M8 2.2l6.2 10.9H1.8z" /><path d="M8 6.4v3.2M8 11.4v.2" />`,
  clock: () => html`<circle cx="8" cy="8" r="5.75" /><path d="M8 4.8V8l2.2 1.5" />`,
  chevron: () => html`<path d="M6 3.5L10.5 8 6 12.5" />`,
  drop: () => html`<path d="M8 2.5v7.5M4.8 7L8 10.2 11.2 7M2.8 12.2v1.3h10.4v-1.3" />`,
};

function Icon({name, size = 16}) {
  return html`<svg class="pc-icon pc-icon--${name}" width=${size} height=${size} viewBox="0 0 16 16" aria-hidden="true">${GLYPHS[name]()}</svg>`;
}

const NUMBER = {format: n => numberFormat().format(n)};   // the page's locale (locale.js)
const plural = (n, one, many) => `${NUMBER.format(n)} ${n === 1 ? one : many}`;
const typeOf = node => (KIND[node.kind] || KIND.source)[0];
const posKey = pos => (pos ? `${pos.x},${pos.y}` : '');
const errorText = node => (typeof node.error === 'string' ? node.error : node.error?.message) || 'Not built.';

function sizeText(node) {
  if (node.rows == null) return node.kind === 'source' ? 'Reading…' : 'Working…';
  const rows = plural(node.rows, 'row', 'rows');
  return node.cols == null ? rows : `${rows} · ${plural(node.cols, 'column', 'columns')}`;
}

/** The size as the card shows it: "24,070 × 15" (rows × columns); the words are the card's tooltip and its label. */
const shapeText = node => (node.rows == null || node.cols == null
  ? sizeText(node) : `${NUMBER.format(node.rows)} × ${NUMBER.format(node.cols)}`);

/** What a screen reader says for a card: name, type, state and what it feeds. */
function spoken(node, {waitingOn, feeds}) {
  const state = node.status === 'error' ? `broken: ${errorText(node)}`
    : node.status === 'blocked' ? `waiting on ${waitingOn}`
    : node.status === 'pending' ? `${sizeText(node)}, refreshing` : sizeText(node);
  return [
    node.name, KIND[node.kind]?.[1] || 'Table', state,
    feeds.length ? `feeds ${feeds.join(', ')}` : '',
  ].filter(Boolean).join(', ');
}

function Rename({name, onDone}) {
  const el = useRef(null), done = useRef(false);
  useEffect(() => { el.current.focus(); el.current.select(); }, []);
  const end = value => {
    if (done.current) return;
    done.current = true;
    onDone(value);
  };
  const onKey = e => {
    if (e.key !== 'Enter' && e.key !== 'Escape') return;
    e.preventDefault();
    e.stopPropagation();
    end(e.key === 'Enter' ? e.target.value : null);
  };
  return html`<input ref=${el} class="pc-rename" value=${name} maxlength=${LIMITS.NAME_TABLE_CHARS} spellcheck=${false} autocomplete="off"
    aria-label=${`New name for ${name}`} onKeyDown=${onKey} onBlur=${e => end(e.target.value)} />`;
}

function Card({node, x, y, tabbable, selected, lineage, waitingOn, feeds, renaming, onRenamed, onFix}) {
  const type = typeOf(node);
  const broken = node.status === 'error';
  // A note runs over two lines; the <i> keeps the end of the second line clear for the Fix button.
  const line = broken ? html`<span class="pc-card__note is-error" title=${errorText(node)}>
        <span><i /><${Icon} name="alert" size=${12} />${errorText(node)}</span></span>`
    : node.status === 'blocked' ? html`<span class="pc-card__note" title=${`Waiting on ${waitingOn}`}>
        <span><${Icon} name="clock" size=${12} />Waiting on ${waitingOn}</span></span>`
    : html`<span class="pc-card__line"><span title=${sizeText(node)}>${shapeText(node)}</span></span>`;
  return html`
    <div class=${cx('pc-node', `pc-node--${type}`, {
           'is-selected': selected, 'is-lineage': lineage, 'is-error': node.status === 'error',
           'is-waiting': node.status === 'blocked', 'has-note': broken || node.status === 'blocked'})}
         data-id=${node.id} style=${{transform: `translate(${x}px, ${y}px)`}}>
      <div class="pc-card" role="button" tabindex=${tabbable ? 0 : -1}
           aria-label=${spoken(node, {waitingOn, feeds})} aria-current=${selected ? 'true' : null}>
        <${Icon} name=${type} />
        <span class="pc-card__name" title=${node.name}>${node.name}</span>
        ${line}
      </div>
      ${renaming && html`<${Rename} name=${node.name} onDone=${onRenamed} />`}
      ${broken && html`<button type="button" class="pc-fix" aria-label=${`Fix ${node.name}`} onClick=${onFix}>Fix</button>`}
      ${node.status === 'pending' && html`<span class="pc-progress" />`}
    </div>`;
}

export function ConfirmDelete({name, dependents, onCancel, onConfirm}) {
  const el = useRef(null), confirmed = useRef(false), heading = useMemo(() => uid('pc-dialog'), []);
  useEffect(() => { el.current.showModal(); }, []);
  const confirm = () => {
    confirmed.current = true;
    el.current.close();
  };
  const listed = dependents.slice(0, 4).join(', ') + (dependents.length > 4 ? ` and ${dependents.length - 4} more` : '');
  return html`
    <dialog class="pc-dialog" ref=${el} aria-labelledby=${heading}
            onClose=${() => (confirmed.current ? onConfirm() : onCancel())}
            onKeyDown=${e => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); confirm(); } }}>
      <h2 id=${heading}>Delete ${name}?</h2>
      <p>${dependents.length === 1
        ? html`Also deleted: <b>${listed}</b>`
        : html`Also deleted, ${dependents.length} tables: <b>${listed}</b>`}</p>
      <div class="pc-dialog__actions">
        <button type="button" class="pc-btn" autofocus onClick=${() => el.current.close()}>Cancel</button>
        <button type="button" class="pc-btn pc-btn--danger" onClick=${confirm}>Delete ${dependents.length + 1} tables</button>
      </div>
    </dialog>`;
}

function Legend() {
  return html`
    <ul class="pc-legend" aria-label="Table types">
      ${LEGEND.map(([type, word]) => html`
        <li key=${type} class="pc-node--${type}" title=${word}><${Icon} name=${type} /><span>${word}</span></li>`)}
    </ul>`;
}

export function PipelineCanvas(props) {
  const {nodes = [], selected = null} = props;
  const empty = nodes.length === 0;
  const api = useRef(props);
  api.current = props;

  const nudged = useRef(null);                         // the last Alt+arrow step: {id, drawn, pos}
  const [moved, setMoved] = useState({});              // drops the host has not answered yet: {id: {pos, was}}
  const [renaming, setRenaming] = useState(null);
  const [asking, setAsking] = useState(null);          // delete confirmation: {id, dependents}
  const [focused, setFocused] = useState(null);
  const [zoom, setZoom] = useState(1);
  const hint = useMemo(() => uid('pc-hint'), []);

  const geo = useMemo(() => {
    const shown = nodes.map(n => (moved[n.id]?.was === posKey(n.pos) ? {...n, pos: moved[n.id].pos} : n));
    const positions = layout(shown);
    const byId = new Map(nodes.map(n => [n.id, n]));
    const feeds = new Map(nodes.map(n => [n.id, []]));
    for (const n of nodes) for (const input of new Set(n.inputs || [])) feeds.get(input)?.push(n.name);
    const cards = Object.values(positions).map(p => ({...p, w: CARD_W, h: CARD_H}));
    return {positions, byId, feeds, edges: edgesOf(shown, positions), bounds: boundsOf(cards), anyMoved: shown.some(n => n.pos)};
  }, [nodes, moved]);
  const live = useRef(geo);
  live.current = geo;

  const lineage = useMemo(() => (selected ? ancestorsOf(nodes, selected) : new Set()), [nodes, selected]);

  const viewEl = useRef(null), worldEl = useRef(null);
  const view = useRef({tx: 0, ty: 0, k: 1});
  const room = useRef({w: 0, h: 0});
  const fitted = useRef(false);
  const gesture = useRef(null);
  const dragged = useRef(false);                       // swallow the click that ends a drag
  const clicked = useRef(null);                        // a card picked with the pointer is already in view

  const nodeEl = id => worldEl.current?.querySelector(`.pc-node[data-id="${CSS.escape(id)}"]`);
  const focusCard = id => nodeEl(id)?.querySelector('.pc-card')?.focus({preventScroll: true});
  const cardRect = id => ({...live.current.positions[id], w: CARD_W, h: CARD_H});
  const name = id => geo.byId.get(id)?.name;
  const has = id => geo.byId.has(id);

  const show = (next, glide = false) => {
    const v = clampView(next, live.current.bounds, room.current);
    view.current = v;
    const el = worldEl.current;
    if (el) {
      el.classList.toggle('is-gliding', glide);
      el.style.transform = `translate(${Math.round(v.tx)}px, ${Math.round(v.ty)}px) scale(${v.k})`;
    }
    setZoom(v.k);
  };
  const fit = (options, glide = true) => {
    if (live.current.bounds && room.current.w) show(fitView(live.current.bounds, room.current, options), glide);
  };
  const reveal = (id, glide = true) => {
    if (live.current.positions[id]) show(revealView(view.current, cardRect(id), room.current), glide);
  };
  const zoomBy = factor => show(zoomAbout(view.current, view.current.k * factor, room.current.w / 2, room.current.h / 2), true);
  const firstFit = () => {
    if (fitted.current || !live.current.bounds || !room.current.w) return;
    fitted.current = true;
    fit({min: READABLE}, false);
    reveal(api.current.selected, false);
  };

  // Viewport size: fit once when there is something to show, afterwards only keep the canvas in reach.
  useLayoutEffect(() => {
    const el = viewEl.current;
    if (!el) return undefined;
    const measure = () => {
      room.current = {w: el.clientWidth, h: el.clientHeight};
      if (fitted.current) show(view.current); else firstFit();
    };
    const watcher = new ResizeObserver(measure);
    watcher.observe(el);
    measure();
    return () => watcher.disconnect();
  }, []);

  useLayoutEffect(() => {
    if (empty) fitted.current = false; else firstFit();
  }, [empty]);

  // Wheel pans; Ctrl/Cmd + wheel (a pinch on a trackpad) zooms about the cursor.
  useEffect(() => {
    const el = viewEl.current;
    if (!el) return undefined;
    const onWheel = e => {
      e.preventDefault();
      const unit = e.deltaMode === 1 ? 16 : 1, v = view.current;
      if (e.ctrlKey || e.metaKey) {
        const box = el.getBoundingClientRect();
        const step = Math.max(-24, Math.min(24, e.deltaY * unit));
        show(zoomAbout(v, v.k * Math.exp(-0.01 * step), e.clientX - box.left, e.clientY - box.top));
      } else {
        const sideways = e.shiftKey && !e.deltaX;
        show({k: v.k, tx: v.tx - (sideways ? e.deltaY : e.deltaX) * unit, ty: v.ty - (sideways ? 0 : e.deltaY) * unit});
      }
    };
    el.addEventListener('wheel', onWheel, {passive: false});
    return () => el.removeEventListener('wheel', onWheel);
  }, []);

  // Keep the selected table in view when the selection comes from the keyboard or from outside.
  const at = geo.positions[selected];
  useEffect(() => {
    if (!at || !fitted.current) return;
    if (clicked.current === selected) clicked.current = null; else reveal(selected);
  }, [selected, at?.x, at?.y]);

  // Forget a drop once the host has answered it (its pos changed), so a later Tidy cannot bring it back.
  useEffect(() => {
    const stale = Object.keys(moved).filter(id => !has(id) || moved[id].was !== posKey(geo.byId.get(id).pos));
    if (stale.length) setMoved(m => Object.fromEntries(Object.entries(m).filter(([id]) => !stale.includes(id))));
  }, [nodes, moved]);

  // If the focused table disappears (deleted, undone), move focus to the current one instead of losing it.
  const gone = focused !== null && !has(focused);
  useEffect(() => {
    if (!gone) return;
    setFocused(null);
    if (document.activeElement === document.body) focusCard(api.current.selected);
  }, [gone]);

  const firstId = useMemo(() => Object.keys(geo.positions).sort((a, b) =>
    geo.positions[a].x - geo.positions[b].x || geo.positions[a].y - geo.positions[b].y)[0], [geo]);
  const roving = has(selected) ? selected : has(focused) ? focused : firstId;

  const select = id => {
    if (id !== selected) api.current.onSelect?.(id);
  };

  // A card drag moves the card and its edges in the DOM; `undo` puts back what was written before committing.
  const beginDrag = g => {
    const {edges} = live.current;
    const home = g.el.style.transform;
    g.undo = [() => { g.el.style.transform = home; }];
    g.wires = [];
    for (const edge of edges) {
      if (edge.from !== g.id && edge.to !== g.id) continue;
      for (const path of worldEl.current.querySelectorAll(`[data-edge="${CSS.escape(edge.key)}"] path`)) {
        const d = path.getAttribute('d');
        g.undo.push(() => path.setAttribute('d', d));
        g.wires.push({edge, path});
      }
    }
  };
  const dragTo = (g, p) => {
    g.to = p;
    g.el.style.transform = `translate(${p.x}px, ${p.y}px)`;
    const where = id => (id === g.id ? p : live.current.positions[id]);
    for (const {edge, path} of g.wires) path.setAttribute('d', edgePath(where(edge.from), where(edge.to), edge.slot, edge.count));
  };
  const endGesture = commit => {
    const g = gesture.current;
    gesture.current = null;
    if (!g?.active) return;
    dragged.current = true;
    delete viewEl.current.dataset.gesture;
    if (viewEl.current.hasPointerCapture(g.pointer)) viewEl.current.releasePointerCapture(g.pointer);
    if (g.kind !== 'card') return;
    g.undo.forEach(undo => undo());
    if (!commit) return;
    const pos = {x: Math.round(g.to.x), y: Math.round(g.to.y)};
    setMoved(m => ({...m, [g.id]: {pos, was: posKey(live.current.byId.get(g.id)?.pos)}}));
    api.current.onMove?.(g.id, pos);
  };

  const onPointerDown = e => {
    dragged.current = false;
    if (e.button !== 0 || e.target.closest('button, input, .pc-edge')) return;
    const el = e.target.closest('.pc-node');
    const from = el ? live.current.positions[el.dataset.id] : {x: view.current.tx, y: view.current.ty};
    gesture.current = {kind: el ? 'card' : 'pan', id: el?.dataset.id, el, from, x: e.clientX, y: e.clientY,
                       pointer: e.pointerId, active: false};
  };
  const onPointerMove = e => {
    const g = gesture.current;
    if (!g || e.pointerId !== g.pointer) return;
    const dx = e.clientX - g.x, dy = e.clientY - g.y;
    if (!g.active) {
      if (!(e.buttons & 1)) gesture.current = null;      // the button was let go outside the canvas
      if (!gesture.current || Math.hypot(dx, dy) < DRAG_START) return;
      g.active = true;
      viewEl.current.setPointerCapture(g.pointer);
      viewEl.current.dataset.gesture = g.kind;
      if (g.kind === 'card') beginDrag(g);
    }
    if (g.kind === 'pan') show({k: view.current.k, tx: g.from.x + dx, ty: g.from.y + dy});
    else dragTo(g, {x: g.from.x + dx / view.current.k, y: g.from.y + dy / view.current.k});
  };
  const onClick = e => {
    if (dragged.current || e.target.closest('button, input')) return;
    const id = e.target.closest('.pc-node')?.dataset.id;
    if (!id || id === selected) return;
    clicked.current = id;
    select(id);
  };
  const onDblClick = e => {
    const id = e.target.closest('.pc-node')?.dataset.id;
    if (!id || e.target.closest('button, input')) return;
    if (e.target.closest('.pc-card__name')) setRenaming(id); else api.current.onOpen?.(id);
  };
  const onCardKey = (e, id) => {
    if (ARROWS[e.key] && e.altKey) {
      // The keyboard's way to drag a card: one step in that direction, saved like a drop.
      // Presses can come faster than the card is drawn again: the next step starts where the last one ended.
      const drawn = geo.positions[id], last = nudged.current;
      const from = last && last.id === id && last.drawn.x === drawn.x && last.drawn.y === drawn.y ? last.pos : drawn;
      const [dx, dy] = {left: [-1, 0], right: [1, 0], up: [0, -1], down: [0, 1]}[ARROWS[e.key]];
      const pos = {x: Math.round(from.x + dx * NUDGE), y: Math.round(from.y + dy * NUDGE)};
      nudged.current = {id, drawn, pos};
      setMoved(m => ({...m, [id]: {pos, was: posKey(geo.byId.get(id)?.pos)}}));
      api.current.onMove?.(id, pos);
    } else if (ARROWS[e.key]) {
      const next = nearestInDirection(geo.positions, id, ARROWS[e.key]);
      if (next) focusCard(next);
      if (next) select(next);
    } else if (e.key === 'Enter') {
      api.current.onOpen?.(id);
    } else if (e.key === 'F2') {
      setRenaming(id);
    } else if (e.key === 'Delete' || e.key === 'Backspace') {
      const dependents = [...descendantsOf(nodes, id)];
      if (dependents.length) setAsking({id, dependents});
      else api.current.onAction?.(id, 'delete', {cascade: false, dependents});
    } else {
      return;
    }
    e.preventDefault();
  };
  const onKeyDown = e => {
    if (isTyping(e) || e.ctrlKey || e.metaKey || e.target.closest('dialog')) return;
    if (e.altKey) {
      if (ARROWS[e.key] && e.target.classList.contains('pc-card')) onCardKey(e, e.target.closest('.pc-node').dataset.id);
    } else if (e.key === 'Escape' && gesture.current?.active) {
      endGesture(false);
    } else if (e.key === '0' && !empty) {
      e.preventDefault();
      fit();
    } else if (e.target.classList.contains('pc-card')) {
      onCardKey(e, e.target.closest('.pc-node').dataset.id);
    }
  };
  const onFocus = e => {
    if (e.target.classList.contains('pc-card')) setFocused(e.target.closest('.pc-node').dataset.id);
  };
  const renamed = (id, value) => {
    setRenaming(null);
    focusCard(id);
    const clean = (value || '').trim();
    if (clean && clean !== name(id)) api.current.onRename?.(id, clean);
  };
  const tidy = () => {
    setMoved({});
    api.current.onTidy?.();
  };
  const answerDelete = confirmed => {
    const {id, dependents} = asking;
    setAsking(null);
    if (confirmed) api.current.onAction?.(id, 'delete', {cascade: true, dependents});
  };

  const box = geo.bounds && {x: geo.bounds.x - 400, y: geo.bounds.y - 400, w: geo.bounds.w + 800, h: geo.bounds.h + 800};
  const tinted = edge => edge.to === selected || lineage.has(edge.to);

  const graph = html`
    <div class="pc-view" ref=${viewEl} tabindex="-1" onPointerDown=${onPointerDown} onPointerMove=${onPointerMove}
         onPointerUp=${() => endGesture(true)} onPointerCancel=${() => endGesture(false)}
         onClick=${onClick} onDblClick=${onDblClick} onFocusCapture=${onFocus}>
      <div class="pc-world" ref=${worldEl} role="group" aria-label="Tables" aria-describedby=${hint}>
        ${box && html`
          <svg class="pc-edges" viewBox="${box.x} ${box.y} ${box.w} ${box.h}"
               style=${{left: `${box.x}px`, top: `${box.y}px`, width: `${box.w}px`, height: `${box.h}px`}}>
            ${[...geo.edges].sort((a, b) => tinted(a) - tinted(b)).map(edge => {
              const d = edgePath(geo.positions[edge.from], geo.positions[edge.to], edge.slot, edge.count, edge.via);
              return html`
                <g key=${edge.key} class=${cx('pc-edge', tinted(edge) && 'is-lineage')} data-edge=${edge.key}
                   onClick=${() => select(edge.to)}>
                  <title>${name(edge.from)} feeds ${name(edge.to)}</title>
                  <path class="pc-edge__line" d=${d} /><path class="pc-edge__hit" d=${d} />
                </g>`;
            })}
          </svg>`}
        ${nodes.map(node => html`
          <${Card} key=${node.id} node=${node} x=${geo.positions[node.id].x} y=${geo.positions[node.id].y}
                   tabbable=${node.id === roving} selected=${node.id === selected} lineage=${lineage.has(node.id)}
                   waitingOn=${name(blockerOf(nodes, node.id)) || 'another table'} feeds=${geo.feeds.get(node.id)}
                   renaming=${renaming === node.id} onRenamed=${value => renamed(node.id, value)}
                   onFix=${() => api.current.onAction?.(node.id, 'fix')} />`)}
      </div>
      <p class="pc-sr" id=${hint}>Arrows: move · Enter: rows · F2: rename · Delete · Alt+arrow: move table · 0: fit</p>
      ${empty && html`
        <div class="pc-empty">
          <${Icon} name="drop" size=${24} />
          <strong>Drop files here</strong>
        </div>`}
    </div>`;

  return html`
    <section class="pc" aria-label="Map of tables" onKeyDown=${onKeyDown}>
      ${graph}
      <div class="pc-bar"><${Legend} /></div>
      ${!empty && html`
        <div class="pc-tools" role="group" aria-label="Zoom and layout">
          <button type="button" class="pc-tool" onClick=${() => fit()}>Fit <kbd>0</kbd></button>
          <button type="button" class="pc-tool" disabled=${!geo.anyMoved} onClick=${tidy}>Tidy</button>
          <span class="pc-zoom">
            <button type="button" class="pc-tool" aria-label="Zoom out" disabled=${zoom <= ZOOM_MIN} onClick=${() => zoomBy(1 / ZOOM_STEP)}>−</button>
            <button type="button" class="pc-tool pc-zoom__level" title="Back to 100%" aria-label=${`Zoom ${Math.round(zoom * 100)}%: reset`}
                    onClick=${() => zoomBy(1 / view.current.k)}>${Math.round(zoom * 100)}%</button>
            <button type="button" class="pc-tool" aria-label="Zoom in" disabled=${zoom >= ZOOM_MAX} onClick=${() => zoomBy(ZOOM_STEP)}>+</button>
          </span>
        </div>`}
      ${asking && html`
        <${ConfirmDelete} name=${name(asking.id)} dependents=${asking.dependents.map(name)}
                          onCancel=${() => answerDelete(false)} onConfirm=${() => answerDelete(true)} />`}
    </section>`;
}
