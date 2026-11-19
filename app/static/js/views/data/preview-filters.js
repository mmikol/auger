// The filters of the table preview (SPEC 37). The owner (2026-11-18 16:40): "make sure the filters applied in the table
// preview are only for the preview, there should be an option to save to transforms above, but that should NOT be
// automatic". Every filter made from the data - the column filter of a header, the bars of a header's chart, picked
// cells, the cell menu, the column facts, Keep / Remove on what is picked inside a view, the palette's Find value -
// adds a CHIP here. Chips narrow only the rows of the bottom table: the pipeline, the recipe and the undo history do
// not change. They belong to a table and to this browser tab (sessionStorage), and follow the selected node: a chip
// applies where every column it reads is there with the same kind, and is drawn greyed (and not sent) elsewhere.
// "Save as step" is the one way to keep them: ONE Filter step with the chips that apply (chip-logic.js stepParams),
// right after the selected node, which is then selected; those chips go. Undo takes the step back like any step.
//
//   addPreviewFilter(tableId, where, mode, columns?)   a pick: Keep ('keep') or Remove ('remove') of the rows of a
//                                       Filter (SPEC 2.1); columns: [{name, family}] where it was picked. A Keep of an
//                                       AND across columns is one chip per column. Returns the new chips.
//   replacePreviewFilter(tableId, id, where, mode, columns?)   the column filter's edit of a chip (where null: it goes)
//   removePreviewFilter(tableId, id) / clearPreviewFilters(tableId) / removeColumnFilters(tableId, col)
//   chipsOf(tableId) / useChips(tableId)   the chips of a table, in the order they were made
//   usePreviewFilter(tableId)           -> {chips: [{chip, state, words, title}], viewFilter: {filter, label} | null,
//                                       pending, columns, filtered: [names]}: what every read of the bottom table's rows
//                                       sends (state.js viewArgs takes viewFilter), for the node the preview shows.
//                                       pending: there are chips and the columns there are not known yet (the grid
//                                       waits, so no read is sent with a chip that does not apply)
//   saveAsStep(tableId)                 the Filter step, as above -> the store's promise
//   <PreviewFilters tableId shown counts />   the bar under the preview's head: the chips, "1,204 of 24,034", Save as
//                                       step, Clear all. Nothing when there is no chip.
//
// Selectors: .dt-filters[aria-label="Preview filters"]; .dt-chip[data-chip=<id>][data-col=<column>] (.is-off: does not
// apply at this node; aria-disabled); .dt-chip .ui-chip-main (opens the column filter of a one-column chip);
// .dt-chip .ui-chip-x ("Remove filter <col> <words>"); .dt-filters-n; [data-act=save-step]; [data-act=clear-filters].

import { html, cx, useEffect, useMemo, useRef, useState } from '../../lib.js';
import { api, casePath } from '../../api.js';
import { useQuery } from '../../query.js';
import { createStore, store, useStore } from '../../store.js';
import { formatCount, formatValue } from '../../format.js';
import { Button, Chip, Icon } from '../../ui/index.js';
import { getData, setViewFilter, useData } from './state.js';
import { useTable } from './queries.js';
import { stepBelow } from './actions.js';
import { whenStepIsThere } from './step-reads.js';
import {
  activeColumns, chipState, chipTitle, chipWords, chipsOfPick, composeFilter, filledGroups, makeChip, plainSay, stepParams,
  withChips, without,
} from './chip-logic.js';
import { isBlank } from './filter-logic.js';

const NONE = [];
const KEPT = 'auger.preview.filters';   // sessionStorage: {"<EDA id>/<table id>": [chip, ...]}

function load() {
  try {
    const raw = sessionStorage.getItem(KEPT);
    const all = raw ? JSON.parse(raw) : {};
    return all && typeof all === 'object' && !Array.isArray(all) ? all : {};
  } catch {
    return {};
  }
}

function persist(all) {
  try { sessionStorage.setItem(KEPT, JSON.stringify(all)); } catch { /* not kept past this page: private mode or a full store */ }
}

const box = createStore({ all: load() });
const slotOf = (caseId, tableId) => `${caseId}/${tableId}`;
let made = 0;
const newId = () => `f${Date.now().toString(36)}${(made += 1)}`;

export const chipsOf = (tableId) => box.get().all[slotOf(store.get().caseId, tableId)] || NONE;

function setChips(tableId, list) {
  const slot = slotOf(store.get().caseId, tableId);
  const { [slot]: was, ...rest } = box.get().all;
  const all = list.length ? { ...rest, [slot]: list } : rest;
  box.set({ all });
  persist(all);
}

export function useChips(tableId) {
  const caseId = useStore((s) => s.caseId);
  return useStore((s) => s.all[slotOf(caseId, tableId)] || NONE, box);
}

export function addPreviewFilter(tableId, where, mode, columns = null) {
  const list = chipsOfPick(newId(), where, mode, columns);
  if (list.length) setChips(tableId, withChips(chipsOf(tableId), list));
  return list;
}

export function replacePreviewFilter(tableId, id, where, mode, columns = null) {
  const chips = chipsOf(tableId);
  const chip = where ? makeChip(newId(), where, mode, columns) : null;
  const at = chips.findIndex((other) => other.id === id);
  if (at < 0) return chip ? addPreviewFilter(tableId, where, mode, columns) : [];
  const next = [...chips];
  if (chip) next.splice(at, 1, chip);
  else next.splice(at, 1);
  setChips(tableId, next);
  return chip ? [chip] : [];
}

export const removePreviewFilter = (tableId, id) => setChips(tableId, without(chipsOf(tableId), [id]));
export const clearPreviewFilters = (tableId) => setChips(tableId, []);
/** The chips that read this column go (the column facts renamed its values). */
export const removeColumnFilters = (tableId, col) => setChips(tableId, chipsOf(tableId).filter((chip) => !(chip.cols || []).includes(col)));

// ---- the columns where the preview reads ---------------------------------------------------------------------------

/** The step the preview reads at (preview.js usePeek): a step that is gone reads as the end of the pipeline. */
function peekOf(table, peek) {
  return peek && table && (table.steps.some((step) => step.id === peek) || (peek === 'start' && table.steps.length > 0)) ? peek : null;
}

/** The columns at that node, never those of another node while they load (the same request as queries.js useColumns:
 *  the key is the same). While the table is rebuilt the columns last read at the same node stand in. */
function useColumnsAt(tableId, at, wanted) {
  const caseId = useStore((s) => s.caseId);
  const hash = useStore((s) => (s.nodes[tableId] || {}).hash || null);
  const latest = useStore((s) => (s.nodes[tableId] || {}).columns || undefined);
  const key = wanted && at && caseId && tableId && hash ? ['columns', caseId, tableId, hash, { at }] : null;
  const read = useQuery(key, (signal) => whenStepIsThere(tableId, at, signal).then(() => api.get(
    casePath(caseId, `/nodes/${encodeURIComponent(tableId)}/columns`), { query: { at }, signal })), { keep: false });
  const last = useRef({ node: null, columns: undefined });
  const node = `${caseId}/${tableId}/${at || ''}`;
  const now = !at ? latest : read.data ? read.data.columns : undefined;
  if (now) last.current = { node, columns: now };
  return now || (last.current.node === node ? last.current.columns : undefined);
}

/** A value in a chip: as the table shows it (the locale's numbers and dates), text as it is, Null for a blank. */
function sayer(columns) {
  return (value, col) => {
    if (isBlank(value)) return 'Null';
    const column = (columns || []).find((item) => item.name === col);
    if (!column || column.family === 'text' || column.family === 'other' || typeof value === 'object') return plainSay(value);
    return formatValue(value, column.family) || plainSay(value);
  };
}

export function usePreviewFilter(tableId) {
  const table = useTable(tableId);
  const peek = peekOf(table, useData((s) => s.peek));
  const chips = useChips(tableId);
  const columns = useColumnsAt(tableId, peek, chips.length > 0);
  const said = sayer(columns);
  const listed = useMemo(() => chips.map((chip) => ({
    chip, state: chipState(chip, columns), words: chipWords(chip, said), title: chipTitle(chip, said),
  })), [chips, columns]);
  const filter = useMemo(() => composeFilter(chips, columns), [chips, columns]);
  const key = filter ? JSON.stringify(filter) : '';
  const label = listed.filter((item) => item.state.active).map((item) => item.title).join(' AND ');
  const viewFilter = useMemo(() => (filter ? { filter, label } : null), [key, label]);
  const filtered = useMemo(() => activeColumns(chips, columns), [chips, columns]);
  // a chip made where its columns were not known (a pick inside a view) learns their kinds where they are
  useEffect(() => {
    if (!columns) return;
    let next = null;
    chips.forEach((chip, i) => {
      const filled = filledGroups(chip, columns);
      if (filled) { next = next || [...chips]; next[i] = filled; }
    });
    if (next) setChips(tableId, next);
  }, [chips, columns]);
  return { chips: listed, viewFilter, pending: chips.length > 0 && !columns, columns, filtered };
}

/** The chips that apply, also in state.js (viewFilter), for what reads it at a click: an export of the rows shown, the
 *  palette's Clear filter. Mounted once, by the preview. */
export function useMirror(viewFilter) {
  const mirror = useData((s) => s.viewFilter);
  const want = viewFilter ? JSON.stringify(viewFilter.filter) : '';
  const have = mirror ? JSON.stringify(mirror.filter) : '';
  useEffect(() => {
    if (want !== have) setViewFilter(viewFilter ? viewFilter.filter : null, viewFilter ? viewFilter.label : null);
  }, [want, have]);
}

// ---- Save as step ---------------------------------------------------------------------------------------------------

export async function saveAsStep(tableId, applying) {
  const chips = applying.map((item) => item.chip);
  const params = stepParams(chips);
  if (!params) return null;
  const resp = await stepBelow(tableId, getData().board, 'filter', params);
  setChips(tableId, without(chipsOf(tableId), chips.map((chip) => chip.id)));
  return resp;
}

// ---- the bar ---------------------------------------------------------------------------------------------------------

function whyOff(state) {
  if (state.missing.length) return `No column ${state.missing.join(', ')} here`;
  if (state.changed.length) return `${state.changed.join(', ')}: another type here`;
  return '';
}

export function PreviewFilters({ tableId, shown, counts, onOpen }) {
  const [busy, setBusy] = useState(false);
  if (!shown.chips.length) return null;
  const applying = shown.chips.filter((item) => item.state.active);
  const save = async () => {
    if (busy || !applying.length) return;
    setBusy(true);
    try { await saveAsStep(tableId, applying); } catch { /* the store has shown why; the chips stay */ }
    setBusy(false);
  };
  return html`<div class="dt-filters" role="group" aria-label="Preview filters">
    <${Icon} name="filter" size=${14} />
    <ul class="dt-chips">
      ${shown.chips.map(({ chip, state, words, title }) => {
        const off = !state.active && !state.pending;
        const one = chip.cols && chip.cols.length === 1 ? chip.cols[0] : null;
        const tip = off ? `${title} · ${whyOff(state)}` : title;
        return html`<li key=${chip.id}>
          <${Chip} class=${cx('dt-chip', off && 'is-off', chip.mode === 'remove' && 'is-remove')} data-chip=${chip.id} data-col=${one || undefined}
              aria-disabled=${off ? 'true' : undefined} title=${tip}
              onClick=${one && !off && onOpen ? () => onOpen(one) : undefined}
              onRemove=${() => removePreviewFilter(tableId, chip.id)} removeLabel=${`Remove filter ${title}`}>
            ${words.col && html`<b class="dt-chip-col">${words.col}</b> `}<span class="dt-chip-words">${words.text}</span>
          <//>
        </li>`;
      })}
    </ul>
    ${applying.length > 0 && html`<span class="dt-filters-n" role="status">${counts
      ? html`<b>${formatCount(counts.matched)}</b> of ${formatCount(counts.total)}` : ''}</span>`}
    <${Button} size="sm" icon="plus" busy=${busy} disabled=${!applying.length} data-act="save-step" onClick=${save}>Save as step<//>
    <${Button} size="sm" variant="ghost" data-act="clear-filters" onClick=${() => clearPreviewFilters(tableId)}>Clear all<//>
  </div>`;
}
