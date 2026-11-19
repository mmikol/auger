// The step form (SPEC 13), drawn inside a board of the path: the body of the board that is being changed, or
// of the new board where it will go.
//
//   <StepForm tableId form onClose />
//     form      {op, params, stepId, at}: params prefill the form; stepId = the step to change; stepId null =
//               a new step, put at position `at` among the steps (null: the end of the path)
//     onClose() closes the form (closeStepForm). A new step is selected once it is applied: the preview shows it.
//
// ONE form for every kind of step: the fields come from the step's entry in GET /api/catalog, one component
// per field kind (FIELDS below). The form shows what the step would do while it is typed ("418 of 24,070 rows change"
// and up to 5 before -> after examples, from POST steps/preview 250 ms after the last change).
// A step that is changed is previewed where it stands (steps/preview with "step_id"): the count and the
// examples are measured against the table just before it. Enter applies (Cmd/Ctrl+Enter from a box of
// several lines), Escape closes, and a step the server refuses keeps its message inside the form.
//
// The pickers show the columns as they are where the step runs: the table's own for a new step, the ones
// just before the step for one that is changed or put in the middle (also when a step before it fails). `families`
// on a field narrows them.
//
// FilterField is the condition builder; the Summarize sheet uses the same one:
//   <FilterField field={label} value onChange columns tableId at />    value / onChange: a Filter of SPEC 2.1 | null
// CatalogField draws one field of any catalog entry by its kind:
//   <CatalogField field entry params value onChange columns tableId at />

import { html, cx, uid, useEffect, useLayoutEffect, useMemo, useRef, useState } from '../../lib.js';
import { familyName, formatCount, formatValue } from '../../format.js';
import { useShortcut } from '../../shortcuts.js';
import {
  Button, Checkbox, Combobox, ErrorBox, Field, Icon, IconButton, MultiCombobox, NumberField, ProgressLine, Select,
  TextArea, TextField,
} from '../../ui/index.js';
import { useCatalog, useColumns, useJsonKeys, useStepPreview, useTable, useValues } from './queries.js';
import { addRows, addStep, changeStep, showBoard } from './actions.js';
import { FormulaBox, FormulaLine } from './functions.js';
import { SourcedField } from './unit-fields.js';
import { WithValue } from './values.js';
import { kindSetOf, kindSetsFor, readResult, rowsValue, upgradeIfElse, writeResult } from './form-logic.js';
import {
  blankRow, briefField, describeFilter, familyGroup, fromBuilder, isBlank, missingField, numberNote, operatorsFor, previewLines, readSet,
  sendParams, shownFields, startParams, toBuilder, TYPE_FAMILIES, writeSet,
} from './panel-logic.js';
import { DateText, ListText, NumberText, ValuesPicker } from './locale-fields.js';
import { castHints, castSpec, cellEdit, formulaHint } from './locale-forms.js';

const TYPES = TYPE_FAMILIES.map((value) => ({ value, label: familyName(value) }));
const JOINS = [{ value: 'all', label: 'AND' }, { value: 'any', label: 'OR' }];
const DIRECTIONS = [{ value: 'asc', label: 'Ascending' }, { value: 'desc', label: 'Descending' }];
const SET_MODES = [{ value: 'value', label: 'this value' }, { value: 'formula', label: 'this formula' }, { value: 'blank', label: 'blank' }];
const YES_NO = [{ value: true, label: 'Yes' }, { value: false, label: 'No' }];
const PAIR_OPS = ['=', '!=', '>', '>=', '<', '<='];
const RESULTS = [{ value: 'value', label: 'A value' }, { value: 'col', label: 'A column' }, { value: 'expr', label: 'A formula' }];
const UNIX = [{ value: null, label: 'Text' }, { value: 's', label: 'Seconds since 1970' }, { value: 'ms', label: 'Milliseconds since 1970' }];

/** The value as it was 250 ms after its last change (typing settles before anything is asked). */
export function useDebounced(value, ms = 250) {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), ms);
    return () => clearTimeout(timer);
  }, [value]);
  return settled;
}

/** The columns a picker offers; a name the step uses that is not in the table (any more) stays pickable. */
function columnOptions(columns, families, current = []) {
  const options = columns.filter((column) => !families || families.includes(column.family)).map((column) => ({ value: column.name, family: column.family }));
  for (const name of current) {
    if (name && !options.some((option) => option.value === name)) options.push({ value: name, hint: 'not in the table here' });
  }
  return options;
}

const familyOf = (columns, name) => (columns.find((column) => column.name === name) || {}).family || 'text';
const withAt = (list, index, item) => list.map((old, i) => (i === index ? item : old));
const without = (list, index) => list.filter((_, i) => i !== index);

/** A label over a control made of several parts. */
function Group({ label, hint, note, children }) {
  const id = useMemo(() => uid('dpf'), []);
  return html`<div class="dp-field" role="group" aria-labelledby=${id}>
    <div class="dp-field-label" id=${id} title=${note}>${label}</div>
    ${children}
    ${hint && html`<div class="dp-field-hint">${hint}</div>`}
  </div>`;
}

const AddButton = ({ onClick, children }) => html`<${Button} size="sm" variant="ghost" icon="plus" onClick=${onClick}>${children}<//>`;
const RemoveButton = ({ onClick, label }) => html`<${IconButton} size="sm" icon="close" label=${label} onClick=${onClick} />`;

// ---- simple fields ----------------------------------------------------------------------------------------

/** One column, or a named value of kind column in its place (SPEC 19.2: sent as "{name}"; values.js WithValue). */
function ColField({ field, value, onChange, columns }) {
  return html`<${Field} label=${field.label}>
    <${WithValue} value=${value} onChange=${onChange} want="column">
      <${Combobox} options=${columnOptions(columns, field.families, [value])} value=${value || null} clearable=${!!field.optional}
        onChange=${(name) => onChange(name || undefined)} placeholder="Pick a column" label=${field.label} />
    <//>
  <//>`;
}

/** A list of columns; in a step also "All number / text / date columns" ({families}: read when the table is built). */
function ColsField({ field, value, onChange, columns, byKind = false }) {
  const picked = Array.isArray(value) ? value : [];
  const sets = byKind ? kindSetsFor(field) : [];
  const on = kindSetOf(value);
  return html`<${Field} label=${field.label}>
    ${!on && html`<${MultiCombobox} options=${columnOptions(columns, field.families, picked)} value=${picked} onChange=${onChange}
      placeholder=${field.note || 'Pick columns'} label=${field.label} />`}
    ${sets.length > 0 && html`<div class="dp-kinds" role="group" aria-label=${`${field.label}: by type`}>
      ${sets.map((set) => html`<button type="button" key=${set.key} class=${cx('dp-kind', on === set.key && 'is-on')} data-kind=${set.key}
        aria-pressed=${on === set.key ? 'true' : 'false'}
        onClick=${() => onChange(on === set.key ? [] : { families: set.families })}>${set.label}</button>`)}
    </div>`}
  <//>`;
}

function TextInput({ field, value, onChange, columns }) {
  const taken = field.new_column && columns.some((column) => column.name === value);
  return html`<${Field} label=${field.label} hint=${taken ? 'Replaces column' : null}>
    <${TextField} value=${value === undefined ? '' : value} onChange=${onChange} label=${field.label} />
  <//>`;
}

function LongTextField({ field, value, onChange }) {
  return html`<${Field} label=${field.label}><${TextArea} value=${value || ''} onChange=${onChange} rows=${3} label=${field.label} /><//>`;
}

function NumberInput({ field, value, onChange }) {
  return html`<${Field} label=${field.label}>
    <${WithValue} value=${value} onChange=${onChange} want="number">
      <${NumberField} value=${typeof value === 'number' ? value : null} onChange=${(n) => onChange(n === null ? undefined : n)} label=${field.label} />
    <//>
  <//>`;
}

function BoolField({ field, value, onChange }) {
  return html`<div class="dp-field"><${Checkbox} checked=${!!value} onChange=${onChange}>${field.label}<//></div>`;
}

function ChoiceField({ field, value, onChange }) {
  return html`<${Field} label=${field.label}><${Select} options=${field.options || []} value=${value} onChange=${onChange} label=${field.label} /><//>`;
}

/** A list of numbers when the step works on a number column (the catalog's column field allows numbers only). */
const numbersOnly = (entry) => !!entry && entry.fields.some((other) => other.kind === 'col' && Array.isArray(other.families) && other.families.length > 0
  && other.families.every((family) => family === 'int' || family === 'decimal'));

function ListField({ field, value, onChange, entry }) {
  // a list picked from the catalog's own options (the calculations of "For every column")
  const options = field.numbers || field.options;
  if (options) {
    return html`<${Field} label=${field.label}>
      <${MultiCombobox} options=${options} value=${Array.isArray(value) ? value : []} onChange=${onChange} placeholder="Pick" label=${field.label} />
    <//>`;
  }
  // typed: quotes keep a separator inside a value, numbers read the locale's way (locale-fields.js)
  return html`<${ListText} field=${field} value=${value} onChange=${onChange} numeric=${numbersOnly(entry)} />`;
}

function ExprField({ field, value, onChange, columns }) {
  // The box, the function list, the named values and the column buttons: functions.js.
  return html`<${Group} label=${field.label} note=${field.note} hint="Strings in 'single quotes'">
    <${FormulaBox} value=${value} onChange=${onChange} columns=${columns} label=${field.label} />
  <//>`;
}

// ---- lists of rows ----------------------------------------------------------------------------------------

function NamesField({ field, value, onChange }) {
  const names = Array.isArray(value) && value.length ? value : ['', ''];
  return html`<${Group} label=${field.label} note=${field.note}>
    ${names.map((name, i) => html`<div class="dp-line" key=${i}>
      <${TextField} size="sm" value=${name} onChange=${(text) => onChange(withAt(names, i, text))} label=${`Name ${i + 1}`} placeholder=${`Name ${i + 1}`} />
      ${names.length > 1 && html`<${RemoveButton} label=${`Remove name ${i + 1}`} onClick=${() => onChange(without(names, i))} />`}
    </div>`)}
    <div><${AddButton} onClick=${() => onChange([...names, ''])}>Name<//></div>
  <//>`;
}

function SortField({ field, value, onChange, columns }) {
  const rows = Array.isArray(value) && value.length ? value : [{ col: null, dir: 'asc' }];
  return html`<${Group} label=${field.label} note=${field.note}>
    ${rows.map((row, i) => html`<div class="dp-line" key=${i}>
      <${Combobox} size="sm" options=${columnOptions(columns, null, [row.col])} value=${row.col} placeholder="Pick a column"
        onChange=${(col) => onChange(withAt(rows, i, { ...row, col }))} label=${`Sort column ${i + 1}`} />
      <${Select} size="sm" options=${DIRECTIONS} value=${row.dir || 'asc'} onChange=${(dir) => onChange(withAt(rows, i, { ...row, dir }))} label="Order" />
      ${rows.length > 1 && html`<${RemoveButton} label=${`Remove sort column ${i + 1}`} onClick=${() => onChange(without(rows, i))} />`}
    </div>`)}
    <div><${AddButton} onClick=${() => onChange([...rows, { col: null, dir: 'asc' }])}>Then by<//></div>
  <//>`;
}

/** More new columns of a formula step: [{name, expr}]. */
function NewColumnsField({ field, value, onChange, columns }) {
  const rows = Array.isArray(value) ? value : [];
  const set = (i, patch) => onChange(withAt(rows, i, { ...rows[i], ...patch }));
  return html`<${Group} label=${field.label} note=${field.note}>
    ${rows.map((row, i) => html`<div class="dp-set" key=${i}>
      <div class="dp-line">
        <${TextField} size="sm" value=${row.name || ''} onChange=${(name) => set(i, { name })} label=${`New name ${i + 2}`} placeholder="New name" />
        <${RemoveButton} label=${`Remove column ${i + 2}`} onClick=${() => onChange(without(rows, i))} />
      </div>
      <${FormulaLine} value=${row.expr || ''} onChange=${(expr) => set(i, { expr })} label=${`Formula ${i + 2}`} columns=${columns} />
    </div>`)}
    <div><${AddButton} onClick=${() => onChange([...rows, { name: '', expr: '' }])}>Column<//></div>
  <//>`;
}

function SetsField(props) {
  return props.field.new_column ? html`<${NewColumnsField} ...${props} />` : html`<${UpdateSetsField} ...${props} />`;
}

function UpdateSetsField({ field, value, onChange, columns }) {
  const [rows, setRows] = useState(() => (Array.isArray(value) && value.length ? value.map((item) => ({ col: item.col, ...readSet(item.expr) })) : [{ col: null, mode: 'value', text: '' }]));
  const change = (next) => {
    setRows(next);
    onChange(next.map((row) => ({ col: row.col, expr: writeSet(row.mode, row.text, familyOf(columns, row.col)) })));
  };
  const set = (i, patch) => change(withAt(rows, i, { ...rows[i], ...patch }));
  return html`<${Group} label=${field.label} note=${field.note}>
    ${rows.map((row, i) => html`<div class="dp-set" key=${i}>
      <div class="dp-line">
        <${Combobox} size="sm" options=${columnOptions(columns, null, [row.col])} value=${row.col} placeholder="Pick a column"
          onChange=${(col) => set(i, { col })} label=${`Column ${i + 1}`} />
        ${rows.length > 1 && html`<${RemoveButton} label=${`Remove column ${i + 1}`} onClick=${() => change(without(rows, i))} />`}
      </div>
      <div class="dp-line">
        <span class="dp-word">becomes</span>
        <${Select} size="sm" options=${SET_MODES} value=${row.mode} onChange=${(mode) => set(i, { mode })} label="What it becomes" />
      </div>
      ${row.mode === 'value' && html`<${TextField} size="sm" value=${row.text} onChange=${(text) => set(i, { text })} label="New value" placeholder="New value"
        note=${familyGroup(familyOf(columns, row.col)) === 'number' ? numberNote(row.text) : null} />`}
      ${row.mode === 'formula' && html`<${FormulaLine} value=${row.text} onChange=${(text) => set(i, { text })} label="Formula" placeholder=${formulaHint(columns, row.col)} columns=${columns} />`}
    </div>`)}
    <div><${AddButton} onClick=${() => change([...rows, { col: null, mode: 'value', text: '' }])}>Column<//></div>
  <//>`;
}

function TypeField({ field, value, onChange, columns, tableId }) {
  const table = useTable(tableId);
  // a new type starts the way the table's own Cast type steps (the import's inference) read dates and numbers (locale-forms.js)
  const startSpec = (to, row) => castSpec(to, row.spec, castHints(table ? table.steps : [], row.col));
  const [rows, setRows] = useState(() => {
    const given = Object.entries(value || {}).map(([col, spec]) => ({ col, spec: typeof spec === 'string' ? { to: spec } : spec }));
    return given.length ? given : [{ col: null, spec: { to: 'text' } }];
  });
  const change = (next) => {
    setRows(next);
    onChange(Object.fromEntries(next.filter((row) => row.col).map((row) => [row.col, row.spec])));
  };
  const set = (i, patch) => change(withAt(rows, i, { ...rows[i], ...patch }));
  const flag = (i, name, on) => {
    const { formats, ...spec } = rows[i].spec;
    set(i, { spec: { ...(name === 'day_first' ? spec : rows[i].spec), [name]: on } });
  };
  return html`<${Group} label=${field.label} note=${field.note}>
    ${rows.map((row, i) => {
      const group = familyGroup(row.spec.to);
      return html`<div class="dp-set" key=${i}>
        <div class="dp-line">
          <${Combobox} size="sm" options=${columnOptions(columns, null, [row.col]).filter((option) => option.value === row.col || !rows.some((other) => other.col === option.value))}
            value=${row.col} placeholder="Pick a column" onChange=${(col) => set(i, { col })} label=${`Column ${i + 1}`} />
          ${rows.length > 1 && html`<${RemoveButton} label=${`Remove column ${i + 1}`} onClick=${() => change(without(rows, i))} />`}
        </div>
        <div class="dp-line">
          <span class="dp-word">read as</span>
          <${Select} size="sm" options=${TYPES} value=${row.spec.to} onChange=${(to) => set(i, { spec: startSpec(to, row) })} label="Type" />
        </div>
        ${group === 'number' && html`
          <${Checkbox} checked=${!!row.spec.clean} onChange=${(on) => flag(i, 'clean', on)}>Ignore currency signs and group marks<//>
          <${Checkbox} checked=${!!row.spec.decimal_comma} onChange=${(on) => flag(i, 'decimal_comma', on)}>Decimal comma (1.234,5)<//>
          <${Checkbox} checked=${!!row.spec.percent} onChange=${(on) => flag(i, 'percent', on)}>Read 45% as 0.45<//>`}
        ${group === 'date' && html`<div class="dp-line">
          <span class="dp-word">from</span>
          <${Select} size="sm" options=${UNIX} value=${row.spec.unix || null} label="Read from"
            onChange=${(unix) => { const { unix: was, day_first: first, formats, ...spec } = row.spec; set(i, { spec: unix ? { ...spec, unix } : spec }); }} />
        </div>`}
        ${group === 'date' && !row.spec.unix && html`<${Checkbox} checked=${!!row.spec.day_first} onChange=${(on) => flag(i, 'day_first', on)}>Day first (3/4 is 3 April)<//>`}
      </div>`;
    })}
    <div><${AddButton} onClick=${() => change([...rows, { col: null, spec: { to: 'text' } }])}>Column<//></div>
  <//>`;
}

// ---- map: old -> new --------------------------------------------------------------------------------------

function RenameMap({ field, value, onChange, columns }) {
  const [rows, setRows] = useState(() => {
    const given = Object.entries(value || {}).map(([col, name]) => ({ col, name }));
    return given.length ? given : [{ col: null, name: '' }];
  });
  const change = (next) => {
    setRows(next);
    onChange(Object.fromEntries(next.filter((row) => row.col && !isBlank(row.name)).map((row) => [row.col, row.name.trim()])));
  };
  return html`<${Group} label=${field.label} note=${field.note}>
    ${rows.map((row, i) => html`<div class="dp-set" key=${i}>
      <div class="dp-line">
        <${Combobox} size="sm" options=${columnOptions(columns, null, [row.col])} value=${row.col} placeholder="Pick a column"
          onChange=${(col) => change(withAt(rows, i, { ...row, col }))} label=${`Column ${i + 1}`} />
        ${rows.length > 1 && html`<${RemoveButton} label=${`Remove column ${i + 1}`} onClick=${() => change(without(rows, i))} />`}
      </div>
      <div class="dp-line">
        <span class="dp-word">new name</span>
        <${TextField} size="sm" value=${row.name} onChange=${(name) => change(withAt(rows, i, { ...row, name }))} label="New name" />
      </div>
    </div>`)}
    <div><${AddButton} onClick=${() => change([...rows, { col: null, name: '' }])}>Column<//></div>
  <//>`;
}

/** The column's actual values with their counts on the left, what each becomes on the right. */
function ValuesMap({ field, value, onChange, tableId, at, column }) {
  const map = value || {};
  const [find, setFind] = useState('');
  const settled = useDebounced(find);
  const found = useValues(tableId, column || null, { at, find: settled.trim() || null, limit: 200 });
  if (!column) return html`<${Group} label=${field.label} note=${field.note}><div class="dp-quiet">Pick the column</div><//>`;
  const data = found.data;
  const listed = data ? data.values.map((entry) => ({ key: isBlank(entry.value) ? '' : String(entry.value), n: entry.n })) : [];
  if (data && data.blank && !settled.trim() && !listed.some((entry) => entry.key === '')) listed.push({ key: '', n: data.blank });
  const extra = Object.keys(map).filter((key) => !listed.some((entry) => entry.key === key)).map((key) => ({ key, n: null }));
  const rows = [...extra, ...listed];
  const set = (key, to) => {
    const next = { ...map };
    if (to === '') delete next[key];
    else next[key] = to;
    onChange(next);
  };
  return html`<${Group} label=${field.label} note=${field.note} hint=${data && data.distinct > data.values.length && !settled.trim()
      ? `Top ${formatCount(data.values.length)} of ${formatCount(data.distinct)}` : null}>
    ${(find || (data && data.distinct > 8)) && html`<${TextField} size="sm" icon="search" clearable value=${find} onChange=${setFind} label="Search the values" placeholder="Search" />`}
    <div class=${cx('dp-map', found.stale && 'is-stale')}>
      ${rows.map((row) => html`<div class="dp-map-row" key=${row.key}>
        <span class=${cx('dp-map-from truncate', row.key === '' && 'dp-blank')} title=${row.key}>${row.key === '' ? 'blank' : row.key}</span>
        <span class="dp-map-n">${row.n === null ? '' : formatCount(row.n)}</span>
        <${Icon} name="arrow-right" size=${12} />
        <${TextField} size="sm" value=${map[row.key] === undefined ? '' : map[row.key]} onChange=${(to) => set(row.key, to)}
          label=${`${row.key === '' ? 'blank' : row.key} becomes`} placeholder="unchanged" />
      </div>`)}
      ${data && !rows.length && html`<div class="dp-quiet">No match</div>`}
    </div>
  <//>`;
}

/** The values inside a column of JSON: the paths found in its cells (POST json_keys), each ticked with the name of its new column. */
function JsonMap({ field, value, onChange, tableId, at, column }) {
  const map = value || {};
  const found = useJsonKeys(tableId, column || null, at);
  const [path, setPath] = useState('');
  if (!column) return html`<${Group} label=${field.label}><div class="dp-quiet">Pick the column</div><//>`;
  const keys = found.data ? found.data.keys.filter((key) => key.kind !== 'group') : [];
  const extra = Object.keys(map).filter((key) => !keys.some((item) => item.path === key)).map((key) => ({ path: key, rows: null }));
  const tick = (key, on) => {
    const { [key]: was, ...rest } = map;
    onChange(on ? { ...map, [key]: '' } : rest);
  };
  const add = () => {
    const typed = path.trim();
    if (!typed) return;
    onChange({ ...map, [typed]: map[typed] || '' });
    setPath('');
  };
  return html`<${Group} label=${field.label}>
    <${ProgressLine} active=${found.loading} />
    ${keys.length > 1 && html`<div class="dp-line">
      <button type="button" class="ui-link" data-act="all" onClick=${() => onChange(Object.fromEntries(keys.map((key) => [key.path, map[key.path] || ''])))}>All</button>
      <button type="button" class="ui-link" data-act="none" onClick=${() => onChange({})}>None</button>
    </div>`}
    <div class="dp-map dp-json">
      ${[...extra, ...keys].map((key) => html`<div class="dp-map-row" key=${key.path} data-path=${key.path}>
        <${Checkbox} checked=${key.path in map} onChange=${(on) => tick(key.path, on)}><span class="truncate" title=${key.path}>${key.path}</span><//>
        <span class="dp-map-n">${key.rows === null ? '' : formatCount(key.rows)}</span>
        ${key.path in map
          ? html`<${TextField} size="sm" value=${map[key.path]} onChange=${(name) => onChange({ ...map, [key.path]: name })} label=${`Name of ${key.path}`} placeholder="Name" />`
          : html`<span></span>`}
      </div>`)}
      ${found.data && !keys.length && !extra.length && html`<div class="dp-quiet">No JSON</div>`}
    </div>
    ${found.data && found.data.note && html`<div class="dp-quiet" data-note="limit">${found.data.note}</div>`}
    <div class="dp-line">
      <${TextField} size="sm" value=${path} onChange=${setPath} label="Key" placeholder=${keys.length ? keys[0].path : ''}
        onKeyDown=${(event) => { if (event.key === 'Enter') { event.preventDefault(); add(); } }} />
      <${AddButton} onClick=${add}>Key<//>
    </div>
  <//>`;
}

function MapField(props) {
  if (props.field.keys === 'col') return html`<${RenameMap} ...${props} />`;
  if (props.entry.op === 'json_fields') return html`<${JsonMap} ...${props} column=${props.params.col} />`;
  const picker = props.entry.fields.find((other) => other.kind === 'col');
  return html`<${ValuesMap} ...${props} column=${picker ? props.params[picker.name] : null} />`;
}

// ---- filter: the condition builder ------------------------------------------------------------------------

/** The value of a condition, or a named value of the case in its place (values.js). */
function ValueInput(props) {
  return html`<${WithValue} value=${props.value} onChange=${(value) => props.onChange(value === undefined ? null : value)} want=${props.group}>
    <${TypedValue} ...${props} />
  <//>`;
}

function TypedValue({ group, family, value, onChange, label, suggestions }) {
  const listId = useMemo(() => uid('dpv'), []);
  if (group === 'bool') return html`<${Select} size="sm" options=${YES_NO} value=${value} onChange=${onChange} label=${label} placeholder="Yes or no" />`;
  const text = value === null || value === undefined ? '' : String(value);
  // a date-time column keeps the time (to the second); numbers are read the locale's way (locale-fields.js)
  if (group === 'date') return html`<${DateText} value=${text} onChange=${onChange} family=${family === 'datetime' ? 'datetime' : 'date'} label=${label} />`;
  if (group === 'number') return html`<${NumberText} value=${value} onChange=${onChange} label=${label} placeholder="A number" />`;
  return html`<${TextField} size="sm" value=${text} onChange=${onChange} label=${label} placeholder=${group === 'number' ? 'A number' : 'A value'}
      inputmode=${group === 'number' ? 'decimal' : undefined} list=${suggestions ? listId : undefined} />
    ${suggestions && html`<datalist id=${listId}>${suggestions.map((option) => html`<option key=${option} value=${option}></option>`)}</datalist>`}`;
}

function ConditionRow({ row, onChange, onRemove, columns, tableId, at, n }) {
  const family = familyOf(columns, row.col);
  const group = familyGroup(family);
  const operators = operatorsFor(family);
  const entry = operators.find((candidate) => candidate.op === row.op) || operators[0];
  // the most common values as suggestions under "is" / "is not"; Is in / Not in search all of them (ValuesPicker)
  const wantsValues = !!row.col && group === 'text' && row.other === null && entry.needs === 'value' && (row.op === '=' || row.op === '!=');
  const values = useValues(tableId, wantsValues ? row.col : null, { at, limit: 200 }).data;
  const known = values ? values.values.map((item) => item.value).filter((value) => !isBlank(value)).map(String) : [];
  const others = columns.filter((column) => column.name !== row.col && familyGroup(column.family) === group).map((column) => ({ value: column.name, family: column.family }));

  const pickColumn = (col) => {
    const allowed = operatorsFor(familyOf(columns, col));
    const same = familyGroup(familyOf(columns, col)) === group && allowed.some((candidate) => candidate.op === row.op);
    onChange(same ? { ...row, col } : { col, op: allowed[0].op, value: null, other: null });
  };
  const pickOperator = (op) => {
    const next = operators.find((candidate) => candidate.op === op);
    const keeps = next.needs === entry.needs;
    onChange({ ...row, op, value: keeps ? row.value : null, other: next.vsColumn ? row.other : null });
  };
  const pair = Array.isArray(row.value) ? row.value : [null, null];
  return html`<div class="dp-cond">
    <div class="dp-line">
      <${Combobox} size="sm" options=${columnOptions(columns, null, [row.col])} value=${row.col} placeholder="Pick a column" onChange=${pickColumn} label=${`Condition ${n}: column`} />
      <${RemoveButton} label=${`Remove condition ${n}`} onClick=${onRemove} />
    </div>
    ${row.col && html`<div class="dp-line dp-cond-how">
      <${Select} size="sm" class="dp-cond-op" options=${operators.map((candidate) => ({ value: candidate.op, label: candidate.label }))} value=${entry.op}
        onChange=${pickOperator} label=${`Condition ${n}: how to compare`} />
      ${entry.needs === 'value' && row.other === null && html`<${ValueInput} group=${group} family=${family} value=${row.value} onChange=${(value) => onChange({ ...row, value })}
        label=${`Condition ${n}: value`} suggestions=${wantsValues ? known : null} />`}
      ${entry.needs === 'value' && row.other !== null && html`<${Combobox} size="sm" options=${others} value=${row.other || null} placeholder="Pick a column"
        emptyText="No other column of this kind" onChange=${(other) => onChange({ ...row, other: other || '' })} label=${`Condition ${n}: the other column`} />`}
      ${entry.vsColumn && PAIR_OPS.includes(entry.op) && group !== 'bool' && html`<${IconButton} size="sm" icon="columns" pressed=${row.other !== null}
        label=${row.other !== null ? 'Compare with a value' : 'Compare with another column'}
        onClick=${() => onChange({ ...row, value: null, other: row.other === null ? '' : null })} />`}
    </div>`}
    ${row.col && entry.needs === 'pair' && html`<div class="dp-line">
      <${ValueInput} group=${group} family=${family} value=${pair[0]} onChange=${(value) => onChange({ ...row, value: [value, pair[1]] })} label=${`Condition ${n}: from`} />
      <span class="dp-word">and</span>
      <${ValueInput} group=${group} family=${family} value=${pair[1]} onChange=${(value) => onChange({ ...row, value: [pair[0], value] })} label=${`Condition ${n}: to`} />
    </div>`}
    ${row.col && entry.needs === 'list' && html`<${ValuesPicker} tableId=${tableId} at=${at} col=${row.col}
      value=${Array.isArray(row.value) ? row.value : []} onChange=${(value) => onChange({ ...row, value })} label=${`Condition ${n}: values`} />`}
  </div>`;
}

export function FilterField({ field, value, onChange, columns, tableId, at = null }) {
  const [model, setModel] = useState(() => toBuilder(value));
  const change = (next) => {
    setModel(next);
    onChange(fromBuilder(next, columns));
  };
  if (!model) {
    return html`<${Group} label=${field.label} note=${field.note}>
      <div class="dp-quiet">${describeFilter(value, columns)}</div>
      <div><${Button} size="sm" onClick=${() => change({ join: 'all', items: [blankRow()] })}>Rewrite<//></div>
    <//>`;
  }
  const setItem = (i, item) => change({ ...model, items: withAt(model.items, i, item) });
  const dropItem = (i) => change({ ...model, items: model.items.length > 1 ? without(model.items, i) : [blankRow()] });
  let n = 0;
  return html`<${Group} label=${field.label} note=${field.note}>
    ${model.items.length > 1 && html`<div class="dp-line">
      <${Select} size="sm" options=${JOINS} value=${model.join} onChange=${(join) => change({ ...model, join })} label="How the conditions combine" />
    </div>`}
    ${model.items.map((item, i) => (item.rows
      ? html`<div class="dp-cond-group" key=${i} role="group" aria-label="Group of conditions">
          <div class="dp-line">
            <${Select} size="sm" options=${JOINS} value=${item.join} onChange=${(join) => setItem(i, { ...item, join })} label="How the group combines" />
            <${RemoveButton} label="Remove the group" onClick=${() => dropItem(i)} />
          </div>
          ${item.rows.map((row, j) => html`<${ConditionRow} key=${j} n=${++n} row=${row} columns=${columns} tableId=${tableId} at=${at}
            onChange=${(next) => setItem(i, { ...item, rows: withAt(item.rows, j, next) })}
            onRemove=${() => (item.rows.length > 1 ? setItem(i, { ...item, rows: without(item.rows, j) }) : dropItem(i))} />`)}
          <div><${AddButton} onClick=${() => setItem(i, { ...item, rows: [...item.rows, blankRow()] })}>Condition<//></div>
        </div>`
      : html`<${ConditionRow} key=${i} n=${++n} row=${item} columns=${columns} tableId=${tableId} at=${at}
          onChange=${(next) => setItem(i, next)} onRemove=${() => dropItem(i)} />`))}
    <div class="dp-line">
      <${AddButton} onClick=${() => change({ ...model, items: [...model.items, blankRow()] })}>Condition<//>
      <${AddButton} onClick=${() => change({ ...model, items: [...model.items, { join: model.join === 'all' ? 'any' : 'all', rows: [blankRow(), blankRow()] }] })}>Group<//>
    </div>
  <//>`;
}

// ---- if / else: conditions and their results ----------------------------------------------------------------

/** A result: a typed value, a column, or a formula. */
function ResultInput({ value, onChange, columns, label }) {
  const [held, setHeld] = useState(() => readResult(value));
  const change = (next) => {
    setHeld(next);
    onChange(writeResult(next.mode, next.text));
  };
  return html`<div class="dp-line dp-result">
    <${Select} size="sm" class="dp-result-mode" options=${RESULTS} value=${held.mode} onChange=${(mode) => change({ mode, text: '' })} label=${`${label}: kind`} />
    ${held.mode === 'value' && html`<${TextField} size="sm" value=${held.text} onChange=${(text) => change({ ...held, text })} label=${label} placeholder="blank" />`}
    ${held.mode === 'col' && html`<${Combobox} size="sm" options=${columnOptions(columns, null, [held.text])} value=${held.text || null} placeholder="Pick a column"
      onChange=${(col) => change({ ...held, text: col || '' })} label=${label} />`}
    ${held.mode === 'expr' && html`<${FormulaLine} value=${held.text} onChange=${(text) => change({ ...held, text })} label=${label} columns=${columns} />`}
  </div>`;
}

function ResultField({ field, value, onChange, columns }) {
  return html`<${Group} label=${field.label}><${ResultInput} value=${value} onChange=${onChange} columns=${columns} label=${field.label} /><//>`;
}

function CasesField({ field, value, onChange, columns, tableId, at }) {
  const [rows, setRows] = useState(() => (Array.isArray(value) && value.length ? value : [{ where: null, then: null }]).map((item) => ({ id: uid('dpc'), ...item })));
  const change = (next) => {
    setRows(next);
    onChange(next.map(({ where, then }) => ({ where, then: then === undefined ? null : then })));
  };
  const set = (i, patch) => change(withAt(rows, i, { ...rows[i], ...patch }));
  return html`<${Group} label=${field.label}>
    ${rows.map((row, i) => html`<div class="dp-case" key=${row.id} data-case=${i + 1} role="group" aria-label=${`When ${i + 1}`}>
      <div class="dp-line dp-case-head">
        <span class="dp-word">When</span>
        ${rows.length > 1 && html`<${RemoveButton} label=${`Remove when ${i + 1}`} onClick=${() => change(without(rows, i))} />`}
      </div>
      <${FilterField} field=${{ label: 'Where' }} value=${row.where} onChange=${(where) => set(i, { where })} columns=${columns} tableId=${tableId} at=${at} />
      <div class="dp-field">
        <div class="dp-field-label">Then</div>
        <${ResultInput} value=${row.then} onChange=${(then) => set(i, { then })} columns=${columns} label=${`Then ${i + 1}`} />
      </div>
    </div>`)}
    <div><${AddButton} onClick=${() => change([...rows, { id: uid('dpc'), where: null, then: null }])}>When<//></div>
  <//>`;
}

// ---- rows typed by hand -----------------------------------------------------------------------------------

function RowsField({ field, value, onChange, columns }) {
  const width = Math.max(columns.length, 1);
  const blank = () => Array.from({ length: width }, () => '');
  const [grid, setGrid] = useState(() => (Array.isArray(value) && value.length
    ? value.map((row) => Array.from({ length: width }, (_, i) => (row[i] === null || row[i] === undefined ? '' : String(row[i])))) : [blank()]));
  // the columns can arrive after the first drawing: every line is as wide as the table
  const lines = grid.map((row) => Array.from({ length: width }, (_, i) => row[i] || ''));
  // a number cell is read the locale's way ("2,5" -> "2.5"); one that reads two ways leaves the rows unfilled (locale-forms.js)
  const read = (cell, i) => cellEdit(cell, (columns[i] || {}).family);
  const change = (next) => {
    setGrid(next);
    const typed = rowsValue(next).map((row) => row.map((cell, i) => (cell === null ? null : read(cell, i))));
    onChange(typed.some((row) => row.some((cell) => cell && cell.error)) ? [] : typed.map((row) => row.map((cell) => (cell === null ? null : cell.text))));
  };
  const paste = (event, r, c) => {
    const text = event.clipboardData ? event.clipboardData.getData('text/plain') : '';
    if (!/[\t\n]/.test(text)) return;
    event.preventDefault();
    const pasted = text.replace(/\r/g, '').replace(/\n$/, '').split('\n').map((line) => line.split('\t'));
    const next = lines.map((row) => [...row]);
    pasted.forEach((line, i) => {
      while (next.length <= r + i) next.push(blank());
      line.forEach((cell, j) => { if (c + j < width) next[r + i][c + j] = cell; });
    });
    change(next);
  };
  return html`<${Group} label=${field.label}>
    <div class="dp-rows" role="region" aria-label=${field.label} tabIndex=${-1}>
      <table class="dp-rows-table">
        <thead><tr>${columns.map((column) => html`<th key=${column.name} scope="col" title=${column.name}>${column.name}</th>`)}<th></th></tr></thead>
        <tbody>${lines.map((row, r) => html`<tr key=${r}>
          ${row.map((cell, c) => html`<td key=${c}><input class=${cx('dp-rows-cell', read(cell, c).error && 'is-invalid')} value=${cell}
            aria-invalid=${read(cell, c).error ? 'true' : undefined} title=${read(cell, c).error || undefined} aria-label=${`Row ${r + 1}: ${(columns[c] || {}).name || c + 1}`}
            onInput=${(event) => change(withAt(lines, r, withAt(row, c, event.target.value)))} onPaste=${(event) => paste(event, r, c)} /></td>`)}
          <td>${grid.length > 1 && html`<${RemoveButton} label=${`Remove row ${r + 1}`} onClick=${() => change(without(lines, r))} />`}</td>
        </tr>`)}</tbody>
      </table>
    </div>
    <div><${AddButton} onClick=${() => change([...lines, blank()])}>Row<//></div>
  <//>`;
}

const FIELDS = {
  col: ColField, cols: ColsField, text: TextInput, longtext: LongTextField, number: NumberInput, bool: BoolField,
  choice: ChoiceField, filter: FilterField, expr: ExprField, map: MapField, list: ListField, type: TypeField,
  names: NamesField, sort: SortField, sets: SetsField, cases: CasesField, result: ResultField, rows: RowsField,
};

/** One field of a catalog entry, drawn by its kind (the sheets of the small kinds of table use it too). */
export function CatalogField({ field, ...props }) {
  if (field.source) return html`<${SourcedField} field=${field} ...${props} />`;   // choices read from the data (unit-fields.js)
  const Part = FIELDS[field.kind];
  return Part ? html`<${Part} field=${field} ...${props} />` : null;
}

// ---- the preview ------------------------------------------------------------------------------------------

function Cell({ value, family }) {
  return isBlank(value) ? html`<span class="dp-blank">blank</span>` : html`<span class="dp-cell">${formatValue(value, family)}</span>`;
}

/** What a type change does that the count of changed rows does not say: Decimal read as Whole number rounds. */
export function roundingNotes(before, after) {
  return (after || [])
    .filter((column) => column.family === 'int' && before.some((old) => old.name === column.name && old.family === 'decimal'))
    .map((column) => `${column.name}: rounded to whole numbers`);
}

function Preview({ preview, ready, columns, op }) {
  const data = preview.data;
  let body;
  if (!ready) return null;
  if (preview.error) body = html`<${ErrorBox} compact error=${preview.error} />`;
  else if (!data) body = null;
  else if (!data.ok) body = html`<${ErrorBox} compact title=${data.error || 'Not applicable'} />`;
  else {
    const lines = previewLines(data, columns, op);
    const { headline } = lines;
    const notes = op === 'set_types' ? [...lines.notes, ...roundingNotes(columns, data.columns)] : lines.notes;
    const several = new Set(data.examples.map((example) => example.col)).size > 1;
    body = html`
      <div class="dp-preview-head">${headline}</div>
      ${notes.map((note) => html`<div class="dp-preview-note" key=${note}>${note}</div>`)}
      ${data.examples.length > 0 && html`<ul class="dp-examples" aria-label="Examples">
        ${data.examples.map((example) =>  /* as many as the server gives (AUGER_PREVIEW_EXAMPLES) */ html`<li key=${`${example.rid} ${example.col}`}>
          ${several && html`<span class="dp-example-col truncate">${example.col}</span>`}
          <${Cell} value=${example.before} family=${familyOf(columns, example.col)} />
          <${Icon} name="arrow-right" size=${12} label="becomes" />
          <${Cell} value=${example.after} family=${familyOf(data.columns || columns, example.col)} />
        </li>`)}
      </ul>`}`;
  }
  return html`<div class=${cx('dp-preview', (preview.stale || preview.loading) && data && 'is-stale')} aria-live="polite">
    <${ProgressLine} active=${ready && preview.loading} onCancel=${preview.cancel} />
    ${body}
  </div>`;
}

// ---- the form ---------------------------------------------------------------------------------------------

function Form({ tableId, form, entry, onClose }) {
  const table = useTable(tableId);
  const steps = table ? table.steps : [];
  const index = form.stepId ? steps.findIndex((step) => step.id === form.stepId) : -1;
  const editing = index >= 0;
  const place = editing ? index : Number.isInteger(form.at) && form.at < steps.length ? form.at : null;
  const at = place === null ? null : place > 0 ? steps[place - 1].id : 'start';
  const latest = useColumns(tableId);
  const before = useColumns(tableId, at);
  const columns = (at ? before : latest) || latest || [];

  const [params, setParams] = useState(() => startParams(entry, form.op === 'if_else' ? upgradeIfElse(form.params) : form.params));
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState(null);
  const settled = useDebounced(params);
  const ready = !missingField(entry, settled);
  const preview = useStepPreview(tableId, ready ? form.op : null, sendParams(entry, settled), editing ? form.stepId : null);
  const root = useRef(null);

  useEffect(() => {
    const first = root.current && root.current.querySelector('.dp-form-fields input, .dp-form-fields select, .dp-form-fields textarea, .dp-form-fields .ce-static');
    if (first && !form.quiet) first.focus();   // quiet: opened by selecting its node, the keyboard stays on the graph
  }, []);

  const set = (name, value) => {
    setRefused(null);
    setParams((old) => {
      const next = { ...old, [name]: value };
      // The values listed in a map belong to the column picked above it.
      if (entry.fields.find((field) => field.name === name).kind === 'col' && old[name] !== value) {
        for (const other of entry.fields) if (other.kind === 'map' && !other.keys) next[other.name] = {};
      }
      return next;
    });
  };
  const apply = async () => {
    if (busy) return;
    const missing = missingField(entry, params);
    if (missing) {
      setRefused({ message: `Required: ${missing.label}` });
      return;
    }
    setBusy(true);
    setRefused(null);
    try {
      const body = sendParams(entry, params);
      if (editing) await changeStep(tableId, form.stepId, body, { inline: true });
      else if (form.op === 'add_rows' && place === null) {
        // at the end of the path the rows go the grid's road: a cell that does not fit its column is refused by name
        const resp = await addRows(tableId, body.rows, { inline: true });
        if (resp && resp.step_id) showBoard(tableId, resp.step_id);
      } else {
        const resp = await addStep(tableId, form.op, body, { inline: true, at: place === null ? undefined : place });
        if (resp && resp.step_id) showBoard(tableId, resp.step_id);
      }
      onClose();
    } catch (error) {
      setBusy(false);
      setRefused(error);
    }
  };
  const keyDown = (event) => {
    if (event.defaultPrevented) return;
    if (event.key === 'Escape') {
      event.preventDefault();
      onClose();
    } else if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
      event.preventDefault();
      apply();
    }
  };
  useShortcut('escape', onClose, { label: 'Close form', group: 'Data' });

  return html`<form ref=${root} class="dp-form" aria-label=${entry.label} onSubmit=${(event) => { event.preventDefault(); apply(); }} onKeyDown=${keyDown}>
    <div class="dp-form-fields">
      ${shownFields(entry, params).map(briefField).map((field) => html`<${CatalogField} key=${field.name} field=${field} entry=${entry} params=${params}
        value=${params[field.name]} onChange=${(value) => set(field.name, value)} columns=${columns} tableId=${tableId} at=${at} byKind=${true} />`)}
    </div>
    <${Preview} preview=${preview} ready=${ready} columns=${columns} op=${form.op} />
    ${refused && !(preview.data && preview.data.error === refused.message) && html`<${ErrorBox} compact title=${refused.message} next=${refused.hint} />`}
    <footer class="dp-form-foot">
      <${Button} type="submit" size="sm" variant="primary" keys="enter" busy=${busy}>${editing ? 'Save' : 'Apply'}<//>
      <${Button} size="sm" variant="ghost" keys="escape" onClick=${onClose}>Cancel<//>
    </footer>
  </form>`;
}

export function StepForm({ tableId, form, onClose }) {
  const catalog = useCatalog();
  // The same kind of step asked for again with other values (a second fix, say) is a new form.
  const opened = useRef({ form, n: 0 });
  if (opened.current.form !== form) opened.current = { form, n: opened.current.n + 1 };
  const entry = catalog.data ? catalog.data.steps.find((step) => step.op === form.op) : null;
  if (!catalog.data) {
    return catalog.error
      ? html`<div class="dp-form"><${ErrorBox} compact error=${catalog.error} actions=${html`<${Button} size="sm" onClick=${onClose}>Back<//>`} /></div>`
      : html`<${ProgressLine} active=${true} />`;
  }
  if (!entry) {
    return html`<div class="dp-form"><${ErrorBox} compact title="No form" actions=${html`<${Button} size="sm" onClick=${onClose}>Back<//>`} /></div>`;
  }
  return html`<${Form} key=${opened.current.n} tableId=${tableId} form=${form} entry=${entry} onClose=${onClose} />`;
}
