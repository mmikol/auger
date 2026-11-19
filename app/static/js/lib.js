// The one place Preact + htm are imported from (a single Preact copy for the whole app).
export {
  html, h, render, Component, createContext,
  useState, useEffect, useLayoutEffect, useRef, useMemo, useCallback, useReducer, useContext, useErrorBoundary,
} from '../vendor/htm-preact.js';

/** Join class names, skipping falsy ones: cx('a', cond && 'b', {c: true}). */
export function cx(...parts) {
  const out = [];
  for (const p of parts) {
    if (!p) continue;
    if (typeof p === 'string') out.push(p);
    else if (Array.isArray(p)) out.push(cx(...p));
    else for (const k of Object.keys(p)) if (p[k]) out.push(k);
  }
  return out.join(' ');
}

/** Run fn after `ms` of quiet. The returned function has .cancel() and .flush(). */
export function debounce(fn, ms = 250) {
  let timer = null, lastArgs = null;
  const run = () => { timer = null; const a = lastArgs; lastArgs = null; if (a) fn(...a); };
  const wrapped = (...args) => { lastArgs = args; clearTimeout(timer); timer = setTimeout(run, ms); };
  wrapped.cancel = () => { clearTimeout(timer); timer = null; lastArgs = null; };
  wrapped.flush = () => { if (timer) { clearTimeout(timer); run(); } };
  return wrapped;
}

export const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

let _uid = 0;
/** A short id unique within this page load, for DOM ids and keys. */
export const uid = (prefix = 'u') => `${prefix}${(++_uid).toString(36)}`;

/** True when a keyboard event comes from somewhere the user is typing. A textbox that is not read-only counts too: a
 *  code or formula box shows its text that way until its editor has started (code-editor.js ce-static). */
export function isTyping(event) {
  const t = event.target;
  if (!t || !t.tagName) return false;
  return t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName)
    || !!t.closest?.('.ag-cell-inline-editing, .ag-popup-editor, [role="textbox"]:not([aria-readonly="true"])');
}
