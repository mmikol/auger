// Filtering from the data, on the page (SPEC 32, 37): the column filter of a header, the bars of a header's small chart,
// the cells of the table below and the cell menu all end in a PREVIEW FILTER CHIP (preview-filters.js): Keep / Remove
// narrow only the rows of the table below; nothing in the pipeline changes. The chips' bar has "Save as step". The rules
// are in filter-logic.js and chip-logic.js; the grid's side (buttons, picks, keys) is grid-filters.js.
//
//   GRID_FILTERS                    the grid's callbacks (preview.js spreads them into createGrid): they fill the store
//                                   below; maxCells reads AUGER_PICK_CELLS
//   openColumnFilter(name)          the column filter of that column, under its header (the column menu's Filter, a
//                                   click on a chip of one column)
//   resetPicks()                    the grid went away: nothing is picked
//   cellsFor(cell)                  the cells a cell menu acts on: the picked ones when the cell is one of them
//   keepCells(tableId, cells, mode, columns?)   a preview filter: an In list per column (Keep: one chip per column)
//   <FilterLayer tableId />         the column filter popover and the Keep / Remove of picked header bars
//   <CellsBar tableId onClear />    the picked cells in the preview's head: how many, Keep, Remove, clear
//
// The popover (aria-label "Filter <column>", .cf-pop): text, yes / no and any other column: the values with their rows
// at the selected node, searched on the server (all of them), All, Null; number and date columns: Range (the histogram,
// drag or click bars; Min / Max typed in the locale's way; Null, Not null) or Values. Keep / Remove add a chip, or change
// the last chip of this column (data-edits=<chip id>), which it then starts from; Delete filter takes that chip away.
// Selectors: .cf-pop, .cf-values li[data-key] input, .cf-all, .cf-bars .cf-bar[data-i] (.is-picked), input[aria-label=Min|Max],
// [data-act=keep|remove|delete|unpick], .cf-mark (picked header bars), .dt-picks (picked cells).

import { html, cx, useEffect, useLayoutEffect, useMemo, useRef, useState } from '../../lib.js';
import { api, casePath } from '../../api.js';
import { useQuery } from '../../query.js';
import { createStore, useStore } from '../../store.js';
import { formatCount, formatDate, formatNumber, formatValue } from '../../format.js';
import { printNumber, readNumber } from '../../locale.js';
import { LIMITS, cutNote } from '../../limits.js';
import { useShortcut } from '../../shortcuts.js';
import { Button, Checkbox, IconButton, ProgressLine, Segmented, TextField, placeNear } from '../../ui/index.js';
import { useData } from './state.js';
import { useColumns, useValues } from './queries.js';
import { whenStepIsThere } from './step-reads.js';
import { DateText, NumberText } from './locale-fields.js';
import {
  allState, barsIn, barsPiece, cellsPiece, groupOf, histRanges, isBlank, isEverything, isNothing,
  pieceOf, rangeOfPick, ticked, tidy, toggled, valueKey, withAll,
} from './filter-logic.js';
import { columnChip } from './chip-logic.js';
import { addPreviewFilter, chipsOf, removePreviewFilter, replacePreviewFilter } from './preview-filters.js';

const picks = createStore({ filter: null, bars: null, cells: { list: [], quiet: true, spanned: 0 } });
const usePicks = (selector) => useStore(selector, picks);

export const GRID_FILTERS = {
  // the button of the column whose filter is open closes it
  onColumnFilter: (anchor, name) => picks.set((s) => ({ filter: s.filter && s.filter.col === name ? null : { col: name, anchor } })),
  onPickBars: (name, picked, anchor, items) => picks.set({ bars: name && picked.length ? { col: name, picked: picked.map((bar) => bar.index), items, anchor } : null }),
  onPickCells: (list, { quiet, spanned }) => picks.set({ cells: { list, quiet, spanned } }),
  maxCells: () => LIMITS.PICK_CELLS,
};

export const resetPicks = () => picks.set({ filter: null, bars: null, cells: { list: [], quiet: true, spanned: 0 } });

/** The header cell of a column in the table below, for the popover to stand under. */
function headerCell(name) {
  const button = [...document.querySelectorAll('.dv-preview .cd-head-filter')].find((el) => el.dataset.col === name);
  return (button && button.closest('.ag-header-cell')) || document.querySelector('.dv-preview .dt-grid') || document.body;
}

export function openColumnFilter(name) {
  if (name) picks.set({ filter: { col: name, anchor: headerCell(name) } });
}

export function cellsFor(cell) {
  const { cells } = picks.get();
  const among = !cells.quiet && cells.list.length > 1 && cells.list.some((other) => other.col === cell.col && String(other.rid) === String(cell.rid));
  return among ? cells.list : [cell];
}

/** Picked cells as a preview filter (nothing in the pipeline changes): resolves with the chips made. */
export function keepCells(tableId, cells, mode, columns = null) {
  const where = cellsPiece(cells);
  return Promise.resolve(where ? addPreviewFilter(tableId, where, mode, columns) : []);
}

/** One column's selection as a preview filter: a new chip, or the chip the popover started from changed (piece null:
 *  that chip goes). */
function apply(tableId, piece, mode, target, columns) {
  if (!target) return piece ? addPreviewFilter(tableId, piece, mode, columns) : [];
  if (!piece) return removePreviewFilter(tableId, target.chip.id);
  return replacePreviewFilter(tableId, target.chip.id, piece, mode, columns);
}

// ---- reads ---------------------------------------------------------------------------------------------------------

function useHistogram(tableId, col, at, on) {
  const caseId = useStore((s) => s.caseId);
  const hash = useStore((s) => (s.nodes[tableId] || {}).hash || null);
  const key = on && caseId && hash && col ? ['col-filter-hist', caseId, tableId, hash, col, at || null, LIMITS.HIST_BINS] : null;
  return useQuery(key, (signal) => whenStepIsThere(tableId, at || null, signal).then(() => api.post(
    casePath(caseId, `/nodes/${encodeURIComponent(tableId)}/histogram`), { col, at: at || null, bins: LIMITS.HIST_BINS }, { signal })));
}

// ---- words ---------------------------------------------------------------------------------------------------------

const valueText = (value, family) => (isBlank(value) ? 'Null' : formatValue(value, family));
const edgeText = (value, group) => (isBlank(value) ? '' : group === 'date' ? formatDate(String(value)) : formatNumber(tidy(Number(value)), { compact: false }));
const gestureOf = (event) => (event.shiftKey ? 'span' : event.metaKey || event.ctrlKey ? 'toggle' : 'one');

// ---- the value list ------------------------------------------------------------------------------------------------

function ValueList({ tableId, col, family, at, model, onChange }) {
  const [find, setFind] = useState('');
  const [settled, setSettled] = useState('');
  useEffect(() => {
    const timer = setTimeout(() => setSettled(find.trim()), 200);
    return () => clearTimeout(timer);
  }, [find]);
  const read = useValues(tableId, col, { at, q: settled || null, limit: LIMITS.VALUES_LISTED });
  const data = read.data;
  const listed = data ? data.values.map((item) => item.value) : [];
  const counts = new Map(data ? data.values.map((item) => [valueKey(item.value), item.n]) : []);
  // what is ticked (or left out) but not among the values listed: shown first, without a count
  const lower = settled.toLowerCase();
  const extras = model.values.filter((value) => !isBlank(value) && !counts.has(valueKey(value))
    && (!lower || valueText(value, family).toLowerCase().includes(lower)));
  const searching = !!settled;
  const all = allState(model, listed, searching);
  const cut = data && !searching ? cutNote('VALUES_LISTED', data.values.length, data.distinct, 'values') : '';
  const row = (value, n) => html`<li key=${valueKey(value)} data-key=${valueKey(value)} class=${cx('cf-value', isBlank(value) && 'is-null')}>
    <${Checkbox} checked=${ticked(model, value)} onChange=${() => onChange(toggled(model, value))}>
      <span class="cf-value-text" title=${valueText(value, family)}>${valueText(value, family)}</span>
    <//>
    <span class="cf-value-n">${n === undefined ? '' : formatCount(n)}</span>
  </li>`;
  return html`<div class="cf-list">
    ${family !== 'bool' && html`<${TextField} size="sm" icon="search" clearable value=${find} onChange=${setFind} label=${`Search ${col}`} placeholder="Search" autoFocus />`}
    <div class="cf-all-line">
      <${Checkbox} class="cf-all" checked=${all === true} indeterminate=${all === 'some'}
        onChange=${(on) => onChange(withAll(model, on, searching ? listed : null))}>All<//>
      ${cut && html`<span class="cf-note" title=${cut}>${cut}</span>`}
    </div>
    <div class="cf-scroll">
      <${ProgressLine} active=${read.loading} />
      <ul class=${cx('cf-values', read.stale && 'is-stale')} aria-label=${`Values of ${col}`}>
        ${data && !searching && row(null, data.blank)}
        ${extras.map((value) => row(value, undefined))}
        ${listed.map((value) => row(value, counts.get(valueKey(value))))}
      </ul>
      ${data && searching && !listed.length && !extras.length && html`<div class="cf-quiet">No match</div>`}
    </div>
  </div>`;
}

// ---- the range of a number or a date column ------------------------------------------------------------------------

function Bars({ data, model, onChange }) {
  const drag = useRef(null);
  const anchor = useRef(null);
  const picked = useMemo(() => barsIn(data, model.ranges), [data, model.ranges]);
  const most = Math.max(1, ...data.bars.map((bar) => bar.n));
  useEffect(() => {
    const end = () => { drag.current = null; };
    window.addEventListener('pointerup', end);
    return () => window.removeEventListener('pointerup', end);
  }, []);
  const set = (list) => onChange({ how: 'range', ranges: histRanges(data, list), nulls: model.nulls === 'not_null' ? null : model.nulls });
  const down = (i) => (event) => {
    if (event.button !== 0) return;
    event.preventDefault();
    const how = gestureOf(event);
    const list = rangeOfPick(picked, anchor.current, i, how);
    if (how !== 'span') anchor.current = i;
    drag.current = { from: i, base: how === 'toggle' ? list : [] };
    set(list);
  };
  const enter = (i) => () => {
    const now = drag.current;
    if (!now || now.from === i) return;
    set([...new Set([...now.base, ...rangeOfPick([], now.from, i, 'span')])]);
  };
  const label = (bar) => (data.kind === 'dates' ? bar.label : `${edgeText(bar.lo, 'number')} – ${edgeText(bar.hi, 'number')}`);
  return html`<div class="cf-bars" role="group" aria-label="Bars">
    ${data.bars.map((bar, i) => html`<button type="button" key=${i} data-i=${i} class=${cx('cf-bar', picked.includes(i) && 'is-picked')}
        aria-pressed=${picked.includes(i) ? 'true' : 'false'} title=${`${label(bar)}: ${formatCount(bar.n)}`} aria-label=${`${label(bar)}: ${formatCount(bar.n)}`}
        onPointerDown=${down(i)} onPointerEnter=${enter(i)} onClick=${(event) => { if (event.detail === 0) set(rangeOfPick(picked, anchor.current, i, gestureOf(event))); }}>
      <span style=${{ height: `${bar.n ? Math.max(4, (bar.n / most) * 100) : 0}%` }}></span>
    </button>`)}
  </div>`;
}

function RangeFields({ col, family, model, onChange }) {
  const group = groupOf(family);
  const first = model.ranges[0] || null;
  const last = model.ranges[model.ranges.length - 1] || null;
  const lo = first ? first.lo : null;
  const hi = last ? last.hi : null;
  const hiOpen = !!last && last.hiOpen && !isBlank(hi);
  // number boxes keep what is typed; a pick of bars writes its edges in
  const [texts, setTexts] = useState(() => ({ lo: isBlank(lo) ? '' : printNumber(tidy(lo)), hi: isBlank(hi) ? '' : printNumber(tidy(hi)) }));
  const typedKey = useRef(null);   // the ends the boxes last sent: those are not written back over what is typed
  const shownKey = JSON.stringify([isBlank(lo) ? null : lo, isBlank(hi) ? null : hi]);
  useEffect(() => {
    if (group !== 'number' || shownKey === typedKey.current) return;
    setTexts({ lo: isBlank(lo) ? '' : printNumber(tidy(lo)), hi: isBlank(hi) ? '' : printNumber(tidy(hi)) });
  }, [shownKey]);
  // typed ends make one range; a typed Max is included (<=), a Min typed under a bar's open end keeps it open
  const typed = (next) => {
    const one = { lo: next.lo, hi: next.hi, hiOpen: next.hiOpen && !isBlank(next.hi) };
    typedKey.current = JSON.stringify([isBlank(one.lo) ? null : one.lo, isBlank(one.hi) ? null : one.hi]);
    onChange({ how: 'range', ranges: isBlank(one.lo) && isBlank(one.hi) ? [] : [one], nulls: model.nulls === 'not_null' ? null : model.nulls, invalid: !!next.invalid });
  };
  const number = (side) => (text) => {
    const next = { ...texts, [side]: text };
    setTexts(next);
    const read = (value) => (value.trim() === '' ? { value: null } : readNumber(value));
    const [a, b] = [read(next.lo), read(next.hi)];
    typed({ lo: a.error ? null : a.value, hi: b.error ? null : b.value, hiOpen: side === 'lo' && hiOpen, invalid: !!(a.error || b.error) });
  };
  const date = (side) => (text) => typed({ lo: side === 'lo' ? (text || null) : lo, hi: side === 'hi' ? (text || null) : hi, hiOpen: side === 'lo' && hiOpen });
  return html`<div class="cf-fields">
    <label class="cf-field"><span class="cf-op">≥</span>
      ${group === 'number' ? html`<${NumberText} label="Min" value=${texts.lo} onChange=${number('lo')} />`
        : html`<${DateText} label="Min" family=${family} value=${lo || ''} onChange=${date('lo')} />`}
    </label>
    <label class="cf-field"><span class="cf-op" title=${hiOpen ? '<' : '≤'}>${hiOpen ? '<' : '≤'}</span>
      ${group === 'number' ? html`<${NumberText} label="Max" value=${texts.hi} onChange=${number('hi')} />`
        : html`<${DateText} label="Max" family=${family} value=${hi || ''} onChange=${date('hi')} />`}
    </label>
  </div>`;
}

function RangePick({ tableId, col, family, at, model, onChange }) {
  const read = useHistogram(tableId, col, at, true);
  const data = read.data && read.data.col === col ? read.data : null;
  const group = groupOf(family);
  const bars = data && data.bars.filter((bar) => !bar.other).length ? { ...data, bars: data.bars.filter((bar) => !bar.other) } : null;
  const firstEdge = bars ? (bars.kind === 'dates' ? bars.bars[0].label : edgeText(bars.bars[0].lo, group)) : '';
  const lastBar = bars ? bars.bars[bars.bars.length - 1] : null;
  const lastEdge = !lastBar ? '' : bars.kind === 'dates' ? lastBar.label : edgeText(lastBar.hi, group);
  const nulls = (which) => (on) => onChange({ ...model, ranges: which === 'not_null' && on ? [] : model.ranges, nulls: on ? which : null, invalid: false });
  return html`<div class="cf-range">
    <div class="cf-hist">
      <${ProgressLine} active=${read.loading} />
      ${bars && html`<${Bars} data=${bars} model=${model} onChange=${onChange} />`}
      ${bars && html`<div class="cf-axis"><span>${firstEdge}</span><span>${lastEdge}</span></div>`}
    </div>
    <${RangeFields} col=${col} family=${family} model=${model} onChange=${onChange} />
    <div class="cf-nulls">
      <${Checkbox} class="cf-null" checked=${model.nulls === 'null'} onChange=${nulls('null')}>Null<//>
      ${data && html`<span class="cf-value-n">${formatCount(data.blank)}</span>`}
      <${Checkbox} class="cf-not-null" checked=${model.nulls === 'not_null'} onChange=${nulls('not_null')}>Not null<//>
    </div>
  </div>`;
}

// ---- the popover ---------------------------------------------------------------------------------------------------

const HOWS = [{ value: 'range', label: 'Range' }, { value: 'values', label: 'Values' }];
const startOf = (how) => (how === 'range' ? { how: 'range', ranges: [], nulls: null } : { how: 'values', op: 'in', values: [] });

function ColumnFilter({ tableId, col, anchor, onClose }) {
  const panel = useRef(null);
  const peek = useData((s) => s.peek);
  const columns = useColumns(tableId, peek);
  const column = (columns || []).find((item) => item.name === col) || null;
  const family = column ? column.family : 'text';
  const group = groupOf(family);
  const ranged = group === 'number' || group === 'date';
  // the last preview filter chip of this column is read once, when the popover opens: the popover starts from it and
  // changes it (chip-logic.js columnChip); the values and bars are those of the rows at the selected node
  const [target] = useState(() => columnChip(chipsOf(tableId), col, family));
  const [model, setModel] = useState(() => (target ? target.model : startOf(ranged ? 'range' : 'values')));
  const [busy, setBusy] = useState(false);
  const at = peek;

  useLayoutEffect(() => {
    const el = panel.current;
    if (!el.matches(':popover-open')) el.showPopover();
    const place = () => { if (anchor && anchor.isConnected) placeNear(el, anchor.getBoundingClientRect(), 'bottom-start', 2); };
    place();
    const frame = requestAnimationFrame(() => {
      place();
      // the search box of a value list, else the Min box of a range
      const first = el.querySelector('[autofocus]') || el.querySelector('input:not([type="checkbox"])') || el.querySelector('input, button');
      if (first && !el.contains(document.activeElement)) first.focus({ preventScroll: true });
    });
    window.addEventListener('resize', place);
    const sized = new ResizeObserver(() => place());   // the values or the bars arrive: placed again (above when below is short)
    for (const part of el.children) sized.observe(part);
    return () => { cancelAnimationFrame(frame); sized.disconnect(); window.removeEventListener('resize', place); };
  }, []);

  const close = () => { if (panel.current && panel.current.matches(':popover-open')) panel.current.hidePopover(); };
  const piece = pieceOf(col, model);
  const none = isNothing(model) || isEverything(model) || !!model.invalid || !piece;
  const run = (mode) => () => {
    if (busy) return;
    setBusy(true);
    apply(tableId, mode === 'delete' ? null : piece, mode === 'delete' ? (target ? target.chip.mode : 'keep') : mode, target, columns);
    close();
  };
  const keys = (event) => {
    if (event.key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      close();
    } else if (event.key === 'Enter' && (event.metaKey || event.ctrlKey) && !none) {
      event.preventDefault();
      run('keep')();
    }
  };

  return html`<div ref=${panel} popover="manual" class="ui-popover cf-pop" role="dialog" aria-label=${`Filter ${col}`} data-col=${col}
      data-edits=${target ? target.chip.id : undefined} onKeyDown=${keys}
      ontoggle=${(event) => { if (event.newState === 'closed') onClose(); }}>
    <header class="cf-head">
      <span class="cf-name" title=${col}>${col}</span>
      ${ranged && html`<${Segmented} size="sm" options=${HOWS} value=${model.how} label="Range or values"
        onChange=${(how) => { if (how !== model.how) setModel(startOf(how)); }} />`}
    </header>
    ${!column ? null : model.how === 'range'
      ? html`<${RangePick} tableId=${tableId} col=${col} family=${family} at=${at} model=${model} onChange=${setModel} />`
      : html`<${ValueList} tableId=${tableId} col=${col} family=${family} at=${at} model=${model} onChange=${setModel} />`}
    <footer class="cf-foot">
      ${target && html`<${IconButton} size="sm" icon="trash" label="Delete filter" data-act="delete" disabled=${busy} onClick=${run('delete')} />`}
      <span class="cf-fill"></span>
      <${Button} size="sm" variant="primary" busy=${busy} disabled=${none} data-act="keep" onClick=${run('keep')}>Keep<//>
      <${Button} size="sm" disabled=${none || busy} data-act="remove" onClick=${run('remove')}>Remove<//>
    </footer>
  </div>`;
}

/** Light dismiss of the manual popover: a press outside it (not on a header's filter button, which opens another). */
function useOutside(panelSelector, onOutside) {
  useEffect(() => {
    const down = (event) => {
      const panel = document.querySelector(panelSelector);
      if (!panel || panel.contains(event.target)) return;
      if (event.target.closest && event.target.closest('.ui-popover:not(.cf-pop), .ui-menu')) return;   // a picker's own list
      onOutside(event);
    };
    window.addEventListener('pointerdown', down, true);
    return () => window.removeEventListener('pointerdown', down, true);
  }, []);
}

function FilterPopover({ tableId }) {
  const filter = usePicks((s) => s.filter);
  const closeAll = () => picks.set({ filter: null });
  useOutside('.cf-pop', (event) => { if (!event.target.closest('.cd-head-filter')) closeAll(); });
  // Escape closes it wherever the keyboard is (it may not have reached the popover yet), and goes no further
  useLayoutEffect(() => {
    if (!filter) return undefined;
    const key = (event) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      event.preventDefault();
      event.stopPropagation();
      closeAll();
    };
    window.addEventListener('keydown', key, true);
    return () => window.removeEventListener('keydown', key, true);
  }, [filter]);
  if (!filter) return null;
  return html`<${ColumnFilter} key=${`${filter.col}:${tableId}`} tableId=${tableId} col=${filter.col} anchor=${filter.anchor} onClose=${closeAll} />`;
}

// ---- picked bars of a header chart -------------------------------------------------------------------------------

function BarsMark({ tableId, grid }) {
  const bars = usePicks((s) => s.bars);
  const peek = useData((s) => s.peek);
  const columns = useColumns(tableId, peek);
  const panel = useRef(null);
  const [busy, setBusy] = useState(false);
  useLayoutEffect(() => {
    const el = panel.current;
    if (!el || !bars) return undefined;
    if (!el.matches(':popover-open')) el.showPopover();
    const place = () => { if (bars.anchor && bars.anchor.isConnected) placeNear(el, bars.anchor.getBoundingClientRect(), 'bottom-start', 2); };
    place();
    window.addEventListener('resize', place);
    window.addEventListener('scroll', place, true);
    return () => { window.removeEventListener('resize', place); window.removeEventListener('scroll', place, true); };
  }, [bars]);
  // Escape lets go of the picked bars wherever the keyboard is (agent page), after a dialog, a menu or another popover
  // that is open has closed itself, and goes no further
  const shown = !!bars;
  useLayoutEffect(() => {
    if (!shown) return undefined;
    const key = (event) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      if (document.querySelector('dialog[open], .ui-popover:popover-open:not(.cf-mark)')) return;   // menus are popovers too
      event.preventDefault();
      event.stopPropagation();
      if (grid.current) grid.current.clearPicks();
      else picks.set({ bars: null });
    };
    window.addEventListener('keydown', key, true);
    return () => window.removeEventListener('keydown', key, true);
  }, [shown]);
  if (!bars) return null;
  const column = (columns || []).find((item) => item.name === bars.col);
  const rows = bars.picked.reduce((sum, i) => sum + ((bars.items[i] || {}).n || 0), 0);
  const clear = () => { if (grid.current) grid.current.clearPicks(); else picks.set({ bars: null }); };
  const run = (mode) => () => {   // a preview filter chip: nothing in the pipeline changes
    const where = column ? barsPiece(bars.col, column.family, bars.items, bars.picked) : null;
    if (!where || busy) return;
    addPreviewFilter(tableId, where, mode, columns);
    clear();
  };
  return html`<div ref=${panel} popover="manual" class="ui-popover cf-mark" role="group" aria-label=${`Picked bars of ${bars.col}`}
      onKeyDown=${(event) => { if (event.key === 'Escape') { event.stopPropagation(); clear(); } }}>
    <span class="cf-mark-n">${formatCount(rows)}</span>
    <${Button} size="sm" variant="primary" busy=${busy} data-act="keep" onClick=${run('keep')}>Keep<//>
    <${Button} size="sm" disabled=${busy} data-act="remove" onClick=${run('remove')}>Remove<//>
    <${IconButton} size="sm" icon="close" label="Clear selection" data-act="unpick" onClick=${clear} />
  </div>`;
}

export function FilterLayer({ tableId, grid }) {
  const column = useData((s) => s.column);
  useShortcut('alt+down', () => openColumnFilter(column), { label: 'Column filter', group: 'Data', whileTyping: false, when: () => !!column });
  return html`<${FilterPopover} tableId=${tableId} /><${BarsMark} tableId=${tableId} grid=${grid} />`;
}

// ---- picked cells -------------------------------------------------------------------------------------------------

export function CellsBar({ tableId, grid }) {
  const cells = usePicks((s) => s.cells);
  const peek = useData((s) => s.peek);
  const columns = useColumns(tableId, peek);
  const [busy, setBusy] = useState(false);
  if (cells.quiet || !cells.list.length) return null;
  const n = cells.list.length;
  const said = n >= LIMITS.PICK_CELLS && cells.spanned > n ? cutNote('PICK_CELLS', n, cells.spanned, 'cells')
    : cells.spanned > n ? `${formatCount(n)} of ${formatCount(cells.spanned)} cells` : `${formatCount(n)} ${n === 1 ? 'cell' : 'cells'}`;
  const clear = () => { if (grid.current) grid.current.clearPicks(); else resetPicks(); };
  const run = (mode) => async () => {
    if (busy) return;
    setBusy(true);
    try {
      await keepCells(tableId, cells.list, mode, columns);   // a preview filter chip: nothing in the pipeline changes
      clear();
    } catch { /* the store has shown why */ }
    setBusy(false);
  };
  return html`<div class="dt-picks" role="group" aria-label="Picked cells">
    <span class="dt-picks-n">${said}</span>
    <${Button} size="sm" busy=${busy} data-act="keep" onClick=${run('keep')}>Keep<//>
    <${Button} size="sm" disabled=${busy} data-act="remove" onClick=${run('remove')}>Remove<//>
    <${IconButton} size="sm" icon="close" label="Clear selection" data-act="unpick" onClick=${clear} />
  </div>`;
}
