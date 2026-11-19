// The Column tab of the right panel (SPEC 12.2). Owner: builder "panel".
//
//   <ColumnTab tableId />     rendered with key = tableId inside .dv-panel-body; the column is state.column
//
// For the selected column, from the profile of the rows on screen (viewArgs): its type with a change control
// (picking another type opens the set_types form for the column, which says what would be lost), how much
// of it is filled, how many different values it has, lowest / highest / typical, and
//   the histogram (numbers and dates): drag across the bars, or press Enter on one, to pick that range;
//   the value list with counts and bars, searchable: click a value (or Enter, or its box) to tick it,
//   double-click or F2 = rename it everywhere (a map_values step); several ticked values can be merged
//   ("Merge into…", one map_values step).
// What is picked is kept or removed by a preview filter chip (Keep / Remove; SPEC 37, preview-filters.js): it narrows
// only the rows of the table below, nothing in the pipeline changes. Renames and merges are offered at the end of the
// path only.

import { html, cx, useMemo, useRef, useState } from '../../lib.js';
import { familyName, formatCount, formatDate, formatNumber, formatPercent, formatValue, plural } from '../../format.js';
import { Button, Checkbox, EmptyState, ErrorBox, ProgressLine, Select, TextField, TypeGlyph } from '../../ui/index.js';
import { openStepForm, useData, viewArgs } from './state.js';
import { displayText } from '../../grid.js';
import { useColumns, useProfile, useValues } from './queries.js';
import { addStep } from './actions.js';
import { addPreviewFilter, removeColumnFilters } from './preview-filters.js';
import { useDebounced } from './step-form.js';
import { familyGroup, isBlank, rangeFilter, TYPE_FAMILIES, valuesFilter } from './panel-logic.js';
import { castFor } from './locale-fields.js';

const TYPES = TYPE_FAMILIES.map((value) => ({ value, label: familyName(value) }));
const same = (a, b) => (isBlank(a) && isBlank(b)) || a === b;
const mapKey = (value) => (isBlank(value) ? '' : String(value));

/** A value of a summary's "% of rows where" column, as the rows show it: 0.0592 reads 5.9%. */
export const shareText = (value) => displayText(Number(value), 'decimal', false, 'percent');

function Stats({ info, rows, percent }) {
  const group = familyGroup(info.family);
  const filled = rows ? (rows - info.blank) / rows : null;
  const number = (value) => (percent ? shareText(value) : formatNumber(value, { compact: false }));
  const facts = [
    ['Non-null', filled === null ? '' : `${formatPercent(filled)}${info.blank ? ` (${formatCount(info.blank)} null)` : ''}`],
    ['Distinct', `${formatCount(info.distinct)}${info.unique ? ' (all)' : ''}`],
  ];
  if (group === 'number' && info.min !== undefined && info.min !== null) {
    facts.push(['Min', number(info.min)], ['Max', number(info.max)], ['Median', number(info.median)], ['Mean', number(info.mean)]);
  }
  if (group === 'date' && info.min) {
    facts.push(['Min', formatDate(info.min)], ['Max', formatDate(info.max)]);
    if (info.span_days !== undefined && info.span_days !== null) facts.push(['Covers', plural(info.span_days + 1, 'day')]);
  }
  if (group === 'text' && info.max_len) {
    facts.push(['Length', info.min_len === info.max_len ? plural(info.max_len, 'character') : `${formatCount(info.min_len)} to ${plural(info.max_len, 'character')}`]);
  }
  return html`<dl class="dp-stats">${facts.map(([label, value]) => html`<div key=${label}><dt>${label}</dt><dd title=${value}>${value}</dd></div>`)}</dl>`;
}

function Histogram({ tableId, column, bins, family, percent }) {
  const box = useRef(null);
  const [drag, setDrag] = useState(null);
  const [range, setRange] = useState(null);   // the picked bars {from, to}, kept or removed by a preview filter chip
  const [busy, setBusy] = useState(false);
  const most = Math.max(1, ...bins.map((bin) => bin.n));
  const edge = (value) => (familyGroup(family) === 'date' ? formatDate(value) : percent ? shareText(value) : formatNumber(value, { compact: false }));
  const indexAt = (event) => {
    const rect = box.current.getBoundingClientRect();
    return Math.max(0, Math.min(bins.length - 1, Math.floor(((event.clientX - rect.left) / rect.width) * bins.length)));
  };
  const pick = (from, to) => setRange({ from: Math.min(from, to), to: Math.max(from, to) });
  const record = (mode) => async () => {
    if (!range || busy) return;
    setBusy(true);
    try {
      addPreviewFilter(tableId, rangeFilter(column, bins, range.from, range.to, family).filter, mode, [{ name: column, family }]);
      setRange(null);
    } catch { /* the store has shown why */ }
    setBusy(false);
  };
  const down = (event) => {
    if (event.button !== 0) return;
    box.current.setPointerCapture(event.pointerId);
    const i = indexAt(event);
    setDrag({ from: i, to: i });
  };
  const move = (event) => { if (drag) setDrag({ ...drag, to: indexAt(event) }); };
  const up = () => {
    if (!drag) return;
    pick(drag.from, drag.to);
    setDrag(null);
  };
  const shown = drag || range;
  const low = shown ? Math.min(shown.from, shown.to) : -1;
  const high = shown ? Math.max(shown.from, shown.to) : -1;
  const rows = range ? bins.slice(range.from, range.to + 1).reduce((sum, bin) => sum + bin.n, 0) : 0;
  return html`<div class="dp-hist-box">
    <div ref=${box} class=${cx('dp-hist', drag && 'is-picking')} role="group" aria-label=${`${column} distribution`}
        onPointerDown=${down} onPointerMove=${move} onPointerUp=${up} onPointerCancel=${() => setDrag(null)}>
      ${bins.map((bin, i) => html`<button type="button" key=${i} class=${cx('dp-hist-bar', i >= low && i <= high && 'is-picked')}
          aria-label=${`${edge(bin.lo)} to ${edge(bin.hi)}: ${plural(bin.n, 'row')}`} data-tip=${`${edge(bin.lo)} to ${edge(bin.hi)}: ${plural(bin.n, 'row')}`}
          onClick=${(event) => { if (event.detail === 0) pick(i, i); }}>
        <span style=${{ height: `${bin.n ? Math.max(2, (bin.n / most) * 100) : 0}%` }}></span>
      </button>`)}
    </div>
    <div class="dp-hist-axis"><span>${edge(bins[0].lo)}</span><span>${edge(bins[bins.length - 1].hi)}</span></div>
    ${range && html`<div class="dp-values-bar dp-hist-mark" role="group" aria-label="The picked bars">
      <span>${formatCount(rows)}</span>
      <${Button} size="sm" busy=${busy} data-act="keep" onClick=${record('keep')}>Keep<//>
      <${Button} size="sm" disabled=${busy} data-act="remove" onClick=${record('remove')}>Remove<//>
      <${Button} size="sm" variant="ghost" data-act="unpick" onClick=${() => setRange(null)}>Clear<//>
    </div>`}
  </div>`;
}

function Values({ tableId, column, family, percent, args, own, canChange }) {
  const [find, setFind] = useState('');
  const settled = useDebounced(find).trim();
  const [picked, setPicked] = useState([]);
  const [renaming, setRenaming] = useState(null);
  const [merging, setMerging] = useState(null);
  const found = useValues(tableId, column, { filter: own ? null : args.filter, q: args.q, at: args.at, find: settled || null, limit: 200 });
  const data = found.data;
  const rows = data ? data.values.map((entry) => ({ value: isBlank(entry.value) ? null : entry.value, n: entry.n })) : [];
  if (data && data.blank && !settled && !rows.some((row) => row.value === null)) rows.push({ value: null, n: data.blank });
  const most = Math.max(1, ...rows.map((row) => row.n));
  const shown = own && own.op === 'in' ? own.value : [];
  const isPicked = (value) => picked.some((other) => same(other, value));
  const text = (value) => (value === null ? 'blank' : percent ? shareText(value) : formatValue(value, family));

  const tick = (value, on = !isPicked(value)) => {
    setMerging(null);
    setPicked(on ? [...picked, value] : picked.filter((other) => !same(other, value)));
  };
  // the ticked values as one In list, kept or removed by a preview filter chip (only the table below changes)
  const record = (mode) => { addPreviewFilter(tableId, valuesFilter(column, picked, false).filter, mode, [{ name: column, family }]); setPicked([]); };
  const click = (event, value) => {
    if (event.detail > 1) return;   // the second click of a double click renames
    tick(value);
  };
  const change = async (map) => {
    await addStep(tableId, 'map_values', { col: column, map });
    if (own) removeColumnFilters(tableId, column);   // the values it lists are renamed
  };
  const rename = (value, to) => {
    setRenaming(null);
    if (to === '' || to === mapKey(value)) return;
    change({ [mapKey(value)]: to });
  };
  const merge = () => {
    const into = merging;
    const map = Object.fromEntries(picked.filter((value) => mapKey(value) !== into).map((value) => [mapKey(value), into]));
    if (into === '' || !Object.keys(map).length) return;
    setMerging(null);
    setPicked([]);
    change(map);
  };
  const startMerge = () => {
    const commonest = rows.filter((row) => isPicked(row.value) && row.value !== null).sort((a, b) => b.n - a.n)[0];
    setMerging(commonest ? String(commonest.value) : '');
  };

  return html`<div class="dp-values-box">
    <div class="dp-values-head">
      ${data && html`<span class="dp-heading">${data.distinct > rows.length && !settled ? `top ${formatCount(data.values.length)} of ${formatCount(data.distinct)}` : plural(rows.length, 'value')}</span>`}
    </div>
    <${TextField} size="sm" icon="search" clearable value=${find} onChange=${setFind} label="Search the values" placeholder="Search" />
    ${picked.length > 0 && html`<div class="dp-values-bar" role="group" aria-label="The ticked values">
      ${merging === null ? html`
        <span>${picked.length} ticked</span>
        <${Button} size="sm" data-act="keep" onClick=${() => record('keep')}>Keep<//>
        <${Button} size="sm" data-act="remove" onClick=${() => record('remove')}>Remove<//>
        ${canChange && picked.length > 1 && html`<${Button} size="sm" variant="primary" onClick=${startMerge}>Merge into…<//>`}
        <${Button} size="sm" variant="ghost" onClick=${() => setPicked([])}>Clear<//>`
      : html`
        <span>Into</span>
        <${TextField} size="sm" autoFocus selectOnFocus value=${merging} onChange=${setMerging} onKeyDown=${(event) => { if (event.key === 'Enter') { event.preventDefault(); merge(); } else if (event.key === 'Escape') { event.stopPropagation(); setMerging(null); } }}
          label="New value" />
        <${Button} size="sm" variant="primary" disabled=${merging === ''} onClick=${merge}>Merge<//>
        <${Button} size="sm" variant="ghost" onClick=${() => setMerging(null)}>Cancel<//>`}
    </div>`}
    <div class="dp-values-wrap">
      <${ProgressLine} active=${found.loading} />
      <ul class=${cx('dp-values', found.stale && 'is-stale')} aria-label=${`Values of ${column}`}>
        ${rows.map((row) => {
          const label = text(row.value);
          const active = shown.some((value) => same(value, row.value));
          return html`<li key=${mapKey(row.value)} class=${cx('dp-value', active && 'is-shown')}>
            <${Checkbox} checked=${isPicked(row.value)} aria-label=${`Tick ${label}`}
              onChange=${(on) => tick(row.value, on)} />
            ${renaming !== null && same(renaming, row.value)
              ? html`<${TextField} size="sm" autoFocus selectOnFocus value=${mapKey(row.value)} label=${`New name for ${label}`}
                  onCommit=${(to) => rename(row.value, to.trim())} onCancel=${() => setRenaming(null)} />`
              : html`<button type="button" class="dp-value-main" aria-pressed=${isPicked(row.value) ? 'true' : 'false'}
                    title=${label}
                    onClick=${(event) => click(event, row.value)} onDblClick=${() => { if (canChange) setRenaming(row.value === null ? '' : row.value); }}
                    onKeyDown=${(event) => {
                      if (event.key === 'F2' && canChange) { event.preventDefault(); setRenaming(row.value === null ? '' : row.value); }
                    }}>
                  <span class="dp-value-bar" style=${{ width: `${(row.n / most) * 100}%` }}></span>
                  <span class=${cx('dp-value-text', row.value === null && 'dp-blank')}>${label}</span>
                  <span class="dp-value-n">${formatCount(row.n)}</span>
                </button>`}
          </li>`;
        })}
      </ul>
      ${data && !rows.length && html`<div class="dp-quiet">${settled ? 'No match' : 'No values'}</div>`}
      ${found.error && !data && html`<${ErrorBox} compact error=${found.error} />`}
    </div>
  </div>`;
}

export function ColumnTab({ tableId }) {
  const column = useData((s) => s.column);
  const viewFilter = useData((s) => s.viewFilter);
  const search = useData((s) => s.search);
  const peek = useData((s) => s.peek);
  const args = useMemo(() => viewArgs({ viewFilter, search, peek }), [viewFilter, search, peek]);
  const profile = useProfile(tableId, args.filter, args);
  const shown = (useColumns(tableId, peek) || []).find((entry) => entry.name === column);
  if (!column) return html`<${EmptyState} compact icon="columns" title="No column selected" />`;
  const data = profile.data;
  const info = data ? data.columns.find((entry) => entry.name === column) : null;
  if (!info) {
    if (profile.error) return html`<div class="dp-col"><${ErrorBox} compact error=${profile.error} /></div>`;
    return data && !profile.stale
      ? html`<${EmptyState} compact icon="columns" title=${`No column ${column} here`} />`
      : html`<div class="dp-col"><${ProgressLine} active=${true} /></div>`;
  }
  // The view filter made by the value list of this very column: the list stays whole and marks what is shown.
  const filter = args.filter;
  const own = filter && filter.col === column && (filter.op === 'in' || filter.op === 'not_in') && Array.isArray(filter.value) ? filter : null;
  const narrowed = data.rows !== data.total;
  const changeType = (to) => {
    if (to !== info.family) openStepForm({ op: 'set_types', params: { columns: { [column]: castFor(tableId, column, to) } } });
  };
  // A summary's "% of rows where" column reads here as it does in the rows.
  const percent = !!shown && shown.format === 'percent';
  return html`<div class=${cx('dp-col', profile.stale && 'is-stale')}>
    <${ProgressLine} active=${profile.loading} />
    <div class="dp-col-head"><${TypeGlyph} family=${info.family} /><h2 title=${column}>${column}</h2></div>
    <div class="dp-col-type">
      <${Select} size="sm" options=${TYPES} value=${info.family} placeholder=${familyName(info.family)} onChange=${changeType} disabled=${!!peek}
        label="Type of this column" />
    </div>
    ${narrowed && html`<div class="dp-quiet">In ${formatCount(data.rows)} of ${plural(data.total, 'row')}</div>`}
    <${Stats} info=${info} rows=${data.rows} percent=${percent} />
    ${info.hist && info.hist.length > 1 && html`<${Histogram} key=${column} tableId=${tableId} column=${column} bins=${info.hist} family=${info.family} percent=${percent} />`}
    <${Values} key=${column} tableId=${tableId} column=${column} family=${info.family} percent=${percent} args=${args} own=${own}
      canChange=${!peek && familyGroup(info.family) === 'text'} />
  </div>`;
}
