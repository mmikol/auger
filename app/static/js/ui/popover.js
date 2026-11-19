// Floating panels built on the popover attribute: the browser provides the top layer, light dismiss and Escape.
//   Popover   a panel for a small form or a list of settings, opened by its trigger
//   Menu      a list of MenuItems with arrow keys, Home/End and type-ahead; `at` opens it at a point
//   placeNear position any shown popover element next to a rectangle, flipping and clamping to the window
//   Popover place=(el, invoker) -> placed?   a placer of its own: true when it placed the panel, else placeNear
// A trigger is a render function: trigger=${(p) => html`<${Button} ...${p}>More<//>`}. The props carry
// `popovertarget`, so the element they land on must be a <button> (Button and IconButton are).

import { html, cx, uid, clamp, createContext, useContext, useLayoutEffect, useMemo, useRef, useState } from '../lib.js';
import { Icon } from './icon.js';
import { Kbd } from './button.js';

const EDGE = 8;
const OPPOSITE = { top: 'bottom', bottom: 'top', left: 'right', right: 'left' };
const FOCUSABLE = 'input:not([disabled]), select:not([disabled]), textarea:not([disabled]), button:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])';
const MENU_ITEMS = '[role^="menuitem"]:not([disabled])';

export function placeNear(el, anchor, placement = 'bottom-start', gap = 4) {
  const [wanted, align = 'center'] = placement.split('-');
  const vw = document.documentElement.clientWidth;
  const vh = document.documentElement.clientHeight;
  el.style.maxHeight = '';
  const w = el.offsetWidth;
  const room = {
    top: anchor.top - gap - EDGE, bottom: vh - anchor.bottom - gap - EDGE,
    left: anchor.left - gap - EDGE, right: vw - anchor.right - gap - EDGE,
  };
  const vertical = wanted === 'top' || wanted === 'bottom';
  const needed = vertical ? el.offsetHeight : w;
  const side = room[wanted] < needed && room[OPPOSITE[wanted]] > room[wanted] ? OPPOSITE[wanted] : wanted;
  let x;
  let y;
  if (vertical) {
    const h = Math.min(el.offsetHeight, Math.max(96, room[side]));
    el.style.maxHeight = `${h}px`;
    y = side === 'bottom' ? anchor.bottom + gap : anchor.top - gap - h;
    x = align === 'start' ? anchor.left : align === 'end' ? anchor.right - w : anchor.left + (anchor.width - w) / 2;
  } else {
    const h = el.offsetHeight;
    x = side === 'right' ? anchor.right + gap : anchor.left - gap - w;
    y = align === 'start' ? anchor.top : align === 'end' ? anchor.bottom - h : anchor.top + (anchor.height - h) / 2;
  }
  el.style.left = `${Math.round(clamp(x, EDGE, Math.max(EDGE, vw - w - EDGE)))}px`;
  el.style.top = `${Math.round(clamp(y, EDGE, Math.max(EDGE, vh - el.offsetHeight - EDGE)))}px`;
  el.dataset.side = side;
}

const pointRect = ({ x, y }) => ({ left: x, right: x, top: y, bottom: y, width: 0, height: 0 });
const invokerOf = (id) => document.querySelector(`[popovertarget="${id}"]`);

/** The shared mechanics: show / hide, render the content only while shown, position, focus in and back. */
function Floating({ id, placement, at, open, onOpenChange, role, label, focusFirst, class: cls, onKeyDown, panelRef, place: own = null, children }) {
  const ref = useRef(null);
  const returnTo = useRef(null);
  const [shown, setShown] = useState(false);

  useLayoutEffect(() => {
    if (open === undefined) return;
    const el = ref.current;
    const isOpen = el.matches(':popover-open');
    if (open && !isOpen) el.showPopover();
    else if (!open && isOpen) el.hidePopover();
  });

  useLayoutEffect(() => {
    if (!shown) return undefined;
    const el = ref.current;
    const place = (event) => {
      if (event && event.target instanceof Node && el.contains(event.target)) return;
      const invoker = invokerOf(id);
      if (own && invoker && own(el, invoker)) return;
      const anchor = at ? pointRect(at) : invoker && invoker.getBoundingClientRect();
      if (anchor) placeNear(el, anchor, placement, at ? 0 : 4);
    };
    const settle = () => {
      place();
      (el.querySelector('[autofocus]') || el.querySelector(focusFirst) || el).focus({ preventScroll: true });
    };
    // Opened by its trigger, the content renders before the browser displays the popover: wait for the frame.
    const frame = el.matches(':popover-open') ? settle() : requestAnimationFrame(settle);
    window.addEventListener('resize', place);
    window.addEventListener('scroll', place, true);
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener('resize', place);
      window.removeEventListener('scroll', place, true);
    };
  }, [shown, at && at.x, at && at.y]);

  const onBeforeToggle = (event) => {
    if (event.newState !== 'open') return;
    returnTo.current = invokerOf(id) || document.activeElement;
    setShown(true);
  };
  const onToggle = (event) => {
    const isOpen = event.newState === 'open';
    if (!isOpen) {
      setShown(false);
      const active = document.activeElement;
      if (returnTo.current && (!active || active === document.body)) returnTo.current.focus({ preventScroll: true });
    }
    if (onOpenChange) onOpenChange(isOpen);
  };
  const setRef = (el) => {
    ref.current = el;
    if (panelRef) panelRef.current = el;
  };

  return html`<div ref=${setRef} id=${id} popover="auto" tabIndex=${-1} class=${cx('ui-popover', cls)} role=${role} aria-label=${label}
    onbeforetoggle=${onBeforeToggle} ontoggle=${onToggle} onKeyDown=${onKeyDown}>
    ${shown && (typeof children === 'function' ? children({ close: () => ref.current && ref.current.hidePopover() }) : children)}
  </div>`;
}

const hide = (panel) => { if (panel.current && panel.current.matches(':popover-open')) panel.current.hidePopover(); };

export function Popover({ trigger, placement = 'bottom-start', open, onOpenChange, label, class: cls, place = null, children }) {
  const id = useMemo(() => uid('pop'), []);
  const [isOpen, setOpen] = useState(false);
  const change = (next) => {
    setOpen(next);
    if (onOpenChange) onOpenChange(next);
  };
  return html`
    ${trigger && trigger({ popovertarget: id, 'aria-haspopup': 'dialog', 'data-open': isOpen ? '' : undefined })}
    <${Floating} id=${id} placement=${placement} open=${open} onOpenChange=${change} role="dialog" label=${label}
      focusFirst=${FOCUSABLE} class=${cls} place=${place}>${children}<//>`;
}

const MenuContext = createContext(null);

export function Menu({ trigger, placement = 'bottom-start', label, at, onClose, class: cls, children }) {
  const id = useMemo(() => uid('menu'), []);
  const panel = useRef(null);
  const [isOpen, setOpen] = useState(false);
  const menu = useMemo(() => ({ close: () => hide(panel) }), []);

  const change = (next) => {
    setOpen(next);
    if (!next && onClose) onClose();
  };
  const onKeyDown = (event) => {
    const items = [...panel.current.querySelectorAll(MENU_ITEMS)];
    const index = items.indexOf(document.activeElement);
    let next = null;
    if (event.key === 'ArrowDown') next = items[(index + 1) % items.length];
    else if (event.key === 'ArrowUp') next = items[(index - 1 + items.length) % items.length];
    else if (event.key === 'Home') next = items[0];
    else if (event.key === 'End') next = items[items.length - 1];
    else if (event.key === 'Tab') { event.preventDefault(); hide(panel); return; }
    else if (event.key.length === 1 && !event.metaKey && !event.ctrlKey && !event.altKey && event.key !== ' ') {
      const letter = event.key.toLowerCase();
      const rest = [...items.slice(index + 1), ...items.slice(0, index + 1)];
      next = rest.find((item) => item.textContent.trim().toLowerCase().startsWith(letter));
    } else return;
    event.preventDefault();
    event.stopPropagation();
    if (next) next.focus();
  };

  return html`
    ${trigger && trigger({ popovertarget: id, 'aria-haspopup': 'menu', 'data-open': isOpen ? '' : undefined })}
    <${MenuContext.Provider} value=${menu}>
      <${Floating} id=${id} placement=${placement} at=${at} open=${at ? true : undefined} onOpenChange=${change} role="menu"
        label=${label} focusFirst=${MENU_ITEMS} class=${cx('ui-menu', cls)} onKeyDown=${onKeyDown} panelRef=${panel}>${children}<//>
    <//>`;
}

export function MenuItem({ icon, keys, hint, checked, danger = false, disabled = false, href, keepOpen = false, onSelect, class: cls, children, ...rest }) {
  const menu = useContext(MenuContext);
  const onClick = (event) => {
    if (!keepOpen && menu) menu.close();
    if (onSelect) onSelect(event);
  };
  const shared = {
    class: cx('ui-menu-item', danger && 'is-danger', cls),
    role: checked === undefined ? 'menuitem' : 'menuitemcheckbox',
    'aria-checked': checked,
    tabIndex: -1,
    onClick,
    onPointerMove: (event) => event.currentTarget.focus({ preventScroll: true }),
  };
  const parts = html`
    <span class="ui-menu-lead">${checked ? html`<${Icon} name="check" />` : icon && html`<${Icon} name=${icon} />`}</span>
    <span class="ui-menu-text">${children}</span>
    ${hint && html`<span class="ui-menu-hint">${hint}</span>`}
    ${keys && html`<${Kbd} keys=${keys} />`}`;
  if (href && !disabled) return html`<a ...${shared} href=${href} ...${rest}>${parts}</a>`;
  return html`<button ...${shared} type="button" disabled=${disabled} ...${rest}>${parts}</button>`;
}

export function MenuLabel({ children }) {
  return html`<div class="ui-menu-label">${children}</div>`;
}

export function MenuSeparator() {
  return html`<div class="ui-menu-sep" role="separator"></div>`;
}
