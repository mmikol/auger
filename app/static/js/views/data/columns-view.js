// The Columns view of the table area (SPEC 12.2), shown in place of the grid by preview.js when
// state.mode is 'columns'. Owner: builder "panel".
//
//   <ColumnsView tableId />   fills .dt-body and scrolls by itself
//
// Every column of the table on one line, for cleaning up many at once: its name (double-click, F2 or the
// pencil renames it in place: a rename step), its type (picking another opens the set_types form, which says
// what would be lost), how much of it is filled, how many different values it has, three examples (its
// commonest values) and remove (a drop_columns step, with Undo). Tick several lines to remove them or to
// change their type together. Clicking a line selects the column (state.selectColumn, the tab stays).
// The numbers are those of the rows on screen (viewArgs).

import { html, cx, useMemo, useState } from '../../lib.js';
import { familyName, formatCount, formatPercent, formatValue, plural } from '../../format.js';
import { Button, Checkbox, EmptyState, ErrorBox, IconButton, ProgressLine, Select, TextField, TypeGlyph } from '../../ui/index.js';
import { openStepForm, selectColumn, useData, viewArgs } from './state.js';
import { useProfile } from './queries.js';
import { addStep } from './actions.js';
import { isBlank, TYPE_FAMILIES } from './panel-logic.js';
import { castFor } from './locale-fields.js';

const TYPES = TYPE_FAMILIES.map((value) => ({ value, label: familyName(value) }));
const stop = (event) => event.stopPropagation();

export function ColumnsView({ tableId }) {
  const selected = useData((s) => s.column);
  const viewFilter = useData((s) => s.viewFilter);
  const search = useData((s) => s.search);
  const peek = useData((s) => s.peek);
  const args = useMemo(() => viewArgs({ viewFilter, search, peek }), [viewFilter, search, peek]);
  const profile = useProfile(tableId, args.filter, args);
  const [ticked, setTicked] = useState([]);
  const [renaming, setRenaming] = useState(null);

  const data = profile.data;
  if (!data) {
    return profile.error
      ? html`<div class="dp-cols"><${ErrorBox} compact error=${profile.error} /></div>`
      : html`<div class="dp-cols"><${ProgressLine} active=${true} /></div>`;
  }
  const columns = data.columns;
  const names = columns.map((column) => column.name);
  const picked = ticked.filter((name) => names.includes(name));
  const together = (name) => (picked.includes(name) ? picked : [name]);

  const rename = async (old, text) => {
    const name = text.trim();
    setRenaming(null);
    if (!name || name === old) return;
    await addStep(tableId, 'rename', { map: { [old]: name } });
    if (selected === old) selectColumn(name);
  };
  const retype = (list, to) => {
    const specs = Object.fromEntries(columns.filter((column) => list.includes(column.name) && column.family !== to).map((column) => [column.name, castFor(tableId, column.name, to)]));
    if (Object.keys(specs).length) openStepForm({ op: 'set_types', params: { columns: specs } });
  };
  const remove = async (list) => {
    await addStep(tableId, 'drop_columns', { cols: list });
    setTicked([]);
    if (list.includes(selected)) selectColumn(null);
  };

  if (!columns.length) return html`<${EmptyState} compact icon="columns" title="No columns" />`;
  return html`<div class=${cx('dp-cols', profile.stale && 'is-stale')}>
    <${ProgressLine} active=${profile.loading} />
    ${picked.length > 0 && html`<div class="dp-cols-bar" role="group" aria-label="The ticked columns">
      <span>${plural(picked.length, 'column')} ticked</span>
      <${Button} size="sm" icon="trash" disabled=${!!peek} onClick=${() => remove(picked)}>Remove<//>
      <${Select} size="sm" options=${TYPES} value=${null} placeholder="Cast to" disabled=${!!peek} onChange=${(to) => retype(picked, to)} label="Cast to" />
      <${Button} size="sm" variant="ghost" onClick=${() => setTicked([])}>Clear<//>
    </div>`}
    <div class="dp-cols-scroll">
      <table class="dp-cols-table" aria-label="Columns of this table">
        <thead><tr>
          <th class="dp-cols-check"><${Checkbox} checked=${picked.length === names.length} indeterminate=${picked.length > 0 && picked.length < names.length}
            onChange=${(on) => setTicked(on ? names : [])} aria-label="Tick every column" /></th>
          <th>Column</th><th>Type</th><th>Filled</th><th class="is-num">Distinct</th><th>Examples</th><th></th>
        </tr></thead>
        <tbody>
          ${columns.map((column) => {
            const filled = data.rows ? (data.rows - column.blank) / data.rows : null;
            const examples = (column.top || []).filter((entry) => !isBlank(entry.value)).slice(0, 3).map((entry) => formatValue(entry.value, column.family));
            return html`<tr key=${column.name} class=${cx(selected === column.name && 'is-selected')} onClick=${() => selectColumn(column.name)}>
              <td class="dp-cols-check" onClick=${stop}><${Checkbox} checked=${picked.includes(column.name)} aria-label=${`Tick ${column.name}`}
                onChange=${(on) => setTicked(on ? [...picked, column.name] : picked.filter((name) => name !== column.name))} /></td>
              <td><div class="dp-cols-name">
                <${TypeGlyph} family=${column.family} />
                ${renaming === column.name
                  ? html`<${TextField} size="sm" autoFocus selectOnFocus value=${column.name} label=${`New name for ${column.name}`} onClick=${stop}
                      onCommit=${(text) => rename(column.name, text)} onCancel=${() => setRenaming(null)} />`
                  : html`<button type="button" class="dp-cols-label" onDblClick=${() => { if (!peek) setRenaming(column.name); }}
                        onKeyDown=${(event) => { if (event.key === 'F2' && !peek) { event.preventDefault(); setRenaming(column.name); } }}>${column.name}</button>
                      ${!peek && html`<${IconButton} size="sm" icon="edit" label=${`Rename ${column.name}`} keys="f2" onClick=${(event) => { stop(event); setRenaming(column.name); }} />`}`}
              </div></td>
              <td class="dp-cols-type" onClick=${stop}><${Select} size="sm" options=${TYPES} value=${column.family} placeholder=${familyName(column.family)}
                disabled=${!!peek} onChange=${(to) => retype(together(column.name), to)} label=${`Type of ${column.name}`} /></td>
              <td><div class=${cx('dp-fill', filled !== null && filled < 0.5 && 'is-low')}>
                <span class="dp-fill-bar" aria-hidden="true"><span style=${{ width: `${(filled || 0) * 100}%` }}></span></span>
                <span>${filled === null ? '' : formatPercent(filled)}</span>
              </div></td>
              <td class="is-num">${formatCount(column.distinct)}</td>
              <td class="dp-cols-examples" title=${examples.join(' · ')}>${examples.join(' · ')}</td>
              <td onClick=${stop}>${!peek && html`<${IconButton} size="sm" icon="trash" label=${`Remove ${column.name}`} onClick=${() => remove(together(column.name))} />`}</td>
            </tr>`;
          })}
        </tbody>
      </table>
    </div>
  </div>`;
}
