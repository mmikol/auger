// Resizable panes: a divider that can be dragged, moved with the arrow keys, reset and collapsed.
//
//   const pane = usePane('data.tables', { initial: 220, min: 160, max: 420 });
//   ${!pane.collapsed && html`<aside style=${pane.style('row')}>...</aside>`}
//   <${PaneHandle} pane=${pane} label="tables" collapsible />   the pane is the element just before the handle
//   <main class="ui-pane-fill">...</main>                        the part that takes the rest
//   <${PaneHandle} pane=${side} edge="start" label="steps" />   edge="start": the pane is the element just after
//
//   usePane(storageKey, {initial, min, max}) -> {size, collapsed, min, max, initial, set(px), reset(), toggle(), style(direction)}
//       The size is remembered in localStorage under auger.split.<storageKey>, the collapsed state under
//       auger.split.<storageKey>.collapsed. Without a storageKey nothing is remembered. size is always
//       within min..max, also when those change after the first render.
//   <PaneHandle pane direction="row" | "column" edge="end" | "start" label collapsible onResize />
//       direction "row": panes side by side, the handle is a vertical line; "column": stacked.
//       The pane takes its size from pane.style(direction). Drag: follows the pointer (pointer capture),
//       never past min / max and never so far that the .ui-pane-fill next to it gets smaller than its CSS
//       min-width / min-height. Arrows move 16 px (Shift 64), Home / End go to min / max, a double click
//       returns to `initial`. With `collapsible`, the tab in the middle of the handle (or Enter on the handle)
//       hides the pane and brings it back.

import { html, cx, clamp, useRef, useState } from '../lib.js';
import { Icon } from './icon.js';

const PREFIX = 'auger.split.';
const SLOP = 3;   // px the pointer may wander before a press becomes a drag

function recall(storageKey, fallback) {
  if (!storageKey) return fallback;
  try {
    const stored = Number(localStorage.getItem(PREFIX + storageKey));
    return Number.isFinite(stored) && stored > 0 ? stored : fallback;
  } catch {
    return fallback;
  }
}

function recallCollapsed(storageKey) {
  if (!storageKey) return false;
  try { return localStorage.getItem(`${PREFIX}${storageKey}.collapsed`) === '1'; } catch { return false; }
}

function remember(key, value) {
  if (!key) return;
  // Private mode or a full store: the size just is not kept.
  try { localStorage.setItem(PREFIX + key, value); } catch { /* not kept */ }
}

export function usePane(storageKey, { initial = 320, min = 160, max = 640 } = {}) {
  const [stored, setSize] = useState(() => recall(storageKey, initial));
  const size = clamp(stored, min, max);
  const [collapsed, setCollapsed] = useState(() => recallCollapsed(storageKey));
  const set = (next) => {
    const px = clamp(Math.round(next), min, max);
    setSize(px);
    remember(storageKey, String(px));
    return px;
  };
  const toggle = () => {
    setCollapsed(!collapsed);
    if (storageKey) remember(`${storageKey}.collapsed`, collapsed ? '0' : '1');
  };
  const style = (direction = 'row') => (direction === 'row'
    ? { flex: `0 1 ${size}px`, width: `${size}px`, minWidth: `${min}px` }
    : { flex: `0 1 ${size}px`, height: `${size}px`, minHeight: `${min}px` });
  return { size, collapsed, min, max, initial, set, reset: () => set(initial), toggle, style };
}

/** How far the pane may grow before the part that takes the rest falls under its own smallest size. */
function roomFor(handle, horizontal) {
  const fill = [...handle.parentElement.children].find((el) => el.classList.contains('ui-pane-fill'));
  if (!fill) return Infinity;
  const rect = fill.getBoundingClientRect();
  const least = parseFloat(getComputedStyle(fill)[horizontal ? 'minWidth' : 'minHeight']) || 0;
  return Math.max(0, (horizontal ? rect.width : rect.height) - least);
}

export function PaneHandle({ pane, direction = 'row', edge = 'end', label = 'panel', collapsible = false, onResize, class: cls }) {
  const drag = useRef(null);
  const horizontal = direction === 'row';
  const sign = edge === 'start' ? -1 : 1;
  const paneOf = (handle) => (edge === 'start' ? handle.nextElementSibling : handle.previousElementSibling);
  const commit = (next) => {
    const px = pane.set(next);
    if (onResize) onResize(px);
  };

  const pointerDown = (event) => {
    if (event.button !== 0) return;
    event.preventDefault();
    const handle = event.currentTarget;
    const onTab = Boolean(event.target.closest('.ui-pane-tab'));
    handle.setPointerCapture(event.pointerId);
    if (pane.collapsed) {
      drag.current = { onTab: true };   // the whole strip of a hidden pane brings it back
      return;
    }
    const el = paneOf(handle);
    const rect = el.getBoundingClientRect();
    const shown = horizontal ? rect.width : rect.height;
    drag.current = {
      el, onTab, moved: false, from: horizontal ? event.clientX : event.clientY, size: shown, now: Math.round(shown),
      max: Math.max(pane.min, Math.min(pane.max, shown + roomFor(handle, horizontal))),
    };
  };
  const pointerMove = (event) => {
    const d = drag.current;
    if (!d || !d.el) return;
    const moved = (horizontal ? event.clientX : event.clientY) - d.from;
    if (!d.moved && Math.abs(moved) < SLOP) return;
    d.moved = true;
    d.now = Math.round(clamp(d.size + sign * moved, pane.min, d.max));
    d.el.style.flexBasis = `${d.now}px`;
    d.el.style[horizontal ? 'width' : 'height'] = `${d.now}px`;
  };
  // A press on the tab that did not move is a click on it: the pointer is captured, so no click event comes.
  const pointerUp = (event) => {
    const d = drag.current;
    if (!d) return;
    drag.current = null;
    if (d.moved) commit(d.now);
    else if (d.onTab && event.type === 'pointerup') pane.toggle();
  };
  const keyDown = (event) => {
    if (event.target !== event.currentTarget) return;
    if (collapsible && (event.key === 'Enter' || event.key === ' ')) {
      event.preventDefault();
      pane.toggle();
      return;
    }
    if (pane.collapsed) return;
    const grow = horizontal ? 'ArrowRight' : 'ArrowDown';
    const shrink = horizontal ? 'ArrowLeft' : 'ArrowUp';
    const by = event.shiftKey ? 64 : 16;
    let next = null;
    if (event.key === grow) next = pane.size + sign * by;
    else if (event.key === shrink) next = pane.size - sign * by;
    else if (event.key === 'Home') next = pane.min;
    else if (event.key === 'End') next = pane.max;
    if (next === null) return;
    event.preventDefault();
    event.stopPropagation();
    commit(Math.min(next, pane.size + roomFor(event.currentTarget, horizontal)));
  };

  // The arrow on the tab points where the pane goes: away when it can be hidden, back when it is hidden.
  const towardPane = (edge === 'start') === pane.collapsed;
  const arrow = horizontal ? (towardPane ? 'chevron-left' : 'chevron-right') : (towardPane ? 'chevron-up' : 'chevron-down');
  return html`<div class=${cx('ui-pane-handle', `ui-pane-handle-${direction}`, pane.collapsed && 'is-collapsed', cls)} role="separator"
    tabIndex=${0} aria-label=${`Resize ${label}`} aria-orientation=${horizontal ? 'vertical' : 'horizontal'}
    aria-valuenow=${pane.collapsed ? 0 : pane.size} aria-valuemin=${pane.min} aria-valuemax=${pane.max}
    onPointerDown=${pointerDown} onPointerMove=${pointerMove} onPointerUp=${pointerUp} onPointerCancel=${pointerUp}
    onDblClick=${(event) => { if (!pane.collapsed && !event.target.closest('.ui-pane-tab')) commit(pane.initial); }} onKeyDown=${keyDown}>
    ${collapsible && html`<button type="button" class="ui-pane-tab" aria-expanded=${String(!pane.collapsed)}
      aria-label=${`${pane.collapsed ? 'Show' : 'Hide'} ${label}`} data-tip=${`${pane.collapsed ? 'Show' : 'Hide'} ${label}`}
      onClick=${(event) => { if (event.detail === 0) pane.toggle(); }}><${Icon} name=${arrow} size=${12} /></button>`}
  </div>`;
}
