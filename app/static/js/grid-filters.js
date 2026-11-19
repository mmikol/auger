// What the data grid (grid.js) offers for filtering from the data, as plain DOM: the filter button of each header,
// picking bars of a header's small chart, and picking cells of the rows. The grid owns the rows and the headers; this
// keeps what is picked, draws it through the grid's own repaint, and reports it. Nothing here builds a Filter
// (views/data/filter-logic.js does) or sends anything.
//
//   createPicks({host, api, columns, valueAt, onColumnFilter, onPickBars, onPickCells, repaint, paintHeaders, maxCells})
//     api() / columns()     the grid's AG api and column list, read when needed
//     valueAt(row, i)       what a cell of a loaded row shows (the grid's typed-ahead value)
//     onColumnFilter(anchor, name)          the header's filter button, or Alt+Down on a header or a cell; anchor is the
//                                           header cell to place the popover under
//     onPickBars(name, bars, anchor, all)   bars of a header chart picked: [{...bar, index}] ([] when let go), and
//                                           every bar of that chart (miniBars items)
//     onPickCells(cells, {quiet, spanned})  cells picked: [{rid, col, value}]; quiet for a plain click on one cell (the
//                                           grid's focus shows it), spanned: the cells the gesture covered, rows not
//                                           loaded and cells past maxCells included
//   -> {button(name), paintButton(button, name, on), barsOf(name), bindBars(svg, name, bars, anchor), cellOn(rid, name),
//       clear(), clearBars(), clearCells(), carryBars(barsOfColumn), headerOf(name), destroy()}
//
// Header chart: click a bar (only that one), Cmd/Ctrl+click (add or take out), Shift+click (every bar from the last one
// clicked), or drag across bars. Cells: click, Cmd/Ctrl+click, Shift+click (the block from the last cell clicked), or
// drag. Escape lets go of both.

import { carryPicked } from './grid-bars.js';   // picked bars across a new profile (agent page)

const SVG_NS = 'http://www.w3.org/2000/svg';
export const FILTER_ICON = 'M2.25 3.25h11.5L9.5 8.5v4.25l-3-1.5V8.5z';
/** What a header click on these is not: they are the header's own controls (no sort, no column selection). */
export const HEAD_OWN = '.ag-header-cell-resize, .cd-head-menu, .cd-head-filter, .cd-mini';

const cellKey = (rid, name) => `${rid}\u0000${name}`;

function filterIcon() {
  const root = document.createElementNS(SVG_NS, 'svg');
  root.setAttribute('viewBox', '0 0 16 16');
  root.setAttribute('width', 12);
  root.setAttribute('height', 12);
  root.setAttribute('aria-hidden', 'true');
  const path = document.createElementNS(SVG_NS, 'path');
  path.setAttribute('d', FILTER_ICON);
  root.append(path);
  return root;
}

/** The bars a click picks: only this one, this one added or taken out, or every one from the anchor. */
function pickOf(picked, anchor, index, how) {
  if (how === 'toggle') return picked.has(index) ? [...picked].filter((i) => i !== index) : [...picked, index];
  if (how === 'span' && anchor !== null) {
    const out = [];
    for (let i = Math.min(anchor, index); i <= Math.max(anchor, index); i += 1) out.push(i);
    return out;
  }
  return [index];
}

const gesture = (event) => (event.shiftKey ? 'span' : event.metaKey || event.ctrlKey ? 'toggle' : 'one');

export function createPicks({ host, api, columns, valueAt, onColumnFilter, onPickBars, onPickCells, repaint, paintHeaders, maxCells = () => Infinity }) {
  let bars = { name: null, picked: new Set(), anchor: null, items: [], cell: null };
  let cells = { map: new Map(), quiet: true, anchor: null };
  let drag = null;

  const indexOfCell = (el) => Number((el.getAttribute('col-id') || '').slice(1));
  const headerOf = (name) => {
    const i = columns().findIndex((col) => col.name === name);
    return i < 0 ? null : host.querySelector(`.ag-header-cell[col-id="c${i}"]`);
  };

  // ---- the filter button ----------------------------------------------------------------------------------------

  function button(name) {
    if (!onColumnFilter) return null;
    const el = document.createElement('button');
    el.type = 'button';
    el.className = 'cd-head-filter';
    el.tabIndex = -1;   // by keyboard: Alt+Down on the header (AG owns Tab inside the header row)
    el.append(filterIcon());
    el.addEventListener('click', (event) => {
      event.preventDefault();
      event.stopPropagation();
      const col = el.dataset.col || name;
      onColumnFilter(el.closest('.ag-header-cell') || el, col);
    });
    return el;
  }

  function paintButton(el, name, on) {
    if (!el) return;
    el.dataset.col = name;
    el.classList.toggle('is-on', !!on);
    el.setAttribute('aria-pressed', on ? 'true' : 'false');
    el.setAttribute('aria-label', `Filter ${name}`);
    el.closest('.ag-header-cell')?.classList.toggle('cd-filtered', !!on);
  }

  // ---- the bars of a header chart -------------------------------------------------------------------------------

  const barsOf = (name) => (bars.name === name ? bars.picked : new Set());

  function reportBars() {
    if (!onPickBars) return;
    const picked = [...bars.picked].sort((a, b) => a - b).map((index) => ({ ...bars.items[index], index }));
    onPickBars(bars.name, picked, picked.length ? (headerOf(bars.name) || bars.cell) : null, bars.items);
  }

  function setBars(name, picked, items, cell, anchor) {
    bars = { name: picked.length ? name : null, picked: new Set(picked), anchor, items, cell };
    paintHeaders();
  }

  /** The bar under the pointer: the one whose middle is nearest. */
  function barAt(svg, items, event) {
    const box = svg.getBoundingClientRect();
    const width = Number(svg.getAttribute('width')) || box.width || 1;
    const x = ((event.clientX - box.left) / (box.width || 1)) * width;
    let best = 0;
    items.forEach((item, i) => {
      if (Math.abs(item.x + item.width / 2 - x) < Math.abs(items[best].x + items[best].width / 2 - x)) best = i;
    });
    return best;
  }

  function bindBars(svg, name, items, cell) {
    if (!onPickBars || !items.length) return;
    svg.classList.add('is-pickable');
    svg.addEventListener('pointerdown', (event) => {
      if (event.button !== 0) return;
      event.preventDefault();
      event.stopPropagation();
      const index = barAt(svg, items, event);
      const how = gesture(event);
      if (!cells.quiet) publish(new Map(), true, 0);   // one pick at a time: picked cells are let go
      const was = bars.name === name ? bars.picked : new Set();
      const anchor = bars.name === name ? bars.anchor : null;
      const picked = pickOf(was, anchor, index, how);
      drag = { kind: 'bars', name, from: index, base: how === 'toggle' ? picked : [], moved: false, items, cell };
      setBars(name, picked, items, cell, how === 'span' ? anchor : index);
      try { svg.setPointerCapture(event.pointerId); } catch { /* a synthetic event */ }
    });
    svg.addEventListener('pointermove', (event) => {
      if (!drag || drag.kind !== 'bars' || drag.name !== name) return;
      const index = barAt(svg, items, event);
      if (index === drag.from && !drag.moved) return;
      drag.moved = true;
      setBars(name, [...new Set([...drag.base, ...pickOf(new Set(), drag.from, index, 'span')])], items, cell, drag.from);
    });
    const end = (event) => {
      if (!drag || drag.kind !== 'bars') return;
      event.stopPropagation();
      drag = null;
      reportBars();
    };
    svg.addEventListener('pointerup', end);
    svg.addEventListener('pointercancel', end);
    // the click that ends a press on the chart is the chart's: no sort, no column selection
    svg.addEventListener('click', (event) => { event.preventDefault(); event.stopPropagation(); });
  }

  // ---- cells ------------------------------------------------------------------------------------------------------

  const cellOn = (rid, name) => !cells.quiet && cells.map.has(cellKey(rid, name));

  /** Display order of the data columns (the tick column left out): [index into columns()]. */
  const order = () => api().getAllDisplayedColumns().map((column) => column.getColId()).filter((id) => /^c\d+$/.test(id)).map((id) => Number(id.slice(1)));
  const entry = (row, i) => ({ rid: row[0], col: columns()[i].name, value: valueAt(row, i) });

  /** The cells of the block between two cells, from the rows that are loaded; spanned counts every cell of it. */
  function block(from, to) {
    const cols = order();
    const [c0, c1] = [cols.indexOf(from.col), cols.indexOf(to.col)].sort((a, b) => a - b);
    const list = [];
    let spanned = 0;
    for (let row = Math.min(from.row, to.row); row <= Math.max(from.row, to.row); row += 1) {
      const node = api().getDisplayedRowAtIndex(row);
      for (let k = Math.max(0, c0); k <= c1; k += 1) {
        spanned += 1;
        if (node && node.data !== undefined && columns()[cols[k]]) list.push(entry(node.data, cols[k]));
      }
    }
    return { list, spanned };
  }

  function publish(map, quiet, spanned = map.size) {
    cells = { ...cells, map, quiet };
    repaint();
    if (onPickCells) onPickCells([...map.values()], { quiet, spanned });
  }

  /** `base` with the cells of `list` added, up to maxCells. */
  function joined(base, list) {
    const map = new Map(base);
    for (const cell of list) {
      if (map.size >= maxCells()) break;
      map.set(cellKey(cell.rid, cell.col), cell);
    }
    return map;
  }

  function cellOf(event) {
    const el = event.target.closest('.ag-cell');
    const rowEl = el && el.closest('.ag-row');
    if (!el || !rowEl || el.classList.contains('ag-cell-inline-editing') || el.getAttribute('col-id') === 'tick') return null;
    const row = Number(rowEl.getAttribute('row-index'));
    const col = indexOfCell(el);
    const node = Number.isInteger(row) ? api().getDisplayedRowAtIndex(row) : null;
    if (!node || node.data === undefined || !columns()[col]) return null;
    return { row, col, data: node.data };
  }

  function onPointerDown(event) {
    if (!onPickCells || event.button !== 0 || event.target.closest('.ag-header')) return;
    const at = cellOf(event);
    if (!at) return;
    clearBars();   // one pick at a time: picked bars are let go
    const how = gesture(event);
    if (how === 'span' && cells.anchor) {
      const { list, spanned } = block(cells.anchor, at);
      event.preventDefault();   // no text selection between the two cells
      publish(joined(new Map(), list), false, spanned);
      return;
    }
    cells.anchor = at;
    if (how === 'toggle') {
      // the cell clicked before (shown by the grid's focus) stays picked, as in a spreadsheet
      const map = new Map(cells.map);
      const key = cellKey(at.data[0], columns()[at.col].name);
      if (map.has(key)) map.delete(key);
      else if (map.size < maxCells()) map.set(key, entry(at.data, at.col));
      drag = { kind: 'cells', from: at, base: new Map(map), moved: false };
      publish(map, false);
      return;
    }
    drag = { kind: 'cells', from: at, base: new Map(), moved: false };
    publish(joined(new Map(), [entry(at.data, at.col)]), true);
  }

  function onPointerOver(event) {
    if (!drag || drag.kind !== 'cells' || !(event.buttons & 1)) return;
    const at = cellOf(event);
    if (!at || (at.row === drag.from.row && at.col === drag.from.col && !drag.moved)) return;
    drag.moved = true;
    const { list, spanned } = block(drag.from, at);
    publish(joined(drag.base, list), false, drag.base.size + spanned);
  }

  function onPointerUp() {
    if (drag && drag.kind === 'cells') drag = null;
  }

  /** The header charts are drawn again from a new profile: the picked bars go over to the new bars that hold the same
   *  values (grid-bars.js carryPicked), else they are let go. barsOfColumn(name) -> the new bars (agent page). */
  function carryBars(barsOfColumn) {
    if (bars.name === null) return;
    const items = barsOfColumn(bars.name) || [];
    const kept = carryPicked([...bars.picked].map((i) => bars.items[i]), items);
    if (!kept.length) {
      clearBars();
      return;
    }
    bars = { ...bars, picked: new Set(kept), anchor: null, items };
    if (drag && drag.kind === 'bars') drag = null;
    reportBars();
  }

  /** Let go of picked cells only: the rows were read again; picked bars wait for the new profile (carryBars). */
  function clearCells() {
    if (drag && drag.kind === 'cells') drag = null;
    if (cells.quiet && !cells.map.size && cells.anchor === null) return;
    const had = !cells.quiet;
    cells = { map: new Map(), quiet: true, anchor: null };
    if (!had) return;
    repaint();
    if (onPickCells) onPickCells([], { quiet: true, spanned: 0 });
  }

  /** Let go of picked bars only. */
  function clearBars() {
    if (bars.name === null) return;
    bars = { name: null, picked: new Set(), anchor: null, items: [], cell: null };
    paintHeaders();
    if (onPickBars) onPickBars(null, [], null);
  }

  function clear() {
    const had = bars.name !== null || !cells.quiet;
    bars = { name: null, picked: new Set(), anchor: null, items: [], cell: null };
    cells = { map: new Map(), quiet: true, anchor: null };
    drag = null;
    if (!had) return false;
    paintHeaders();
    repaint();
    if (onPickBars) onPickBars(null, [], null);
    if (onPickCells) onPickCells([], { quiet: true, spanned: 0 });
    return true;
  }

  /** Keys the grid hands over first (capture): Alt+Down opens the column filter, Escape lets go of what is picked. */
  function keydown(event) {
    if (event.target.tagName === 'INPUT') return;
    if (event.key === 'ArrowDown' && event.altKey && onColumnFilter) {
      const head = event.target.closest('.ag-header-cell');
      const cellEl = event.target.closest('.ag-cell');
      const el = head || cellEl;
      const col = el ? columns()[indexOfCell(el)] : null;
      if (!col) return;
      event.preventDefault();
      event.stopPropagation();
      onColumnFilter(headerOf(col.name) || el, col.name);
    } else if (event.key === 'Escape' && (bars.name !== null || !cells.quiet)) {
      event.preventDefault();
      event.stopPropagation();
      clear();
    }
  }

  const view = host;
  view.addEventListener('pointerdown', onPointerDown);
  view.addEventListener('pointerover', onPointerOver);
  window.addEventListener('pointerup', onPointerUp);
  host.addEventListener('keydown', keydown, true);

  return {
    button, paintButton, barsOf, bindBars, cellOn, clear, clearBars, clearCells, carryBars, headerOf,
    destroy() {
      view.removeEventListener('pointerdown', onPointerDown);
      view.removeEventListener('pointerover', onPointerOver);
      window.removeEventListener('pointerup', onPointerUp);
      host.removeEventListener('keydown', keydown, true);
    },
  };
}
