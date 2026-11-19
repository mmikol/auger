// Import settings of a table read from a file (SPEC 12.2, 14). Owner: builder "sheets".
//
//   <ImportSheet tableId onClose />      openSheet('import', {tableId?})   (tableId defaults to the selected table)
//
// For the file table's settings (sheet, header_row, first_row, last_row, encoding): the sheet picker of a workbook
// (hidden sheets are marked), the encoding of a text file (agent readers: the reader's guess, or one picked; the rows
// below are read in it), the reader's receipt sentence, and the first 60 raw rows plus the last ones of
// GET C/files/{fid}/raw. A click on a row (or Enter on its number) makes it the row with the column names,
// the first or the last row of data, whichever is being picked; "No header row" and "Use what the reader
// found" are there too. Nothing changes until Apply: changeLayout(tableId, {sheet, header_row, first_row,
// last_row, encoding}) - encoding null: the one the reader found. When the server has something to say about the new
// layout, the sheet stays open to show it.

import { html, cx, useState } from '../../lib.js';
import { formatCount, plural } from '../../format.js';
import { useStore } from '../../store.js';
import { Banner, Button, Checkbox, EmptyState, ProgressLine, Segmented, Select } from '../../ui/index.js';
import { changeLayout } from './actions.js';
import { useRawRows, useTable } from './queries.js';
import { SheetDialog, SheetError, SheetFooter, layoutOf, layoutWords, pickRow, rowRole, useApply } from './sheets.js';

const PICKS = [
  { value: 'header', label: 'Header' },
  { value: 'first', label: 'First row' },
  { value: 'last', label: 'Last row' },
];
const ROLE_WORD = { header: 'Header', first: 'First row', last: 'Last row' };
const same = (a, b) => a.sheet === b.sheet && a.header_row === b.header_row && a.first_row === b.first_row && a.last_row === b.last_row
  && (a.encoding || null) === (b.encoding || null);
const withEncoding = (params) => ({ ...layoutOf(params), encoding: params.encoding || null });   // agent readers

export function ImportSheet({ tableId, onClose }) {
  const table = useTable(tableId);
  const isFile = !!table && table.kind === 'source';
  const file = useStore((s) => (isFile ? s.files[table.params.file_id] : null) || null);
  const [layout, setLayout] = useState(() => (isFile ? withEncoding(table.params) : null));
  const [picking, setPicking] = useState('header');
  const [notes, setNotes] = useState(null);
  const { busy, error, run } = useApply(onClose);
  const raw = useRawRows(isFile ? table.params.file_id : null, layout ? layout.sheet : null, layout ? layout.encoding : null);

  if (!isFile) {
    return html`<${SheetDialog} size="md" title="Import settings" onClose=${onClose}>
      <${EmptyState} compact icon="file" title="Not read from a file" />
    <//>`;
  }

  const sheets = (file && file.sheets) || [];
  const sheet = sheets.find((item) => item.index === layout.sheet) || null;
  const guess = (raw.data && raw.data.guess) || (sheet && sheet.guess) || null;
  const guessed = guess ? { ...layoutOf(guess), sheet: layout.sheet, encoding: layout.encoding } : null;
  const saved = withEncoding(table.params);
  const found = (sheet && sheet.receipt && sheet.receipt.encoding) || null;   // the encoding the reader found
  const encodings = (raw.data && raw.data.encodings) || [];
  const changed = !same(layout, saved);
  const data = raw.data && !raw.stale ? raw.data : null;

  const pick = (n) => { setNotes(null); setLayout(pickRow(layout, picking, n)); if (picking === 'header') setPicking('first'); };
  const toSheet = (index) => {
    const next = sheets.find((item) => item.index === index);
    setNotes(null);
    setLayout(index === saved.sheet ? saved : { ...layoutOf((next && next.guess) || {}), sheet: index, encoding: null });
  };
  const toEncoding = (label) => { setNotes(null); setLayout({ ...layout, encoding: label === found ? null : label }); };
  const apply = () => {
    if (!changed || busy) return;
    run(async () => {
      const resp = await changeLayout(tableId, layout, { inline: true });
      if (!resp.notes || !resp.notes.length) return onClose();
      return setNotes(resp.notes);
    }, { close: false });
  };

  const rowOf = (row, edge) => {
    const n = row[0];
    const role = rowRole(n, layout);
    const mark = role === 'header' ? ROLE_WORD.header : n === layout.first_row ? ROLE_WORD.first : n === layout.last_row ? ROLE_WORD.last : null;
    return html`<tr key=${n} class=${cx(`is-${role}`, edge && 'is-edge')} onClick=${() => pick(n)}>
      <td><button type="button" class="ds-raw-n" aria-label=${`Row ${n}${mark ? `, ${mark}` : ''}: set ${ROLE_WORD[picking]}`}
        onClick=${(event) => { event.stopPropagation(); pick(n); }}>${formatCount(n)}</button></td>
      ${data.letters.map((letter, i) => html`<td key=${letter}>${i === 0 && mark ? html`<span class="ds-raw-role">${mark}</span>` : null}${
        row[i + 1] === null || row[i + 1] === undefined ? '' : String(row[i + 1])}</td>`)}
    </tr>`;
  };
  const between = data ? data.n_rows - data.rows.length - data.tail.length : 0;

  return html`<${SheetDialog} size="xl" title=${`Import settings: ${file ? file.name : table.name}`} onClose=${onClose} onConfirm=${apply}
      footer=${notes
        ? html`<${Button} variant="primary" onClick=${() => onClose('button')}>Done<//>`
        : html`<${SheetFooter} onClose=${onClose} onApply=${apply} busy=${busy} disabled=${!changed} note=${layoutWords(layout)} />`}>
    <div class="ds-import-bar">
      ${sheets.length > 1 && html`<span class="ds-label">Sheet</span>
      <${Select} size="sm" label="Sheet of the workbook" value=${layout.sheet} onChange=${toSheet}
        options=${sheets.map((item) => ({ value: item.index, label: `${item.name}${item.hidden ? ' (hidden)' : ''} · ${plural(item.rows, 'row')}` }))} />`}
      ${encodings.length > 0 && html`<span class="ds-label">Encoding</span>
      <${Select} size="sm" label="Encoding" class="ds-encoding" value=${layout.encoding || found} onChange=${toEncoding}
        options=${encodings.map((label) => ({ value: label, label }))} />`}
      <span class="ds-label">Set</span>
      <${Segmented} size="sm" label="Row role" options=${PICKS} value=${picking} onChange=${setPicking} />
      <${Checkbox} checked=${layout.header_row === null} onChange=${(none) => { setNotes(null); setLayout(none
        ? { ...layout, header_row: null, first_row: layout.header_row } : pickRow(layout, 'header', layout.first_row)); }}>No header<//>
      ${layout.last_row !== null && html`<${Button} size="sm" onClick=${() => setLayout({ ...layout, last_row: null })}>To the end<//>`}
      ${guessed && !same(layout, guessed) && html`<${Button} size="sm" icon="undo" onClick=${() => { setNotes(null); setLayout(guessed); }}>Reset<//>`}
    </div>
    ${sheet && sheet.receipt && same(layout, saved) && html`<p class="ds-note">${sheet.receipt.sentence}</p>`}
    ${notes && html`<${Banner} kind="info">Applied. <ul class="ds-notes">${notes.map((note, i) => html`<li key=${i}>${note}</li>`)}</ul><//>`}
    <${SheetError} error=${error || raw.error} />
    <div class="ds-wait">
      <${ProgressLine} active=${raw.loading} />
      ${data && html`<div class=${cx('ds-preview ds-raw', raw.loading && 'is-stale')} role="region" aria-label="Raw rows" tabIndex=${0}>
        <table class="ds-table">
          <thead><tr><th scope="col">Row</th>${data.letters.map((letter) => html`<th key=${letter} scope="col">${letter}</th>`)}</tr></thead>
          <tbody>
            ${data.rows.map((row, i) => rowOf(row, between > 0 && i === data.rows.length - 1))}
            ${between > 0 && html`<tr class="ds-raw-gap"><td></td><td colspan=${data.letters.length}>${plural(between, 'more row')} in between</td></tr>`}
            ${data.tail.map((row) => rowOf(row, false))}
          </tbody>
        </table>
      </div>`}
    </div>
  <//>`;
}
