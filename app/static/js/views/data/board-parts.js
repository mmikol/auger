// What the display boards share (boards.js says what a display board is).
//
//   useSpec(saved, onChange, fill)      -> [spec, change(patch)]: the board's live copy of its spec. `fill` adds
//                                       the defaults; a change is handed to onChange({spec}); the copy follows
//                                       the saved spec when that changes from outside (Undo)
//   useBoardRead(name, board, path, body)   POST C/nodes/{table}/{path} with the board's `at`; body null = no
//                                       request. The key holds the board's `flow`, so the answer is asked for
//                                       again only when the rows flowing in, or the body, change.
//                                       board: {caseId, tableId, flow, at}
//   usePicked(resetKey)                 -> {picked, toggle(id), setPicked(ids), clear()}: what is selected inside
//                                       a board; let go when resetKey changes
//   <Mark label busy onKeep onRemove onClear>extra buttons<//>   the line under a board with a selection
//   <BoardNote error>text<//>           the one line a board shows in place of its picture
//   columnChoices(columns, only)        options for the kit's pickers; only: (column) => boolean
//   isNumber(column) / isDate(column)
//   saveText(name, text, type) / copyText(text)   a file to save, text to the clipboard (a toast says "Copied")

import { html, useEffect, useState } from '../../lib.js';
import { api, casePath } from '../../api.js';
import { useQuery } from '../../query.js';
import { Button, IconButton, toast } from '../../ui/index.js';

export const isNumber = (column) => !!column && (column.family === 'int' || column.family === 'decimal');
export const isDate = (column) => !!column && (column.family === 'date' || column.family === 'datetime');
export const columnChoices = (columns, only = null) => (columns || []).filter((column) => !only || only(column))
  .map((column) => ({ value: column.name, label: column.name, family: column.family }));

export function useSpec(saved, onChange, fill) {
  const [held, setHeld] = useState(() => fill(saved || {}));
  const key = JSON.stringify(saved || {});
  useEffect(() => {
    const next = fill(saved || {});
    if (JSON.stringify(next) !== JSON.stringify(held)) setHeld(next);
  }, [key]);
  const change = (patch) => {
    const next = { ...held, ...patch };
    setHeld(next);
    onChange({ spec: next });
  };
  return [held, change];
}

export function useBoardRead(name, { caseId, tableId, flow, at }, path, body) {
  const key = body ? [name, caseId, tableId, flow, body] : null;
  return useQuery(key, (signal) => api.post(casePath(caseId, `/nodes/${encodeURIComponent(tableId)}/${path}`), { ...body, at }, { signal }));
}

export function usePicked(resetKey) {
  const [picked, setPicked] = useState([]);
  useEffect(() => { setPicked([]); }, [resetKey]);
  const toggle = (id) => setPicked((now) => (now.includes(id) ? now.filter((other) => other !== id) : [...now, id]));
  return { picked, toggle, setPicked, clear: () => setPicked([]) };
}

export function Mark({ label, onKeep, onRemove, onClear, children }) {
  const [busy, setBusy] = useState(false);
  const hand = (give) => async () => {
    if (busy) return;
    setBusy(true);
    try {
      await give();
      onClear();
    } catch {
      // The store has shown why; the selection stays.
    }
    setBusy(false);
  };
  return html`<div class="bd-mark">
    <span class="bd-mark-name" title=${label}>${label}</span>
    ${children}
    ${onKeep && html`<${Button} size="sm" busy=${busy} onClick=${hand(onKeep)} data-act="keep">Keep<//>`}
    ${onRemove && html`<${Button} size="sm" disabled=${busy} onClick=${hand(onRemove)} data-act="remove">Remove<//>`}
    <${IconButton} size="sm" icon="close" label="Clear selection" onClick=${onClear} data-act="unpick" />
  </div>`;
}

export function BoardNote({ error = null, children }) {
  return error
    ? html`<p class="bd-note" role="alert">${error.message} ${error.hint || ''}</p>`
    : html`<p class="bd-note">${children}</p>`;
}

export function saveText(name, text, type) {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function copyText(text) {
  return navigator.clipboard.writeText(text).then(() => toast('Copied'), () => toast('Not copied', { kind: 'warn' }));
}
