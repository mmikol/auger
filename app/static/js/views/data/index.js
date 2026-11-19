// The workspace of a case: the frame, and the wiring between its parts. Rendered by the shell as
// <DataView route caseId /> inside .app-view.
//
//   +- TablesPane -+- PathBar (the table's name, Map | Flow, tools, export, settings) -----+
//   |  list | map  +- the view (views.js): Flow = the graph of the table's   | Editor      |
//   |              |  pipeline (flow.js); Map = the same graph as Python     | (editor.js, |
//   |              |  cells, registered by its own module                    |  Flow only) |
//   |              +- the dock (dock.js): Table = the rows as they leave the selected node  |
//   |              |  (preview.js), Code = its code; always under the view ----------------+
//   + the open sheet (sheets.js), over everything
//
// This file owns: the selected table following the URL (and a default when the URL names none), the three
// dividers (kit panes: each size, and whether the tables are hidden, is kept in this browser; a double click on
// a divider puts it back), which view is showing (state.js view), the T key, and the default
// table of the case (the ui document's `starred`: the largest table, moved to a larger one that arrives).
// Files that could not be read are said once in a toast, with the full list one click away. Everything else
// belongs to the parts: state.js is the contract for what they share, boards.js for what a view node is,
// views.js for what a view of the pipeline is and builds on.

import { html, useEffect, useState } from '../../lib.js';
import { actions, useDoc, useStore } from '../../store.js';
import { useShortcut } from '../../shortcuts.js';
import { formatCount } from '../../format.js';
import { Button, Dialog, EmptyState, PaneHandle, toast, usePane } from '../../ui/index.js';
import { closeSheet, selectTable, syncTable, useData } from './state.js';
import { useStarred, useTables } from './queries.js';
import { uploadFiles } from './actions.js';
import { PathBar, chooseFiles } from './toolbar.js';
import { TablesPane } from './tables-pane.js';
import { Editor, useEditing } from './editor.js';
import { ViewSwitch, viewEntry } from './views.js';
import './flow.js';
import './map.js';
import './flow-column.js';
import { LayoutSwitch, useLayout } from './layout.js';
import { Dock } from './dock.js';   // the bottom dock: Table | Code (preview.js is its Table tab)
import { NodeCommands } from './node-commands.js';
import { NodeNames } from './node-names.js';
import { Branches } from './branch.js';   // Branch on every node: palette, key B, the question before a delete (agent page)
import { NodeBulk } from './node-ticks.js';
import { SHEETS } from './sheets.js';
import '../chart/board.js';
import './board-histogram.js';
import './board-pivot.js';
import './board-stats.js';
import './board-table.js';
import './board-checks.js';
import './board-note.js';
import './board-metric.js';   // the Metric view (agent metric, SPEC 45)

// The tables start wide enough for a made table's name one level in ("orders_customers_by_region", 240 px from a
// 1440 px window), never narrower than 200 px; the width is the user's once dragged.
const TABLES = { initial: Math.round(Math.min(240, Math.max(200, window.innerWidth / 6))), min: 140, max: 900 };
// The preview never gets smaller than its header, the column names and about four rows. It starts at a third of
// the window (300 px at most), so that a short window leaves the editor above it the room of a chart.
const PREVIEW = { initial: Math.round(Math.min(300, Math.max(200, window.innerHeight / 3))), min: 200, max: 2000 };
const EDITOR = { initial: 440, min: 300, max: 1400 };
const largest = (tables) => tables.reduce((best, table) => (!best || (table.rows || 0) > (best.rows || 0) ? table : best), null);

let announced = 0; // the `at` of the last arrival of files that was announced, so that it is said once

/** The file picker behind "Choose files" and the palette's "Add files": the same road as a drop. */
function FileInput() {
  const pick = (event) => {
    const files = [...event.target.files];
    event.target.value = '';
    uploadFiles(files).catch(() => {});
  };
  return html`<input class="dv-file" type="file" multiple hidden aria-label="Add files" onChange=${pick} />`;
}

/** Said once after files came in: the ones that could not be read; else the import's notes (SPEC 14: an encoding that
 *  is not UTF-8, a totals row removed, a limit hit with its setting ...), the first in the toast, all under Show all. */
function announce(failed, notes, show) {
  const lines = [...failed.map((file) => ({ name: file.name, text: file.message })), ...notes.map((text) => ({ text }))];
  const all = { label: 'Show all', run: () => show({ title: failed.length ? 'Not read' : 'Import', lines }) };
  if (failed.length) {
    const first = `${failed[0].name}: ${failed[0].message}`;
    toast(`${failed.length === 1 ? '1 file' : `${formatCount(failed.length)} files`} not read`, {
      kind: 'warn', hint: failed.length > 1 ? `${first} (and ${failed.length - 1} more)` : first, duration: 0,
      action: lines.length > 1 ? all : null,
    });
  } else if (notes.length) {
    // in place of the import's own toast: its Undo stays (the files came in as one undo step)
    toast(notes[0], { kind: 'info', hint: notes.length > 1 ? `${formatCount(notes.length - 1)} more` : null, duration: 10_000,
      action: notes.length > 1 ? all : null, undo: actions.undo });
  }
}

function FilesReport({ report, onClose }) {
  return html`<${Dialog} open onClose=${onClose} title=${report.title} size="md"
      footer=${html`<${Button} variant="primary" onClick=${onClose}>Close<//>`}>
    <ul class="dv-report">${report.lines.map((line) => html`<li>${line.name && html`<b>${line.name}</b>: `}${line.text}</li>`)}</ul>
  <//>`;
}

export default function DataView({ route, caseId }) {
  const tables = useTables();
  const tableId = useData((s) => s.tableId);
  const sheet = useData((s) => s.sheet);
  const view = useData((s) => s.view);
  const editing = useEditing();
  const vertical = useLayout() === 'vertical';   // layout.js: the Vertical layout opens every form in its card, no editor beside
  const starred = useStarred();
  const ui = useDoc('ui');
  const neverStarred = !!ui && typeof ui.starred !== 'string';
  const lastAdded = useStore((s) => s.lastAdded);
  const [report, setReport] = useState(null);
  const known = !!route.node && tables.some((table) => table.id === route.node);
  const fallback = (tables.find((table) => table.id === starred) || largest(tables) || {}).id || null;

  // The URL names the table; without a usable name the starred (else the largest) table is opened in its place.
  useEffect(() => {
    if (known) syncTable(route.node);
    else selectTable(fallback, { replace: true });
  }, [route.node, known, fallback]);

  useEffect(() => {
    // Only a case that never had a star: a starred table that was deleted keeps its star for when Undo brings it back.
    if (neverStarred && fallback) actions.patchDoc('ui', { starred: fallback });
  }, [neverStarred, fallback]);

  useEffect(() => {
    if (!lastAdded || lastAdded.at === announced) return;
    announced = lastAdded.at;
    announce(lastAdded.failed, lastAdded.notes || [], setReport);
    const rows = (id) => (tables.find((table) => table.id === id) || {}).rows || 0;
    const arrived = largest(tables.filter((table) => lastAdded.nodes.includes(table.id)));
    if (arrived && (!starred || rows(arrived.id) > rows(starred))) actions.patchDoc('ui', { starred: arrived.id });
  }, [lastAdded]);

  const list = usePane('data.tables', TABLES);
  const bottom = usePane('data.preview.bottom', PREVIEW);
  const side = usePane('data.editor', EDITOR);
  useShortcut('t', list.toggle, { label: 'Tables', group: 'Data', when: () => tables.length > 0 });

  if (!tables.length) {
    return html`<div class="dv"><div class="dv-empty">
      <${EmptyState} icon="upload" title="Drop files here" action=${html`<${Button} icon="upload" onClick=${chooseFiles}>Choose files<//>`} />
    </div><${FileInput} />
    ${report && html`<${FilesReport} report=${report} onClose=${() => setReport(null)} />`}</div>`;
  }
  if (!tableId || tableId !== route.node) return html`<div class="dv"></div>`;

  const Sheet = sheet && SHEETS[sheet.name];
  const shown = viewEntry(view);
  return html`<div class="dv">
    <div class="dv-body">
      ${!list.collapsed && html`<${TablesPane} tableId=${tableId} style=${list.style('row')} onHide=${list.toggle} />`}
      <${PaneHandle} pane=${list} label="the tables" collapsible />
      <div class="dv-main dv-main-bottom ui-pane-fill">
        <section class="dv-path ui-pane-fill" aria-label=${shown ? shown.label : 'View'} data-view=${view}>
          <${PathBar} tableId=${tableId} lead=${html`<${ViewSwitch} /><${LayoutSwitch} />`} />
          <${NodeCommands} tableId=${tableId} />
          <${NodeNames} tableId=${tableId} />
          <${Branches} tableId=${tableId} />
          <div class="dv-work">
            <div class="dv-graph ui-pane-fill">
              ${shown && html`<${shown.View} key=${tableId} caseId=${caseId} tableId=${tableId} />`}
              <${NodeBulk} key=${`ticks-${tableId}`} tableId=${tableId} />
            </div>
            ${view === 'flow' && editing && !vertical && html`<${PaneHandle} pane=${side} edge="start" label="the editor" />
              <${Editor} key=${tableId} caseId=${caseId} tableId=${tableId} style=${side.style('row')} />`}
          </div>
        </section>
        <${PaneHandle} pane=${bottom} direction="column" edge="start" label="the table" />
        <section class="dv-preview" aria-label="Table" style=${bottom.style('column')}>
          <${Dock} key=${tableId} caseId=${caseId} tableId=${tableId} />
        </section>
      </div>
    </div>
    ${Sheet && html`<${Sheet} key=${sheet.name} tableId=${tableId} ...${sheet.props} onClose=${closeSheet} />`}
    <${FileInput} />
    ${report && html`<${FilesReport} report=${report} onClose=${() => setReport(null)} />`}
  </div>`;
}
