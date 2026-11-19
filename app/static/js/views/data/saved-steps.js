// Saved steps (SPEC 19.4): a run of boards kept in the case under a name, and put into another table with
// that table's columns in place of the ones it was written for. A copy: changing it later changes no table.
//
// Both are mounted when they open (path-tools.js), so each starts empty.
//   <SaveStepsDialog open onClose tableId />    "Save steps": the picked boards (else the selected one, else every
//                                               board of the table) under a name; a name already taken is replaced
//   <ApplyStepsDialog open onClose tableId />   "Apply saved steps": pick one, say which column of this table
//                                               stands for each column it needs, see which steps fit (a dry run),
//                                               apply them below the selected board as one undo step; delete one
//
// Selectors: .ss (both dialogs), li.ss-step[data-ok], .ss-map-row[data-slot], [data-act="steps-save" |
// "steps-apply" | "steps-rename" | "steps-duplicate" | "steps-delete"] (rename and duplicate: agent crud).

import { html, cx, useMemo, useState } from '../../lib.js';
import { api, casePath } from '../../api.js';
import { useQuery } from '../../query.js';
import { store, useStore } from '../../store.js';
import { LIMITS } from '../../limits.js';
import { Button, Combobox, Dialog, ErrorBox, Field, Icon, IconButton, Select, TextField, toast } from '../../ui/index.js';
import { getData } from './state.js';
import { useCatalog, useColumns, useTable } from './queries.js';
import { showBoard } from './actions.js';
import { boardLabel, isView, positionOf } from './boards.js';
import { stepSentence } from './panel-logic.js';
import { chosenSteps } from './clipboard.js';
import { copyReport, mapMissing, startMap } from './tools-logic.js';
import { applySaved, removeSaved, saveSteps, tryApply } from './tools-actions.js';
import { duplicateSaved, renameSaved } from './tool-ticks.js';

const NONE = [];

function StepLines({ lines }) {
  return html`<ol class="ss-steps">${lines.map((line, i) => html`<li key=${i} class=${cx('ss-step', line.ok === false && 'is-out')} data-ok=${line.ok === false ? 'false' : line.ok ? 'true' : null}>
    <${Icon} name=${line.ok === false ? 'error' : line.ok ? 'check' : 'bolt'} size=${12} />
    <span class="ss-sentence">${line.sentence}</span>
    ${line.error && html`<span class="ss-error">${line.error}</span>`}
  </li>`)}</ol>`;
}

export function SaveStepsDialog({ open, onClose, tableId }) {
  const table = useTable(tableId);
  const catalog = useCatalog().data;
  const taken = useStore((s) => (s.recipe && s.recipe.saved_steps) || null);
  const [name, setName] = useState('');
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState(null);
  // What is saved is settled when the dialog opens.
  const ids = useMemo(() => {
    if (!open || !table) return NONE;
    const chosen = chosenSteps(tableId);
    return chosen.length ? chosen : table.steps.map((step) => step.id);
  }, [open, tableId]);
  const steps = table ? table.steps.filter((step) => ids.includes(step.id)) : NONE;
  const lines = steps.map((step) => ({ sentence: isView(step) ? boardLabel(step, catalog) : stepSentence(step, table, null, catalog) }));
  const save = async () => {
    if (busy || !steps.length) return;
    if (!name.trim()) { setRefused({ message: 'Required: Name' }); return; }
    setBusy(true);
    try {
      await saveSteps(name.trim(), tableId, steps.map((step) => step.id), { inline: true });
      onClose();
    } catch (error) {
      setRefused(error);
      setBusy(false);
    }
  };
  return html`<${Dialog} open=${open} onClose=${onClose} title="Save steps" size="sm" class="ss" onConfirm=${save}
      footer=${html`<${Button} variant="ghost" onClick=${onClose}>Cancel<//>
        <${Button} variant="primary" busy=${busy} disabled=${!steps.length} data-act="steps-save" onClick=${save}>${taken && taken[name.trim()] ? 'Replace' : 'Save'}<//>`}>
    <${Field} label="Name">
      <${TextField} value=${name} onChange=${(text) => { setRefused(null); setName(text); }} onCommit=${save} label="Name" autoFocus maxlength=${LIMITS.NAME_TABLE_CHARS} />
    <//>
    <${StepLines} lines=${lines} />
    ${refused && html`<${ErrorBox} compact title=${refused.message} next=${refused.hint} />`}
  <//>`;
}

function useSaved(open) {
  const caseId = useStore((s) => s.caseId);
  const kept = useStore((s) => (s.recipe && s.recipe.saved_steps) || null);
  return useQuery(open && caseId ? ['saved-steps', caseId, kept] : null, (signal) => api.get(casePath(caseId, '/saved-steps'), { signal }));
}

export function ApplyStepsDialog({ open, onClose, tableId }) {
  const read = useSaved(open);
  const columns = useColumns(tableId) || NONE;
  const saved = (read.data && read.data.saved) || NONE;
  const [name, setName] = useState(null);
  const [maps, setMaps] = useState({});   // saved name -> {their column: column here}
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState(null);
  const entry = saved.find((item) => item.name === name) || saved[0] || null;
  const map = entry ? maps[entry.name] || startMap(entry.columns, columns) : {};
  const missing = entry ? mapMissing(entry.columns, map) : NONE;

  const at = open ? positionOf(((store.get().recipe.nodes[tableId] || {}).steps) || NONE, getData().board) : null;
  const body = entry && !missing.length ? { name: entry.name, map, at } : null;
  const hash = useStore((s) => (s.nodes[tableId] || {}).hash || null);
  const tried = useQuery(open && body ? ['saved-steps-try', store.get().caseId, tableId, hash, body] : null, (signal) => tryApply(tableId, body, signal));
  const report = body && tried.data ? tried.data.report : null;
  const lines = entry ? entry.steps.map((step, i) => ({ sentence: step.sentence, ok: report && report[i] ? report[i].ok : null, error: report && report[i] ? report[i].error : null })) : NONE;
  const fits = report ? report.filter((line) => line.ok).length : 0;

  const apply = async () => {
    if (busy || !body) return;
    setBusy(true);
    setRefused(null);
    try {
      const resp = await applySaved(tableId, body, { inline: true });
      const said = copyReport(resp, entry.steps.length);
      if (said) toast(said.message, { kind: said.kind, hint: said.hint });
      const made = resp.step_ids || [];
      if (made.length) showBoard(tableId, made[made.length - 1]);
      if (made.length) onClose();
    } catch (error) {
      setRefused(error);
    }
    setBusy(false);
  };
  const remove = () => {
    setRefused(null);
    removeSaved(entry.name, { inline: true }).then(() => setName(null), setRefused);
  };
  // agent crud: rename in place, duplicate (the copy is picked)
  const [renaming, setRenaming] = useState(false);
  const rename = (text) => {
    setRenaming(false);
    const to = text.trim();
    if (!to || to === entry.name) return;
    setRefused(null);
    renameSaved(entry.name, to, { inline: true }).then((resp) => setName(resp.name), setRefused);
  };
  const duplicate = () => {
    setRefused(null);
    duplicateSaved([entry.name], { inline: true }).then((resp) => setName(resp.names[0]), setRefused);
  };

  return html`<${Dialog} open=${open} onClose=${onClose} title="Apply saved steps" size="md" class="ss" onConfirm=${apply}
      footer=${html`<${Button} variant="ghost" onClick=${onClose}>Cancel<//>
        <${Button} variant="primary" busy=${busy} disabled=${!body || (!!report && !fits)} data-act="steps-apply" onClick=${apply}>Apply<//>`}>
    ${read.data && !saved.length && html`<p class="bd-note">None saved</p>`}
    ${entry && html`
      <div class="ss-pick">
        ${renaming
          ? html`<${TextField} value=${entry.name} autoFocus selectOnFocus label=${`New name for ${entry.name}`} onCommit=${rename} onCancel=${() => setRenaming(false)} />`
          : html`<${Select} options=${saved.map((item) => ({ value: item.name, label: item.name }))} value=${entry.name} onChange=${(next) => { setRefused(null); setName(next); }} label="Saved steps" />`}
        <${IconButton} icon="edit" label=${`Rename ${entry.name}`} data-act="steps-rename" onClick=${() => setRenaming(true)} />
        <${IconButton} icon="copy" label=${`Duplicate ${entry.name}`} data-act="steps-duplicate" onClick=${duplicate} />
        <${IconButton} icon="trash" label=${`Delete ${entry.name}`} data-act="steps-delete" onClick=${remove} />
      </div>
      ${entry.columns.length > 0 && html`<div class="ss-map" role="group" aria-label="Columns">
        ${entry.columns.map((slot) => html`<div class="ss-map-row" key=${slot} data-slot=${slot}>
          <span class="ss-slot" title=${slot}>${slot}</span>
          <${Icon} name="arrow-right" size=${12} />
          <${Combobox} size="sm" options=${columns.map((column) => ({ value: column.name, family: column.family }))} value=${map[slot] || null} placeholder="Pick a column"
            onChange=${(column) => { setRefused(null); setMaps({ ...maps, [entry.name]: { ...map, [slot]: column || null } }); }} label=${`Column for ${slot}`} />
        </div>`)}
      </div>`}
      <${StepLines} lines=${lines} />`}
    ${(refused || tried.error) && html`<${ErrorBox} compact title=${(refused || tried.error).message} next=${(refused || tried.error).hint} />`}
  <//>`;
}
