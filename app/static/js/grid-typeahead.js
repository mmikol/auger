// Typing into the table before its rows are there (owner: polish; defects-nodes 1). The grid draws its rows as
// empty placeholders the moment a table opens, a little before the first page of rows arrives; a cell of such a row
// cannot be edited yet, so the keys typed into it used to go nowhere. They are kept here, and typed into the cell
// as soon as its row is there: the editor opens with that text, and an Enter (or Tab) typed meanwhile saves it.
//
//   keepTyping(host, api, {editable, passKeys}) -> stop()   reads keys in the capture phase on the grid's element,
//                                                 before AG Grid does; does nothing when cells cannot be edited; a
//                                                 first key of passKeys ('/') is the page's, as the grid leaves it
// Pure (tests tests/verification/js/grid-typeahead.test.mjs):
//   keyKind(event) -> 'text' | 'back' | 'enter' | 'cancel' | null
//   typeAhead(held, {kind, key, rowIndex, colId, loading, pass}) -> {held, swallow}   pass: keys the page takes first
//       held = null | {rowIndex, colId, text, commit}: what is kept for which cell; swallow: the key is taken here

const WAIT_MS = 10000;   // a row that is not there after this long: the keys are let go
const POLL_MS = 40;

export function keyKind(event) {
  if (!event || event.metaKey || event.ctrlKey || event.altKey || event.isComposing) return null;
  if (event.key === 'Enter' || event.key === 'Tab') return 'enter';
  if (event.key === 'Escape') return 'cancel';
  if (event.key === 'Backspace') return 'back';
  return typeof event.key === 'string' && [...event.key].length === 1 ? 'text' : null;
}

export function typeAhead(held, { kind, key = '', rowIndex, colId, loading, pass = [] }) {
  const same = held && held.rowIndex === rowIndex && held.colId === colId;
  const kept = same ? held : null;
  if (!kind) return { held: kept, swallow: false };
  if (!kept && !(loading && kind === 'text' && !pass.includes(key))) return { held: null, swallow: false };   // a row that is there: AG Grid edits it
  if (kind === 'cancel') return { held: null, swallow: true };
  const next = kept ? { ...kept } : { rowIndex, colId, text: '', commit: false };
  if (next.commit) return { held: next, swallow: true };   // after Enter nothing more is typed into it
  if (kind === 'text') next.text += key;
  else if (kind === 'back') next.text = [...next.text].slice(0, -1).join('');
  else next.commit = true;
  return { held: next, swallow: true };
}

export function keepTyping(host, api, { editable = false, passKeys = [] } = {}) {
  if (!editable || !host || !api) return () => {};
  let held = null;
  let since = 0;
  let timer = null;
  const loading = (rowIndex) => {
    const node = api.getDisplayedRowAtIndex(rowIndex);
    return !node || node.data === undefined;
  };
  const drop = () => { held = null; clearTimeout(timer); timer = null; };
  const fill = (text, tries = 0) => {
    const input = host.querySelector('.ag-cell-inline-editing input, .ag-cell-inline-editing textarea');
    if (!input) {
      if (tries < 10) requestAnimationFrame(() => fill(text, tries + 1));
      return null;
    }
    input.value = text;
    input.dispatchEvent(new Event('input', { bubbles: true }));
    if (typeof input.setSelectionRange === 'function') input.setSelectionRange(text.length, text.length);
    return input;
  };
  const replay = () => {
    timer = null;
    if (!held || (api.isDestroyed && api.isDestroyed())) return;
    if (loading(held.rowIndex)) {
      if (Date.now() - since > WAIT_MS) drop();
      else timer = setTimeout(replay, POLL_MS);
      return;
    }
    const { rowIndex, colId, text, commit } = held;
    held = null;
    api.startEditingCell({ rowIndex, colKey: colId });
    const done = () => { if (commit) api.stopEditing(); };
    if (fill(text)) done();
    else requestAnimationFrame(() => requestAnimationFrame(done));
  };
  const onKey = (event) => {
    if (event.target instanceof Element && event.target.closest('input, textarea, select, .ag-cell-inline-editing')) return;
    const at = api.getFocusedCell();
    if (!at || !at.column || at.column.getColId() === 'tick') { drop(); return; }
    const colId = at.column.getColId();
    const { held: next, swallow } = typeAhead(held, { kind: keyKind(event), key: event.key, rowIndex: at.rowIndex, colId, loading: loading(at.rowIndex), pass: passKeys });
    if (!held && next) since = Date.now();
    held = next;
    if (!swallow) return;
    event.preventDefault();
    event.stopPropagation();
    if (held && !timer) timer = setTimeout(replay, 0);
    if (!held) drop();
  };
  const onFocus = () => {
    const at = api.getFocusedCell();
    if (held && (!at || at.rowIndex !== held.rowIndex || !at.column || at.column.getColId() !== held.colId)) drop();
  };
  host.addEventListener('keydown', onKey, true);
  api.addEventListener('cellFocused', onFocus);
  return () => {
    drop();
    host.removeEventListener('keydown', onKey, true);
    if (!api.isDestroyed || !api.isDestroyed()) api.removeEventListener('cellFocused', onFocus);
  };
}
