// The kinds of table that start from a place in the path, as a board of the path: a small form where the "+"
// was pressed. Applying it makes a new table from the rows as they are at that place (SPEC 16.4: inputs
// [{table, at}]) and opens that table's path; the place keeps a link to it (path.js). The sheets of sheets.js
// stay for changing such a table later.
//
//   <TableForm tableId form onClose />    form: {kind, at}   (state.js stepForm; kind is one of TABLE_FORMS)
//   TABLE_FORMS                           the kinds this form makes
//   <Extra field value onChange columns n what />   one thing a calculation asks for besides its column (the sheets use it too)
//
// Join       the other table, the join type (a row of Venn buttons, venn.js; a cross join asks for no keys; the
//            as-of switch at its end sets the last key's operator), the pairs of key columns, each with its
//            operator (the first pair the server finds is filled in), exact or loose, all matches or only the first / last, a prefix for the
//            names of the added columns; Matched / Unmatched / Rows as numbers
// Summarize  the columns to group by; the numbers (calculation, column, what the calculation asks for besides:
//            a percent, a weight, the other column ..., a name, "only where"); calculations for every column;
//            subtotals; empty groups; Rows as a number
// Stack      the tables to put under this one, lined up by name or by position, which columns stay, the
//            table-name column; Rows as a number
// Replace from table, Number / date list, Blank table: the fields of the kind's catalog entry; Rows as a number
// The numbers are read for the rows as they are at that place of the path (SPEC 20.6).
//
// Selectors: form.tf-form[data-kind], .tf-pair, .tf-number, .tf-facts [data-fact=matched|unmatched|rows],
// button[type=submit].

import { html, uid, useEffect, useRef, useState } from '../../lib.js';
import { formatCount } from '../../format.js';
import { useShortcut } from '../../shortcuts.js';
import { Button, Checkbox, Combobox, ErrorBox, Field, IconButton, MultiCombobox, NumberField, ProgressLine, Select, TextField } from '../../ui/index.js';
import { useCatalog, useColumns, useJoinPairs, useJoinPreview, useTable, useTablePreview, useTables } from './queries.js';
import { addTable, anchorOf } from './actions.js';
import { joinBody, pairsOf, useDebounced } from './sheets.js';
import { columnChoices, isDate, isNumber } from './board-parts.js';
import { aggNeeds, aggPart, joinParams, moveAgg, pairOp } from './form-logic.js';
import { missingField, sendParams, shownFields, startParams } from './panel-logic.js';
import { CatalogField, FilterField } from './step-form.js';
import { JoinTypePicker } from './venn.js';
import { asOfLabel, canAsOf, withAsOf } from './venn-logic.js';

export const TABLE_FORMS = ['join', 'group', 'append', 'lookup', 'sequence', 'blank'];
const EMPTY_PAIR = { left: null, right: null, op: '=' };
const fieldOf = (entry, name) => entry.fields.find((field) => field.name === name) || {};
const replaced = (list, index, item) => list.map((old, i) => (i === index ? item : old));
const NO_KEYS = ['cross'];
const NO_ADDED = ['left_only', 'left_match'];
const ONE_ROW = ['cross', 'left_only', 'left_match'];

function Facts({ facts, loading }) {
  return html`<div class="tf-facts" aria-live="polite">
    <${ProgressLine} active=${loading} />
    ${facts.map(([key, name, n]) => html`<span key=${key} class="tf-fact" data-fact=${key}>${name} <b>${n == null ? '' : formatCount(n)}</b></span>`)}
  </div>`;
}

// ---- join -------------------------------------------------------------------------------------------------

function useJoin({ tableId, first, entry, columns, others }) {
  const [form, setForm] = useState({ right: others.length === 1 ? others[0].id : null, pairs: [], how: 'left', match: 'exact', one: 'all', prefix: '' });
  const [own, setOwn] = useState(false);
  const rightColumns = useColumns(form.right);
  const set = (patch) => setForm((now) => ({ ...now, ...patch }));
  const found = useJoinPairs(own ? null : first, own ? null : form.right);
  const suggested = found.data && !found.stale && !own ? found.data.pairs : null;
  const filled = useRef(null);
  useEffect(() => {
    if (!suggested || filled.current === form.right) return;
    filled.current = form.right;
    const names = columns.map((column) => column.name);
    const pairs = pairsOf(suggested[0]).filter((pair) => !names.length || names.includes(pair.left)).map((pair) => ({ ...pair, op: '=' }));
    set({ pairs: pairs.length ? pairs : [EMPTY_PAIR] });
  }, [suggested, form.right]);
  const setPairs = (pairs) => { setOwn(true); set({ pairs }); };
  const keyed = !NO_KEYS.includes(form.how);
  const params = form.right ? joinParams({ ...form, pairs: keyed ? form.pairs : [] }) : null;
  const body = params ? joinBody({ left: first, right: form.right, pairs: keyed ? form.pairs : [], how: form.how, match: form.match, one: params.one, prefix: params.prefix }) : null;
  const asked = useDebounced(body);
  const report = useJoinPreview(asked);
  const preview = asked && report.data ? report.data : null;
  // The rows each join type would give; a cross join is asked without keys, so the others keep their last numbers.
  const counted = useRef({ right: null, rows: null });
  if (counted.current.right !== form.right) counted.current = { right: form.right, rows: null };
  if (preview && !report.stale) {
    const known = Object.fromEntries(Object.entries(preview.result_rows_by_how || {}).filter(([, n]) => n != null));
    counted.current.rows = keyed ? known : { ...counted.current.rows, ...known };
  }
  const ops = fieldOf(entry, 'on').ops || [{ value: '=', label: '=' }];
  const closest = form.pairs.some((pair) => pairOp(pair) === 'nearest_before');

  const fields = html`
    <${Field} label="Table">
      <${Select} options=${others.map((table) => ({ value: table.id, label: table.name }))} value=${form.right} placeholder="Table" label="Table"
        onChange=${(right) => { setOwn(false); filled.current = null; set({ right, pairs: [] }); }} />
    <//>
    <div class="dp-field">
      <div class="dp-field-label">${fieldOf(entry, 'how').label || 'Join type'}</div>
      <${JoinTypePicker} options=${fieldOf(entry, 'how').options || []} value=${form.how} label=${fieldOf(entry, 'how').label || 'Join type'}
        onChange=${(how) => set({ how, pairs: canAsOf(how) ? form.pairs : withAsOf(form.pairs, false) })}
        counts=${counted.current.rows} asOf=${closest} asOfLabel=${asOfLabel(ops)}
        onAsOf=${form.right ? (on) => setPairs(withAsOf(form.pairs, on)) : null} />
    </div>
    ${form.right && keyed && html`<div class="dp-field" role="group" aria-label="Keys">
      <div class="dp-field-label">${fieldOf(entry, 'on').label || 'On'}</div>
      ${form.pairs.map((pair, i) => html`<div class="dp-line tf-pair" key=${i}>
        <${Combobox} size="sm" options=${columnChoices(columns)} value=${pair.left} placeholder="Column" label=${`Key ${i + 1}`}
          onChange=${(left) => setPairs(replaced(form.pairs, i, { ...pair, left }))} />
        <${Select} size="sm" class="tf-op" options=${ops} value=${pairOp(pair)} label=${`Key ${i + 1} operator`}
          onChange=${(op) => setPairs(replaced(form.pairs, i, { ...pair, op }))} />
        <${Combobox} size="sm" options=${columnChoices(rightColumns)} value=${pair.right} placeholder="Column" label=${`Key ${i + 1} right`}
          onChange=${(right) => setPairs(replaced(form.pairs, i, { ...pair, right }))} />
        ${form.pairs.length > 1 && html`<${IconButton} size="sm" icon="close" label=${`Remove key ${i + 1}`} onClick=${() => setPairs(form.pairs.filter((_, at) => at !== i))} />`}
      </div>`)}
      <div><${Button} size="sm" variant="ghost" icon="plus" onClick=${() => setPairs([...form.pairs, EMPTY_PAIR])}>Key<//></div>
    </div>`}
    ${keyed && html`<${Field} label=${fieldOf(entry, 'match').label || 'Key match'}>
      <${Select} options=${fieldOf(entry, 'match').options || []} value=${form.match} label=${fieldOf(entry, 'match').label || 'Key match'} onChange=${(match) => set({ match })} />
    <//>`}
    ${!ONE_ROW.includes(form.how) && !closest && fieldOf(entry, 'one').options && html`<${Field} label=${fieldOf(entry, 'one').label}>
      <${Select} options=${fieldOf(entry, 'one').options} value=${form.one} label=${fieldOf(entry, 'one').label} onChange=${(one) => set({ one })} />
    <//>`}
    ${!NO_ADDED.includes(form.how) && fieldOf(entry, 'prefix').label && html`<${Field} label=${fieldOf(entry, 'prefix').label}>
      <${TextField} value=${form.prefix} onChange=${(prefix) => set({ prefix })} label=${fieldOf(entry, 'prefix').label} />
    <//>`}`;
  return {
    fields,
    missing: !form.right ? 'Table' : !params ? 'Keys' : null,
    inputs: (start) => [start, form.right],
    params,
    facts: body ? [
      ['matched', 'Matched', preview && preview.left.matched_rows], ['unmatched', 'Unmatched', preview && preview.left.unmatched_rows],
      ['rows', 'Rows', preview && preview.result_rows],
    ] : null,
    loading: !!asked && report.loading,
    error: asked ? report.error : null,
  };
}

// ---- summarize --------------------------------------------------------------------------------------------

const newNumber = (agg) => ({ id: uid('tfn'), agg, col: null, where: null, filtered: false, name: '' });

/** What a calculation asks for besides its column: a percent, a weight, the other column, the text between items. */
export function Extra({ field, value, onChange, columns, n, what = 'Aggregation' }) {
  const label = `${what} ${n}: ${field.label}`;
  if (field.kind === 'number') {
    return html`<${NumberField} size="sm" class="tf-extra" value=${typeof value === 'number' ? value : null} onChange=${onChange} label=${label} placeholder=${field.label} />`;
  }
  if (field.kind === 'col') {
    return html`<${Combobox} size="sm" class="tf-extra" options=${columnChoices(columns, field.families ? isNumber : null)} value=${value || null}
      placeholder=${field.label} label=${label} onChange=${onChange} />`;
  }
  return html`<${TextField} size="sm" class="tf-extra" value=${value === undefined ? field.default || '' : value} onChange=${onChange} label=${label} placeholder=${field.label} />`;
}

function NumberRow({ row, n, numbers, whereLabel, columns, tableId, at, removable, onChange, onRemove }) {
  const needs = aggNeeds(row.agg, numbers);
  const columnOf = (name) => columns.find((column) => column.name === name) || null;
  return html`<div class="tf-number" role="group" aria-label=${`Aggregation ${n}`} data-agg=${row.agg}>
    <div class="dp-line">
      <${Select} size="sm" options=${numbers} value=${row.agg} label=${`Aggregation ${n}: calculation`}
        onChange=${(agg) => onChange(moveAgg(row, agg, numbers, (name) => isNumber(columnOf(name))))} />
      ${needs.column && html`<${Combobox} size="sm" options=${columnChoices(columns, needs.numbers ? isNumber : null)} value=${row.col}
        placeholder="Column" label=${`Aggregation ${n}`} onChange=${(col) => onChange({ ...row, col })} />`}
      ${removable && html`<${IconButton} size="sm" icon="close" label=${`Remove aggregation ${n}`} onClick=${onRemove} />`}
    </div>
    <div class="dp-line">
      ${needs.fields.map((field) => html`<${Extra} key=${field.name} field=${field} value=${row[field.name]} columns=${columns} n=${n}
        onChange=${(value) => onChange({ ...row, [field.name]: value })} />`)}
      <${TextField} size="sm" value=${row.name} onChange=${(name) => onChange({ ...row, name })} label=${`Aggregation ${n}: name`} placeholder="Name" />
      ${!needs.where && html`<${IconButton} size="sm" icon="filter" label=${whereLabel} pressed=${row.filtered} data-act="where"
        onClick=${() => onChange({ ...row, filtered: !row.filtered, where: row.filtered ? null : row.where })} />`}
    </div>
    ${(needs.where || row.filtered) && html`<${FilterField} field=${{ label: needs.where ? 'Where' : whereLabel }} value=${row.where} columns=${columns}
      tableId=${tableId} at=${at} onChange=${(where) => onChange({ ...row, where })} />`}
  </div>`;
}

function useSummary({ tableId, first, anchor, entry, columns }) {
  const [form, setForm] = useState({ by: [], grain: null, aggs: [newNumber('count')], each: [], each_of: 'numbers', each_cols: [], subtotals: false, gaps: false });
  const set = (patch) => setForm((now) => ({ ...now, ...patch }));
  const columnOf = (name) => columns.find((column) => column.name === name) || null;
  const numbers = fieldOf(entry, 'aggs').numbers || [];
  const whereLabel = fieldOf(entry, 'aggs').where || 'Where';
  const each = fieldOf(entry, 'each');
  const grains = [{ value: null, label: 'Each date' }, ...(fieldOf(entry, 'by').grains || [])];
  const parts = form.aggs.map((row) => aggPart(row, numbers));
  const complete = parts.every(Boolean) && (parts.length > 0 || form.each.length > 0) && (form.each_of !== 'cols' || !form.each.length || form.each_cols.length > 0);
  const params = complete ? {
    by: form.by.map((col) => (isDate(columnOf(col)) && form.grain ? { col, grain: form.grain } : { col })),
    aggs: parts,
    each: form.each.length ? form.each : null,
    each_of: form.each_of,
    each_cols: form.each.length && form.each_of === 'cols' ? form.each_cols : null,
    subtotals: form.subtotals,
    gaps: form.gaps,
  } : null;
  const asked = useDebounced(params);
  const result = useTablePreview(asked ? 'group' : null, [first], asked);
  const answer = asked && result.data ? result.data : null;

  const fields = html`
    <${Field} label="Group by">
      <${MultiCombobox} options=${columnChoices(columns)} value=${form.by} onChange=${(by) => set({ by })} placeholder="Columns" label="Group by" />
    <//>
    ${form.by.some((col) => isDate(columnOf(col))) && html`<${Field} label="Dates">
      <${Select} options=${grains} value=${form.grain} label="Dates" onChange=${(grain) => set({ grain })} />
    <//>`}
    <div class="dp-field" role="group" aria-label=${fieldOf(entry, 'aggs').label || 'Aggregations'}>
      <div class="dp-field-label">${fieldOf(entry, 'aggs').label || 'Aggregations'}</div>
      ${form.aggs.map((row, i) => html`<${NumberRow} key=${row.id} row=${row} n=${i + 1} numbers=${numbers} whereLabel=${whereLabel} columns=${columns}
        tableId=${tableId} at=${anchor} removable=${form.aggs.length > 1 || form.each.length > 0}
        onChange=${(next) => set({ aggs: replaced(form.aggs, i, next) })} onRemove=${() => set({ aggs: form.aggs.filter((_, at) => at !== i) })} />`)}
      <div><${Button} size="sm" variant="ghost" icon="plus" onClick=${() => set({ aggs: [...form.aggs, newNumber('sum')] })}>Aggregation<//></div>
    </div>
    ${each.numbers && html`<${Field} label=${each.label}>
      <${MultiCombobox} options=${each.numbers} value=${form.each} onChange=${(list) => set({ each: list })} placeholder="Calculations" label=${each.label} />
    <//>`}
    ${form.each.length > 0 && html`<${Field} label=${fieldOf(entry, 'each_of').label || 'Of'}>
      <${Select} options=${fieldOf(entry, 'each_of').options || []} value=${form.each_of} label=${`${each.label}: of`} onChange=${(of) => set({ each_of: of })} />
    <//>`}
    ${form.each.length > 0 && form.each_of === 'cols' && html`<${Field} label=${fieldOf(entry, 'each_cols').label || 'Columns'}>
      <${MultiCombobox} options=${columnChoices(columns)} value=${form.each_cols} onChange=${(cols) => set({ each_cols: cols })} placeholder="Columns"
        label=${`${each.label}: columns`} />
    <//>`}
    ${fieldOf(entry, 'subtotals').label && html`<div class="dp-field tf-checks">
      <${Checkbox} checked=${form.subtotals} onChange=${(on) => set({ subtotals: on })}>${fieldOf(entry, 'subtotals').label}<//>
      <${Checkbox} checked=${form.gaps} onChange=${(on) => set({ gaps: on })}>${fieldOf(entry, 'gaps').label}<//>
    </div>`}`;
  return {
    fields,
    missing: params ? null : 'Aggregations',
    inputs: (start) => [start],
    params,
    facts: params ? [['rows', 'Rows', answer && answer.ok ? answer.total : null]] : null,
    loading: !!asked && result.loading,
    error: answer && !answer.ok ? { message: answer.error } : asked ? result.error : null,
  };
}

// ---- stack ------------------------------------------------------------------------------------------------

function useStack({ first, entry, others }) {
  const [form, setForm] = useState({ tables: others.length === 1 ? [others[0].id] : [], by: 'name', columns: 'all', label: true });
  const set = (patch) => setForm((now) => ({ ...now, ...patch }));
  const params = form.tables.length ? { by: form.by, columns: form.columns, label: form.label } : null;
  const asked = useDebounced(params ? { inputs: [first, ...form.tables], params } : null);
  const result = useTablePreview(asked ? 'append' : null, asked ? asked.inputs : [], asked ? asked.params : null);
  const answer = asked && result.data ? result.data : null;
  const keep = fieldOf(entry, 'columns');
  const fields = html`
    <${Field} label="Tables">
      <${MultiCombobox} options=${others.map((table) => ({ value: table.id, label: table.name }))} value=${form.tables} onChange=${(tables) => set({ tables })}
        placeholder="Tables" label="Tables" />
    <//>
    <${Field} label=${fieldOf(entry, 'by').label || 'Match columns by'}><${Select} options=${fieldOf(entry, 'by').options || []} value=${form.by} label=${fieldOf(entry, 'by').label || 'Match columns by'} onChange=${(by) => set({ by })} /><//>
    ${keep.options && html`<${Field} label=${keep.label}>
      <${Select} options=${keep.options} value=${form.columns} label=${keep.label} onChange=${(columns) => set({ columns })} />
    <//>`}
    ${fieldOf(entry, 'label').label && html`<div class="dp-field">
      <${Checkbox} checked=${form.label} onChange=${(on) => set({ label: on })}>${fieldOf(entry, 'label').label}<//>
    </div>`}`;
  return {
    fields,
    missing: params ? null : 'Tables',
    inputs: (start) => [start, ...form.tables],
    params,
    facts: params ? [['rows', 'Rows', answer && answer.ok ? answer.total : null]] : null,
    loading: !!asked && result.loading,
    error: answer && !answer.ok ? { message: answer.error } : asked ? result.error : null,
  };
}

// ---- the kinds drawn from their catalog entry: replace from a table, a list of numbers or dates, a blank table ----

function useFields({ tableId, first, anchor, entry, columns, others }) {
  const second = entry.fields.some((field) => field.input === 1);   // a kind that reads a second table
  const own = entry.kind === 'lookup';                              // ... and starts from the rows of this one
  const [right, setRight] = useState(second && others.length === 1 ? others[0].id : null);
  const [params, setParams] = useState(() => startParams(entry, {}));
  const rightColumns = useColumns(right) || [];
  const missing = second && !right ? { label: 'Table' } : missingField(entry, params);
  const body = sendParams(entry, params);
  const inputs = (start) => (second ? [start, right] : own ? [start] : []);
  const asked = useDebounced(missing ? null : { inputs: inputs(first), params: body });
  const result = useTablePreview(asked ? entry.kind : null, asked ? asked.inputs : [], asked ? asked.params : null);
  const answer = asked && result.data ? result.data : null;
  const fields = html`
    ${second && html`<${Field} label="Table">
      <${Select} options=${others.map((table) => ({ value: table.id, label: table.name }))} value=${right} placeholder="Table" label="Table"
        onChange=${(id) => { setRight(id); setParams((old) => Object.fromEntries(Object.entries(old).filter(([name]) => fieldOf(entry, name).input !== 1))); }} />
    <//>`}
    ${shownFields(entry, params).map((field) => html`<${CatalogField} key=${field.name} field=${field} entry=${entry} params=${params}
      value=${params[field.name]} onChange=${(value) => setParams((old) => ({ ...old, [field.name]: value }))}
      columns=${field.input === 1 ? rightColumns : columns} tableId=${field.input === 1 ? right : tableId} at=${field.input === 1 ? null : anchor} />`)}`;
  return {
    fields,
    missing: missing ? missing.label : null,
    inputs,
    params: missing ? null : body,
    facts: missing ? null : [['rows', 'Rows', answer && answer.ok ? answer.total : null]],
    loading: !!asked && result.loading,
    error: answer && !answer.ok ? { message: answer.error } : asked ? result.error : null,
  };
}

const PARTS = { join: useJoin, group: useSummary, append: useStack };

function Form({ tableId, form, entry, onClose }) {
  const table = useTable(tableId);
  const tables = useTables();
  const steps = table ? table.steps : [];
  const place = Number.isInteger(form.at) && form.at < steps.length ? form.at : null;
  const anchor = anchorOf(tableId, place);
  const columns = useColumns(tableId, anchor) || [];
  const others = tables.filter((other) => other.id !== tableId);
  // what the numbers are read from: the whole table at the end of the path, else the rows as they leave the board above
  const first = place === null ? tableId : { table: tableId, at: anchor };
  const part = (PARTS[form.kind] || useFields)({ tableId, first, anchor, entry, columns, others });
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState(null);
  const root = useRef(null);
  useEffect(() => {
    const start = root.current.querySelector('input, select');
    if (start) start.focus();
  }, []);
  useShortcut('escape', onClose, { label: 'Close form', group: 'Data' });

  const apply = async (event) => {
    event.preventDefault();
    if (busy) return;
    if (part.missing) {
      setRefused({ message: `Required: ${part.missing}` });
      return;
    }
    setBusy(true);
    setRefused(null);
    try {
      await addTable(form.kind, part.inputs({ table: tableId, at: anchor }), part.params, { inline: true });
      onClose();
    } catch (error) {
      setBusy(false);
      setRefused(error);
    }
  };
  const error = refused || part.error;
  return html`<form ref=${root} class="dp-form tf-form" data-kind=${form.kind} aria-label=${entry.label} onSubmit=${apply}
      onKeyDown=${(event) => { if (event.key === 'Escape' && !event.defaultPrevented) { event.preventDefault(); onClose(); } }}>
    <div class="dp-form-fields">${part.fields}</div>
    ${part.facts && html`<${Facts} facts=${part.facts} loading=${part.loading} />`}
    ${error && html`<${ErrorBox} compact title=${error.message} next=${error.hint} />`}
    <footer class="dp-form-foot">
      <${Button} type="submit" size="sm" variant="primary" keys="enter" busy=${busy}>${entry.label}<//>
      <${Button} size="sm" variant="ghost" keys="escape" onClick=${onClose}>Cancel<//>
    </footer>
  </form>`;
}

export function TableForm({ tableId, form, onClose }) {
  const catalog = useCatalog().data;
  const entry = catalog ? catalog.nodes.find((node) => node.kind === form.kind) : null;
  return entry ? html`<${Form} tableId=${tableId} form=${form} entry=${entry} onClose=${onClose} />` : html`<${ProgressLine} active=${true} />`;
}
