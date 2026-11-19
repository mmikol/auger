// Named values (SPEC 19.2): a number, a text, a date, a list or a column kept under a name in the case and
// used in any step as {name}.
//
//   <ValuesPanel open onClose tableId />    the "Values" dialog of the path bar: every value with where it is
//                                           used, add, change (a new name moves every use), delete
//   <ValuePick onPick(name) want compact onOpenChange />   a button that lists the values to pick from; draws
//                                           nothing while the case has no value of the wanted kind.
//                                           want: 'any' | 'number' | 'text' | 'date' | 'list' | 'column'
//   <WithValue value onChange want>control<//>   a field that can hold a named value: the control with a
//                                           ValuePick beside it, or - once a value is picked - its name as a chip
//   useValueList()                          [{name, kind, value}] of the case, by name (plain value from the store)
//
// Selectors: .nv (the dialog), tr.nv-row[data-name], .nv-form, [data-act="value-add" | "value-save" |
// "value-edit" | "value-duplicate" | "value-delete"], [data-act="values"] (a pick button), .nv-chip.
// Several at once (agent crud): td.crud-tick boxes, .crud-tools over the table (tool-ticks.js).

import { html, useMemo, useState } from '../../lib.js';
import { api, casePath } from '../../api.js';
import { useQuery } from '../../query.js';
import { useStore } from '../../store.js';
import { LIMITS } from '../../limits.js';
import { formatCount } from '../../format.js';
import { Button, Checkbox, Chip, Combobox, Dialog, ErrorBox, IconButton, Menu, MenuItem, Select, TextField } from '../../ui/index.js';
import { useTicks } from '../../ui/bulk.js';
import { useCatalog, useColumns } from './queries.js';
import { goodName, readValue, refName, valueList, valueRef, valueShown, valuesFor } from './tools-logic.js';
import { removeValue, saveValue } from './tools-actions.js';
import { TickBar, duplicateValues, removeValues, tickKeys } from './tool-ticks.js';
import { joinList, printNumber } from '../../locale.js';

const KINDS = [{ value: 'number', label: 'Number' }, { value: 'text', label: 'Text' }, { value: 'date', label: 'Date' }, { value: 'list', label: 'List' }, { value: 'column', label: 'Column' }];
const PLACEHOLDER = { number: printNumber(0.2), text: 'Text', list: joinList(['a', 'b', 'c']) };   // the locale's marks (locale.js)
const BLANK = { name: '', kind: 'number', text: '', was: null };

export function useValueList() {
  const values = useStore((s) => (s.recipe && s.recipe.values) || null);
  return useMemo(() => valueList(values), [values]);
}

export function ValuePick({ onPick, want = 'any', compact = false, onOpenChange = null, label = 'Values' }) {
  const list = valuesFor(useValueList(), want);
  if (!list.length) return null;
  const trigger = (props) => {
    const state = { ...props, 'data-act': 'values' };
    return compact
      ? html`<${IconButton} size="sm" icon="hash" label="Use a value" ...${state} />`
      : html`<${Button} size="sm" variant="ghost" icon="hash" ...${state}>${label}<//>`;
  };
  return html`<${Menu} label="Values" class="nv-menu" trigger=${trigger} onClose=${onOpenChange ? () => onOpenChange(false) : undefined}>
    ${list.map((entry) => html`<${MenuItem} key=${entry.name} data-value=${entry.name} hint=${valueShown(entry)} onSelect=${() => onPick(entry.name)}>${entry.name}<//>`)}
  <//>`;
}

export function WithValue({ value, onChange, want = 'any', children }) {
  const name = refName(value);
  const any = valuesFor(useValueList(), want).length > 0;
  if (name) return html`<${Chip} class="nv-chip" icon="hash" onRemove=${() => onChange(undefined)} removeLabel="Clear the value">${name}<//>`;
  // A case without a value of this kind shows the control as it always was.
  if (!any) return children;
  return html`<div class="nv-with">${children}<${ValuePick} compact want=${want} onPick=${(picked) => onChange(valueRef(picked))} /></div>`;
}

function useUses() {
  const caseId = useStore((s) => s.caseId);
  const rev = useStore((s) => s.rev);
  return useQuery(caseId ? ['values', caseId, rev] : null, (signal) => api.get(casePath(caseId, '/values'), { signal }));
}

function ValueForm({ draft, setDraft, columns, kinds, onDone }) {
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState(null);
  const set = (patch) => { setRefused(null); setDraft({ ...draft, ...patch }); };
  const save = async () => {
    if (busy) return;
    const name = draft.name.trim();
    if (!goodName(name) || /^\d/.test(name)) return setRefused({ message: 'Name: letters, digits and _' });
    const read = readValue(draft.kind, draft.text);
    if (read.error) return setRefused({ message: read.error });
    setBusy(true);
    try {
      await saveValue(draft.was || name, { kind: draft.kind, value: read.value, ...(draft.was && draft.was !== name ? { name } : {}) }, { inline: true });
      onDone();
    } catch (error) {
      setRefused(error);
    }
    return setBusy(false);
  };
  const enter = (event) => {
    if (event.key !== 'Enter') return;
    event.preventDefault();
    event.stopPropagation();
    save();
  };
  return html`<div class="nv-form" onKeyDown=${enter}>
    <div class="nv-form-line">
      <${TextField} size="sm" class="nv-name" value=${draft.name} onChange=${(name) => set({ name })} label="Name" placeholder="Name" maxlength=${LIMITS.NAME_VALUE_CHARS} />
      <${Select} size="sm" options=${kinds} value=${draft.kind} onChange=${(kind) => set({ kind, text: '' })} label="Kind" />
      ${draft.kind === 'column'
        ? html`<${Combobox} size="sm" class="nv-value" options=${(columns || []).map((column) => ({ value: column.name, family: column.family }))}
            value=${draft.text || null} onChange=${(text) => set({ text: text || '' })} placeholder="Pick a column" label="Value" />`
        : html`<${TextField} size="sm" class="nv-value" type=${draft.kind === 'date' ? 'date' : 'text'} value=${draft.text} onChange=${(text) => set({ text })}
            label="Value" placeholder=${PLACEHOLDER[draft.kind] || ''} inputmode=${draft.kind === 'number' ? 'decimal' : undefined} />`}
      <${Button} size="sm" variant="primary" busy=${busy} data-act=${draft.was ? 'value-save' : 'value-add'} onClick=${save}>${draft.was ? 'Save' : 'Add'}<//>
      ${draft.was && html`<${Button} size="sm" variant="ghost" onClick=${onDone}>Cancel<//>`}
    </div>
    ${refused && html`<${ErrorBox} compact title=${refused.message} next=${refused.hint} />`}
  </div>`;
}

export function ValuesPanel({ open, onClose, tableId }) {
  const list = useValueList();
  const uses = useUses().data;
  const columns = useColumns(tableId);
  const catalog = useCatalog().data;
  const kinds = (catalog && catalog.value_kinds) || KINDS;
  const [draft, setDraft] = useState(BLANK);
  const [refused, setRefused] = useState(null);
  const used = (name) => ((uses && uses.values.find((entry) => entry.name === name)) || { used: [] }).used;
  const kindName = (kind) => (kinds.find((entry) => entry.value === kind) || { label: kind }).label;
  const where = (name) => [...new Set(used(name).map((use) => use.table))].join(', ');
  const remove = (name) => {
    setRefused(null);
    removeValue(name, { inline: true }).catch(setRefused);
  };
  // several at once (agent crud, tool-ticks.js): a box per row, the bar over the table, the list's keys
  const order = list.map((entry) => entry.name);
  const ticks = useTicks(order);
  const many = {
    onDuplicate: (names) => { setRefused(null); duplicateValues(names, { inline: true }).then(ticks.clear, setRefused); },
    onDelete: (names) => { setRefused(null); removeValues(names, { inline: true }).then(ticks.clear, setRefused); },
  };
  return html`<${Dialog} open=${open} onClose=${onClose} title="Values" size="md" class="nv">
    <${TickBar} ticks=${ticks} order=${order} what="Select all values" ...${many} />
    ${list.length > 0 && html`<table class="bd-table nv-table" onKeyDown=${tickKeys(ticks, order, many)}>
      <thead><tr><th scope="col" class="crud-tick"></th><th scope="col">Name</th><th scope="col">Kind</th><th scope="col">Value</th><th scope="col" class="bd-num">Used</th><th scope="col"></th></tr></thead>
      <tbody>${list.map((entry) => html`<tr key=${entry.name} class=${ticks.selected.has(entry.name) ? 'nv-row is-picked' : 'nv-row'} data-name=${entry.name}>
        <td class="crud-tick"><${Checkbox} checked=${ticks.selected.has(entry.name)} aria-label=${`Select ${entry.name}`} onClick=${(event) => ticks.pick(entry.name, event)} /></td>
        <th scope="row"><code>${valueRef(entry.name)}</code></th>
        <td>${kindName(entry.kind)}</td>
        <td class="nv-shown" title=${valueShown(entry)}>${valueShown(entry)}</td>
        <td class="bd-num" title=${where(entry.name)}>${uses ? formatCount(used(entry.name).length) : ''}</td>
        <td class="nv-tools">
          <${IconButton} size="sm" icon="edit" label=${`Edit ${entry.name}`} data-act="value-edit"
            onClick=${() => { setRefused(null); setDraft({ name: entry.name, kind: entry.kind, text: valueShown(entry), was: entry.name }); }} />
          <${IconButton} size="sm" icon="copy" label=${`Duplicate ${entry.name}`} data-act="value-duplicate" onClick=${() => many.onDuplicate([entry.name])} />
          <${IconButton} size="sm" icon="trash" label=${`Delete ${entry.name}`} data-act="value-delete" disabled=${!!uses && used(entry.name).length > 0}
            onClick=${() => remove(entry.name)} />
        </td>
      </tr>`)}</tbody>
    </table>`}
    ${refused && html`<${ErrorBox} compact title=${refused.message} next=${refused.hint} />`}
    <${ValueForm} key=${draft.was || 'new'} draft=${draft} setDraft=${setDraft} columns=${columns} kinds=${kinds} onDone=${() => setDraft(BLANK)} />
  <//>`;
}
