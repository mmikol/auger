// Keyboard shortcut registry (SPEC 11.2). One keydown listener on window, installed with the first shortcut.
//
//   register(keys, handler(event), {label, group = 'Everywhere', when, whileTyping, inDialogs = false}) -> off()
//   useShortcut(keys, handler, opts)        the same, for as long as the component is mounted
//   listShortcuts() -> [{keys, label, group}]   every registration that has a label: the ? cheat sheet
//   formatKeys(keys, mac?) -> '⇧⌘Z' on a Mac, 'Ctrl+Shift+Z' elsewhere      keysToAria(keys) -> 'Control+Shift+Z'
//
// keys   'j'  '?'  '/'  '1'  'f2'  'escape'  'enter'  'space'  'backspace'  'delete'  'left' 'right' 'up' 'down',
//        optionally behind 'shift+', 'alt+', 'mod+' ('mod' is Cmd on a Mac, Ctrl elsewhere): 'mod+k',
//        'shift+mod+z'. An array registers alternatives: ['right', 'down', 'space'].
// Rules
//   - The newest registration wins. A handler that returns false passes the key on to the next one.
//   - Keys without mod or alt never fire while the user is typing (lib.isTyping), inside a menu or list, or,
//     for Enter and Space, on a focused button or link. whileTyping overrides the typing rule both ways:
//     Escape handlers want true; 'mod+z' wants false so a text field keeps its own undo.
//   - While a modal dialog is open only shortcuts registered with inDialogs: true fire.
//   - when() returning false skips the entry. A key that was handled is preventDefault()ed.

import { isTyping, useEffect, useRef } from './lib.js';

const ALIASES = {
  esc: 'escape', del: 'delete', return: 'enter', ' ': 'space', spacebar: 'space',
  left: 'arrowleft', right: 'arrowright', up: 'arrowup', down: 'arrowdown',
};
const MODIFIERS = ['mod', 'ctrl', 'meta', 'alt', 'shift'];
const MAC_SYMBOLS = { ctrl: '⌃', alt: '⌥', shift: '⇧', mod: '⌘', meta: '⌘' };
const PC_WORDS = { ctrl: 'Ctrl', alt: 'Alt', shift: 'Shift', mod: 'Ctrl', meta: 'Win' };
const KEY_WORDS = {
  escape: 'Esc', enter: 'Enter', space: 'Space', backspace: 'Backspace', delete: 'Del', tab: 'Tab',
  arrowleft: '←', arrowright: '→', arrowup: '↑', arrowdown: '↓', pageup: 'PgUp', pagedown: 'PgDn',
};
const ARIA_WORDS = {
  escape: 'Escape', enter: 'Enter', space: 'Space', backspace: 'Backspace', delete: 'Delete', tab: 'Tab',
  arrowleft: 'ArrowLeft', arrowright: 'ArrowRight', arrowup: 'ArrowUp', arrowdown: 'ArrowDown',
  pageup: 'PageUp', pagedown: 'PageDown', home: 'Home', end: 'End',
};
const ACTIVATES_ITSELF = 'button, a[href], summary, select, [role="button"], [role="tab"], [role="switch"], [role="option"]';
const OWNS_PLAIN_KEYS = '[role="menu"], [role="listbox"]';

const entries = [];
let installed = false;

export function isMac() {
  if (typeof navigator === 'undefined') return false;
  return /mac|iphone|ipad/i.test((navigator.userAgentData && navigator.userAgentData.platform) || navigator.platform || '');
}

/** 'Shift+Mod+Z' -> {mods: ['mod', 'shift'], key: 'z'}. */
function parse(combo) {
  const parts = String(combo).toLowerCase().split('+').map((p) => p.trim());
  const key = parts.pop() || '+';
  const mods = MODIFIERS.filter((m) => parts.includes(m));
  return { mods, key: ALIASES[key] || key };
}

const canonical = (combo) => { const { mods, key } = parse(combo); return [...mods, key].join('+'); };
const hasCase = (key) => key.length === 1 && key.toLowerCase() !== key.toUpperCase();

/** The canonical combo for a keydown event, or null for a bare modifier or a dead key. */
export function comboOf(event, mac = isMac()) {
  let key = event.key;
  if (!key || key === 'Dead' || key === 'Unidentified' || /^(Shift|Control|Alt|Meta)$/.test(key)) return null;
  if (event.altKey && /^(Key|Digit)/.test(event.code || '')) key = event.code.replace(/^(Key|Digit)/, '');
  key = key.toLowerCase();
  key = ALIASES[key] || key;
  const mods = [];
  if (mac ? event.metaKey : event.ctrlKey) mods.push('mod');
  if (mac ? event.ctrlKey : event.metaKey) mods.push(mac ? 'ctrl' : 'meta');
  if (event.altKey) mods.push('alt');
  if (event.shiftKey && (key.length > 1 || hasCase(key))) mods.push('shift');
  return [...mods, key].join('+');
}

function blockedByFocus(event, combo, entry) {
  const plain = !(event.metaKey || event.ctrlKey || event.altKey);
  const typingOk = entry.whileTyping === undefined ? !plain : entry.whileTyping;
  if (!typingOk && isTyping(event)) return true;
  if (!plain) return false;
  const target = event.target;
  if (!target || !target.closest) return false;
  if (combo !== 'escape' && target.closest(OWNS_PLAIN_KEYS)) return true;
  return /^(shift\+)?(enter|space)$/.test(combo) && !!target.closest(ACTIVATES_ITSELF);
}

function onKeyDown(event) {
  if (event.defaultPrevented || event.isComposing) return;
  const combo = comboOf(event);
  if (!combo) return;
  const modalOpen = !!document.querySelector('dialog:modal');
  for (let i = entries.length - 1; i >= 0; i--) {
    const entry = entries[i];
    if (!entry.combos.includes(combo)) continue;
    if (modalOpen && !entry.inDialogs) continue;
    if (entry.when && !entry.when()) continue;
    if (blockedByFocus(event, combo, entry)) continue;
    if (entry.handler(event) === false) continue;
    event.preventDefault();
    return;
  }
}

export function register(keys, handler, { label = null, group = 'Everywhere', when = null, whileTyping, inDialogs = false } = {}) {
  if (!installed && typeof window !== 'undefined') {
    window.addEventListener('keydown', onKeyDown);
    installed = true;
  }
  const list = Array.isArray(keys) ? keys : [keys];
  const entry = { keys: list, combos: list.map(canonical), handler, label, group, when, whileTyping, inDialogs };
  entries.push(entry);
  return () => {
    const at = entries.indexOf(entry);
    if (at >= 0) entries.splice(at, 1);
  };
}

export function useShortcut(keys, handler, opts = {}) {
  const live = useRef(null);
  live.current = { handler, when: opts.when };
  const signature = [].concat(keys).join(' ');
  useEffect(() => register(keys, (event) => live.current.handler(event), {
    ...opts,
    when: () => !live.current.when || live.current.when(),
  }), [signature, opts.label, opts.group, opts.whileTyping, opts.inDialogs]);
}

export function listShortcuts() {
  const seen = new Set();
  const out = [];
  for (const { keys, label, group } of entries) {
    if (!label || seen.has(`${group}|${label}`)) continue;
    seen.add(`${group}|${label}`);
    out.push({ keys: keys[0], label, group });
  }
  return out;
}

export function formatKeys(keys, mac = isMac()) {
  const { mods, key } = parse(Array.isArray(keys) ? keys[0] : keys);
  const name = KEY_WORDS[key] || (key.length === 1 ? key.toUpperCase() : key[0].toUpperCase() + key.slice(1));
  if (!mac) return [...mods.map((m) => PC_WORDS[m]), name].join('+');
  const order = ['ctrl', 'alt', 'shift', 'mod', 'meta'];
  return order.filter((m) => mods.includes(m)).map((m) => MAC_SYMBOLS[m]).join('') + name;
}

export function keysToAria(keys, mac = isMac()) {
  const { mods, key } = parse(Array.isArray(keys) ? keys[0] : keys);
  const words = { mod: mac ? 'Meta' : 'Control', ctrl: 'Control', meta: 'Meta', alt: 'Alt', shift: 'Shift' };
  const name = ARIA_WORDS[key] || (key.length === 1 ? key.toUpperCase() : key[0].toUpperCase() + key.slice(1));
  return [...mods.map((m) => words[m]), name].join('+');
}
