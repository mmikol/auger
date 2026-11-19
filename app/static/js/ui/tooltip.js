// Tooltips: one shared bubble for the whole page, shown for any element that carries data-tip.
//   <button data-tip="Undo" data-tip-keys="mod+z" data-tip-place="bottom">   works on any DOM, Preact or not
//   <Tooltip text="Undo" keys="mod+z"><button>...</button></Tooltip>          the same as a wrapper
// It appears after 500 ms of hovering (at once when another tip was just showing) or on keyboard focus, and
// goes away on click, key press, scroll or leaving. The text is set as text. It is a hint, never the only
// name of a control: give icon-only buttons an aria-label (IconButton does).

import { html } from '../lib.js';
import { formatKeys } from '../shortcuts.js';
import { placeNear } from './popover.js';

const DELAY = 500;
const WARM = 400;

let bubble = null;
let timer = 0;
let current = null;
let hiddenAt = 0;

function show(el) {
  const text = el.getAttribute('data-tip');
  if (!text || !el.isConnected || !(el.matches(':hover') || el.matches(':focus-within'))) return;
  if (!bubble) {
    bubble = document.createElement('div');
    bubble.className = 'ui-tooltip';
    bubble.setAttribute('popover', 'manual');
    bubble.setAttribute('role', 'tooltip');
    document.body.append(bubble);
  }
  const label = document.createElement('span');
  label.textContent = text;
  bubble.replaceChildren(label);
  const keys = el.getAttribute('data-tip-keys');
  if (keys) {
    const kbd = document.createElement('kbd');
    kbd.className = 'ui-kbd';
    kbd.textContent = formatKeys(keys);
    bubble.append(kbd);
  }
  if (bubble.matches(':popover-open')) bubble.hidePopover();
  bubble.showPopover();
  const target = el.classList.contains('ui-tip-wrap') && el.firstElementChild ? el.firstElementChild : el;
  placeNear(bubble, target.getBoundingClientRect(), el.getAttribute('data-tip-place') || 'top', 6);
}

function hide() {
  clearTimeout(timer);
  if (current && bubble && bubble.matches(':popover-open')) {
    bubble.hidePopover();
    hiddenAt = Date.now();
  }
  current = null;
}

function aim(el, delay) {
  if (el === current) return;
  hide();
  if (!el) return;
  current = el;
  timer = setTimeout(() => show(el), Date.now() - hiddenAt < WARM ? 0 : delay);
}

if (typeof document !== 'undefined') {
  const tipOf = (event) => (event.target instanceof Element ? event.target.closest('[data-tip]') : null);
  document.addEventListener('pointerover', (event) => { if (event.pointerType !== 'touch') aim(tipOf(event), DELAY); });
  document.addEventListener('focusin', (event) => {
    if (event.target instanceof Element && event.target.matches(':focus-visible')) aim(tipOf(event), 150);
  });
  for (const type of ['pointerdown', 'keydown', 'focusout', 'wheel']) document.addEventListener(type, hide, true);
  // A scroll moves what a showing tip points at; a tip that is still waiting is checked again when it shows.
  document.addEventListener('scroll', () => { if (bubble && bubble.matches(':popover-open')) hide(); }, true);
  document.addEventListener('pointerleave', hide);
}

export function Tooltip({ text, keys, placement = 'top', children }) {
  return html`<span class="ui-tip-wrap" data-tip=${text} data-tip-keys=${keys} data-tip-place=${placement}>${children}</span>`;
}
