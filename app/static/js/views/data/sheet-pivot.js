// The Pivot sheet: rows by columns, with a number in each cell.
//
//   <PivotSheet tableId input rows editId onClose />      openSheet('pivot', {input?, rows?, editId?})
//     input    the table to pivot (the selected table when missing)
//     rows     column names to start the Rows with (a column's menu: "Pivot by this")
//     editId   an existing pivot table to change (its settings fill the sheet)
//
// Rows (any number of columns; dates by week / month / ..., numbers in bands), Across (one column: one column
// of the result per value), Values (one or more, each with its calculation), Show as (the number, or a % of its
// row, its column or everything), Total row, Total column. The result is shown while the fields change (POST
// C/nodes/preview). Build: addTable('pivot', [input], params) or changeTable(editId, {params}).

import { html, uid, useMemo, useState } from '../../lib.js';
import { plural } from '../../format.js';
import { Button, Checkbox, Combobox, IconButton, ProgressLine, Select } from '../../ui/index.js';
import { addTable, changeTable } from './actions.js';
import { fetchBands, useColumns, useTable, useTablePreview, useTables } from './queries.js';
import { EXTRA_KEYS } from './form-logic.js';
import { CatalogField } from './step-form.js';
import { Extra } from './table-form.js';
import {
  DimControls, NUMBER_KINDS, PreviewTable, edgesText, SheetDialog, SheetError, SheetFooter, columnOptions, fieldOf, pivotForm, pivotPlan,
  useApply, useDebounced, useKind,
} from './sheets.js';

const isDate = (column) => !!column && (column.family === 'date' || column.family === 'datetime');
const isNumber = (column) => !!column && (column.family === 'int' || column.family === 'decimal');
const replaced = (list, at, patch) => list.map((item, i) => (i === at ? { ...item, ...patch } : item));
const without = (list, at) => list.filter((_, i) => i !== at);
const BLANK = { col: null, grain: null, edges: null };
const keyed = (form) => ({ ...form, values: form.values.map((part) => ({ id: uid('dpv'), ...part })) });
const unkeyed = (form) => ({ ...form, values: form.values.map(({ id, ...part }) => part) });

export function PivotSheet({ tableId, input, rows, editId, onClose }) {
  const tables = useTables();
  const editing = useTable(editId);
  const kind = useKind('pivot');
  const [source, setSource] = useState(() => (editing ? editing.inputs[0] : input || tableId));
  const [form, setForm] = useState(() => keyed(pivotForm(editing ? editing.params : { rows: rows || [] })));
  const { busy, error, run } = useApply(onClose);
  const columns = useColumns(source);
  const numbers = fieldOf(kind, 'value').numbers || [];
  const shows = fieldOf(kind, 'show').options || [];

  const plan = useMemo(() => pivotPlan(unkeyed(form)), [form]);
  const asked = useDebounced(plan.params);
  const result = useTablePreview(asked ? 'pivot' : null, [source], asked);
  const answered = asked && result.data ? result.data : null;
  const preview = answered && answered.ok ? answered : null;
  const failed = answered && !answered.ok ? answered.error : result.error;

  const set = (patch) => setForm((now) => ({ ...now, ...patch }));
  const columnOf = (name) => (columns || []).find((column) => column.name === name) || null;
  const pickDim = (name) => ({ col: name, grain: isDate(columnOf(name)) ? 'month' : null, edges: null });
  /** Clean split points for a column that was just set to bands, unless something was typed meanwhile. */
  const askBands = (col, row, write) => fetchBands(source, col).then((found) => setForm((now) => {
    const there = row(now);
    return there && there.col === col && there.edges === '' ? write(now, edgesText(found.edges)) : now;
  }), () => {});
  const pickAgg = (i, agg) => {
    const needs = NUMBER_KINDS[agg] || {};
    const col = needs.column === false || (needs.numbers && !isNumber(columnOf(form.values[i].col))) ? null : form.values[i].col;
    const fresh = Object.fromEntries(EXTRA_KEYS.map((key) => [key, undefined]));   // what the old calculation asked for goes
    for (const field of (numbers.find((option) => option.value === agg) || {}).fields || []) if (field.default !== undefined) fresh[field.name] = field.default;
    set({ values: replaced(form.values, i, { ...fresh, agg, col }) });
  };
  const apply = () => {
    if (!plan.params || busy) return;
    run(() => (editId ? changeTable(editId, { params: plan.params }, { inline: true }) : addTable('pivot', [source], plan.params, { inline: true })));
  };

  return html`<${SheetDialog} size="xl" class="ds-pivot-sheet" title=${editing ? editing.name : 'Pivot table'} onClose=${onClose} onConfirm=${apply}
      footer=${html`<${SheetFooter} onClose=${onClose} onApply=${apply} busy=${busy} disabled=${!plan.params} label=${editId ? 'Apply' : 'Build'}
        note=${plan.problem || (preview ? `${plural(preview.total, 'row')} × ${plural(preview.columns.length, 'column')}` : null)} />`}>
    <div class="ds-pivot">
      <div class="ds-pivot-fields">
        ${!editId && html`<${Select} size="sm" options=${tables.map((item) => ({ value: item.id, label: item.name }))} value=${source} label="Table"
          onChange=${(id) => { setSource(id); setForm(keyed(pivotForm())); }} />`}
        <section class="ds-section">
          <h3 class="section-title">Rows</h3>
          ${form.rows.map((row, i) => html`<div class="ds-row" key=${i}>
            <${Combobox} size="sm" options=${columnOptions(columns)} value=${row.col} placeholder="Column" label=${`Row ${i + 1}`}
              onChange=${(name) => set({ rows: replaced(form.rows, i, pickDim(name)) })} />
            <${DimControls} row=${row} column=${columnOf(row.col)} label=${`Row ${i + 1}`} onChange=${(patch) => set({ rows: replaced(form.rows, i, patch) })}
              onBands=${(col) => askBands(col, (now) => now.rows[i], (now, edges) => ({ ...now, rows: replaced(now.rows, i, { edges }) }))} />
            <${IconButton} size="sm" icon="close" label=${`Remove row ${i + 1}`} onClick=${() => set({ rows: without(form.rows, i) })} />
          </div>`)}
          <div class="ds-rows-add"><${Button} size="sm" variant="ghost" icon="plus" onClick=${() => set({ rows: [...form.rows, BLANK] })}>Row<//></div>
        </section>
        <section class="ds-section">
          <h3 class="section-title">Across</h3>
          <div class="ds-row">
            <${Combobox} size="sm" options=${columnOptions(columns)} value=${form.across.col} placeholder="Column" label="Across"
              onChange=${(name) => set({ across: name ? pickDim(name) : BLANK })} />
            <${DimControls} row=${form.across} column=${columnOf(form.across.col)} label="Across" onChange=${(patch) => set({ across: { ...form.across, ...patch } })}
              onBands=${(col) => askBands(col, (now) => now.across, (now, edges) => ({ ...now, across: { ...now.across, edges } }))} />
          </div>
          ${fieldOf(kind, 'only').label && html`<${CatalogField} field=${fieldOf(kind, 'only')} value=${form.only}
            onChange=${(only) => set({ only: only.length ? only : null })} columns=${columns || []} tableId=${source} />`}
        </section>
        <section class="ds-section">
          <h3 class="section-title">Values</h3>
          ${form.values.map((part, i) => {
            const needs = NUMBER_KINDS[part.agg] || {};
            return html`<div class="ds-row" key=${part.id}>
              <${Select} size="sm" options=${numbers} value=${part.agg} label=${`Value ${i + 1}: calculation`} onChange=${(agg) => pickAgg(i, agg)} />
              ${needs.column !== false && html`<${Combobox} size="sm" options=${columnOptions(needs.numbers ? (columns || []).filter(isNumber) : columns)}
                value=${part.col} placeholder="Column" label=${`Value ${i + 1}`} onChange=${(col) => set({ values: replaced(form.values, i, { col }) })} />`}
              ${((numbers.find((option) => option.value === part.agg) || {}).fields || []).map((field) => html`<${Extra} key=${field.name} field=${field}
                value=${part[field.name]} columns=${columns || []} n=${i + 1} what="Value" onChange=${(value) => set({ values: replaced(form.values, i, { [field.name]: value }) })} />`)}
              ${form.values.length > 1 && html`<${IconButton} size="sm" icon="close" label=${`Remove value ${i + 1}`} onClick=${() => set({ values: without(form.values, i) })} />`}
            </div>`;
          })}
          <div class="ds-rows-add"><${Button} size="sm" variant="ghost" icon="plus"
            onClick=${() => set({ values: [...form.values, { id: uid('dpv'), agg: 'sum', col: null }] })}>Value<//></div>
        </section>
        <section class="ds-section">
          <div class="ds-row">
            <${Select} size="sm" options=${shows} value=${form.show} label="Show as" onChange=${(show) => set({ show })} />
          </div>
          <${Checkbox} checked=${form.totalRow} onChange=${(on) => set({ totalRow: on })}>Total row<//>
          <${Checkbox} checked=${form.totalCol} onChange=${(on) => set({ totalCol: on })}>Total column<//>
        </section>
      </div>
      <section class="ds-wait ds-pivot-result" aria-label="Result">
        <${ProgressLine} active=${!!plan.params && result.loading} />
        <${SheetError} error=${error || (plan.params && failed) || null} />
        ${plan.params && preview && html`<${PreviewTable} columns=${preview.columns} rows=${preview.rows} stale=${result.stale || result.loading} label="Result" />`}
      </section>
    </div>
  <//>`;
}
