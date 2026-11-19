// The chart renderer's public surface (SPEC 9 and 11.7).
//
//   <Chart spec data mode view onPick fmt fmtDelta height label />
//     Draws any chart spec + data. mode 'screen' follows the app theme and is interactive; mode
//     'slide' is the slide form, always light. view 'table' swaps the picture for its table twin.
//     The `number` and `table` types are plain HTML; everything else is ECharts. height is px
//     (default: what the chart needs, see preferredHeight); the width is the width of its box.
//     onPick(pick, event) receives the clicked mark's raw key and ready-made filter.
//   renderPng(spec, data, {width, height})   the slide form as a PNG data URL, for decks and exports.
//   specToOption / EChart / ChartTable / NumberTiles / readTokens ...   the parts, for callers that
//     need only one of them.

import { html, useEffect, useMemo, useRef, useState } from '../lib.js';
import { EChart } from './echart.js';
import { isEmpty, preferredHeight, specToOption } from './render.js';
import { ChartTable, NumberTiles } from './table.js';
import { SLIDE, readTokens, watchTheme } from './tokens.js';

export { EChart } from './echart.js';
export { renderPng } from './png.js';
export { CHART_TYPES, HTML_TYPES, SLOT, THIN, formatters, isEmpty, preferredHeight, specToOption } from './render.js';
export { ChartTable, NumberTiles, tableModel } from './table.js';
export { PLAIN_TYPES, exact, gridOf } from './plain.js';
export { LIGHT, SLIDE, readTokens } from './tokens.js';

/** The chart tokens of the current theme; a new object whenever the theme changes. */
export function useChartTokens() {
  const [tokens, setTokens] = useState(readTokens);
  useEffect(() => watchTheme(() => setTokens(readTokens())), []);
  return tokens;
}

/** The width of an element in steps of 16 px, so dragging a splitter does not rebuild the chart per pixel. */
function useWidth(ref) {
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const watcher = new ResizeObserver(([entry]) => setWidth(Math.max(48, Math.floor(entry.contentRect.width / 16) * 16)));
    watcher.observe(ref.current);
    return () => watcher.disconnect();
  }, []);
  return width;
}

export function Chart({ spec, data, mode = 'screen', view = 'chart', onPick, fmt, fmtDelta, height, label, class: className }) {
  const box = useRef(null);
  const width = useWidth(box);
  const theme = useChartTokens();
  const tokens = mode === 'slide' ? SLIDE : theme;
  const tall = height ?? preferredHeight(spec, data, mode);
  const html5 = view === 'table' || spec.type === 'table' || spec.type === 'number';
  const empty = isEmpty(spec, data);
  const option = useMemo(
    () => (html5 || empty || !width ? null : specToOption(spec, data, tokens, mode, { fmt, fmtDelta, width, height: tall, pickable: Boolean(onPick) })),
    [spec, data, tokens, mode, fmt, fmtDelta, width, tall, html5, empty, Boolean(onPick)],
  );
  const name = label ?? ([spec.title, spec.subtitle].filter(Boolean).join('. ') || 'Chart');
  const classes = ['cd-chart', mode === 'slide' && 'cd-chart-slide', className].filter(Boolean).join(' ');
  // drawn as HTML (nothing to draw, number tiles, a table): it is there once it is rendered ("chartdrawn", echart.js)
  const plain = empty || spec.type === 'number' || html5;
  useEffect(() => {
    if (plain && box.current) box.current.dispatchEvent(new CustomEvent('chartdrawn', { bubbles: true }));
  }, [plain, spec, data, view]);

  if (empty) return html`<div class=${classes} ref=${box}><p class="cd-chart-empty">Nothing to draw</p></div>`;
  if (spec.type === 'number' && view !== 'table') return html`<div class=${classes} ref=${box}><${NumberTiles} data=${data} mode=${mode} /></div>`;
  if (html5) return html`<div class=${classes} ref=${box}><${ChartTable} spec=${spec} data=${data} fmt=${fmt} fmtDelta=${fmtDelta} label=${name} /></div>`;
  return html`
    <div class=${classes} ref=${box} style=${{ height: `${tall}px` }}>
      ${option && html`<${EChart} option=${option} onPick=${onPick} nearest=${spec.type === 'scatter'} label=${name} />`}
    </div>`;
}
