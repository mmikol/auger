// The Unpivot sheet, "turn columns into rows" (SPEC 12.2). Owner: builder "sheets".
//
//   <UnpivotSheet tableId input editId onClose />      openSheet('unpivot', {input, editId?})
//     input    the table to reshape (the selected table when missing)
//     editId   an existing table of this kind to change
//
// Pick the columns to turn into rows and name the two new columns (the labels and the default names are the
// fields of the catalog's 'unpivot' entry); the live result comes from POST C/nodes/preview.
// Apply: addTable('unpivot', [input], {columns, names_to, values_to}) or changeTable(editId, {params}).

import { html, useState } from '../../lib.js';
import { plural } from '../../format.js';
import { Button, EmptyState, Field, MultiCombobox, ProgressLine, TextField } from '../../ui/index.js';
import { addTable, changeTable } from './actions.js';
import { useColumns, useTable, useTablePreview } from './queries.js';
import { PreviewTable, SheetDialog, SheetError, SheetFooter, columnOptions, fieldOf, useApply, useDebounced, useKind } from './sheets.js';

export function UnpivotSheet({ tableId, input, editId, onClose }) {
  const editing = useTable(editId);
  const kind = useKind('unpivot');
  const source = editing ? editing.inputs[0] : input || tableId;
  const columns = useColumns(source);
  const [picked, setPicked] = useState(() => (editing ? editing.params.columns : []));
  const [namesTo, setNamesTo] = useState(() => (editing ? editing.params.names_to : ''));
  const [valuesTo, setValuesTo] = useState(() => (editing ? editing.params.values_to : ''));
  const { busy, error, run } = useApply(onClose);

  const names = fieldOf(kind, 'names_to'), values = fieldOf(kind, 'values_to');
  const which = fieldOf(kind, 'columns').label || 'Columns';
  const params = { columns: picked, names_to: namesTo.trim() || names.default || 'name', values_to: valuesTo.trim() || values.default || 'value' };
  const ready = picked.length > 0;
  const asked = useDebounced(ready ? params : null);
  const result = useTablePreview(asked ? 'unpivot' : null, [source], asked);
  const answered = asked && result.data ? result.data : null;
  const preview = answered && answered.ok ? answered : null;
  const failed = answered && !answered.ok ? answered.error : result.error;
  const numbers = (columns || []).filter((column) => column.family === 'int' || column.family === 'decimal').map((column) => column.name);

  const apply = () => {
    if (!ready || busy) return;
    run(() => (editId ? changeTable(editId, { params }, { inline: true }) : addTable('unpivot', [source], params, { inline: true })));
  };

  return html`<${SheetDialog} size="lg" title=${kind ? kind.label : 'Unpivot'}
      onClose=${onClose} onConfirm=${apply}
      footer=${html`<${SheetFooter} onClose=${onClose} onApply=${apply} busy=${busy} disabled=${!ready} label=${editId ? 'Apply' : 'Create'}
        note=${preview ? `${plural(preview.total, 'row')} · ${plural(preview.columns.length, 'column')}` : null} />`}>
    <div class="ds-fields">
      <div class="ds-wide ds-section">
        <${Field} label="Columns">
          <${MultiCombobox} options=${columnOptions(columns)} value=${picked} onChange=${setPicked} placeholder="Add" label=${which} />
        <//>
        <div class="ds-rows-add">
          ${numbers.length > 1 && html`<${Button} size="sm" variant="ghost" onClick=${() => setPicked(numbers)}>All ${numbers.length} numbers<//>`}
          ${picked.length > 0 && html`<${Button} size="sm" variant="ghost" onClick=${() => setPicked([])}>Clear<//>`}
        </div>
      </div>
      <${Field} label=${names.label || 'Names to'}>
        <${TextField} value=${namesTo} onChange=${setNamesTo} placeholder=${names.default || 'name'} label=${names.label || 'Names to'} />
      <//>
      <${Field} label=${values.label || 'Values to'}>
        <${TextField} value=${valuesTo} onChange=${setValuesTo} placeholder=${values.default || 'value'} label=${values.label || 'Values to'} />
      <//>
    </div>

    <${SheetError} error=${error || (ready && failed) || null} />
    <section class="ds-wait" aria-label="Rows">
      <${ProgressLine} active=${ready && result.loading} />
      ${!ready && html`<${EmptyState} compact icon="unpivot" title="Columns" />`}
      ${ready && preview && html`<h3 class="section-title">First ${preview.rows.length} rows</h3>
      <${PreviewTable} columns=${preview.columns} rows=${preview.rows} stale=${result.stale || result.loading} />`}
    </section>
  <//>`;
}
