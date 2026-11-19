// Buttons and the small things printed on them.
//   Button      text button; variants default | primary | ghost | danger; optional icon, key hint, busy state
//   IconButton  square icon-only button; `label` is its accessible name and tooltip
//   Kbd         a key hint in the platform's spelling
//   Spinner     inline progress mark for inside a button or a sentence (never a page-level spinner)
// A key hint is display only: register the shortcut itself with shortcuts.register / useShortcut.

import { html, cx } from '../lib.js';
import { formatKeys, keysToAria } from '../shortcuts.js';
import { Icon } from './icon.js';

export function Kbd({ keys, class: cls, children, ...rest }) {
  return html`<kbd class=${cx('ui-kbd', cls)} ...${rest}>${keys ? formatKeys(keys) : children}</kbd>`;
}

export function Spinner({ size = 14, label = 'Working', class: cls }) {
  return html`<span class=${cx('ui-spinner', cls)} role="status" aria-label=${label} style=${{ width: size, height: size }}></span>`;
}

function buttonParts({ icon, iconRight, keys, busy, children }) {
  const hasText = children !== undefined && children !== null && children !== false;
  return html`
    ${busy ? html`<${Spinner} />` : icon && html`<${Icon} name=${icon} />`}
    ${hasText && html`<span class="ui-btn-label">${children}</span>`}
    ${iconRight && html`<${Icon} name=${iconRight} />`}
    ${keys && html`<${Kbd} keys=${keys} aria-hidden="true" />`}`;
}

export function Button({
  variant = 'default', size = 'md', icon, iconRight, keys, busy = false, disabled = false, pressed, block = false,
  href, type = 'button', onClick, class: cls, innerRef, children, ...rest
}) {
  const className = cx('ui-btn', `ui-btn-${variant}`, `ui-size-${size}`, block && 'ui-btn-block', busy && 'is-busy', cls);
  const parts = buttonParts({ icon, iconRight, keys, busy, children });
  const shared = { class: className, ref: innerRef, 'aria-keyshortcuts': keys ? keysToAria(keys) : undefined };
  if (href !== undefined && href !== null && !disabled) {
    return html`<a ...${shared} href=${href} onClick=${onClick} ...${rest}>${parts}</a>`;
  }
  return html`<button ...${shared} type=${type} disabled=${disabled} aria-pressed=${pressed} aria-busy=${busy ? 'true' : undefined}
    onClick=${busy ? undefined : onClick} ...${rest}>${parts}</button>`;
}

export function IconButton({ icon, label, variant = 'ghost', keys, tip = true, class: cls, ...rest }) {
  const tooltip = tip ? { 'data-tip': label, 'data-tip-keys': keys } : {};
  return html`<${Button} variant=${variant} icon=${icon} class=${cx('ui-btn-icon', cls)} aria-label=${label}
    aria-keyshortcuts=${keys ? keysToAria(keys) : undefined} ...${tooltip} ...${rest} />`;
}
