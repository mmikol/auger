// The Stack sheet (SPEC 12.2): put the rows of several tables under each other. Owner: builder "sheets".
//
//   <StackSheet tableId inputs editId onClose />      openSheet('stack', {inputs: [table ids], editId?})
//     inputs   the tables to stack, the first one first (more can be added in the sheet)
//     editId   an existing stacked table to change
//
// One line per column of the result with what each table puts there. Columns line up by name (ignoring
// capitals) or by position, as the server does it. Every cell is a dropdown of that table's columns: pick
// another one to re-point the result column, pick "blank" to leave that table out of it. What is picked is
// kept in the stacked table itself (its "mapping"), so the tables that go in are not changed. A source_table
// column is always added. The live result comes from POST C/nodes/preview with the same settings.
// Apply: addTable('append', inputs, {by, mapping}) or changeTable(editId, ...).

import { html, cx, useMemo, useState } from '../../lib.js';
import { plural } from '../../format.js';
import { Button, Checkbox, Chip, EmptyState, ProgressLine, Segmented, Select } from '../../ui/index.js';
import { addTable, changeTable } from './actions.js';
import { useTable, useTablePreview, useTables } from './queries.js';
import {
  PreviewTable, SheetDialog, SheetError, SheetFooter, cleanMapping, fieldOf, pointAt, sameName, stackSlots,
  useApply, useDebounced, useKind,
} from './sheets.js';

const BLANK = null;

export function StackSheet({ tableId, inputs, editId, onClose }) {
  const tables = useTables();
  const editing = useTable(editId);
  const kind = useKind('append');
  const [ids, setIds] = useState(() => (editing ? editing.inputs : inputs && inputs.length ? inputs : [tableId]));
  const [by, setBy] = useState(() => (editing ? editing.params.by : 'name') || 'name');
  const [picked, setPicked] = useState(() => (editing && editing.params.mapping) || null);
  const [keep, setKeep] = useState(() => (editing && editing.params.columns) || 'all');
  const [named, setNamed] = useState(() => !(editing && editing.params.label === false));
  const { busy, error, run } = useApply(onClose);

  const chosen = ids.map((id) => tables.find((table) => table.id === id)).filter(Boolean);
  const chosenKey = chosen.map((table) => table.hash).join(' ');
  const mapping = useMemo(() => cleanMapping(picked, chosen), [picked, chosenKey]);
  const slots = useMemo(() => stackSlots(chosen, by, mapping), [chosenKey, by, mapping]);
  const ready = chosen.length >= 2;
  const params = { by, mapping, columns: keep, label: named };

  const asked = useDebounced(ready ? { inputs: chosen.map((table) => table.id), params } : null);
  const result = useTablePreview(asked ? 'append' : null, asked && asked.inputs, asked && asked.params);
  const preview = asked && result.data && result.data.ok ? result.data : null;
  const failed = asked && result.data && !result.data.ok ? result.data.error : result.error;

  const addable = tables.filter((table) => !ids.includes(table.id) && table.id !== editId).map((table) => ({ value: table.id, label: table.name }));
  const byOptions = (fieldOf(kind, 'by').options || []).map((option) => ({ value: option.value, label: option.label }));
  const byHand = (slot, i) => !!mapping && Object.entries(mapping).some(([output, sources]) => sameName(output, slot.name) && sources[chosen[i].id] !== undefined);

  const apply = () => {
    if (!ready || busy) return;
    const order = chosen.map((table) => table.id);
    run(() => (editId ? changeTable(editId, { inputs: order, params }, { inline: true }) : addTable('append', order, params, { inline: true })));
  };

  return html`<${SheetDialog} size="xl" title=${editId && editing ? `Union: ${editing.name}` : 'Union'}
      onClose=${onClose} onConfirm=${apply}
      footer=${html`<${SheetFooter} onClose=${onClose} onApply=${apply} busy=${busy} disabled=${!ready} label=${editId ? 'Apply' : 'Union'}
        note=${preview ? `${plural(preview.total, 'row')} · ${plural(preview.columns.length, 'column')}` : null} />`}>
    <div class="ds-stack-tables" role="group" aria-label="Inputs">
      ${chosen.map((table) => html`<${Chip} key=${table.id} icon="table" removeLabel=${`Leave out ${table.name}`}
        onRemove=${chosen.length > 1 ? () => setIds(ids.filter((id) => id !== table.id)) : undefined}>${table.name}<//>`)}
      ${addable.length > 0 && html`<${Select} size="sm" options=${addable} value=${undefined} placeholder="Add" label="Add table"
        onChange=${(id) => setIds([...ids, id])} />`}
    </div>
    ${byOptions.length > 0 && html`<div class="ds-line">
      <span class="ds-label">Line up by</span>
      <${Segmented} size="sm" label=${fieldOf(kind, 'by').label} options=${byOptions} value=${by} onChange=${setBy} />
      ${mapping && html`<${Button} size="sm" variant="ghost" icon="undo" onClick=${() => setPicked(null)} data-tip="Auto align">Reset<//>`}
    </div>`}

    ${fieldOf(kind, 'columns').options && html`<div class="ds-line">
      <span class="ds-label">${fieldOf(kind, 'columns').label}</span>
      <${Segmented} size="sm" label=${fieldOf(kind, 'columns').label} options=${fieldOf(kind, 'columns').options} value=${keep} onChange=${setKeep} />
      <${Checkbox} checked=${named} onChange=${setNamed}>${fieldOf(kind, 'label').label}<//>
    </div>`}

    ${!ready && html`<${EmptyState} compact icon="stack" title="Table" />`}
    ${ready && html`<div class="ds-preview ds-map" role="region" aria-label="Column mapping" tabIndex=${0}>
      <table class="ds-table">
        <thead><tr><th scope="col">Result</th>${chosen.map((table) => html`<th key=${table.id} scope="col">${table.name}</th>`)}</tr></thead>
        <tbody>
          ${slots.map((slot) => html`<tr key=${slot.name}>
            <td>${slot.name}</td>
            ${chosen.map((table, i) => html`<td key=${table.id} class=${cx(!slot.members[i] && 'is-gap', byHand(slot, i) && 'is-hand')}>
              <${Select} size="sm" label=${`${slot.name} from ${table.name}`} value=${slot.members[i] || BLANK}
                options=${[{ value: BLANK, label: 'blank' }, ...(table.columns || []).map((column) => ({ value: column.name, label: column.name }))]}
                onChange=${(column) => setPicked(pointAt(chosen, by, mapping, slot.name, i, column))} />
            </td>`)}
          </tr>`)}
          ${named && html`<tr class="is-auto" title="Source table"><td>source_table</td>${chosen.map((table) => html`<td key=${table.id}>"${table.name}"</td>`)}</tr>`}
        </tbody>
      </table>
    </div>`}

    <${SheetError} error=${error || (ready && failed) || null} />
    ${ready && html`<section class="ds-wait" aria-label="Rows">
      <${ProgressLine} active=${result.loading} />
      ${preview && html`<h3 class="section-title">First ${preview.rows.length} rows</h3>
      <${PreviewTable} columns=${preview.columns} rows=${preview.rows} stale=${result.stale || result.loading} />`}
    </section>`}
  <//>`;
}
