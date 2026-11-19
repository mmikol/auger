// Saved formulas (SPEC 19.3): a formula kept under a name with its arguments, used in any formula box as
// name(a, b) and listed there under "Saved".
//
//   <FormulasPanel open onClose />     the "Saved formulas" dialog of the path bar: add, change (a new name moves
//                                      every call), duplicate, delete; several at once (agent crud, tool-ticks.js)
//
// Selectors: .sf (the dialog), li.sf-row[data-name] (.crud-tick), .sf-form, [data-act="formula-add" | "formula-save" |
// "formula-edit" | "formula-duplicate" | "formula-delete"], .crud-tools.

import { html, useMemo, useState } from '../../lib.js';
import { useStore } from '../../store.js';
import { LIMITS } from '../../limits.js';
import { Button, Checkbox, Dialog, ErrorBox, Field, IconButton, TextField } from '../../ui/index.js';
import { useTicks } from '../../ui/bulk.js';
import { formulaCall, formulaList, readArgs } from './tools-logic.js';
import { removeFormula, saveFormula } from './tools-actions.js';
import { TickBar, duplicateFormulas, removeFormulas, renameFormula, tickKeys } from './tool-ticks.js';
import { FormulaBox } from './functions.js';
import { formulaHint } from './locale-forms.js';
import { joinList } from '../../locale.js';

const BLANK = { name: '', args: '', expr: '', note: '', was: null };

function FormulaForm({ draft, setDraft, onDone }) {
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState(null);
  const set = (patch) => { setRefused(null); setDraft({ ...draft, ...patch }); };
  const args = readArgs(draft.args);
  const save = async () => {
    if (busy) return;
    const name = draft.name.trim();
    if (!name) { setRefused({ message: 'Required: Name' }); return; }
    if (!draft.expr.trim()) { setRefused({ message: 'Required: Formula' }); return; }
    setBusy(true);
    try {
      // a new name first moves every call (agent crud); the same body saved again then changes nothing
      if (draft.was && name !== draft.was) await renameFormula(draft.was, name, { inline: true });
      await saveFormula(name, { args, expr: draft.expr, note: draft.note.trim() }, { inline: true });
      onDone();
    } catch (error) {
      setRefused(error);
    }
    setBusy(false);
  };
  return html`<div class="sf-form">
    <div class="sf-form-line">
      <${Field} label="Name"><${TextField} size="sm" value=${draft.name} onChange=${(name) => set({ name })} label="Name" maxlength=${LIMITS.NAME_VALUE_CHARS} /><//>
      <${Field} label="Arguments"><${TextField} size="sm" value=${draft.args} onChange=${(text) => set({ args: text })} label="Arguments" placeholder=${joinList(['a', 'b'])} /><//>
    </div>
    <${Field} label="Formula">
      <${FormulaBox} value=${draft.expr} onChange=${(expr) => set({ expr })} label="Formula" placeholder=${formulaHint(args.map((name) => ({ name, family: 'decimal' })))}
        columns=${args.map((name) => ({ name }))} plain onSubmit=${save} />
    <//>
    <${Field} label="Label"><${TextField} size="sm" value=${draft.note} onChange=${(note) => set({ note })} label="Label" maxlength="80" /><//>
    ${refused && html`<${ErrorBox} compact title=${refused.message} next=${refused.hint} />`}
    <div class="sf-form-foot">
      <${Button} size="sm" variant="primary" busy=${busy} data-act=${draft.was ? 'formula-save' : 'formula-add'} onClick=${save}>${draft.was ? 'Save' : 'Add'}<//>
      ${draft.was && html`<${Button} size="sm" variant="ghost" onClick=${onDone}>Cancel<//>`}
    </div>
  </div>`;
}

export function FormulasPanel({ open, onClose }) {
  const saved = useStore((s) => (s.recipe && s.recipe.functions) || null);
  const list = useMemo(() => formulaList(saved), [saved]);
  const [draft, setDraft] = useState(BLANK);
  const [refused, setRefused] = useState(null);
  const [n, setN] = useState(0);   // a finished form starts again empty
  const done = () => { setDraft(BLANK); setN(n + 1); };
  const remove = (name) => {
    setRefused(null);
    removeFormula(name, { inline: true }).catch(setRefused);
  };
  // several at once (agent crud, tool-ticks.js): a box per row, the bar over the list, the list's keys
  const order = list.map((entry) => entry.name);
  const ticks = useTicks(order);
  const many = {
    onDuplicate: (names) => { setRefused(null); duplicateFormulas(names, { inline: true }).then(ticks.clear, setRefused); },
    onDelete: (names) => { setRefused(null); removeFormulas(names, { inline: true }).then(ticks.clear, setRefused); },
  };
  return html`<${Dialog} open=${open} onClose=${onClose} title="Saved formulas" size="md" class="sf">
    <${TickBar} ticks=${ticks} order=${order} what="Select all formulas" ...${many} />
    ${list.length > 0 && html`<ul class="sf-list crud-ticked" onKeyDown=${tickKeys(ticks, order, many)}>${list.map((entry) => html`<li key=${entry.name} class=${ticks.selected.has(entry.name) ? 'sf-row is-picked' : 'sf-row'} data-name=${entry.name}>
      <${Checkbox} class="crud-tick" checked=${ticks.selected.has(entry.name)} aria-label=${`Select ${entry.name}`} onClick=${(event) => ticks.pick(entry.name, event)} />
      <code class="sf-call">${formulaCall(entry.name, entry.args)}</code>
      <code class="sf-expr" title=${entry.expr}>${entry.expr}</code>
      <span class="sf-note" title=${entry.note}>${entry.note}</span>
      <${IconButton} size="sm" icon="edit" label=${`Edit ${entry.name}`} data-act="formula-edit"
        onClick=${() => { setRefused(null); setDraft({ name: entry.name, args: entry.args.join(', '), expr: entry.expr, note: entry.note, was: entry.name }); setN(n + 1); }} />
      <${IconButton} size="sm" icon="copy" label=${`Duplicate ${entry.name}`} data-act="formula-duplicate" onClick=${() => many.onDuplicate([entry.name])} />
      <${IconButton} size="sm" icon="trash" label=${`Delete ${entry.name}`} data-act="formula-delete" onClick=${() => remove(entry.name)} />
    </li>`)}</ul>`}
    ${refused && html`<${ErrorBox} compact title=${refused.message} next=${refused.hint} />`}
    <${FormulaForm} key=${n} draft=${draft} setDraft=${setDraft} onDone=${done} />
  <//>`;
}
