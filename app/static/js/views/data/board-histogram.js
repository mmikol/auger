// The Histogram display board: how one column is spread (POST C/nodes/{id}/histogram at the board's step).
//
// Spec (SPEC 16.2): {col, bins, top, grain, how}. Numbers and dates are drawn as bands standing side by side
// (how many bands, or days / weeks / months ...; under a band stands where it starts, its full range is in
// its tip), anything else - and numbers or dates with "Each value" - as
// one bar per value, the most common first. A click selects a bar, further clicks add to it, Shift+click takes every
// bar from the one clicked last, a drag takes every bar it crosses; Keep / Remove put a filter board right below. Two or more values of a text column
// can be merged into one: a change-values board right below.
//
// Selectors: .bd-hist[data-ready], .bh-bar[data-label] (.is-picked), .bh-n, .bd-mark [data-act=keep|remove|
// merge|unpick], .bh-merge input.

import { html, cx, useEffect, useMemo, useRef, useState } from '../../lib.js';
import { formatCount, formatNumber } from '../../format.js';
import { Button, Checkbox, Combobox, NumberField, ProgressLine, Select, TextField } from '../../ui/index.js';
import { useColumns } from './queries.js';
import { LIMITS } from '../../limits.js';
import { stepBelow } from './actions.js';
import { registerBoard } from './boards.js';
import { barsFilter, histBars, mergeMap, mergeable } from './board-logic.js';
import { BoardNote, Mark, columnChoices, isDate, isNumber, useBoardRead, usePicked, useSpec } from './board-parts.js';
import { histRanges, rangePiece } from './filter-logic.js';

const GRAINS = [
  { value: null, label: 'Auto' }, { value: 'day', label: 'Day' }, { value: 'week', label: 'Week' }, { value: 'month', label: 'Month' },
  { value: 'quarter', label: 'Quarter' }, { value: 'year', label: 'Year' },
];
const fill = (spec) => ({ col: spec.col || null, bins: spec.bins || LIMITS.HIST_BINS, top: spec.top || LIMITS.HIST_BINS, grain: spec.grain || null, how: spec.how === 'values' ? 'values' : null });

function request(spec, column) {
  if (!spec.col || !column) return null;
  const banded = (isNumber(column) || isDate(column)) && spec.how !== 'values';
  if (!banded) return { col: spec.col, how: 'values', top: spec.top };
  return isDate(column) ? { col: spec.col, ...(spec.grain ? { grain: spec.grain } : {}) } : { col: spec.col, bins: spec.bins };
}

/** The Filter of the picked bars. Bars of dates are ranges, the first day of a period up to the next one (neighbouring
 *  bars make one range), so that the Filter form shows the node; the rest as board-logic.js barsFilter says. */
function pickedFilter(data, chosen) {
  if (!data || data.kind !== 'dates') return barsFilter(data, chosen);
  const index = chosen.filter((bar) => !bar.blank).map((bar) => data.bars.findIndex((other) => other.label === bar.label)).filter((i) => i >= 0);
  return rangePiece(data.col, { how: 'range', ranges: histRanges(data, index), nulls: chosen.some((bar) => bar.blank) ? 'null' : null });
}

function Bars({ data, bars, picked, onPick }) {
  const drag = useRef(null);
  const dragged = useRef(false);   // the press ended a drag: the click that follows it selects nothing more
  const anchor = useRef(null);     // the bar clicked last: Shift+click picks every bar from it (agent filters)
  const most = Math.max(1, ...bars.map((bar) => bar.n));
  const standing = data.kind !== 'values';
  useEffect(() => {
    const end = () => { drag.current = null; };
    window.addEventListener('pointerup', end);
    return () => window.removeEventListener('pointerup', end);
  }, []);
  const range = (from, to) => bars.slice(Math.min(from, to), Math.max(from, to) + 1).map((bar) => bar.label);
  const down = (i) => (event) => {
    if (event.button !== 0) return;
    drag.current = { from: i, base: picked };
    dragged.current = false;
  };
  const enter = (i) => () => {
    const now = drag.current;
    if (!now || (now.from === i && !dragged.current)) return;
    dragged.current = true;
    onPick([...new Set([...now.base, ...range(now.from, i)])]);
  };
  const click = (bar, i) => (event) => {
    if (dragged.current) {
      dragged.current = false;
      return;
    }
    if (event.shiftKey && anchor.current !== null && bars[anchor.current]) {
      onPick([...new Set([...picked, ...range(anchor.current, i)])]);
      return;
    }
    anchor.current = i;
    onPick(picked.includes(bar.label) ? picked.filter((label) => label !== bar.label) : [...picked, bar.label]);
  };
  return html`<div class=${cx('bh-bars', standing ? 'bh-standing' : 'bh-lying')} role="group" aria-label="Bars">
    ${bars.map((bar, i) => html`<button type="button" key=${bar.label} class=${cx('bh-bar', picked.includes(bar.label) && 'is-picked', bar.blank && 'is-blank')}
        data-label=${bar.label} aria-pressed=${picked.includes(bar.label) ? 'true' : 'false'} title=${`${bar.label}: ${formatCount(bar.n)}`}
        onPointerDown=${down(i)} onPointerEnter=${enter(i)} onClick=${click(bar, i)}>
      <span class="bh-label">${data.kind === 'bands' && typeof bar.lo === 'number' ? formatNumber(bar.lo) : bar.label}</span>
      <span class="bh-track"><span class="bh-fill" style=${standing ? { height: `${(bar.n / most) * 100}%` } : { width: `${(bar.n / most) * 100}%` }}></span></span>
      <span class="bh-n">${formatCount(bar.n)}</span>
    </button>`)}
  </div>`;
}

function HistogramBody({ caseId, tableId, stepId, at, flow, spec: saved, height, onChange, onKeep, onRemove }) {
  const columns = useColumns(tableId, at);
  const [spec, change] = useSpec(saved, onChange, fill);
  const column = (columns || []).find((item) => item.name === spec.col) || null;
  const body = useMemo(() => request(spec, column), [spec, column]);
  const read = useBoardRead('histogram', { caseId, tableId, flow, at }, 'histogram', body);
  const data = body && read.data && read.data.col === spec.col ? read.data : null;
  const bars = useMemo(() => histBars(data), [data]);
  const { picked, setPicked, clear } = usePicked(JSON.stringify(body));
  const [into, setInto] = useState(null);
  const chosen = bars.filter((bar) => picked.includes(bar.label));
  const rows = chosen.reduce((sum, bar) => sum + bar.n, 0);
  const canMerge = mergeable(data, chosen);
  useEffect(() => { if (!canMerge) setInto(null); }, [canMerge]);

  const banded = (isNumber(column) || isDate(column)) && spec.how !== 'values';
  const merge = async (event) => {
    event.preventDefault();
    if (!into || !into.trim()) return;
    await stepBelow(tableId, stepId, 'map_values', { col: spec.col, map: mergeMap(chosen, into.trim()) });
    clear();
  };
  const label = chosen.length === 1 ? chosen[0].label : `${formatCount(chosen.length)} bars`;

  return html`<section class="bd bd-hist" aria-label="Histogram" data-ready=${data && !read.loading ? 'true' : 'false'} style=${{ height: `${height}px` }}>
    <${ProgressLine} active=${read.loading} onCancel=${read.cancel} />
    <header class="bd-bar">
      <${Combobox} size="sm" class="bd-col" label="Column" placeholder="Column" options=${columnChoices(columns)} value=${spec.col}
        onChange=${(col) => change({ col: col || null })} />
      ${banded && isNumber(column) && html`<label class="bd-opt"><span>Bands</span>
        <${NumberField} size="sm" label="Bands" min=${2} max=${LIMITS.HIST_BINS_MAX} value=${spec.bins} onChange=${(bins) => change({ bins: bins || LIMITS.HIST_BINS })} /></label>`}
      ${banded && isDate(column) && html`<label class="bd-opt"><span>By</span>
        <${Select} size="sm" label="Dates by" options=${GRAINS} value=${spec.grain} onChange=${(grain) => change({ grain })} /></label>`}
      ${column && !banded && html`<label class="bd-opt"><span>Top</span>
        <${NumberField} size="sm" label="Top" min=${1} max=${LIMITS.CHART_TOP_MAX} value=${spec.top} onChange=${(top) => change({ top: top || LIMITS.HIST_BINS })} /></label>`}
      ${(isNumber(column) || isDate(column)) && html`<${Checkbox} checked=${spec.how === 'values'} onChange=${(on) => change({ how: on ? 'values' : null })}>Each value<//>`}
      ${data && html`<span class="bd-count">${formatCount(data.n + data.blank)} rows</span>`}
    </header>
    <div class=${cx('bd-stage', read.loading && 'is-stale')}>
      ${read.error ? html`<${BoardNote} error=${read.error} />`
        : !spec.col ? html`<${BoardNote}>Pick a column<//>`
        : data ? html`<${Bars} data=${data} bars=${bars} picked=${picked} onPick=${setPicked} />` : null}
    </div>
    ${chosen.length > 0 && html`<${Mark} label=${`${label} · ${formatCount(rows)} rows`} onClear=${clear}
        onKeep=${() => onKeep(pickedFilter(data, chosen), label)} onRemove=${() => onRemove(pickedFilter(data, chosen), label)}>
      ${canMerge && into === null && html`<${Button} size="sm" data-act="merge" onClick=${() => setInto(String(chosen[0].key))}>Merge<//>`}
      ${canMerge && into !== null && html`<form class="bh-merge" onSubmit=${merge}>
        <${TextField} size="sm" label="Merge into" placeholder="Merge into" value=${into} onChange=${setInto} />
        <${Button} size="sm" type="submit" variant="primary" data-act="merge-apply">Merge<//>
      </form>`}
    <//>`}
  </section>`;
}

registerBoard('histogram', {
  label: 'Histogram',
  icon: 'chart-hist',
  height: 260,
  minHeight: 160,
  start: ({ columns, names }) => ({ col: names.find((name) => columns.some((column) => column.name === name)) || null }),
  summary: (params) => (params.spec && params.spec.col) || '',
  Body: HistogramBody,
});
