// Several things at once, drawn the same way in every list (agent crud, SPEC 38). Styles: css/crud.css.
//
//   BulkBar      {count, actions: [{id, label, icon, danger, keys, onClick, disabled}], onClear, compact, class}
//                a toolbar ".crud-bar" that shows how many are picked ("3 selected"), one button per action
//                ([data-act=<id>]) and a close button that lets go of the selection (Escape in the lists).
//                compact: icon buttons, the label as their name and tooltip (a narrow pane). Draws nothing while count is 0.
//   SelectAll    {state: 'none' | 'some' | 'all', onChange(), label = 'Select all', disabled}
//                the box at the head of a list: ticked when all are, a dash when some are.
//   ConfirmMany  {open, title, names, action = 'Delete', danger = true, onConfirm, onCancel}
//                the one question before something that cannot be taken back with Undo: its title says what and
//                how many ("Delete 3 EDAs"), the body lists the names (the first 8, then "+ N"), Cmd/Ctrl+Enter confirms.
//   useTicks(order)  a list's ticked rows: {selected: Set, pick(id, event) (Shift ticks a run), all(force), clear(),
//                    keepOnly(ids)}; `order` is the ids of the rows shown, top to bottom
//   listKeys(event, {ids, selected, row, onAll, onClear, onDelete(ids, ticked), onDuplicate(ids, ticked), onRename, onPick})
//                    the keys of a list that has the keyboard (its onKeyDown): Cmd/Ctrl+A, Cmd/Ctrl+D, Delete /
//                    Backspace, Escape, F2, Space; Delete and Cmd/Ctrl+D take the ticked rows, else the row `row`
//
// Selectors: .crud-bar[role=toolbar] .crud-count [data-act], .crud-all (the select-all label), dialog.crud-confirm
// li.crud-name, .crud-more.

import { html, cx, useRef, useState } from '../lib.js';
import { formatCount } from '../format.js';
import { namesShown, pickAfter, picked, toggleAll } from '../crud-logic.js';
import { Button, IconButton } from './button.js';
import { Checkbox } from './fields.js';
import { Dialog } from './overlay.js';

export function BulkBar({ count, actions = [], onClear, compact = false, class: cls, ...rest }) {
  if (!count) return null;
  return html`<div class=${cx('crud-bar', compact && 'is-compact', cls)} role="toolbar" aria-label="Selected" ...${rest}>
    <span class="crud-count" aria-live="polite">${formatCount(count)} selected</span>
    ${actions.map((action) => (compact
      ? html`<${IconButton} key=${action.id} size="sm" variant=${action.danger ? 'danger' : 'ghost'} icon=${action.icon} label=${action.label}
          keys=${action.keys} disabled=${action.disabled} data-act=${action.id} onClick=${action.onClick} />`
      : html`<${Button} key=${action.id} size="sm" variant=${action.danger ? 'danger' : 'ghost'} icon=${action.icon}
          keys=${action.keys} disabled=${action.disabled} data-act=${action.id} onClick=${action.onClick}>${action.label}<//>`))}
    <${IconButton} size="sm" icon="close" label="Clear selection" keys="escape" data-act="clear" onClick=${onClear} />
  </div>`;
}

export function SelectAll({ state, onChange, label = 'Select all', disabled = false }) {
  return html`<${Checkbox} class="crud-all" checked=${state === 'all'} indeterminate=${state === 'some'} disabled=${disabled}
    aria-label=${label} title=${label} onChange=${() => onChange()} />`;
}

export function ConfirmMany({ open, title, names = [], action = 'Delete', danger = true, onConfirm, onCancel }) {
  const { shown, more } = namesShown(names);
  return html`<${Dialog} open=${open} onClose=${onCancel} title=${title} size="sm" class="crud-confirm" onConfirm=${onConfirm}
      footer=${html`<${Button} variant="ghost" onClick=${onCancel}>Cancel<//>
        <${Button} variant=${danger ? 'danger' : 'primary'} keys="mod+enter" data-act="confirm" onClick=${onConfirm}>${action}<//>`}>
    <ul class="crud-names">
      ${shown.map((name, at) => html`<li key=${at} class="crud-name truncate" title=${name}>${name}</li>`)}
      ${more > 0 && html`<li class="crud-more muted">+ ${formatCount(more)}</li>`}
    </ul>
  <//>`;
}

const NONE = new Set();

/** A list's ticked rows: {selected: Set, pick(id, event), all(force), clear(), set(Set)}; `order` is the rows shown. */
export function useTicks(order) {
  const [state, setState] = useState({ selected: NONE, anchor: null });
  const live = useRef(order);
  live.current = order;
  return {
    selected: state.selected,
    pick: (id, event) => setState((now) => pickAfter(now.selected, live.current, id, { shift: !!(event && event.shiftKey), anchor: now.anchor })),
    all: (force) => setState((now) => ({ selected: force ? new Set(live.current) : toggleAll(now.selected, live.current), anchor: null })),
    clear: () => setState({ selected: NONE, anchor: null }),
    keepOnly: (ids) => setState((now) => ({ ...now, selected: new Set(picked(now.selected, ids)) })),
  };
}

/** The keys a list answers while it has the keyboard; `row` is the row the keyboard is on, if any. */
export function listKeys(event, { ids, selected, row, onAll, onClear, onDelete, onDuplicate, onRename, onPick }) {
  const mod = event.metaKey || event.ctrlKey;
  const typing = event.target.closest('input[type=text], input:not([type]), textarea, [contenteditable]');
  if (typing) return;
  const key = event.key.toLowerCase();
  const chosen = ids.filter((id) => selected.has(id));
  let done = true;
  if (mod && key === 'a') onAll(true);
  else if (mod && key === 'd' && onDuplicate) onDuplicate(chosen.length ? chosen : row ? [row] : [], chosen.length > 0);
  else if (!mod && (key === 'delete' || key === 'backspace') && onDelete) onDelete(chosen.length ? chosen : row ? [row] : [], chosen.length > 0);
  else if (!mod && key === 'escape' && chosen.length) onClear();
  else if (!mod && key === 'f2' && row && onRename) onRename(row);
  else if (!mod && key === ' ' && row && onPick && !event.target.matches('input[type=checkbox]')) onPick(row, event);
  else done = false;
  if (done) {
    event.preventDefault();
    event.stopPropagation();
  }
}
