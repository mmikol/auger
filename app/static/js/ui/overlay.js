// Dialog and Sheet.
//   Dialog  a modal native <dialog> (showModal): focus trap, Escape and focus return come from the browser.
//   Sheet   the same element docked to the right, left or bottom edge; modal = false leaves the page usable.
// Neither closes itself. Escape, the X and a click outside only call onClose; the owner flips `open`.
// That is what lets a failed action leave its dialog on screen with everything typed still there.
//
// topModal / onModalChange let the toast layer follow the topmost modal, so toasts stay clickable above it.

import { html, cx, uid, useLayoutEffect, useMemo, useRef } from '../lib.js';
import { IconButton } from './button.js';

const modals = [];
const modalListeners = new Set();

export const topModal = () => modals[modals.length - 1] || null;
export function onModalChange(fn) {
  modalListeners.add(fn);
  return () => modalListeners.delete(fn);
}
function trackModal(el, isOpen) {
  const at = modals.indexOf(el);
  if (at >= 0) modals.splice(at, 1);
  if (isOpen) modals.push(el);
  modalListeners.forEach((fn) => fn());
}

function Surface({
  kind, open, onClose, title, description, footer, onConfirm, dismissable = true, modal = true,
  class: cls, style, children, ...rest
}) {
  const ref = useRef(null);
  const pressedOutside = useRef(false);
  const ids = useMemo(() => ({ title: uid('dlg'), description: uid('dlg') }), []);
  const close = (reason) => { if (onClose) onClose(reason); };

  useLayoutEffect(() => {
    if (!open) return undefined;
    const el = ref.current;
    if (modal) {
      el.showModal();
      trackModal(el, true);
    } else {
      el.show();
    }
    return () => {
      if (modal) trackModal(el, false);
      if (el.open) el.close();
    };
  }, [open, modal]);

  const onKeyDown = (event) => {
    if (event.key === 'Enter' && (event.metaKey || event.ctrlKey) && onConfirm) {
      event.preventDefault();
      onConfirm(event);
    } else if (event.key === 'Escape' && !modal && !event.defaultPrevented) {
      event.stopPropagation();
      close('escape');
    }
  };

  return html`<dialog ref=${ref} class=${cx(`ui-${kind}`, cls)} style=${style} aria-labelledby=${title ? ids.title : undefined}
    aria-describedby=${description ? ids.description : undefined}
    onCancel=${(event) => { event.preventDefault(); if (dismissable) close('escape'); }}
    onClose=${() => { if (open) close('closed'); }}
    onPointerDown=${(event) => { pressedOutside.current = event.target === event.currentTarget; }}
    onClick=${(event) => { if (dismissable && pressedOutside.current && event.target === event.currentTarget) close('outside'); }}
    onKeyDown=${onKeyDown} ...${rest}>
    ${open && html`<div class="ui-dialog-box">
      ${title && html`<header class="ui-dialog-head">
        <h2 id=${ids.title}>${title}</h2>
        ${description && html`<p id=${ids.description}>${description}</p>`}
      </header>`}
      <div class="ui-dialog-body">${children}</div>
      ${footer && html`<footer class="ui-dialog-foot">${footer}</footer>`}
      ${dismissable && html`<${IconButton} class="ui-dialog-close" icon="close" label="Close" keys="escape" onClick=${() => close('button')} />`}
    </div>`}
  </dialog>`;
}

export function Dialog({ size = 'md', class: cls, ...props }) {
  return html`<${Surface} kind="dialog" class=${cx(`ui-dialog-${size}`, cls)} ...${props} />`;
}

export function Sheet({ side = 'right', size, modal = true, class: cls, ...props }) {
  const extent = size ? { [side === 'bottom' ? 'height' : 'width']: `${size}px` } : undefined;
  return html`<${Surface} kind="sheet" modal=${modal} style=${extent}
    class=${cx(`ui-sheet-${side}`, !modal && 'ui-sheet-inline', cls)} ...${props} />`;
}
