// The fields of the Standardize units form whose choices come from the data (SPEC 15.8), and the read behind them.
// A catalog field with `source` (app/catalog.py) is drawn here instead of by its kind (step-form.js CatalogField):
//
//   <SourcedField field entry params value onChange columns tableId at />
//     kind "text" (the target unit): a picker of the units of the families found in the column, the ones found first
//     kind "map"  (the unit map): one row per spelling the table does not know or cannot decide, with its row count;
//                 typed: a unit ("short_ton", "lb") or a rate (1.08); a spelling not listed can be added
//   useUnits(tableId, body)        POST C/nodes/{id}/units (app/api/units.py), null body = no request
//   useUnitsEntry(tableId, column, at)   the column menu's entry, or null: asked only for a text column
//
// The pure parts are in unit-logic.js.

import { html, uid, useEffect, useMemo, useState } from '../../lib.js';
import { api, casePath } from '../../api.js';
import { useQuery } from '../../query.js';
import { useStore } from '../../store.js';
import { formatCount } from '../../format.js';
import { Button, Combobox, Field, Icon, ProgressLine, TextField } from '../../ui/index.js';
import { mapRows, menuEntry, unitOptions, unitsBody, withMapped } from './unit-logic.js';

/** The value as it was 300 ms after its last change. */
function useSettled(value, ms = 300) {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), ms);
    return () => clearTimeout(timer);
  }, [JSON.stringify(value)]);
  return settled;
}

export function useUnits(tableId, body) {
  const caseId = useStore((s) => s.caseId);
  const hash = useStore((s) => (s.nodes[tableId] || {}).hash || null);
  const key = caseId && tableId && hash && body && body.col ? ['units', caseId, tableId, hash, body] : null;
  return useQuery(key, (signal) => api.post(casePath(caseId, `/nodes/${encodeURIComponent(tableId)}/units`), body, { signal }));
}

export function useUnitsEntry(tableId, column, at = null) {
  const text = column && column.family === 'text' ? column.name : null;
  const found = useUnits(tableId, text ? unitsBody({ col: text }, at) : null);
  return text ? menuEntry(found.data, text) : null;
}

function UnitTarget({ field, value, onChange, params, tableId, at }) {
  const body = useSettled(unitsBody(params, at));
  const found = useUnits(tableId, body);
  if (!params.col) return html`<${Field} label=${field.label}><div class="dp-quiet">Pick the column</div><//>`;
  const options = unitOptions(found.data, value || null);
  return html`<${Field} label=${field.label}>
    <${Combobox} options=${options} value=${value || null} onChange=${(unit) => onChange(unit || undefined)}
      placeholder=${found.loading && !found.data ? 'Reading the units' : 'Pick a unit'} label=${field.label} emptyText="No units found" />
  <//>`;
}

function UnitMap({ field, value, onChange, params, tableId, at }) {
  const map = value || {};
  const body = useSettled(unitsBody({ ...params, map: undefined }, at));
  const found = useUnits(tableId, body);
  const [typed, setTyped] = useState('');
  const listId = useMemo(() => uid('dpu'), []);
  if (!params.col) return null;
  const data = found.data;
  const rows = mapRows(data, map);
  const add = () => {
    const token = typed.trim();
    if (token && !(token in map)) onChange({ ...map, [token]: '' });
    setTyped('');
  };
  const cut = data ? data.note : null;   // "First 200 of 1,340 spellings (AUGER_UNIT_SPELLINGS)"
  return html`<div class="dp-field dp-units-map" role="group" aria-label=${field.label}>
    <div class="dp-field-label">${field.label}</div>
    <${ProgressLine} active=${found.loading} />
    ${rows.length > 0 && html`<div class="dp-map">
      ${rows.map((row, i) => html`<div class="dp-map-row" key=${row.token} data-token=${row.token}>
        <span class=${row.token === '' ? 'dp-map-from truncate dp-blank' : 'dp-map-from truncate'} title=${row.shown}>${row.shown}</span>
        <span class="dp-map-n">${row.rows === null ? '' : formatCount(row.rows)}</span>
        <${Icon} name="arrow-right" size=${12} />
        <${TextField} size="sm" value=${map[row.token] === undefined ? '' : String(map[row.token])} placeholder=${row.hint}
          label=${`${row.shown} becomes`} list=${row.choices.length ? `${listId}-${i}` : undefined}
          onChange=${(text) => onChange(withMapped(map, row.token, text))} />
        ${row.choices.length > 0 && html`<datalist id=${`${listId}-${i}`}>${row.choices.map((choice) => html`<option key=${choice} value=${choice}></option>`)}</datalist>`}
      </div>`)}
    </div>`}
    ${cut && html`<div class="dp-field-hint">${cut}</div>`}
    <div class="dp-line">
      <${TextField} size="sm" value=${typed} onChange=${setTyped} label="Spelling" placeholder="Spelling"
        onKeyDown=${(event) => { if (event.key === 'Enter') { event.preventDefault(); add(); } }} />
      <${Button} size="sm" variant="ghost" icon="plus" onClick=${add}>Spelling<//>
    </div>
  </div>`;
}

export function SourcedField(props) {
  if (props.field.kind === 'map') return html`<${UnitMap} ...${props} />`;
  return html`<${UnitTarget} ...${props} />`;
}
