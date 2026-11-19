// <EChart option onPick nearest label /> - one Apache ECharts instance in a Preact component.
//
// Contract
//   option   an option from specToOption(); a new object redraws it whole (setOption notMerge),
//            which is also how a chart is re-themed.
//   onPick   (pick, event) => void, called with the `pick` of the mark, axis label or band that was
//            clicked (or chosen with Enter) and the DOM event, so the caller can read alt/ctrl/meta.
//   nearest  true for scatter: hovering or clicking anywhere in the plot takes the closest point.
//   label    the accessible name of the chart.
// The chart is created when it first scrolls into view (useCoarsePointer widens the target of thin
// marks), follows the size of its box and is disposed on unmount. Each time a drawing is finished (its
// animation over) the host sends a bubbling DOM event "chartdrawn". With the keyboard: Tab to the
// chart, arrow keys step through the marks showing the same tooltip as hover, Home / End jump,
// Enter or Space picks, Escape hides. Each readout is also spoken through an aria-live line.

import { html, useEffect, useRef, useState } from '../lib.js';

const list = (value) => (value == null ? [] : [].concat(value));

/** Every mark that has a tooltip, in reading order: along the data, then across the series. */
function marksOf(option) {
  const marks = [];
  list(option?.series).forEach((series, seriesIndex) => {
    list(series.data).forEach((item, dataIndex) => {
      if (item?.tip) marks.push({ seriesIndex, dataIndex, item });
    });
  });
  return marks.sort((a, b) => a.dataIndex - b.dataIndex || a.seriesIndex - b.seriesIndex);
}

const hasMarks = (option) => list(option?.series).some((series) => list(series.data).some((item) => item?.tip));

const tipText = (tip) => [tip.title, ...(tip.rows ?? []).map((r) => `${r.name} ${r.value}`), tip.note].filter(Boolean).join(', ');

/** The pick of the category band under a point of the plot, or null. */
function bandPick(chart, option, point) {
  if (!chart.containPixel('grid', point)) return null;
  const [x, y] = chart.convertFromPixel('grid', point);
  const xAxis = list(option.xAxis)[0], yAxis = list(option.yAxis)[0];
  const axis = xAxis?.type === 'category' ? xAxis : yAxis?.type === 'category' ? yAxis : null;
  return axis?.data?.[Math.round(axis === xAxis ? x : y)]?.pick ?? null;
}

/** The scatter mark closest to a point of the plot (in pixels), or null outside the plot. */
function nearestMark(chart, option, point) {
  if (!chart.containPixel('grid', point)) return null;
  const origin = chart.convertToPixel('grid', [0, 0]), unit = chart.convertToPixel('grid', [1, 1]);
  const [mx, my] = chart.convertFromPixel('grid', point);
  const sx = unit[0] - origin[0], sy = unit[1] - origin[1];
  let best = null, least = Infinity;
  list(option.series).forEach((series, seriesIndex) => {
    if (series.type !== 'scatter') return;
    list(series.data).forEach((item, dataIndex) => {
      const d = ((item.value[0] - mx) * sx) ** 2 + ((item.value[1] - my) * sy) ** 2;
      if (d < least) { least = d; best = { seriesIndex, dataIndex, item }; }
    });
  });
  return best;
}

export function EChart({ option, onPick, nearest = false, label = 'Chart', class: className }) {
  const host = useRef(null);
  const spoken = useRef(null);
  const now = useRef({});
  const [seen, setSeen] = useState(false);
  Object.assign(now.current, { option, onPick, nearest });
  const interactive = hasMarks(option);

  // Mount only when visible: a chart far down a page costs nothing until it is scrolled to.
  useEffect(() => {
    const watcher = new IntersectionObserver((entries) => {
      if (entries.some((entry) => entry.isIntersecting)) setSeen(true);
    });
    watcher.observe(host.current);
    return () => watcher.disconnect();
  }, []);

  useEffect(() => {
    if (!seen) return undefined;
    const state = now.current;
    const chart = globalThis.echarts.init(host.current, null, { renderer: 'canvas', useCoarsePointer: true });
    const zr = chart.getZr();
    state.chart = chart;
    state.at = null;

    // Point at one mark (or none): highlight it, show its tooltip, say it.
    state.show = (mark) => {
      const prev = state.at;
      if (prev && mark && prev.seriesIndex === mark.seriesIndex && prev.dataIndex === mark.dataIndex) return;
      if (prev) chart.dispatchAction({ type: 'downplay', seriesIndex: prev.seriesIndex, dataIndex: prev.dataIndex });
      state.at = mark;
      if (!mark) { chart.dispatchAction({ type: 'hideTip' }); return; }
      chart.dispatchAction({ type: 'highlight', seriesIndex: mark.seriesIndex, dataIndex: mark.dataIndex });
      chart.dispatchAction({ type: 'showTip', seriesIndex: mark.seriesIndex, dataIndex: mark.dataIndex });
      if (spoken.current) spoken.current.textContent = tipText(mark.item.tip);
    };

    // drawn (and done moving): said to whoever holds the chart, as a bubbling DOM event "chartdrawn"
    chart.on('finished', () => { if (host.current) host.current.dispatchEvent(new CustomEvent('chartdrawn', { bubbles: true })); });
    chart.on('click', (params) => {
      if (!state.onPick) return;
      const pick = params.componentType === 'series' ? params.data?.pick
        : params.targetType === 'axisLabel' ? list(state.option[params.componentType])[params.componentIndex]?.data?.[params.dataIndex]?.pick
          : null;
      if (pick) state.onPick(pick, params.event?.event);
    });
    zr.on('click', (event) => {
      if (!state.onPick || event.target) return; // a mark or a label was hit: handled just above
      const point = [event.offsetX, event.offsetY];
      const pick = state.nearest ? nearestMark(chart, state.option, point)?.item.pick : bandPick(chart, state.option, point);
      if (pick) state.onPick(pick, event.event);
    });
    zr.on('mousemove', (event) => {
      if (state.nearest) state.show(nearestMark(chart, state.option, [event.offsetX, event.offsetY]));
    });
    zr.on('globalout', () => { if (state.nearest) state.show(null); });

    const sizer = new ResizeObserver(() => chart.resize({ animation: { duration: 0 } }));
    sizer.observe(host.current);
    return () => {
      sizer.disconnect();
      chart.dispose();
      state.chart = null;
    };
  }, [seen]);

  useEffect(() => {
    const { chart } = now.current;
    if (!chart || !option) return;
    const still = globalThis.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    now.current.at = null;
    chart.setOption(still ? { ...option, animation: false } : option, { notMerge: true });
  }, [seen, option]);

  const onKeyDown = (event) => {
    const state = now.current;
    const marks = marksOf(state.option);
    if (!state.chart || !marks.length) return;
    const at = state.at ? marks.findIndex((m) => m.seriesIndex === state.at.seriesIndex && m.dataIndex === state.at.dataIndex) : -1;
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
    if (step) state.show(marks[at < 0 ? (step > 0 ? 0 : marks.length - 1) : (at + step + marks.length) % marks.length]);
    else if (event.key === 'Home') state.show(marks[0]);
    else if (event.key === 'End') state.show(marks[marks.length - 1]);
    else if ((event.key === 'Enter' || event.key === ' ') && at >= 0) { if (marks[at].item.pick) state.onPick?.(marks[at].item.pick, event); }
    else if (event.key === 'Escape' && at >= 0) { state.show(null); event.stopPropagation(); }
    else return;
    event.preventDefault();
  };
  const onFocus = (event) => {
    const state = now.current;
    if (state.chart && !state.at && event.currentTarget.matches(':focus-visible')) state.show(marksOf(state.option)[0] ?? null);
  };
  const onBlur = () => now.current.show?.(null);

  return html`
    <div class=${['cd-echart', className].filter(Boolean).join(' ')}>
      <div class="cd-echart-canvas" ref=${host}
        role=${interactive ? 'group' : 'img'} aria-roledescription="chart" aria-label=${label}
        tabindex=${interactive ? 0 : undefined} onKeyDown=${interactive ? onKeyDown : undefined}
        onFocus=${interactive ? onFocus : undefined} onBlur=${interactive ? onBlur : undefined}></div>
      ${interactive && html`<div class="cd-sr" aria-live="polite" ref=${spoken}></div>`}
    </div>`;
}
