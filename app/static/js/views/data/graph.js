// A canvas for a placed graph: links drawn as curves, nodes drawn by the caller, pan, zoom and fit. It knows
// nothing about tables or steps; the Flow view and the Map view both draw on it.
//
//   <Graph geo node plus reveal label class apiRef onBackground edgeClass dir fitLeast />
//     geo        what flow-layout.js place() returns: {nodes: [{id, x, y, w, h, ...}], edges: [{key, d, at, ...}], bounds}
//     dir        'right' (default) or 'down': the direction geo was placed in (place({dir})). It sets data-dir on .fg
//                (the ports of css/flow.css and css/layout.css), which node is first (below) and, for 'down', that a
//                graph less tall than the room stands at its top, in the middle across
//     fitLeast   the least zoom a first open fits to (FIT_LEAST); 1 = never zoom out on the first open (the
//                Vertical layout, whose cards are as wide as the room)
//     follow     true (default): the canvas follows the selected node when it moves; false: only when the selection
//                changes (the Vertical layout: a card dragged taller above it must not scroll the column away)
//     node(n)    -> the element of one node. Put ...nodeBox(n) on it: it places the element and marks it as a
//                node (class fg-node, data-id) so that a press on it is not a pan.
//     plus(e)    -> what stands in the middle of a chain link (edge.at), or nothing. Put ...plusBox(e) on it.
//     reveal     the id of the node to keep in sight (the selected one): the canvas scrolls to it when it
//                changes or moves
//     home       the id `reveal` has when nothing was chosen (End); see "first open" below
//     label      the accessible name of the list of nodes
//     apiRef     a ref that receives {fit(), zoomTo(k), reveal(id), zoom()}
//     onBackground()   a click on the empty canvas
//     edgeClass(e)     -> a class name for a link, or nothing
//     drag       (agent drag) null, or {grip, picks(), onDrop(ids, dx, dy), port}: nodes can be dragged anywhere (the
//                Horizontal layout only). A press on a node (inside `grip`, a selector; default the whole node; never on a
//                button, a box or a switch) that moves 4 px picks it up, with every node of picks() when it is one of
//                them; the nodes, their links and their "+" follow the pointer on the 8 px grid without a render; on the
//                drop onDrop gets the ids and the move in canvas px (the caller saves the places), and the click that
//                ends it does nothing else
//     arrange    (agent drag) null, or {run(), moved}: the Auto arrange button beside Fit (disabled while nothing was
//                moved)
//   nodeBox(n) / plusBox(e)   the props that place a node / a "+" (plusBox marks it data-edge-at = the link's key)
//
// The canvas is a scrolling box: a pan is the browser's own scroll (wheel, trackpad, scroll bars, a drag of
// the empty canvas, and whatever brings a focused node into sight), so nothing is rendered while it moves. A
// vertical wheel moves sideways when there is nothing above or below. Ctrl/Cmd + wheel or a pinch zooms about
// the pointer; the zoom is written to two styles, the nodes are not rendered again. 0 fits. A graph that is
// less tall than the room stands in the middle of it.
//
// First open (until the person scrolls, zooms, clicks, presses a key or the selection changes): a graph that fits
// the room at 100 % shows as it is; one that fits at FIT_LEAST or more is fitted; a larger one stays at 100 % and
// shows its first node (the leftmost, then the topmost: the first table read, or the start), and then the
// selection when one was chosen (`reveal` is not `home`). The selection can always be reached by scrolling, and the
// canvas follows it as soon as it changes. A graph that grows while it opens (code arriving, a pane resized) is
// placed again by the same rule.

import { html, cx, clamp, useEffect, useLayoutEffect, useRef, useState } from '../../lib.js';
import { ZOOM_MAX, ZOOM_MIN } from '../../canvas-layout.js';
import { Icon } from '../../ui/index.js';
import { linkRight } from './flow-layout.js';
import { snap } from './arrange-logic.js';

const DRAG_START = 4;
const ZOOM_STEP = 1.25;
const PAD = 24;
const FOOT = 44;          // the room under the graph (css/flow.css .fg-size): the zoom buttons stand there
export const FIT_LEAST = 0.6;   // a first open fits a graph wider than the room when it shows at this zoom or more
const SOLID = '.fg-node, button, input, select, textarea, a, [popover]';   // what a click on the canvas is not "on nothing" for

export const nodeBox = (n) => ({ 'data-id': n.id, style: { transform: `translate(${n.x}px, ${n.y}px)`, width: `${n.w}px`, height: `${n.h}px` } });
export const plusBox = (e) => ({ 'data-edge-at': e.key, style: { transform: `translate(${e.at.x}px, ${e.at.y}px)` } });
const NOT_A_GRIP = 'button, input, select, textarea, a, label, [role="switch"], [contenteditable], .fv-chips';   // a press there is the control's

function ZoomTools({ hook, fit, zoomTo, now, arrange }) {
  const [zoom, setZoom] = useState(1);
  hook.current = setZoom;
  return html`<div class="fg-tools" role="group" aria-label="Zoom">
    <button type="button" class="fg-tool" data-act="fit" data-tip="Fit" data-tip-keys="0" onClick=${fit}>Fit</button>
    ${arrange && html`<button type="button" class="fg-tool fg-arrange" data-act="arrange" aria-label="Auto arrange" data-tip="Auto arrange"
      data-tip-keys="l" disabled=${!arrange.moved} onClick=${arrange.run}><${Icon} name="arrange" size=${14} /></button>`}
    <button type="button" class="fg-tool" data-act="zoom-out" aria-label="Zoom out" disabled=${zoom <= ZOOM_MIN} onClick=${() => zoomTo(now() / ZOOM_STEP)}>−</button>
    <button type="button" class="fg-tool fg-zoom" data-act="zoom-reset" aria-label=${`Zoom ${Math.round(zoom * 100)}%`} onClick=${() => zoomTo(1)}>${Math.round(zoom * 100)}%</button>
    <button type="button" class="fg-tool" data-act="zoom-in" aria-label="Zoom in" disabled=${zoom >= ZOOM_MAX} onClick=${() => zoomTo(now() * ZOOM_STEP)}>+</button>
  </div>`;
}

/** How a graph of `bounds` first shows in a room of `w` x `h` (both without the padding): 'as-is' at 100 %,
 *  'fit' (with the zoom `k`), or 'lead' (100 %, the first node in sight). Pure; tests in data-flow.test.mjs. */
export function firstShow(bounds, w, h, least = FIT_LEAST) {
  if (!bounds || !(w > 0) || !(h > 0)) return { how: 'as-is', k: 1 };
  const k = Math.min(w / bounds.w, h / bounds.h);
  if (k >= 1) return { how: 'as-is', k: 1 };
  if (k >= least) return { how: 'fit', k };
  return { how: 'lead', k: 1 };
}

/** The first node of a placed graph: the leftmost, then the topmost; with dir 'down' the topmost, then the leftmost. */
export const leadOf = (nodes, dir = 'right') => nodes.reduce((best, n) => {
  if (!best) return n;
  const [a, b, c, d] = dir === 'down' ? [n.y, best.y, n.x, best.x] : [n.x, best.x, n.y, best.y];
  return a < b || (a === b && c < d) ? n : best;
}, null);

export function Graph({ geo, node, plus = null, reveal = null, home = null, label = 'Nodes', class: cls, apiRef = null, edgeClass = null, onBackground = null, dir = 'right', fitLeast = FIT_LEAST, follow = true, drag = null, arrange = null }) {
  const viewEl = useRef(null);
  const fitEl = useRef(null);
  const worldEl = useRef(null);
  const k = useRef(1);
  const zoomSet = useRef(null);   // the zoom buttons' own state: a zoom renders them, never the nodes
  const gesture = useRef(null);
  const dragged = useRef(false);
  const pressedEmpty = useRef(false);   // the pointer went down on the empty canvas
  const live = useRef(geo);
  live.current = geo;
  live.dir = dir;
  live.fitLeast = fitLeast;
  live.drag = dir === 'right' ? drag : null;   // nodes are dragged in the Horizontal layout only (the Vertical one is fixed)
  const moving = useRef(null);   // a node being dragged (agent drag): see nodeDown
  const held = useRef(null);     // a node just dropped: {id, x, y (its new place), box (on screen)}, held there by scrolling
  const lift = useRef(0);        // px the graph stands above (-) or below (+) the middle of a room taller than it

  /** Write the zoom: the size of the scrolled content and the scale of the world. */
  const paint = () => {
    const b = live.current.bounds;
    if (!b || !fitEl.current) return;
    fitEl.current.style.width = `${Math.ceil(b.w * k.current)}px`;
    fitEl.current.style.height = `${Math.ceil(b.h * k.current)}px`;
    worldEl.current.style.transform = `scale(${k.current}) translate(${-b.x}px, ${-b.y}px)`;
    // a graph less tall than the room stands in its middle; after a drop it is held where it was (agent drag): `lift`
    // moves it up or down within the room, never beyond it
    const el = viewEl.current;
    const spare = el ? Math.max(0, (el.clientHeight - PAD - FOOT - b.h * k.current) / 2) : 0;
    const y = clamp(lift.current, -spare, spare);
    fitEl.current.style.top = y ? `${y}px` : '';
    if (zoomSet.current) zoomSet.current(k.current);
  };
  /** Zoom to `next`, keeping the point of the canvas under (px, py) of the view where it is. */
  const zoomTo = (next, px = null, py = null) => {
    const el = viewEl.current;
    const was = k.current;
    const now = clamp(next, ZOOM_MIN, ZOOM_MAX);
    if (!el || now === was) return;
    const x = px === null ? el.clientWidth / 2 : px;
    const y = py === null ? el.clientHeight / 2 : py;
    const box = fitEl.current.getBoundingClientRect();
    const view = el.getBoundingClientRect();
    const wx = (view.left + x - box.left) / was;   // the point of the world under the pointer
    const wy = (view.top + y - box.top) / was;
    k.current = now;
    paint();
    const after = fitEl.current.getBoundingClientRect();
    el.scrollLeft += after.left + wx * now - (view.left + x);
    el.scrollTop += after.top + wy * now - (view.top + y);
  };
  const fitTo = () => {
    const el = viewEl.current;
    const b = live.current.bounds;
    if (!el || !b) return;
    lift.current = 0;
    k.current = clamp(Math.min((el.clientWidth - 2 * PAD) / b.w, (el.clientHeight - PAD - FOOT) / b.h), ZOOM_MIN, 1);
    paint();
    el.scrollLeft = 0;
    el.scrollTop = 0;
  };
  const bring = (id) => {
    const el = worldEl.current && worldEl.current.querySelector(`.fg-node[data-id="${CSS.escape(id)}"]`);
    if (el) el.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  };
  // the first open (see the head of the file): placed by `opening` until the person moves anything
  const settling = useRef(true);
  const opened = useRef(reveal);   // the selection the graph opened with
  const aim = useRef(reveal);
  aim.current = reveal;
  const settle = () => { settling.current = false; };
  const placedAt = useRef(null);   // where the first open left the scroll: a scroll away from it is the person's
  const opening = () => {
    openingNow();
    const el = viewEl.current;
    if (el) placedAt.current = { left: el.scrollLeft, top: el.scrollTop };
  };
  const openingNow = () => {
    const el = viewEl.current;
    const { bounds: b, nodes } = live.current;
    if (!el || !b || !nodes.length || !el.clientWidth) return;
    lift.current = 0;
    const shown = firstShow(b, el.clientWidth - 2 * PAD, el.clientHeight - PAD - FOOT, live.fitLeast);
    const target = aim.current && nodes.some((n) => n.id === aim.current) ? aim.current : null;
    if (shown.how === 'fit') { fitTo(); return; }
    if (k.current !== 1) { k.current = 1; paint(); }
    if (shown.how === 'as-is') { if (target) bring(target); return; }
    const lead = leadOf(nodes, live.dir);
    el.scrollLeft = lead.x - b.x;
    el.scrollTop = lead.y - b.y;
    if (target && target !== home) bring(target);
  };
  const fit = () => { settle(); fitTo(); };
  if (apiRef) apiRef.current = { fit, zoomTo: (next) => { settle(); zoomTo(next); }, reveal: bring, zoom: () => k.current };

  // The size of the content follows the graph; the node to keep in sight is scrolled to when it changes or moves.
  const b = geo.bounds;
  useLayoutEffect(paint, [b && b.x, b && b.y, b && b.w, b && b.h]);
  const shownLast = useRef(reveal);
  const at = reveal ? geo.nodes.find((n) => n.id === reveal) : null;
  useLayoutEffect(() => {
    if (settling.current && reveal === opened.current) { opening(); return; }
    const same = shownLast.current === reveal;   // the same node: it moved, or the graph changed size
    shownLast.current = reveal;
    settle();
    if (at && (follow || !same)) bring(reveal);
  }, [reveal, at && at.x, at && at.y, b && b.w, b && b.h]);
  // a room that changes size while the graph opens (a pane, the window) places it again
  useEffect(() => {
    const el = viewEl.current;
    if (typeof ResizeObserver === 'undefined' || !el) return undefined;
    let size = `${el.clientWidth}x${el.clientHeight}`;
    const watch = new ResizeObserver(() => {
      const now = `${el.clientWidth}x${el.clientHeight}`;
      if (now === size) return;
      size = now;
      if (settling.current) opening();
    });
    watch.observe(el);
    return () => watch.disconnect();
  }, []);

  useEffect(() => {
    const el = viewEl.current;
    const onWheel = (event) => {
      settle();
      const unit = event.deltaMode === 1 ? 16 : 1;
      if (event.ctrlKey || event.metaKey) {
        event.preventDefault();
        const box = el.getBoundingClientRect();
        const step = Math.max(-24, Math.min(24, event.deltaY * unit));
        zoomTo(k.current * Math.exp(-0.01 * step), event.clientX - box.left, event.clientY - box.top);
      } else if (!event.deltaX && !event.shiftKey && el.scrollHeight <= el.clientHeight && el.scrollWidth > el.clientWidth) {
        event.preventDefault();   // nothing above or below: the wheel moves along the pipeline
        el.scrollLeft += event.deltaY * unit;
      }
    };
    // a scroll away from where the first open left it (a scroll bar, a key, code that brings a node into sight)
    // ends the first open too: a graph that grows afterwards does not jump back
    const onScroll = () => {
      const at = placedAt.current;
      if (settling.current && at && (Math.abs(el.scrollLeft - at.left) > 1 || Math.abs(el.scrollTop - at.top) > 1)) settle();
    };
    el.addEventListener('wheel', onWheel, { passive: false });
    el.addEventListener('scroll', onScroll, { passive: true });
    return () => { el.removeEventListener('wheel', onWheel); el.removeEventListener('scroll', onScroll); };
  }, []);

  // ---- dragging nodes (agent drag): the moved nodes, their links and their "+" are written to the page directly, frame
  // by frame; the caller renders them where they were dropped
  const nodeDown = (event) => {
    const spec = live.drag;
    const el = event.target.closest('.fg-node');
    if (!spec || event.button !== 0 || !el || !worldEl.current.contains(el) || event.target.closest(NOT_A_GRIP)) return false;
    if (spec.grip && !event.target.closest(spec.grip)) return false;
    const id = el.dataset.id;
    if (!live.current.nodes.some((n) => n.id === id)) return false;
    moving.current = { id, x: event.clientX, y: event.clientY, pointer: event.pointerId, active: false, frame: 0, dx: 0, dy: 0 };
    return true;
  };
  const dragStart = (g) => {
    const geo0 = live.current;
    const picks = (live.drag.picks && live.drag.picks()) || [];
    const ids = (picks.includes(g.id) ? [g.id, ...picks.filter((p) => p !== g.id)] : [g.id]).filter((id) => geo0.nodes.some((n) => n.id === id));
    const world = worldEl.current;
    const els = new Map(ids.map((id) => [id, world.querySelectorAll(`.fg-nodes > [data-id="${CSS.escape(id)}"], .fg-nodes > [data-for="${CSS.escape(id)}"]`)]));
    const edges = geo0.edges.filter((e) => ids.includes(e.from) || ids.includes(e.to)).map((e) => ({
      e, path: world.querySelector(`path.fg-edge[data-edge="${CSS.escape(e.key)}"]`), plus: world.querySelector(`[data-edge-at="${CSS.escape(e.key)}"]`),
    }));
    Object.assign(g, { active: true, ids, els, edges, byId: new Map(geo0.nodes.map((n) => [n.id, n])) });
    for (const list of els.values()) list.forEach((one) => one.classList.add('is-dragging'));
    viewEl.current.setPointerCapture(g.pointer);
    viewEl.current.dataset.gesture = 'drag';
  };
  const dragPaint = (g = moving.current) => {
    if (!g || !g.active) return;
    g.frame = 0;
    const at = (n) => (g.ids.includes(n.id) ? { ...n, x: snap(n.x + g.dx), y: snap(n.y + g.dy) } : n);
    for (const id of g.ids) {
      const n = at(g.byId.get(id));
      g.els.get(id).forEach((one) => { one.style.transform = `translate(${n.x}px, ${n.y}px)`; });
    }
    const port = (live.drag && live.drag.port) || undefined;
    for (const { e, path, plus } of g.edges) {
      const shape = linkRight(at(g.byId.get(e.from)), at(g.byId.get(e.to)), e, port);
      if (path) path.setAttribute('d', shape.d);
      if (plus && shape.at) plus.style.transform = `translate(${shape.at.x}px, ${shape.at.y}px)`;
    }
  };
  const dragEnd = (drop) => {
    const g = moving.current;
    moving.current = null;
    if (!g || !g.active) return;
    if (g.frame) cancelAnimationFrame(g.frame);
    if (drop) dragPaint(g);   // where the pointer left it: the node is held there once the caller draws the drop
    const lead = g.byId.get(g.id);
    const seen = g.els.get(g.id)[0];
    held.current = drop && seen ? { id: g.id, x: snap(lead.x + g.dx), y: snap(lead.y + g.dy), box: seen.getBoundingClientRect(), until: Date.now() + 3000 } : null;
    for (const list of g.els.values()) list.forEach((one) => one.classList.remove('is-dragging'));
    // back where the graph has them: the caller draws the drop (a render with the new places)
    for (const id of g.ids) {
      const n = g.byId.get(id);
      g.els.get(id).forEach((one) => { one.style.transform = `translate(${n.x}px, ${n.y}px)`; });
    }
    for (const { e, path, plus } of g.edges) {
      if (path) path.setAttribute('d', e.d);
      if (plus && e.at) plus.style.transform = `translate(${e.at.x}px, ${e.at.y}px)`;
    }
    delete viewEl.current.dataset.gesture;
    if (viewEl.current.hasPointerCapture(g.pointer)) viewEl.current.releasePointerCapture(g.pointer);
    dragged.current = true;
    swallow.current = true;   // the click that ends the drag selects nothing
    setTimeout(() => { swallow.current = false; }, 0);
    if (drop && live.drag && (g.dx || g.dy)) live.drag.onDrop(g.ids, g.dx, g.dy);
  };
  // After the drop is drawn, the dropped node stays where the pointer left it: the canvas scrolls by what the new
  // bounds moved it (a node dragged above or left of the others), and a graph less tall than the room is lifted.
  useLayoutEffect(() => {
    const h = held.current;
    const el = viewEl.current;
    if (!h || !el) return;
    if (Date.now() > h.until) { held.current = null; return; }
    const node = live.current.nodes.find((n) => n.id === h.id);
    if (!node || node.x !== h.x || node.y !== h.y) return;   // not drawn at its new place yet
    held.current = null;
    paint();
    const one = worldEl.current.querySelector(`.fg-nodes > [data-id="${CSS.escape(h.id)}"]`);
    if (!one) return;
    const now = one.getBoundingClientRect();
    el.scrollLeft += now.left - h.box.left;
    el.scrollTop += now.top - h.box.top;
    const after = one.getBoundingClientRect();
    if (Math.abs(after.top - h.box.top) >= 1) { lift.current -= after.top - h.box.top; paint(); }
  });
  const swallow = useRef(false);
  useEffect(() => {
    const el = viewEl.current;
    const eat = (event) => { if (swallow.current) { event.stopPropagation(); event.preventDefault(); swallow.current = false; } };
    el.addEventListener('click', eat, true);
    return () => el.removeEventListener('click', eat, true);
  }, []);

  const pointerDown = (event) => {
    settle();
    dragged.current = false;
    const el = viewEl.current;
    const box = el.getBoundingClientRect();
    const onBar = event.clientX - box.left > el.clientWidth || event.clientY - box.top > el.clientHeight;
    // Decided here, while the page is as it was pressed: a "+" replaced by its menu on the click is gone by then.
    pressedEmpty.current = !onBar && !event.target.closest(SOLID);
    if (!onBar && nodeDown(event)) return;
    if (event.button !== 0 || onBar || event.target.closest('.fg-node, button, input')) return;
    gesture.current = { left: el.scrollLeft, top: el.scrollTop, x: event.clientX, y: event.clientY, pointer: event.pointerId, active: false };
  };
  const pointerMove = (event) => {
    const m = moving.current;
    if (m && event.pointerId === m.pointer) {
      if (!m.active) {
        if (!(event.buttons & 1)) { moving.current = null; return; }
        if (Math.hypot(event.clientX - m.x, event.clientY - m.y) < DRAG_START) return;
        dragStart(m);
      }
      m.dx = (event.clientX - m.x) / k.current;
      m.dy = (event.clientY - m.y) / k.current;
      if (!m.frame) m.frame = requestAnimationFrame(() => dragPaint());
      return;
    }
    const g = gesture.current;
    if (!g || event.pointerId !== g.pointer) return;
    const dx = event.clientX - g.x;
    const dy = event.clientY - g.y;
    if (!g.active) {
      if (!(event.buttons & 1)) { gesture.current = null; return; }
      if (Math.hypot(dx, dy) < DRAG_START) return;
      g.active = true;
      viewEl.current.setPointerCapture(g.pointer);
      viewEl.current.dataset.gesture = 'pan';
    }
    viewEl.current.scrollLeft = g.left - dx;
    viewEl.current.scrollTop = g.top - dy;
  };
  const pointerUp = (event) => {
    if (moving.current) { dragEnd(event.type === 'pointerup'); return; }
    const g = gesture.current;
    gesture.current = null;
    if (!g || !g.active) return;
    dragged.current = true;
    delete viewEl.current.dataset.gesture;
    if (viewEl.current.hasPointerCapture(g.pointer)) viewEl.current.releasePointerCapture(g.pointer);
  };
  const click = (event) => {
    const el = viewEl.current;
    if (!el) return;   // the click went to another table: this graph is gone
    const box = el.getBoundingClientRect();
    const onBar = event.clientX - box.left > el.clientWidth || event.clientY - box.top > el.clientHeight;
    const empty = pressedEmpty.current && event.target.isConnected && !event.target.closest(SOLID);
    pressedEmpty.current = false;
    if (dragged.current || onBar || !onBackground || !empty) return;
    onBackground();
  };
  const keyDown = (event) => {
    settle();
    if (event.key !== '0' || event.metaKey || event.ctrlKey || event.altKey || event.target.closest('input, textarea, select, [contenteditable]')) return;
    event.preventDefault();
    fit();
  };

  const box = b;   // the svg is as large as the graph and no larger: it must not add to what can be scrolled
  return html`<div class=${cx('fg', cls)} data-dir=${dir} data-drag=${live.drag ? '' : undefined} onKeyDown=${keyDown}>
    <div class="fg-view" ref=${viewEl} onPointerDown=${pointerDown} onPointerMove=${pointerMove} onPointerUp=${pointerUp} onPointerCancel=${pointerUp} onClick=${click}>
      <div class="fg-size">
        <div class="fg-fit" ref=${fitEl}>
          <div class="fg-world" ref=${worldEl}>
            ${box && html`<svg class="fg-edges" viewBox="${box.x} ${box.y} ${box.w} ${box.h}" aria-hidden="true"
                style=${{ left: `${box.x}px`, top: `${box.y}px`, width: `${box.w}px`, height: `${box.h}px` }}>
              ${geo.edges.map((edge) => html`<path key=${edge.key} class=${cx('fg-edge', edgeClass && edgeClass(edge))} data-edge=${edge.key} d=${edge.d} />`)}
            </svg>`}
            <ol class="fg-nodes pp-list" aria-label=${label}>${geo.nodes.map(node)}</ol>
            ${plus && geo.edges.filter((edge) => edge.at).map(plus)}
          </div>
        </div>
      </div>
    </div>
    ${b && html`<${ZoomTools} hook=${zoomSet} fit=${fit} zoomTo=${(next) => { settle(); zoomTo(next); }} now=${() => k.current} arrange=${dir === 'right' ? arrange : null} />`}
  </div>`;
}
