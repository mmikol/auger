// Toasts: the short confirmation of an action, with its Undo.
//   toast(message, {kind: 'info'|'success'|'warn'|'error', hint, action: {label, run, keys?}, undo, duration, id}) -> id
//   dismissToast(id?)        one toast, or all of them
// The host mounts itself on first use (bottom centre, in the top layer). It moves into the topmost modal
// dialog while one is open, because everything outside a modal dialog is inert and could not be clicked.
// Calm by design: a new toast replaces the previous one; only an error stays alongside (10 s or until closed).

import { html, cx, render, useEffect, useState } from '../lib.js';
import { Icon } from './icon.js';
import { Button, IconButton } from './button.js';
import { topModal, onModalChange } from './overlay.js';

const KIND_ICON = { info: null, success: 'check', warn: 'warning', error: 'error' };
let items = [];
let host = null;
let count = 0;

function ToastItem({ item }) {
  const [paused, setPaused] = useState(false);
  useEffect(() => {
    if (!item.duration || paused) return undefined;
    const timer = setTimeout(() => dismissToast(item.id), item.duration);
    return () => clearTimeout(timer);
  }, [item, paused]);

  const act = (fn) => () => { dismissToast(item.id); fn(); };
  const icon = KIND_ICON[item.kind];
  return html`<div class=${cx('ui-toast', `ui-toast-${item.kind}`)} role=${item.kind === 'error' ? 'alert' : 'status'}
    onPointerEnter=${() => setPaused(true)} onPointerLeave=${() => setPaused(false)}
    onfocusin=${() => setPaused(true)} onfocusout=${() => setPaused(false)}>
    ${icon && html`<${Icon} name=${icon} class="ui-toast-icon" />`}
    <div class="ui-toast-text">
      <div>${item.message}</div>
      ${item.hint && html`<div class="ui-toast-hint">${item.hint}</div>`}
    </div>
    ${item.undo && html`<${Button} size="sm" keys="mod+z" onClick=${act(item.undo)}>Undo<//>`}
    ${item.action && html`<${Button} size="sm" keys=${item.action.keys} onClick=${act(item.action.run)}>${item.action.label}<//>`}
    <${IconButton} size="sm" icon="close" label="Dismiss" tip=${false} onClick=${() => dismissToast(item.id)} />
  </div>`;
}

function place() {
  const parent = topModal() || document.body;
  if (host.parentNode !== parent) parent.append(host);
  const isOpen = host.matches(':popover-open');
  if (items.length && !isOpen) host.showPopover();
  else if (!items.length && isOpen) host.hidePopover();
}

function update() {
  if (typeof document === 'undefined') return;
  if (!host) {
    host = document.createElement('div');
    host.className = 'ui-toasts';
    host.setAttribute('popover', 'manual');
    host.setAttribute('aria-label', 'Notifications');
    onModalChange(place);
  }
  render(html`${items.map((item) => html`<${ToastItem} key=${item.id} item=${item} />`)}`, host);
  place();
}

export function toast(message, { kind = 'info', hint = null, action = null, undo = null, duration, id } = {}) {
  const item = {
    id: id || `toast${++count}`,
    message: String(message),
    kind, hint, action, undo,
    duration: duration !== undefined ? duration : kind === 'error' ? 10_000 : undo || action ? 8000 : 4000,
  };
  const keptError = items.filter((other) => other.kind === 'error' && other.id !== item.id).slice(-1);
  items = [...keptError, item];
  update();
  return item.id;
}

export function dismissToast(id) {
  items = id === undefined ? [] : items.filter((item) => item.id !== id);
  update();
}
