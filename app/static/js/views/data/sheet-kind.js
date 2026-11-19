// The sheet of the small kinds of table: Count values, Split into rows, and Describe, Relationships and
// Transpose when one of those is changed.
//
//   <KindSheet tableId kind input params editId onClose />     openSheet('kind', {kind, input?, params?, editId?})
//     kind     the catalog's kind of table: 'describe' | 'relate' | 'count_values' | 'transpose' | 'explode'
//     input    the table it is made from (the selected table when missing)
//     params   settings to start from
//     editId   an existing table of such a kind to change (its kind and settings fill the sheet)
//
// The fields are the ones of the kind's entry in GET /api/catalog, drawn by the step form's field parts; the
// result is shown while they change (POST C/nodes/preview). Build: addTable(kind, [input], params) or
// changeTable(editId, {params}).

import { html, useState } from '../../lib.js';
import { plural } from '../../format.js';
import { ProgressLine } from '../../ui/index.js';
import { addTable, changeTable } from './actions.js';
import { useColumns, useTable, useTablePreview } from './queries.js';
import { missingField, sendParams, shownFields, startParams } from './panel-logic.js';
import { CatalogField } from './step-form.js';
import { PreviewTable, SheetDialog, SheetError, SheetFooter, useApply, useDebounced, useKind } from './sheets.js';

function KindForm({ entry, source, start, editing, onClose }) {
  const columns = useColumns(source) || [];
  // a kind that reads a second table (Replace from table) picks some columns from that one; a kind without a
  // table under it (a list of numbers, a blank table) has none
  const second = editing && editing.inputs.length > 1 ? editing.inputs[1] : null;
  const secondColumns = useColumns(second) || [];
  const inputs = editing ? editing.inputs.map((id, i) => (editing.at && editing.at[i] ? { table: id, at: editing.at[i] } : id)) : [source];
  const [params, setParams] = useState(() => startParams(entry, start));
  const { busy, error, run } = useApply(onClose);
  const ready = !missingField(entry, params);
  const body = sendParams(entry, params);
  const asked = useDebounced(ready ? body : null);
  const result = useTablePreview(asked ? entry.kind : null, inputs, asked);
  const answered = asked && result.data ? result.data : null;
  const preview = answered && answered.ok ? answered : null;
  const failed = answered && !answered.ok ? answered.error : result.error;

  const apply = () => {
    if (!ready || busy) return;
    run(() => (editing ? changeTable(editing.id, { params: body }, { inline: true }) : addTable(entry.kind, [source], body, { inline: true })));
  };

  return html`<${SheetDialog} size="lg" title=${editing ? editing.name : entry.label} onClose=${onClose} onConfirm=${apply}
      footer=${html`<${SheetFooter} onClose=${onClose} onApply=${apply} busy=${busy} disabled=${!ready} label=${editing ? 'Apply' : 'Build'}
        note=${preview ? `${plural(preview.total, 'row')} × ${plural(preview.columns.length, 'column')}` : null} />`}>
    <div class="ds-kind-fields">
      ${shownFields(entry, params).map((field) => html`<${CatalogField} key=${field.name} field=${field} entry=${entry} params=${params}
        value=${params[field.name]} onChange=${(value) => setParams((old) => ({ ...old, [field.name]: value }))}
        columns=${field.input === 1 ? secondColumns : columns} tableId=${field.input === 1 ? second : source} />`)}
    </div>
    <${SheetError} error=${error || (ready && failed) || null} />
    <section class="ds-wait" aria-label="Result">
      <${ProgressLine} active=${ready && result.loading} />
      ${ready && preview && html`<${PreviewTable} columns=${preview.columns} rows=${preview.rows} stale=${result.stale || result.loading} label="Result" />`}
    </section>
  <//>`;
}

export function KindSheet({ tableId, kind, input, params, editId, onClose }) {
  const editing = useTable(editId);
  const entry = useKind(editing ? editing.kind : kind);
  if (!entry) return null;
  return html`<${KindForm} entry=${entry} source=${editing ? editing.inputs[0] : input || tableId} start=${editing ? editing.params : params}
    editing=${editing} onClose=${onClose} />`;
}
