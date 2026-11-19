// The Summarize sheet (SPEC 12.2). Owner: builder "sheets".
//
//   <SummarizeSheet tableId input params editId onClose />   openSheet('summarize', {input, params?, editId?})
//     input    the table to add up (the selected table when missing)
//     params   group params to start from: {by: [Dim], aggs: [{name, agg, col?, where?} | {name, kind: 'share', where}]}
//     editId   an existing summary to change (its settings fill the sheet)
//
// Group by: columns, dates by week / month / ..., numbers in bands (split points prefilled with clean ones from
// GET nodes/{id}/bins). Numbers to work out: the list of the catalog (total, average, count, ...), each with an
// optional "only rows where" condition and a name, and "% of rows where", which the summary holds as a real
// number (a rate that reads as a percentage). Conditions are written with the step forms' builder
// (step-form.js FilterField), so "end_date is after due_date" is one condition. A summary saved
// before that as two counts and a formula step opens as those two counts and still saves. The live result
// comes from POST C/nodes/preview. Apply: addTable('group', [input], params) or changeTable(editId, {params}).
// One column per value of another column is the Pivot sheet (sheet-pivot.js).

import { html, uid, useMemo, useState } from '../../lib.js';
import { plural } from '../../format.js';
import { Button, Checkbox, Combobox, IconButton, MultiCombobox, ProgressLine, Select, TextField } from '../../ui/index.js';
import { EXTRA_KEYS } from './form-logic.js';
import { Extra } from './table-form.js';
import { addTable, changeTable } from './actions.js';
import { fetchBands, useColumns, useTable, useTablePreview, useTables } from './queries.js';
import { FilterField } from './step-form.js';
import {
  DimControls, NUMBER_KINDS, PreviewTable, edgesText, SheetDialog, SheetError, SheetFooter, columnOptions, dimOf, dimRow, fieldOf, parseEdges,
  summaryPlan, useApply, useDebounced, useKind,
} from './sheets.js';

const isDate = (column) => !!column && (column.family === 'date' || column.family === 'datetime');
const isNumber = (column) => !!column && (column.family === 'int' || column.family === 'decimal');
const replaced = (list, at, patch) => list.map((item, i) => (i === at ? { ...item, ...patch } : item));

const newNumber = (agg) => ({ id: uid('dsn'), agg, col: null, where: null, filtered: false, name: '', was: null });
/** A stored number as a row of the sheet. `was` is its stored name: it is let go when what is measured changes. */
const aggRow = (part) => ({
  ...newNumber(part.kind === 'share' ? 'share' : part.agg), col: part.col || null, where: part.where || null, filtered: !!part.where,
  name: part.name || '', was: part.name || null,
  // what the calculation asks for besides its column (a percent, a weight, the other column, the text between items)
  ...Object.fromEntries(EXTRA_KEYS.filter((key) => part[key] !== undefined).map((key) => [key, part[key]])),
});

const MORE = { each: [], each_of: 'numbers', each_cols: [], subtotals: false, gaps: false };

function start(params) {
  if (params && params.aggs) {
    return {
      by: (params.by || []).map(dimRow), aggs: params.aggs.map(aggRow), each: params.each || [], each_of: params.each_of || 'numbers',
      each_cols: params.each_cols || [], subtotals: !!params.subtotals, gaps: !!params.gaps,
    };
  }
  return { by: [{ col: null, grain: null, edges: null }], aggs: [newNumber('count')], ...MORE };
}

export function SummarizeSheet({ tableId, input, params, editId, onClose }) {
  const tables = useTables();
  const editing = useTable(editId);
  const [source, setSource] = useState(() => (editing ? editing.inputs[0] : input || tableId));
  const [form, setForm] = useState(() => start(editing ? editing.params : params));
  const { busy, error, run } = useApply(onClose);
  const columns = useColumns(source);
  const numbers = fieldOf(useKind('group'), 'aggs').numbers || [];
  const whereLabel = fieldOf(useKind('group'), 'aggs').where || 'Only where';
  const table = tables.find((item) => item.id === source) || null;
  // Names that steps of the summary itself may use are kept; otherwise a number that now measures something
  // else lets go of the name it was saved under.
  const keepNames = !!editing && editing.steps.length > 0;

  const kind = useKind('group');
  const eachField = fieldOf(kind, 'each');
  const plan = useMemo(() => summaryPlan({
    by: form.by.map(dimOf).filter(Boolean), aggs: form.aggs, each: form.each.length ? form.each : null, each_of: form.each_of,
    each_cols: form.each.length && form.each_of === 'cols' ? form.each_cols : null, subtotals: form.subtotals, gaps: form.gaps,
  }), [form]);
  const badEdges = form.by.some((row) => row.col && row.edges !== null && !parseEdges(row.edges));
  const ready = !!plan.params && !badEdges;

  const asked = useDebounced(ready ? { params: plan.params, percents: plan.percents } : null);
  const result = useTablePreview(asked ? 'group' : null, [source], asked && asked.params);
  const answered = asked && result.data ? result.data : null;
  const preview = useMemo(() => (answered && answered.ok
    ? { ...answered, columns: answered.columns.map((column, i) => (asked.percents.includes(i) ? { ...column, format: 'percent' } : column)) }
    : null), [answered, asked]);
  const failed = answered && !answered.ok ? answered.error : result.error;
  // The name the server gives a number that is left without one: its column in the result.
  const givenName = (i) => (preview && !result.stale && asked.params.aggs.length === form.aggs.length
    ? (preview.columns[asked.params.by.length + i] || {}).name : null);

  const set = (patch) => setForm((now) => ({ ...now, ...patch }));
  const columnOf = (name) => (columns || []).find((column) => column.name === name) || null;
  const pickDim = (name) => ({ col: name, grain: isDate(columnOf(name)) ? 'month' : null, edges: null });
  /** Clean split points for a column that was just set to bands, unless something was typed meanwhile. */
  const askBands = (col, row, write) => fetchBands(source, col).then((found) => setForm((now) => {
    const there = row(now);
    return there && there.col === col && there.edges === '' ? write(now, edgesText(found.edges)) : now;
  }), () => {});
  const setNumber = (i, patch) => {
    const row = form.aggs[i];
    const measured = ['agg', 'col', 'where'].some((name) => name in patch && patch[name] !== row[name]);
    const letGo = measured && !keepNames && row.was !== null && row.name === row.was;
    set({ aggs: replaced(form.aggs, i, letGo ? { ...patch, name: '', was: null } : patch) });
  };

  const apply = () => {
    if (!ready || busy) return;
    run(() => (editId ? changeTable(editId, { params: plan.params }, { inline: true }) : addTable('group', [source], plan.params, { inline: true })));
  };

  return html`<${SheetDialog} size="xl" title=${editId && editing ? `Group by: ${editing.name}` : 'Group by'}
      onClose=${onClose} onConfirm=${apply}
      footer=${html`<${SheetFooter} onClose=${onClose} onApply=${apply} busy=${busy} disabled=${!ready} label=${editId ? 'Apply' : 'Create'}
        note=${!ready ? plan.problem || `Bands: ${edgesText([5, 10, 20])}`
          : preview ? `${plural(preview.total, 'row')} · ${plural(preview.columns.length, 'column')}` : null} />`}>
    ${!editId && html`<div class="ds-line">
      <${Select} size="sm" options=${tables.map((item) => ({ value: item.id, label: item.name }))} value=${source} label="Input"
        onChange=${(id) => { setSource(id); setForm(start(null)); }} />
      ${table && html`<span class="muted num">${plural(table.rows, 'row')}</span>`}
    </div>`}
    <div class="ds-two">
      <section class="ds-section" aria-label="Group by">
        <h3 class="section-title">Group by</h3>
        <div class="ds-rows">
          ${form.by.map((row, i) => html`<div class="ds-row" key=${i}>
            <${Combobox} size="sm" options=${columnOptions(columns)} value=${row.col} placeholder="Column" label=${`Group ${i + 1}`}
              onChange=${(name) => set({ by: replaced(form.by, i, pickDim(name)) })} />
            <${DimControls} row=${row} column=${columnOf(row.col)} label=${`Group ${i + 1}`} onChange=${(patch) => set({ by: replaced(form.by, i, patch) })}
              onBands=${(col) => askBands(col, (now) => now.by[i], (now, edges) => ({ ...now, by: replaced(now.by, i, { edges }) }))} />
            <${IconButton} size="sm" icon="close" label=${`Remove group ${i + 1}`} onClick=${() => set({ by: form.by.filter((_, at) => at !== i) })} />
          </div>`)}
        </div>
        <div class="ds-rows-add">
          <${Button} size="sm" variant="ghost" icon="plus" onClick=${() => set({ by: [...form.by, { col: null, grain: null, edges: null }] })}>Group<//>
        </div>
      </section>

      <section class="ds-section" aria-label="Aggregations">
        <h3 class="section-title">Aggregations</h3>
        <div class="ds-rows">
          ${form.aggs.map((row, i) => html`<${NumberRow} key=${row.id} row=${row} n=${i + 1} columns=${columns} numbers=${numbers} source=${source}
            removable=${form.aggs.length > 1 || form.each.length > 0} givenName=${givenName(i)} whereLabel=${whereLabel}
            onChange=${(patch) => setNumber(i, patch)} onRemove=${() => set({ aggs: form.aggs.filter((_, at) => at !== i) })} />`)}
        </div>
        <div class="ds-rows-add">
          <${Button} size="sm" variant="ghost" icon="plus" onClick=${() => set({ aggs: [...form.aggs, newNumber('sum')] })}>Aggregation<//>
        </div>
        ${eachField.numbers && html`<div class="ds-rows ds-more" role="group" aria-label=${eachField.label}>
          <div class="ds-row">
            <span class="ds-label">${eachField.label}</span>
            <${MultiCombobox} size="sm" options=${eachField.numbers} value=${form.each} onChange=${(each) => set({ each })} placeholder="Calculations" label=${eachField.label} />
            ${form.each.length > 0 && html`<${Select} size="sm" options=${fieldOf(kind, 'each_of').options || []} value=${form.each_of}
              label=${`${eachField.label}: of`} onChange=${(of) => set({ each_of: of })} />`}
          </div>
          ${form.each.length > 0 && form.each_of === 'cols' && html`<div class="ds-row">
            <${MultiCombobox} size="sm" options=${columnOptions(columns)} value=${form.each_cols} onChange=${(cols) => set({ each_cols: cols })}
              placeholder="Columns" label=${`${eachField.label}: columns`} />
          </div>`}
          <div class="ds-row">
            <${Checkbox} checked=${form.subtotals} onChange=${(on) => set({ subtotals: on })}>${fieldOf(kind, 'subtotals').label}<//>
            <${Checkbox} checked=${form.gaps} onChange=${(on) => set({ gaps: on })}>${fieldOf(kind, 'gaps').label}<//>
          </div>
        </div>`}
      </section>
    </div>

    <${SheetError} error=${error || (ready && failed) || null} />
    <section class="ds-wait" aria-label="Rows">
      <${ProgressLine} active=${ready && result.loading} />
      ${ready && preview && html`<h3 class="section-title">First ${preview.rows.length} rows</h3>
      <${PreviewTable} columns=${preview.columns} rows=${preview.rows} stale=${result.stale || result.loading} />`}
    </section>
  <//>`;
}

/** One number to work out: what, of which column, only for which rows, under which name. */
function NumberRow({ row, n, columns, numbers, source, removable, givenName, whereLabel = 'Only where', onChange, onRemove }) {
  const needs = NUMBER_KINDS[row.agg] || {};
  const extras = ((numbers.find((option) => option.value === row.agg) || {}).fields) || [];
  const label = `Aggregation ${n}`;
  const options = columnOptions(needs.numbers ? (columns || []).filter(isNumber) : columns);
  const pick = (agg) => {
    const next = NUMBER_KINDS[agg] || {};
    const column = (columns || []).find((item) => item.name === row.col);
    // A condition written for a % stays in sight as "only rows where" when the number becomes something else.
    const fresh = Object.fromEntries(EXTRA_KEYS.map((key) => [key, undefined]));   // what the old calculation asked for goes
    for (const field of (numbers.find((option) => option.value === agg) || {}).fields || []) if (field.default !== undefined) fresh[field.name] = field.default;
    onChange({ ...fresh, agg, col: next.column === false || (next.numbers && !isNumber(column)) ? null : row.col, filtered: needs.where ? !!row.where : row.filtered });
  };
  return html`<div class="ds-row ds-number" role="group" aria-label=${label}>
    <${Select} size="sm" options=${numbers} value=${row.agg} label=${`${label}: aggregation`} onChange=${pick} />
    ${needs.column !== false && html`<${Combobox} size="sm" options=${options} value=${row.col} placeholder="Column" label=${`${label}: column`}
      emptyText=${needs.numbers && !options.length ? 'No numeric columns' : undefined} onChange=${(col) => onChange({ col })} />`}
    ${extras.map((field) => html`<${Extra} key=${field.name} field=${field} value=${row[field.name]} columns=${columns || []} n=${n}
      onChange=${(value) => onChange({ [field.name]: value })} />`)}
    <${TextField} size="sm" class="ds-name" value=${row.name} placeholder=${givenName || 'Name'}
      label=${`${label}: name`} onChange=${(name) => onChange({ name })} />
    ${removable && html`<${IconButton} size="sm" icon="close" label=${`Remove aggregation ${n}`} onClick=${onRemove} />`}
    <div class="ds-row-where">
      ${!needs.where && !row.filtered && html`<button type="button" class="ui-link" onClick=${() => onChange({ filtered: true })}>${whereLabel}…</button>`}
      ${(needs.where || row.filtered) && html`<div class="ds-where">
        <${FilterField} field=${{ label: needs.where ? 'Percent where' : 'Where' }} value=${row.where}
          columns=${columns || []} tableId=${source} onChange=${(where) => onChange({ where })} />
        ${!needs.where && html`<button type="button" class="ui-link" onClick=${() => onChange({ filtered: false, where: null })}>Every row</button>`}
      </div>`}
    </div>
  </div>`;
}
