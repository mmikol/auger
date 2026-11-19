// Form controls. All controlled: `value` in, `onChange(value)` out (the value, not the event).
//   Field        a label above one control, with a hint or an error under it
//   TextField    one line of text; onCommit(value) on Enter and on blur after a change,
//                onCancel() on Escape and on blur without a change (rename-in-place uses both)
//   NumberField  a number or null, typed the way the browser's locale writes numbers (locale.js readNumber:
//                "2,5" is 2.5, never 25); text that cannot be read one way keeps its words and says why under the
//                box ("Ambiguous: 1234 or 1,234", "Not a number") and changes nothing; steps with Up / Down
//                (Shift x10), clamps on blur
//   `note` on TextField / NumberField: a short message under the box (role alert), e.g. why a value is refused
//   TextArea     grows with its text up to maxRows; onCommit(value) on Cmd/Ctrl+Enter and blur after a change
//   Select       native <select>; option values may be any type
//   Checkbox     native checkbox with a label
//   Switch       on/off button (role="switch")

import { html, cx, clamp, useEffect, useLayoutEffect, useRef, useState } from '../lib.js';
import { Icon } from './icon.js';
import { IconButton } from './button.js';
import { printNumber as printLocal, readNumber as readLocal } from '../locale.js';

const assign = (ref, el) => {
  if (typeof ref === 'function') ref(el);
  else if (ref) ref.current = el;
};

export function Field({ label, hint, error, class: cls, children }) {
  return html`<label class=${cx('ui-field', cls)}>
    <span class="ui-field-label">${label}</span>
    ${children}
    ${error ? html`<span class="ui-field-error" role="alert">${error}</span>` : hint && html`<span class="ui-field-hint">${hint}</span>`}
  </label>`;
}

export function TextField({
  value, onChange, onCommit, onCancel, size = 'md', icon, suffix, type = 'text', invalid = false, disabled = false,
  readOnly = false, clearable = false, selectOnFocus = false, autoFocus = false, label, class: cls, innerRef,
  onKeyDown, onFocus, onBlur, note = null, ...rest
}) {
  const ref = useRef(null);
  const settled = useRef(value);
  const text = value === null || value === undefined ? '' : String(value);

  useLayoutEffect(() => {
    if (!autoFocus) return;
    ref.current.focus();
    if (selectOnFocus) ref.current.select();
  }, []);

  const commit = (next) => { settled.current = next; if (onCommit) onCommit(next); };
  const keyDown = (event) => {
    if (onKeyDown) onKeyDown(event);
    if (event.defaultPrevented || event.isComposing) return;
    if (event.key === 'Enter' && onCommit) {
      event.preventDefault();
      commit(event.target.value);
    } else if (event.key === 'Escape' && onCancel) {
      event.preventDefault();
      event.stopPropagation();
      settled.current = event.target.value;
      onCancel();
    }
  };
  const blur = (event) => {
    if (onBlur) onBlur(event);
    if (event.target.value !== settled.current) commit(event.target.value);
    else if (onCancel) onCancel();
  };
  const focus = (event) => {
    settled.current = event.target.value;
    if (selectOnFocus) event.target.select();
    if (onFocus) onFocus(event);
  };
  const clear = () => {
    if (onChange) onChange('');
    ref.current.focus();
  };

  return html`<span class=${cx('ui-input', `ui-size-${size}`, (invalid || note) && 'is-invalid', note && 'has-note', disabled && 'is-disabled', cls)}>
    ${icon && html`<${Icon} name=${icon} />`}
    <input ref=${(el) => { ref.current = el; assign(innerRef, el); }} type=${type} value=${text} aria-label=${label}
      aria-invalid=${invalid || note ? 'true' : undefined} disabled=${disabled} readOnly=${readOnly} autofocus=${autoFocus}
      autocomplete="off" spellcheck=${false} onInput=${(event) => onChange && onChange(event.target.value)}
      onKeyDown=${keyDown} onFocus=${focus} onBlur=${blur} ...${rest} />
    ${suffix && html`<span class="ui-input-suffix">${suffix}</span>`}
    ${clearable && text && !disabled && html`<${IconButton} size="sm" icon="close" label="Clear" tip=${false} onClick=${clear} />`}
    ${note && html`<span class="ui-input-note" role="alert">${note}</span>`}
  </span>`;
}

const printNumber = (n) => printLocal(n);

/** '' -> null, "1,234.5" / "1.234,5" -> 1234.5 by the locale's marks, anything else -> undefined (not a number yet). */
function readNumber(text) {
  const read = readLocal(text);
  return read.error ? undefined : read.value;
}

export function NumberField({
  value, onChange, min = -Infinity, max = Infinity, step = 1, unit, size = 'md', invalid = false, disabled = false,
  autoFocus = false, label, class: cls, innerRef, ...rest
}) {
  const [text, setText] = useState(() => printNumber(value));
  const [left, setLeft] = useState(false);   // the box was left (or Enter pressed) with text it cannot read
  const read = readLocal(text);
  const unreadable = !!read.error;
  // An ambiguous number says so at once; "Not a number" waits until the box is left (typing "-" is on its way).
  const note = unreadable && (left || read.ambiguous) ? read.error : null;

  useEffect(() => {
    const typed = readNumber(text);
    if (typed === undefined || !Object.is(typed, value === undefined ? null : value)) {
      setText(printNumber(value));
      setLeft(false);
    }
  }, [value]);

  const emit = (n) => { if (onChange && !Object.is(n, value)) onChange(n); };
  const input = (event) => {
    setText(event.target.value);
    setLeft(false);
    const n = readNumber(event.target.value);
    if (n !== undefined) emit(n);
  };
  const settle = () => {
    const n = readNumber(text);
    if (n === undefined) {   // kept as typed, with its note: nothing is changed or guessed
      setLeft(true);
      return;
    }
    const next = n === null ? null : clamp(n, min, max);
    setText(printNumber(next));
    emit(next);
  };
  const keyDown = (event) => {
    if (event.key === 'Enter' && unreadable) setLeft(true);
    if (event.key !== 'ArrowUp' && event.key !== 'ArrowDown') return;
    event.preventDefault();
    event.stopPropagation();
    const typed = readNumber(text);
    const from = (typed === undefined ? value : typed) || 0;
    const by = step * (event.shiftKey ? 10 : 1) * (event.key === 'ArrowUp' ? 1 : -1);
    const next = clamp(Number((from + by).toPrecision(12)), min, max);
    setText(printNumber(next));
    setLeft(false);
    emit(next);
  };

  return html`<span class=${cx('ui-input', 'ui-input-number', `ui-size-${size}`, (invalid || unreadable) && 'is-invalid', note && 'has-note', disabled && 'is-disabled', cls)}>
    <input ref=${(el) => assign(innerRef, el)} type="text" inputmode="decimal" value=${text} aria-label=${label}
      aria-invalid=${invalid || unreadable ? 'true' : undefined} disabled=${disabled} autofocus=${autoFocus} autocomplete="off"
      onInput=${input} onBlur=${settle} onKeyDown=${keyDown} ...${rest} />
    ${unit && html`<span class="ui-input-suffix">${unit}</span>`}
    ${note && html`<span class="ui-input-note" role="alert">${note}</span>`}
  </span>`;
}

export function TextArea({
  value, onChange, onCommit, rows = 2, maxRows = 12, mono = false, disabled = false, autoFocus = false, label,
  class: cls, innerRef, onKeyDown, ...rest
}) {
  const ref = useRef(null);
  const settled = useRef(value);
  const text = value === null || value === undefined ? '' : String(value);

  // Grow to fit the text. A hidden textarea measures 0, so measure again whenever its width changes.
  const fit = () => {
    const el = ref.current;
    if (!el || !el.scrollHeight) return;
    el.style.height = 'auto';
    el.style.height = `${el.scrollHeight + el.offsetHeight - el.clientHeight}px`;
  };
  useLayoutEffect(fit, [text, maxRows]);
  useLayoutEffect(() => {
    const el = ref.current;
    if (autoFocus) el.focus();
    let width = el.clientWidth;
    const watcher = new ResizeObserver(() => {
      if (el.clientWidth === width) return;
      width = el.clientWidth;
      fit();
    });
    watcher.observe(el);
    return () => watcher.disconnect();
  }, []);

  const commit = (next) => {
    if (next === settled.current) return;
    settled.current = next;
    if (onCommit) onCommit(next);
  };
  const keyDown = (event) => {
    if (onKeyDown) onKeyDown(event);
    if (event.key === 'Enter' && (event.metaKey || event.ctrlKey) && onCommit && !event.defaultPrevented) {
      event.preventDefault();
      event.stopPropagation();
      commit(event.target.value);
    }
  };

  return html`<textarea ref=${(el) => { ref.current = el; assign(innerRef, el); }} class=${cx('ui-textarea', mono && 'ui-mono', cls)}
    rows=${rows} style=${{ '--max-rows': maxRows }} value=${text} aria-label=${label} disabled=${disabled} autofocus=${autoFocus}
    spellcheck=${!mono} onInput=${(event) => onChange && onChange(event.target.value)}
    onFocus=${(event) => { settled.current = event.target.value; }} onBlur=${(event) => commit(event.target.value)}
    onKeyDown=${keyDown} ...${rest}></textarea>`;
}

export function Select({ options = [], value, onChange, placeholder, size = 'md', disabled = false, label, class: cls, innerRef, ...rest }) {
  const list = options.map((option) => (option !== null && typeof option === 'object' ? option : { value: option, label: String(option) }));
  const index = list.findIndex((option) => Object.is(option.value, value));
  const change = (event) => {
    const option = list[Number(event.target.value)];
    if (option && onChange) onChange(option.value);
  };
  return html`<span class=${cx('ui-select', `ui-size-${size}`, disabled && 'is-disabled', cls)}>
    <select ref=${innerRef} value=${index < 0 ? '' : String(index)} aria-label=${label} disabled=${disabled} onChange=${change} ...${rest}>
      ${index < 0 && html`<option value="" disabled>${placeholder || 'Pick one'}</option>`}
      ${list.map((option, i) => html`<option value=${String(i)} disabled=${option.disabled}>${option.label === undefined ? String(option.value) : option.label}</option>`)}
    </select>
    <${Icon} name="chevron-down" size=${14} />
  </span>`;
}

export function Checkbox({ checked = false, indeterminate = false, onChange, disabled = false, class: cls, innerRef, children, ...rest }) {
  const change = (event) => {
    const next = event.target.checked;
    event.target.checked = checked;
    if (onChange) onChange(next);
  };
  return html`<label class=${cx('ui-check', disabled && 'is-disabled', cls)}>
    <input ref=${innerRef} type="checkbox" checked=${checked} indeterminate=${indeterminate} disabled=${disabled} onChange=${change} ...${rest} />
    ${children !== undefined && html`<span>${children}</span>`}
  </label>`;
}

export function Switch({ checked = false, onChange, disabled = false, size = 'md', label, class: cls, innerRef, children, ...rest }) {
  return html`<label class=${cx('ui-switch', `ui-size-${size}`, disabled && 'is-disabled', cls)}>
    <button ref=${innerRef} type="button" role="switch" aria-checked=${checked ? 'true' : 'false'} aria-label=${children === undefined ? label : undefined}
      disabled=${disabled} onClick=${() => onChange && onChange(!checked)} ...${rest}><span class="ui-switch-thumb"></span></button>
    ${children !== undefined && html`<span>${children}</span>`}
  </label>`;
}
