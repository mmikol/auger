// Type-to-filter pickers, made for choosing columns.
//   Combobox       one value.   MultiCombobox  several values, shown as removable chips.
//   options        [{value, label?, family?, hint?, disabled?}] or plain strings. `family` (text, int, decimal,
//                  bool, date, datetime) draws the type glyph; `hint` is quiet text at the right.
// Keys: type to filter, Up / Down to move, Enter to pick, Escape closes the list (and only the list: a
// dialog around it stays open). The list is a popover, so nothing clips it.
//   matchOptions(options, query)   the filter and ranking: starts-with, then word starts, then contains,
//                                  then letters in order.

import { html, cx, uid, useLayoutEffect, useMemo, useRef, useState } from '../lib.js';
import { Icon, TypeGlyph } from './icon.js';
import { placeNear } from './popover.js';
import { LIMITS, cutNote } from '../limits.js';

const maxShown = () => LIMITS.PICKER_OPTIONS;  // AUGER_PICKER_OPTIONS (js/limits.js)

const normalize = (options) => options.map((option) => {
  const o = option !== null && typeof option === 'object' ? option : { value: option };
  return { ...o, label: o.label === undefined || o.label === null ? String(o.value) : String(o.label) };
});

function rank(label, q) {
  const text = label.toLowerCase();
  const at = text.indexOf(q);
  if (at === 0) return 0;
  if (at > 0) return /[\s_\-./]/.test(text[at - 1]) ? 1 : 2;
  let from = 0;
  for (const ch of q) {
    from = text.indexOf(ch, from) + 1;
    if (!from) return -1;
  }
  return 3;
}

export function matchOptions(options, query) {
  const q = String(query || '').trim().toLowerCase();
  if (!q) return options;
  return options
    .map((option, index) => ({ option, index, score: rank(option.label, q) }))
    .filter((m) => m.score >= 0)
    .sort((a, b) => a.score - b.score || a.index - b.index)
    .map((m) => m.option);
}

/** Show the list popover under its field while open, keep it placed, keep the active row in view. */
function useListPopover(open, boxRef, listRef, active, count) {
  const place = () => {
    const box = boxRef.current.getBoundingClientRect();
    listRef.current.style.minWidth = `${Math.round(box.width)}px`;
    placeNear(listRef.current, box, 'bottom-start', 2);
  };

  useLayoutEffect(() => {
    if (!open) return undefined;
    const list = listRef.current;
    list.showPopover();
    const follow = (event) => { if (!(event.target instanceof Node && list.contains(event.target))) place(); };
    window.addEventListener('resize', follow);
    window.addEventListener('scroll', follow, true);
    return () => {
      window.removeEventListener('resize', follow);
      window.removeEventListener('scroll', follow, true);
      if (list.matches(':popover-open')) list.hidePopover();
    };
  }, [open]);

  useLayoutEffect(() => { if (open) place(); }, [open, count]);

  useLayoutEffect(() => {
    const row = open && listRef.current.querySelector('.is-active');
    if (row) row.scrollIntoView({ block: 'nearest' });
  }, [open, active]);
}

function OptionList({ id, listRef, label, shown, active, isSelected, multi, emptyText, onPick, onHover }) {
  const rows = shown.slice(0, maxShown());
  return html`<div ref=${listRef} id=${id} popover="manual" role="listbox" aria-label=${label} aria-multiselectable=${multi ? 'true' : undefined}
    class="ui-popover ui-listbox" onMouseDown=${(event) => event.preventDefault()} onClick=${(event) => event.preventDefault()}>
    ${rows.map((option, i) => html`<div key=${i} id=${`${id}-${i}`} role="option" aria-selected=${isSelected(option) ? 'true' : 'false'}
        aria-disabled=${option.disabled ? 'true' : undefined} class=${cx('ui-option', i === active && 'is-active')}
        onClick=${() => onPick(option)} onPointerMove=${() => onHover(i)}>
      ${multi && html`<span class="ui-option-check">${isSelected(option) && html`<${Icon} name="check" size=${14} />`}</span>`}
      ${option.family && html`<${TypeGlyph} family=${option.family} data-tip=${undefined} />`}
      <span class="ui-option-label">${option.label}</span>
      ${option.hint && html`<span class="ui-option-hint">${option.hint}</span>`}
    </div>`)}
    ${!rows.length && html`<div class="ui-option-note">${emptyText}</div>`}
    ${shown.length > maxShown() && html`<div class="ui-option-note">${cutNote('PICKER_OPTIONS', maxShown(), shown.length, 'options')}</div>`}
  </div>`;
}

/** The state both pickers share: the query, the open flag, the active row and the key handling around them. */
function usePicker({ options, disabled, onPick, isDisabled, onQuery = null, extra = null }) {
  const opts = useMemo(() => normalize(options), [options]);
  const [open, setOpen] = useState(false);
  const [query, setTyped] = useState('');
  const [active, setActive] = useState(0);
  // extra(query, opts): one more row first (a value typed that is not in the list), or null
  const shown = useMemo(() => {
    if (!open) return [];
    const added = extra ? extra(query, opts) : null;
    return added ? [added, ...matchOptions(opts, query)] : matchOptions(opts, query);
  }, [open, opts, query, extra]);
  const usable = (option) => option && !option.disabled && !(isDisabled && isDisabled(option));
  const setQuery = (text) => {
    setTyped(text);
    if (onQuery) onQuery(text);
  };
  // after typing (active -1) Enter takes the first match; the typed value's own "Add" row is first only when alone
  const current = active >= 0 ? active : shown.length > 1 && shown[0] && shown[0].created ? 1 : 0;

  const openAt = (index) => {
    if (disabled) return;
    setActive(Math.max(0, index));
    setOpen(true);
  };
  const close = () => {
    setOpen(false);
    setQuery('');
  };
  const move = (step) => {
    const count = Math.min(shown.length, maxShown());
    for (let i = 1; i <= count; i++) {
      const next = (current + step * i + count * i) % count;
      if (usable(shown[next])) { setActive(next); return; }
    }
  };
  const type = (text) => {
    setQuery(text);
    setActive(-1);
    setOpen(true);
  };
  const pick = (option) => { if (usable(option)) onPick(option); };
  /** Returns true when the key was used; the caller then leaves the event alone. */
  const keyDown = (event, firstIndex) => {
    const used = () => { event.preventDefault(); event.stopPropagation(); return true; };
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      if (!open) openAt(firstIndex);
      else move(event.key === 'ArrowDown' ? 1 : -1);
      return used();
    }
    if (!open) return false;
    if (event.key === 'Enter') { pick(shown[current]); return used(); }
    if (event.key === 'Escape') { close(); return used(); }
    if (event.key === 'Tab') close();
    return false;
  };
  return { opts, open, query, active: current, shown, setActive, setQuery, openAt, close, type, pick, keyDown, usable };
}

export function Combobox({
  options = [], value, onChange, placeholder = 'Pick one', size = 'md', disabled = false, clearable = false,
  emptyText = 'No match', autoFocus = false, label, class: cls, innerRef, ...rest
}) {
  const id = useMemo(() => uid('cb'), []);
  const boxRef = useRef(null);
  const listRef = useRef(null);
  const inputRef = useRef(null);
  const picker = usePicker({
    options, disabled,
    onPick: (option) => { picker.close(); if (onChange) onChange(option.value, option); },
  });
  const { opts, open, query, active, shown } = picker;
  const selected = opts.find((option) => Object.is(option.value, value)) || null;
  useListPopover(open, boxRef, listRef, active, shown.length);
  useLayoutEffect(() => { if (autoFocus) inputRef.current.focus(); }, []);

  const selectedIndex = Math.max(0, opts.indexOf(selected));
  const setInput = (el) => {
    inputRef.current = el;
    if (typeof innerRef === 'function') innerRef(el);
    else if (innerRef) innerRef.current = el;
  };
  const clear = () => {
    if (onChange) onChange(null, null);
    inputRef.current.focus();
  };

  return html`<span ref=${boxRef} class=${cx('ui-input', 'ui-combo', `ui-size-${size}`, disabled && 'is-disabled', cls)}>
    ${selected && selected.family && !open && html`<${TypeGlyph} family=${selected.family} />`}
    <input ref=${setInput} type="text" role="combobox" aria-expanded=${open ? 'true' : 'false'} aria-controls=${id} aria-autocomplete="list"
      aria-activedescendant=${open && shown[active] ? `${id}-${active}` : undefined} aria-label=${label} disabled=${disabled}
      autofocus=${autoFocus} autocomplete="off" spellcheck=${false}
      value=${open ? query : selected ? selected.label : ''} placeholder=${selected ? selected.label : placeholder}
      onInput=${(event) => picker.type(event.target.value)}
      onMouseDown=${() => { if (!open) picker.openAt(selectedIndex); }} onFocus=${(event) => event.target.select()}
      onKeyDown=${(event) => picker.keyDown(event, selectedIndex)}
      onBlur=${picker.close} ...${rest} />
    ${clearable && selected && !disabled && html`<button type="button" class="ui-combo-clear" aria-label="Clear" onClick=${clear}><${Icon} name="close" size=${12} /></button>`}
    <${Icon} name="chevron-down" size=${14} class="ui-combo-arrow" />
    <${OptionList} id=${id} listRef=${listRef} label=${label} shown=${shown} active=${active} emptyText=${emptyText}
      isSelected=${(option) => option === selected} onPick=${picker.pick} onHover=${picker.setActive} />
  </span>`;
}

export function MultiCombobox({
  options = [], value = [], onChange, placeholder = 'Add', size = 'md', disabled = false, max = Infinity,
  emptyText = 'No match', label, class: cls, onQuery = null, create = false, onPasteList = null, ...rest
}) {
  // create: a typed text that is not among the options can be added as it is (the list's first row, "Add");
  // onQuery(text): the typed text, for a list that is searched elsewhere (the server); onPasteList(text) -> [values]
  // | null: a pasted list split into values (null: pasted as typed text)
  const id = useMemo(() => uid('mcb'), []);
  const boxRef = useRef(null);
  const listRef = useRef(null);
  const inputRef = useRef(null);
  const has = (option) => value.some((v) => Object.is(v, option.value));
  const full = value.length >= max;
  const toggle = (option) => {
    if (!onChange) return;
    onChange(has(option) ? value.filter((v) => !Object.is(v, option.value)) : [...value, option.value]);
  };
  const extra = useMemo(() => (create ? (query, opts) => {
    const typed = query.trim();
    if (!typed || opts.some((option) => option.label === typed) || value.some((v) => String(v) === typed)) return null;
    return { value: typed, label: typed, hint: 'Add', created: true };
  } : null), [create, value]);
  const picker = usePicker({
    options, disabled, onQuery, extra,
    isDisabled: (option) => full && !has(option),
    onPick: (option) => { picker.setQuery(''); toggle(option); },
  });
  const paste = (event) => {
    if (!onPasteList || !onChange || !event.clipboardData) return;
    const items = onPasteList(event.clipboardData.getData('text/plain'));
    if (!items) return;
    event.preventDefault();
    const added = items.filter((item) => !value.some((v) => String(v) === String(item)));
    onChange([...value, ...added].slice(0, Number.isFinite(max) ? max : undefined));
  };
  const { opts, open, query, active, shown } = picker;
  const chosen = value.map((v) => opts.find((option) => Object.is(option.value, v)) || { value: v, label: String(v) });
  useListPopover(open, boxRef, listRef, active, shown.length + value.length);

  const keyDown = (event) => {
    if (picker.keyDown(event, 0)) return;
    if (event.key === 'Backspace' && !query && chosen.length) toggle(chosen[chosen.length - 1]);
  };

  return html`<span ref=${boxRef} class=${cx('ui-input', 'ui-combo', 'ui-combo-multi', `ui-size-${size}`, disabled && 'is-disabled', cls)}
    onMouseDown=${(event) => { if (event.target === event.currentTarget) { event.preventDefault(); inputRef.current.focus(); picker.openAt(0); } }}>
    ${chosen.map((option) => html`<span key=${String(option.value)} class="ui-chip ui-chip-in">
      ${option.family && html`<${TypeGlyph} family=${option.family} />`}
      <span class="ui-chip-label">${option.label}</span>
      ${!disabled && html`<button type="button" class="ui-chip-x" aria-label=${`Remove ${option.label}`} onClick=${() => toggle(option)}><${Icon} name="close" size=${12} /></button>`}
    </span>`)}
    <input ref=${inputRef} type="text" role="combobox" aria-expanded=${open ? 'true' : 'false'} aria-controls=${id} aria-autocomplete="list"
      aria-activedescendant=${open && shown[active] ? `${id}-${active}` : undefined} aria-label=${label} disabled=${disabled}
      autocomplete="off" spellcheck=${false} value=${query} placeholder=${chosen.length ? '' : placeholder}
      onInput=${(event) => picker.type(event.target.value)} onMouseDown=${() => { if (!open) picker.openAt(0); }}
      onKeyDown=${keyDown} onBlur=${picker.close} onPaste=${paste} ...${rest} />
    <${OptionList} id=${id} listRef=${listRef} label=${label} shown=${shown} active=${active} emptyText=${emptyText} multi
      isSelected=${has} onPick=${picker.pick} onHover=${picker.setActive} />
  </span>`;
}
