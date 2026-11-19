// renderPng(spec, data, {width, height, fmt, fmtDelta, title}) -> Promise<string | null>
//
// Contract: the slide form of a chart as a PNG data URL, drawn fresh on its own off-screen ECharts
// instance - never a capture of the chart on screen, so no half-grown animation and no dark theme
// can leak into a deck. Always the light tokens on white, no animation, 3 device pixels per px,
// after the page's fonts are ready; the instance is disposed before the promise settles.
// The default size is the 5:3 slide slot (768 x 461; pass SLOT.half for the half-width slot).
// Resolves to null for the plain-HTML types (number, table) and when there is nothing to draw:
// those are laid out by the slide itself. title: true draws the title of a chart built by hand on top.

import { SLOT, specToOption } from './render.js';
import { SLIDE } from './tokens.js';

export async function renderPng(spec, data, { width = SLOT.width, height = SLOT.height, fmt, fmtDelta, title = false } = {}) {
  const option = specToOption(spec, data, SLIDE, 'slide', { width, height, fmt, fmtDelta, title });
  if (!option) return null;
  await document.fonts.ready;
  const chart = globalThis.echarts.init(document.createElement('div'), null, { renderer: 'canvas', width, height });
  try {
    chart.setOption({ ...option, animation: false }, { notMerge: true });
    return chart.getDataURL({ type: 'png', pixelRatio: 3, backgroundColor: '#ffffff' });
  } finally {
    chart.dispose();
  }
}
