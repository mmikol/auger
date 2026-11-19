// The two context menus of the grid (SPEC 12.2). Owner: builder "table". Both are the kit's Menu in its
// context-menu form (`at`), mounted by preview.js while open; every item calls a function of state.js or
// actions.js after onClose() (the owner unmounts the menu; left mounted, a re-render would show it again).
//
//   <ColumnMenu tableId column at onClose />
//     column   the column's name          at   {x, y} in the window          onClose()
//     Sort ascending / descending (the view's sort, setSort) · the boards that fit the column's type (operations.js columnOperations:
//     a display board is added at once, a step opens its form filled in for this column) · Pivot table (a pivot
//     board with the column in its rows) · Computed column (after it) · Remove, which has nothing left to ask and adds
//     its board at once (Undo brings the column back). Every board goes right below the selected board, or to
//     the end of the path when none is selected.
//
//   <CellMenu tableId cell at onClose />
//     cell     {rid, col, value} as the grid reports it
//     Keep · Remove (a preview filter chip that narrows only the table below, SPEC 37: the cell's value as an In list;
//     when the cell is one of several picked cells, all of them: column-filter.js) · Change all like this (the
//     Find and replace form filled in; Change values for a column that is not text) · Copy · Remove this row.
//
// A cell's "Change all like this" and "Remove this row" are hand edits: they go to the end of the path and
// are offered only while the end of the path is shown.
//
// The column menu's Filter opens the column filter under the header (column-filter.js openColumnFilter).
// Also here, because the menus and the Column tab say the same things:
//   valueWords(value, family)                          a cell's value as it reads in a sentence

import { html } from '../../lib.js';
import { actions, store } from '../../store.js';
import { formatCount, formatValue } from '../../format.js';
import { Menu, MenuItem, MenuLabel, MenuSeparator } from '../../ui/index.js';
import { getData, openStepForm, selectColumn, setSort, useData } from './state.js';
import { useCatalog, useColumns } from './queries.js';
import { deleteRows, stepBelow } from './actions.js';
import { columnOperations } from './operations.js';
import { positionOf } from './boards.js';
import { startOperation } from './add-menu.js';
import { useUnitsEntry } from './unit-fields.js';
import { cellsFor, keepCells, openColumnFilter } from './column-filter.js';

const isBlank = (value) => value === null || value === undefined || value === '';
const shorten = (text) => (text.length > 40 ? `${text.slice(0, 39)}…` : text);

export function valueWords(value, family) {
  if (isBlank(value)) return 'blank';
  const text = formatValue(value, family);
  return family === 'text' || family === 'other' ? `"${shorten(text)}"` : text;
}

function copyText(text) {
  navigator.clipboard.writeText(text).then(
    () => actions.say('Copied.'),
    () => actions.say('Copy blocked by the browser. Use Cmd/Ctrl+C.'),
  );
}

export function ColumnMenu({ tableId, column, at, onClose }) {
  const peek = useData((s) => s.peek);
  const sort = useData((s) => s.sort);
  const catalog = useCatalog().data;
  const col = (useColumns(tableId, peek) || []).find((c) => c.name === column);
  const units = useUnitsEntry(tableId, col, peek);   // a text column of numbers with units, by its values (unit-fields.js)
  if (!col) return null;
  const sorted = sort.length === 1 && sort[0].col === column ? sort[0].dir : null;
  const pick = (run) => () => { onClose(); run(); };
  const below = () => positionOf((store.get().recipe.nodes[tableId] || { steps: [] }).steps, getData().board);
  const board = (entry) => pick(() => {
    selectColumn(column);
    startOperation(entry, tableId, { column, at: below() });
  });

  return html`<${Menu} at=${at} onClose=${onClose} label=${`Column ${column}`}>
    <${MenuLabel}>${column}<//>
    <${MenuItem} icon="sort" checked=${sorted === 'asc' ? true : undefined} onSelect=${pick(() => setSort([{ col: column, dir: 'asc' }]))}>Sort ascending<//>
    <${MenuItem} checked=${sorted === 'desc' ? true : undefined} onSelect=${pick(() => setSort([{ col: column, dir: 'desc' }]))}>Sort descending<//>
    ${sort.length > 0 && html`<${MenuItem} onSelect=${pick(() => setSort([]))}>Clear sort<//>`}
    <${MenuSeparator} />
    ${columnOperations(catalog, col).map((item) => html`<${MenuItem} key=${item.id} icon=${item.view ? 'chart-column' : item.op === 'filter' ? 'filter' : undefined}
      onSelect=${item.op === 'filter' ? pick(() => openColumnFilter(column)) : board(item)}>${item.label}<//>`)}
    ${units && catalog && html`<${MenuItem} key="op.units" onSelect=${board(units)}>${(catalog.steps.find((step) => step.op === 'units') || {}).label}<//>`}
    <${MenuItem} icon="pivot" onSelect=${board({ id: 'view.pivot', view: 'pivot', spec: { rows: [{ col: column }] } })}>Pivot table<//>
    <${MenuSeparator} />
    <${MenuItem} icon="plus" onSelect=${board({ op: 'formula', params: { after: column } })}>Computed column<//>
    <${MenuItem} icon="trash" danger onSelect=${pick(() => stepBelow(tableId, getData().board, 'drop_columns', { cols: [column] }).catch(() => {}))}>Remove<//>
  <//>`;
}

export function CellMenu({ tableId, cell, at, onClose }) {
  const peek = useData((s) => s.peek);
  const columns = useColumns(tableId, peek);
  const col = (columns || []).find((c) => c.name === cell.col);
  if (!col) return null;
  const cells = cellsFor(cell);   // the picked cells when this one is among them
  const words = cells.length > 1 ? `${formatCount(cells.length)} cells` : valueWords(cell.value, col.family);
  const filter = (mode) => pick(() => keepCells(tableId, cells, mode, columns));
  const text = isBlank(cell.value) ? '' : String(cell.value);
  const pick = (run) => () => { onClose(); run(); };
  const changeAll = () => {
    if (isBlank(cell.value)) openStepForm({ op: 'fill', params: { col: col.name, mode: 'value' } });
    else if (col.family === 'text') openStepForm({ op: 'replace', params: { cols: [col.name], find: text, mode: 'exact', case_sensitive: true } });
    else openStepForm({ op: 'map_values', params: { col: col.name, map: { [text]: '' } } });
  };

  return html`<${Menu} at=${at} onClose=${onClose} label="Cell">
    <${MenuLabel}>${col.name}<//>
    <${MenuItem} icon="filter" onSelect=${filter('keep')}>Keep ${words}<//>
    <${MenuItem} icon="minus" onSelect=${filter('remove')}>Remove ${words}<//>
    ${!peek && html`<${MenuItem} icon="edit" onSelect=${pick(changeAll)}>Change all like this…<//>`}
    <${MenuItem} icon="copy" keys="mod+c" onSelect=${pick(() => copyText(text))}>Copy<//>
    ${!peek && html`
      <${MenuSeparator} />
      <${MenuItem} icon="trash" danger onSelect=${pick(() => deleteRows(tableId, [cell.rid]).catch(() => {}))}>Remove this row<//>`}
  <//>`;
}
