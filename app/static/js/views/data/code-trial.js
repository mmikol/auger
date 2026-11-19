// The rows of a dry run in the table preview (the Map view's Cmd/Ctrl+Enter): preview.js shows <TrialRows /> in
// place of the table while code-store.js holds a trial for that table. Read only; Clear (or selecting another
// node, or a save) puts the table back.
//
//   <TrialRows trial lead? />    trial: {tableId, cellId, label, columns, rows: [[rid, ...]], total, seconds}; lead: what
//                                starts the head (the dock's Table | Code tabs, dock.js)
//
// Selectors: .dt-head .dt-at[data-at=run], .dt-size, .mt-time, [data-act=clear-run]; the grid as in the preview.

import { html, useEffect, useRef } from '../../lib.js';
import { createGrid } from '../../grid.js';
import { formatCount } from '../../format.js';
import { Button } from '../../ui/index.js';
import { clearTrial } from './code-store.js';

/** Rows sorted the way the grid asks, in this browser: the run already holds every row it shows. */
function sorted(rows, columns, sort) {
  if (!sort || !sort.length) return rows;
  const keys = sort.map(({ col, dir }) => ({ i: columns.findIndex((c) => c.name === col) + 1, sign: dir === 'desc' ? -1 : 1 })).filter((k) => k.i > 0);
  const cmp = (a, b) => {
    if (a === b) return 0;
    if (a === null || a === undefined) return 1;
    if (b === null || b === undefined) return -1;
    return a < b ? -1 : 1;
  };
  return [...rows].sort((a, b) => {
    for (const { i, sign } of keys) {
      const c = cmp(a[i], b[i]);
      if (c) return c * sign;
    }
    return 0;
  });
}

function TrialGrid({ trial }) {
  const host = useRef(null);
  useEffect(() => {
    const grid = createGrid(host.current, {
      columns: trial.columns, rowCount: trial.rows.length,
      fetchRows: ({ offset, limit, sort }) => {
        const rows = sorted(trial.rows, trial.columns, sort).slice(offset, offset + limit);
        return Promise.resolve({ rows, total: trial.rows.length, matched: trial.rows.length });
      },
      onSortChange: () => {},
    });
    return () => grid.destroy();
  }, [trial]);
  return html`<div ref=${host} class="dt-grid"></div>`;
}

export function TrialRows({ trial, lead = null }) {
  const shown = trial.rows.length;
  const size = shown < trial.total ? `${formatCount(shown)} of ${formatCount(trial.total)}` : formatCount(trial.total);
  return html`
    <div class="dt-head mt-head">
      ${lead}
      <span class="dt-at" data-at="run">Run · ${trial.label}</span>
      <span class="dt-size">${size} × ${formatCount(trial.columns.length)}</span>
      ${Number.isFinite(trial.seconds) && html`<span class="mt-time">${trial.seconds < 0.01 ? '<0.01' : trial.seconds.toFixed(2)} s</span>`}
      <div class="dt-tools-fill"></div>
      <span class="dt-readonly">Not saved</span>
      <${Button} size="sm" variant="ghost" data-act="clear-run" onClick=${clearTrial}>Clear<//>
    </div>
    <div class="dt-split"><div class="dt-body ui-pane-fill"><${TrialGrid} key=${trial.n} trial=${trial} /></div></div>
    <footer class="dv-footer" aria-label="Totals"><span><b>${formatCount(trial.total)}</b> ${trial.total === 1 ? 'row' : 'rows'}</span></footer>`;
}
