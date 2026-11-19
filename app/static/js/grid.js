// Auger data grid (SPEC 11.5): AG Grid Community 34 with the infinite row model behind a small contract.
// The grid knows nothing about the API; everything that touches the server is injected.
//
//   createGrid(el, opts) -> handle
//
//   opts.columns        [{name, type, family, role, format}], in the order of the values in a row; a column
//                       with format 'percent' holds rates between 0 and 1 and shows them as "6.2%"
//   opts.rowCount       rows expected; sizes the scrollbar before the first page lands (optional)
//   opts.profile        {rows, columns: [{name, blank, distinct, min, max, top, hist, ...}]} for the header
//                       charts and the column widths (optional, may arrive later through setProfile)
//   opts.sort           [{col, dir}] the sort to start with (optional)
//   opts.selected       the names of the columns to start highlighted (optional)
//   opts.edits          [{rid, col}] cells changed by hand, for the corner mark (optional; without it, and
//                       without pages that say so themselves, the grid marks the cells edited through it for
//                       as long as their value differs from before)
//   opts.fetchRows      ({offset, limit, sort: [{col, dir}], signal}) -> Promise<{rows: [[rid, v1, ...]], total,
//                       matched, edited?}>. edited = {rid: [column names]}: the cells of this page that were
//                       changed by hand. A page that carries it decides the corner marks of its rows.
//   opts.onEditCell     ({rid, col, text, was}) -> Promise. text is what was typed, null for an emptied cell;
//                       was is the value before. The cell shows it at once; a rejection puts the old value
//                       back and shows the error's message. Without onEditCell the grid is read-only.
//   opts.onPasteCells   ([{rid, col, text, was}], {leftOut}) -> Promise. Cells copied from a spreadsheet were
//                       pasted with a cell focused: they fill the grid from that cell rightwards and
//                       downwards, as in a spreadsheet. Only the cells that change are listed; leftOut counts
//                       the pasted cells that had no place (past the last column or the rows on screen). The
//                       cells show the new values at once and go back if the promise is rejected. Without
//                       it a single pasted value goes to onEditCell and a block is left to the page.
//   opts.onSelectColumn (name, names)             a header was clicked (or Enter / Space pressed on it). With Cmd/Ctrl
//                       the column joins or leaves the selected ones, with Shift every column from the last one
//                       clicked to this one is selected (neither sorts). name: the column just selected (null when
//                       the last one was left out); names: every selected column, in the table's order
//   opts.onSortChange   ([{col, dir}])            the sort changed (by the user or setSort); rows are re-fetched
//   opts.onFocusCell    ({rid, col, value})       the focused cell changed
//   opts.onCellMenu     ({clientX, clientY}, {rid, col, value}) right-click on a cell, or Shift+F10 / the menu
//                       key on it (then the place is just under the cell)
//   opts.onColumnMenu   ({x, y}, name)            the header's menu button, or right-click / the menu key on a
//                       header; x, y is where the menu should open, in the window. Without it no button is drawn.
//   opts.onPickRows     ([rid])                   the ticked rows changed. With it the grid has a narrow first column
//                       of tick boxes: a click ticks a row (Shift+click: every row from the last tick to this
//                       one), and so does Shift+Space on any cell of the row or Space on its box. A refresh
//                       clears the ticks.
//   opts.onDeleteRows   ([rid])                   Cmd/Ctrl+Backspace (or Delete) on a cell: the ticked rows, or
//                       the focused row when none is ticked
//   opts.passKeys       ['/']  keys the grid leaves alone on a cell that is not being edited, so that an
//                       app-wide shortcut gets them instead of starting an edit (optional)
//   opts.onColumnFilter (anchor, name)            a header's filter button, or Alt+Down on a header or a cell: open
//                       the column filter under the header cell `anchor`. Without it no button is drawn.
//   opts.onPickBars     (name, bars, anchor, all) bars of a header's small chart picked (click, Cmd/Ctrl+click,
//                       Shift+click, drag): miniBars items with their index ([] when let go), and all of that chart's
//   opts.onPickCells    (cells, {quiet, spanned})  cells picked (click, Cmd/Ctrl+click, Shift+click, drag):
//                       [{rid, col, value}]; quiet for a plain click on one cell. grid-filters.js has the rules.
//   opts.maxCells       () -> the most cells one pick holds (optional)
//
//   handle.setColumns(columns)   new column set; re-fetches by itself when names or order changed, staying
//                                at the same rows
//   handle.setProfile(profile)   header charts; first width hint for columns the user has not resized
//   handle.setEdits(edits)       cells changed by hand
//   handle.setSort(sort)         sort from outside (a menu): rows are re-fetched, onSortChange is told
//   handle.selectColumn(name, names = [name])   highlight columns picked elsewhere and bring `name` into view;
//                                null clears
//   handle.focus()               keyboard focus into the rows: the cell last focused, else the first one
//   handle.refresh()             after a step, undo or filter change: old rows stay until new ones land
//   handle.reset()               new table: drops every cached row and returns to the first row and column
//   handle.getSelection()        {rid, col, value} of the focused cell, or null
//   handle.clearRows()           untick every row
//   handle.setFiltered(names)    the columns whose filter button is filled (a filter node on them is in reach)
//   handle.clearPicks()          let go of picked bars and cells
//   handle.destroy()
//
// Rows are arrays [rid, v1, v2, ...] with values encoded as in SPEC 1.5.

import { clamp } from './lib.js';
import { LIMITS, limitSaid } from './limits.js';
import { currencyText, formatIsoDate, localDigits, numberFormat } from './locale.js';
import { createPicks, HEAD_OWN } from './grid-filters.js';   // filtering from the data (agent filters)
import { keepTyping } from './grid-typeahead.js';   // keys typed before a row is there (agent polish)

const BLOCK_ROWS = 200;   // rows one request asks for; never more than the server returns (AUGER_PAGE_MAX, createGrid)
const HEADER_HEIGHT = 52;
const MINI = { width: 64, height: 14, gap: 2, maxBar: 9, minBar: 2 };
const SVG_NS = 'http://www.w3.org/2000/svg';

const FAMILY_NAMES = {
  text: 'Text', int: 'Whole number', decimal: 'Decimal', bool: 'Yes/No', date: 'Date', datetime: 'Date & time', other: 'Other',
};
// 14 x 14 outlines, one per family: T, #, 0.0, a tick, a calendar, a clock, braces.
const GLYPHS = {
  text: 'M3 3.5h8M7 3.5v7.5',
  int: 'M5.4 2.5l-1 9M9.6 2.5l-1 9M2.6 5.5h9.2M2.2 8.5h9.2',
  decimal: 'M3 3.6a1.8 3.4 0 1 0 0 6.8a1.8 3.4 0 1 0 0-6.8zM7 10.3v.1M11 3.6a1.8 3.4 0 1 0 0 6.8a1.8 3.4 0 1 0 0-6.8z',
  bool: 'M2.5 7.6l3 3 6-7',
  date: 'M2.5 4h9v7.5h-9zM2.5 6.8h9M5 2.4v2.8M9 2.4v2.8',
  datetime: 'M7 2.2a4.8 4.8 0 1 0 0 9.6a4.8 4.8 0 1 0 0-9.6zM7 4.6V7l1.8 1.3',
  other: 'M5 2.5c-2.2 0-.4 4.5-2.6 4.5 2.2 0 .4 4.5 2.6 4.5M9 2.5c2.2 0 .4 4.5 2.6 4.5-2.2 0-.4 4.5-2.6 4.5',
};
const ALERT_ICON = 'M7 1.8l5.6 10H1.4zM7 5.8v3M7 10.6v.1';
const MENU_ICON = 'M3.5 5.5L7 9l3.5-3.5';

// ------------------------------------------------------------------------------------------------ values

// The page's locale (locale.js: navigator.language) writes the digits; the formatters are cached there.
const NUMBERS = {
  get grouped() { return numberFormat({ maximumFractionDigits: 0 }); },
  get plain() { return numberFormat({ maximumFractionDigits: 0, useGrouping: false }); },
  get decimal() { return numberFormat({ maximumSignificantDigits: 10 }); },
  get money() { return numberFormat({ minimumFractionDigits: 2, maximumFractionDigits: 10 }); },  // decimals with a currency (agent infer)
};
const WHOLE = /^-?\d+$/;
const EDGES = /^(\s*)([\s\S]*?)(\s*)$/;
// Whole numbers that read as years: every value within YEARS (the calendar years data holds) and a span of at most
// YEAR_SPAN years; a count or an amount of 1,334 keeps its group mark.
const YEARS = [1900, 2100];
const YEAR_SPAN = 200;

export const isBlank = (value) => value === null || value === undefined || value === '';

/** True for text that starts or ends with white space (drawn as dots so it cannot hide). */
export const hasEdgeSpace = (value) => typeof value === 'string' && /^\s|\s$/.test(value);

/**
 * "2026-03-09" -> "Mar 9, 2026"; "2026-03-09 14:05:00" -> "Mar 9, 2026, 14:05:00" (midnight shows the day only;
 * a fraction of a second is kept). Month names and order are the locale's; read from the ISO text in UTC, so no
 * time zone of the browser shifts the day.
 */
const dateText = (iso) => formatIsoDate(iso, { time: 'auto', seconds: true });

/** What a non-blank cell shows. `plain` prints whole numbers without thousands separators (ids, years);
 *  with `format` 'percent' a rate between 0 and 1 reads as a percentage with one decimal; `currency` (the sign or
 *  ISO code the column's type names, views/data/money-columns.js) is placed the locale's way. */
export function displayText(value, family, plain = false, format = null, currency = null) {
  if (typeof value === 'number') {
    if (format === 'percent') return `${localDigits((value * 100).toFixed(1))}%`;
    if (currency) return currencyText(value, (family !== 'int' ? NUMBERS.money : NUMBERS.grouped).format(Math.abs(value)), currency);
    return (family !== 'int' ? NUMBERS.decimal : plain ? NUMBERS.plain : NUMBERS.grouped).format(value);
  }
  if (typeof value === 'boolean') return value ? 'Yes' : 'No';
  if (typeof value === 'object') return JSON.stringify(value);
  const text = String(value);
  if (family === 'date' || family === 'datetime') return dateText(text);
  // Whole numbers too large for a JS number arrive as digit strings; Intl formats those digit for digit.
  return family === 'int' && !plain && WHOLE.test(text) ? NUMBERS.grouped.format(text) : text;
}

/**
 * Cells as a spreadsheet puts them on the clipboard (lines of tab-separated values; a cell holding a tab, a
 * line break or a quote is wrapped in double quotes, with "" for a quote) -> [[text, ...], ...].
 */
export function parseCells(text) {
  const rows = [[]];
  let cell = '';
  let quoted = false;
  const source = String(text).replace(/\r\n?/g, '\n');
  for (let i = 0; i < source.length; i += 1) {
    const ch = source[i];
    if (quoted) {
      if (ch !== '"') cell += ch;
      else if (source[i + 1] === '"') { cell += '"'; i += 1; } else quoted = false;
    } else if (ch === '"' && cell === '') quoted = true;
    else if (ch === '\t') { rows[rows.length - 1].push(cell); cell = ''; } else if (ch === '\n') {
      rows[rows.length - 1].push(cell);
      cell = '';
      rows.push([]);
    } else cell += ch;
  }
  rows[rows.length - 1].push(cell);
  // A copy ends with a line break: that is not one more row of one empty cell.
  if (rows.length > 1 && rows[rows.length - 1].length === 1 && rows[rows.length - 1][0] === '') rows.pop();
  return rows;
}


/** What the editor starts with, and what a copy puts on the clipboard: the value itself, unformatted. */
export function editText(value) {
  if (isBlank(value)) return '';
  if (typeof value === 'boolean') return value ? 'Yes' : 'No';
  return typeof value === 'object' ? JSON.stringify(value) : String(value);
}

/** Whole numbers that are labels, not amounts: ids, and years - decided by the values, never by the column's
 *  name: every value from 1900 to 2100 within a span of YEAR_SPAN years (YEARS). */
export function isLabelNumber(col, prof) {
  if (col.family !== 'int') return false;
  if (col.role === 'id') return true;
  if (!prof || typeof prof.min !== 'number' || typeof prof.max !== 'number') return false;
  return prof.min >= YEARS[0] && prof.max <= YEARS[1] && prof.max - prof.min <= YEAR_SPAN;
}

/** Characters a typical value of the column takes on screen; 0 when nothing is known yet. */
export function typicalLength(col, prof) {
  if (col.family === 'bool') return 3;
  if (col.family === 'date') return 11;
  if (col.family === 'datetime') return 20;
  if (!prof) return 0;
  if (col.family === 'int' || col.family === 'decimal') {
    const plain = isLabelNumber(col, prof);
    const sizes = [prof.min, prof.median, prof.max].filter((v) => !isBlank(v)).map((v) => displayText(v, col.family, plain, col.format, col.currency).length);
    return Math.max(0, ...sizes);
  }
  const top = (prof.top || []).filter((t) => !isBlank(t.value));
  const rows = top.reduce((sum, t) => sum + t.n, 0);
  if (rows) return Math.ceil(top.reduce((sum, t) => sum + displayText(t.value, col.family).length * t.n, 0) / rows);
  return prof.max_len ? Math.ceil(((prof.min_len || 0) + prof.max_len) / 2) : 0;
}

export const columnWidth = (col, prof) => clamp(8 * Math.max(col.name.length, typicalLength(col, prof)) + 32, 80, 320);

/** AG Grid's sort model ([{colId: 'c3', sort}]) as the API's sort ([{col, dir}]). */
export function toSort(model, columns) {
  return model.filter((s) => columns[Number(s.colId.slice(1))]).map((s) => ({ col: columns[Number(s.colId.slice(1))].name, dir: s.sort }));
}

/**
 * Bars of the 64 x 14 header chart, [{x, width, height, rest}]: up to 12 bins for numbers and dates, the five
 * most frequent values plus one bar for everything else for the other columns (AUGER_HEADER_BARS,
 * AUGER_HEADER_TOP). Empty without a profile.
 */
export function miniBars(prof, rows) {
  let items = [];
  if (prof && prof.hist && prof.hist.length) {
    const step = Math.ceil(prof.hist.length / LIMITS.HEADER_BARS);
    for (let i = 0; i < prof.hist.length; i += step) {
      const group = prof.hist.slice(i, i + step);
      items.push({ n: group.reduce((sum, bin) => sum + bin.n, 0), lo: group[0].lo, hi: group[group.length - 1].hi });
    }
  } else if (prof && prof.top) {
    items = prof.top.filter((t) => !isBlank(t.value)).slice(0, LIMITS.HEADER_TOP).map((t) => ({ n: t.n, value: t.value }));
    const rest = (rows || 0) - (prof.blank || 0) - items.reduce((sum, item) => sum + item.n, 0);
    if (items.length && rest > 0) items.push({ n: rest, rest: true });
  }
  const most = Math.max(0, ...items.map((item) => item.n));
  if (!most) return [];
  const width = Math.min(MINI.maxBar, (MINI.width - MINI.gap * (items.length - 1)) / items.length);
  return items.map((item, i) => ({
    x: i * (width + MINI.gap),
    width,
    height: item.n > 0 ? Math.max(MINI.minBar, (item.n / most) * MINI.height) : 0,
    rest: !!item.rest,
    n: item.n,   // what a picked bar stands for (grid-filters.js): its rows, its range [lo, hi), or its value
    ...(item.lo !== undefined ? { lo: item.lo, hi: item.hi } : {}),
    ...(item.value !== undefined ? { value: item.value } : {}),
  }));
}

/** One line about a column for the header tooltip: "units: Whole number, 98% filled (412 blank), ...". */
export function describeColumn(col, prof, rows) {
  const parts = [FAMILY_NAMES[col.family] || FAMILY_NAMES.other];
  if (prof && rows) {
    const blank = prof.blank || 0;
    const filled = ((rows - blank) / rows) * 100;
    const percent = filled > 99 ? Math.floor(filled * 10) / 10 : Math.round(filled);
    parts.push(blank ? `${percent}% filled (${NUMBERS.grouped.format(blank)} blank)` : 'no blanks');
    if (prof.distinct != null) parts.push(`${NUMBERS.grouped.format(prof.distinct)} different value${prof.distinct === 1 ? '' : 's'}`);
    if (!isBlank(prof.min) && !isBlank(prof.max)) {
      const plain = isLabelNumber(col, prof);
      parts.push(`${displayText(prof.min, col.family, plain, col.format, col.currency)} to ${displayText(prof.max, col.family, plain, col.format, col.currency)}`);
    }
  }
  return `${col.name}: ${parts.join(', ')}`;
}

// ------------------------------------------------------------------------------------------------ pages

/**
 * Fetches pages for AG Grid's block cache. AG hands over every block it wants at once (its own limit is
 * lifted) and this decides the order: pages nearest the viewport first, two at a time, so a refresh repaints
 * what is on screen before the rest of the cache.
 *
 *   want(offset, limit, sort, waiter?)  waiter = {done(page), fail()}; without one the page is only warmed,
 *                                       ready for the moment AG asks for it
 *   restart()                           forget everything asked so far (refresh, reset, new sort)
 *   resume()                            hand over pages that hold(job) kept back
 *   now()                               number of the latest fetch started; a later page is newer than now
 *
 * A page that keeps failing is given up after three tries and reported through onGiveUp; nothing hangs.
 */
export function createLoader({ fetchPage, viewport, hold, onPage, onGiveUp, retryMs = 400 }) {
  let epoch = 0;
  let count = 0;
  let active = 0;
  let abort = new AbortController();
  let queue = [];
  const jobs = new Map(); // key -> page asked for and not yet handed over

  const live = (job) => job.epoch === epoch;

  function pump() {
    while (active < 2 && queue.length) {
      const [top, bottom] = viewport();
      const distance = (job) => Math.max(0, job.offset - bottom, top - (job.offset + job.limit - 1));
      queue.sort((a, b) => distance(a) - distance(b));
      start(queue.shift());
    }
  }

  function start(job) {
    active++;
    job.seq = ++count;
    Promise.resolve()
      .then(() => fetchPage(job, abort.signal))
      .then((page) => { job.page = page; }, (error) => { job.error = error; })
      .then(() => {
        active--;
        if (live(job)) settle(job);
        pump();
      });
  }

  function settle(job) {
    if (job.page) {
      handOver();
    } else if (++job.tries < 3) {
      setTimeout(() => {
        if (!live(job)) return;
        queue.push(job);
        pump();
      }, retryMs * job.tries);
    } else {
      jobs.delete(job.key);
      for (const waiter of job.waiters) waiter.fail();
      onGiveUp(job.error);
    }
  }

  /** Every fetched page that somebody waits for goes out, unless hold(job) keeps it back for now. */
  function handOver() {
    for (const job of [...jobs.values()]) {
      if (!job.page || !job.waiters.length || hold(job)) continue;
      jobs.delete(job.key);
      onPage(job.page, job);
      for (const waiter of job.waiters) waiter.done(job.page);
    }
  }

  return {
    want(offset, limit, sort, waiter) {
      const key = offset + JSON.stringify(sort);
      let job = jobs.get(key);
      if (!job) {
        job = { key, offset, limit, sort, epoch, tries: 0, waiters: [], page: null, error: null };
        jobs.set(key, job);
        queue.push(job);
      }
      if (waiter) job.waiters.push(waiter);
      handOver();
      pump();
    },
    restart() {
      epoch++;
      abort.abort();
      abort = new AbortController();
      queue = [];
      for (const job of jobs.values()) for (const waiter of job.waiters) waiter.fail();
      jobs.clear();
    },
    resume: handOver,
    now: () => count,
  };
}

// ------------------------------------------------------------------------------------------------ DOM bits

function make(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function icon(className, size, paths) {
  const [width, height] = size;
  const root = document.createElementNS(SVG_NS, 'svg');
  root.setAttribute('class', className);
  root.setAttribute('viewBox', `0 0 ${width} ${height}`);
  root.setAttribute('width', width);
  root.setAttribute('height', height);
  root.setAttribute('aria-hidden', 'true');
  for (const [pathClass, d] of paths) {
    if (!d) continue;
    const path = document.createElementNS(SVG_NS, 'path');
    if (pathClass) path.setAttribute('class', pathClass);
    path.setAttribute('d', d);
    root.appendChild(path);
  }
  return root;
}

/** One bar as a path: square on the baseline, a 1 px rounded top. */
function barPath({ x, width, height }) {
  if (!height) return '';
  const r = Math.min(1, height, width / 2);
  const y = MINI.height - height;
  return `M${x} ${MINI.height}V${y + r}q0 ${-r} ${r} ${-r}h${width - 2 * r}q${r} 0 ${r} ${r}V${MINI.height}z`;
}

/** One drawn dot per space (a long run is cut short; the cell would clip it anyway). */
function dots(space) {
  const run = make('span', 'cd-dots');
  run.setAttribute('aria-hidden', 'true');
  for (let i = 0; i < Math.min(space.length, 24); i++) run.append(make('i'));
  return run;
}

/** Cell renderer for text with leading or trailing spaces: each one is drawn as a dot. Only such cells use it. */
class EdgeSpaces {
  init(params) {
    this.gui = make('span', 'cd-spaced');
    this.refresh(params);
  }

  getGui() {
    return this.gui;
  }

  refresh(params) {
    const [, lead, core, trail] = EDGES.exec(String(params.value));
    this.gui.replaceChildren(dots(lead), core, dots(trail));
    return true;
  }
}

let quartz = null;
/** AG Grid's theme, fed from the CSS tokens by reference, so it follows data-theme and the OS on its own. */
function gridTheme() {
  quartz = quartz || window.agGrid.themeQuartz.withParams({
    browserColorScheme: 'inherit',
    fontFamily: 'var(--font)',
    fontSize: 'var(--fs)',
    backgroundColor: 'var(--surface)',
    foregroundColor: 'var(--ink)',
    textColor: 'var(--ink)',
    subtleTextColor: 'var(--muted)',
    borderColor: 'var(--line)',
    accentColor: 'var(--accent)',
    invalidColor: 'var(--critical)',
    chromeBackgroundColor: 'var(--surface)',
    headerBackgroundColor: 'var(--surface)',
    headerTextColor: 'var(--ink)',
    headerFontWeight: 600,
    headerCellHoverBackgroundColor: 'var(--surface-2)',
    headerColumnBorder: true,
    headerColumnResizeHandleColor: 'transparent',
    columnBorder: true,
    rowHoverColor: 'var(--surface-2)',
    rangeSelectionBorderColor: 'var(--focus)',
    cellEditingBorder: { color: 'var(--focus)' },
    cellEditingShadow: false,
    focusShadow: '0 0 0 2px var(--focus)',
    wrapperBorder: false,
    wrapperBorderRadius: 0,
    spacing: 6,
    cellHorizontalPadding: 8,
    iconSize: 14,
    inputBackgroundColor: 'var(--surface)',
    inputBorder: false,
    inputBorderRadius: 0,
    inputFocusBorder: false,
    inputFocusShadow: 'none',
    inputPaddingStart: 7,
    inputHeight: '100%',
    tooltipBackgroundColor: 'var(--surface)',
    tooltipTextColor: 'var(--ink)',
    popupShadow: 'var(--shadow)',
    cardShadow: 'none',
  });
  return quartz;
}

// ------------------------------------------------------------------------------------------------ the grid

export function createGrid(el, opts) {
  let columns = [...opts.columns];
  let profile = opts.profile || null;
  let profiles = profileIndex(profile);
  let labelNumbers = columns.map((col) => isLabelNumber(col, profiles.get(col.name)));
  let handEdits = editKeys(opts.edits);
  let known = opts.rowCount > 0 ? opts.rowCount : null;
  let selected = new Set(opts.selected || []);
  let selectAnchor = null; // the column a Shift+click reaches back to
  let rejected = null;
  let noteTimer = 0;
  const canEdit = typeof opts.onEditCell === 'function';
  const hasMenu = typeof opts.onColumnMenu === 'function';
  const canPickRows = typeof opts.onPickRows === 'function';
  const passKeys = opts.passKeys || [];
  const ticked = new Map(); // String(rid) -> rid of every ticked row
  let tickAnchor = null; // the row index ticked last: where a Shift+click starts from
  const userWidths = new Map(); // column name -> width the user dragged it to
  const hintedWidths = new Map(); // column name -> width worked out from its first profile
  const typed = new Map(); // cell key -> {rid, text, savedAt}: shown instead of the row until fresher rows land
  const before = new Map(); // cell key -> value before the first edit made through this grid
  const headers = new Set(); // header cells on screen (AG renders only the columns in view)
  let api = null;

  const host = make('div', 'cd-grid');
  const view = make('div', 'cd-grid-view');
  const note = make('div', 'cd-note');
  const noteText = make('div', 'cd-note-text');
  const bar = make('div', 'cd-bar');
  const retry = make('button', 'cd-bar-button', 'Try again');
  note.setAttribute('role', 'alert');
  note.hidden = true;
  note.append(icon('cd-note-icon', [14, 14], [['', ALERT_ICON]]), noteText);
  bar.setAttribute('role', 'status');
  bar.hidden = true;
  retry.type = 'button';
  const barText = make('span', '', '');
  bar.append(barText, retry);
  host.append(view, note, bar);
  el.appendChild(host);
  // filtering from the data (grid-filters.js): the header's filter button, picked bars and cells
  let filtered = new Set();
  const picks = createPicks({
    host, api: () => api, columns: () => columns, valueAt: (row, i) => shown(row, i),
    onColumnFilter: opts.onColumnFilter, onPickBars: opts.onPickBars, onPickCells: opts.onPickCells,
    repaint: () => repaint(), paintHeaders: () => paintHeaders(), maxCells: opts.maxCells,
  });

  const cellKey = (rid, name) => `${rid}\u0000${name}`;
  const indexOf = (column) => Number(column.getColId().slice(1));
  const shown = (row, i) => {
    const entry = typed.size ? typed.get(cellKey(row[0], columns[i].name)) : undefined;
    return entry ? entry.text : row[i + 1];
  };
  const isEdited = (row, i) => {
    if (!typed.size && !before.size && !handEdits) return false;
    const key = cellKey(row[0], columns[i].name);
    if (typed.has(key)) return true;
    return handEdits ? handEdits.has(key) : before.has(key) && editText(before.get(key)) !== editText(row[i + 1]);
  };

  function profileIndex(next) {
    return new Map(((next && next.columns) || []).map((prof) => [prof.name, prof]));
  }

  function editKeys(edits) {
    return edits ? new Set(edits.map((edit) => cellKey(edit.rid, edit.col))) : null;
  }

  /** A page that says which of its cells were changed by hand settles the corner marks of its rows. */
  function markEdited(page) {
    if (!page.edited) return;
    handEdits = handEdits || new Set();
    for (const row of page.rows) {
      for (const col of columns) handEdits.delete(cellKey(row[0], col.name));
      for (const name of page.edited[row[0]] || []) handEdits.add(cellKey(row[0], name));
    }
  }

  // A width is hinted from a profile of the column's own type: a column that changes type (text made a number by a step)
  // is hinted again from its first profile of the new type; until then it keeps the width it had (agent page).
  const fits = (col, prof) => !!prof && (!prof.family || prof.family === col.family);
  const hintFor = (col) => {
    const hint = hintedWidths.get(col.name);
    return hint && hint.family === col.family ? hint : null;
  };
  function widthOf(col) {
    const prof = profiles.get(col.name);
    if (fits(col, prof) && !hintFor(col)) hintedWidths.set(col.name, { family: col.family, width: columnWidth(col, prof) });
    const hint = hintedWidths.get(col.name);
    return userWidths.get(col.name) || (hint && hint.width) || columnWidth(col, null);
  }

  // The width worked out from the count of letters cuts a name of wide letters (m, W), of another script or beside the
  // decimal glyph: such a name is measured once on screen and its column gets the room it needs (at most 320 px), kept
  // in its width hint. A header pointed at or picked keeps room for its buttons and is measured later; a column the
  // user sized keeps its width (agent finish2, wave 16).
  let fitFrame = 0;
  function fitNames() {
    fitFrame = 0;
    if (!api) return;
    const wider = [];
    for (const header of headers) {
      const col = header.column && columns[indexOf(header.column)];
      const hint = col && hintFor(col);
      if (!hint || hint.fitted || userWidths.has(col.name) || !header.cell.isConnected) continue;
      if (header.cell.matches(':hover, :focus-within, .cd-picked, .cd-filtered')) continue;
      const name = header.root.querySelector('.cd-head-name');
      if (!name || !name.clientWidth) continue;
      hint.fitted = true;
      const over = Math.ceil(name.scrollWidth - name.clientWidth);
      if (over <= 0 || hint.width >= 320) continue;
      hint.width = Math.min(320, hint.width + over + 2);
      wider.push({ key: header.column.getColId(), newWidth: hint.width });
    }
    if (wider.length) api.setColumnWidths(wider);
  }
  const fitSoon = () => {
    if (!fitFrame && typeof requestAnimationFrame === 'function') fitFrame = requestAnimationFrame(() => requestAnimationFrame(fitNames));
  };

  const isTicked = (p) => p.data !== undefined && ticked.has(String(p.data[0]));

  /** The narrow first column of tick boxes. */
  function tickDef() {
    return {
      colId: 'tick', headerName: '', width: 34, pinned: 'left', sortable: false, resizable: false, editable: false,
      headerComponentParams: {},
      cellClass: 'cd-tick',
      cellClassRules: { 'cd-ticked': isTicked },
      cellRenderer: (p) => {
        const box = make('span', 'cd-tick-box');
        box.setAttribute('role', 'checkbox');
        box.setAttribute('aria-label', 'Select this row');
        box.setAttribute('aria-checked', isTicked(p) ? 'true' : 'false');
        return box;
      },
    };
  }

  function columnDefs(sort) {
    const defs = dataDefs(sort);
    return canPickRows ? [tickDef(), ...defs] : defs;
  }

  function dataDefs(sort) {
    return columns.map((col, i) => {
      const order = sort.findIndex((s) => s.col === col.name);
      return {
        colId: `c${i}`,
        headerName: col.name,
        width: widthOf(col),
        sort: order < 0 ? null : sort[order].dir,
        sortIndex: order < 0 ? null : order,
        cellClass: col.family === 'int' || col.family === 'decimal' ? 'cd-num' : undefined,
        valueGetter: (p) => (p.data === undefined ? undefined : shown(p.data, i)),
        valueFormatter: (p) => {
          if (p.data === undefined) return '';
          return isBlank(p.value) ? 'blank' : displayText(p.value, col.family, labelNumbers[i], col.format, col.currency);
        },
        valueSetter: (p) => edit(p.data, i, p.newValue),
        cellEditorParams: (p) => ({ value: editText(p.value) }),
        cellRendererSelector: (p) => (hasEdgeSpace(p.value) ? { component: EdgeSpaces } : undefined),
        cellClassRules: {
          'cd-blank': (p) => p.data !== undefined && isBlank(p.value),
          'cd-edited': (p) => p.data !== undefined && isEdited(p.data, i),
          'cd-rejected': (p) => rejected !== null && p.data !== undefined && rejected === cellKey(p.data[0], col.name),
          'cd-picked': () => selected.has(col.name),
          'cd-cellpick': (p) => p.data !== undefined && picks.cellOn(p.data[0], col.name),
          'cd-ticked': isTicked,
        },
      };
    });
  }

  /**
   * Header content inside AG's own header cell (which keeps sorting, resizing and keyboard handling).
   * Live headers repaint themselves through paintHeaders(); api.refreshHeader() would rebuild every cell.
   */
  class ColumnHeader {
    init(params) {
      this.root = make('div', 'cd-head');
      this.cell = params.eGridHeader;
      this.filled = make('i');
      this.fill = make('div', 'cd-fill');
      this.fill.append(this.filled);
      // A click anywhere but the resize handle, Enter (AG also sorts on both) or Space selects the column.
      this.pick = (event) => {
        const skip = event.type === 'click' ? event.target.closest(HEAD_OWN) : event.key !== 'Enter' && event.key !== ' ';
        if (skip) return;
        if (event.key === ' ') event.preventDefault();
        select(indexOf(this.column), event);
      };
      // With Shift or Cmd/Ctrl the click only selects: it is kept from AG, which would sort.
      this.pickMore = (event) => {
        if (!(event.shiftKey || event.metaKey || event.ctrlKey) || event.target.closest(HEAD_OWN)) return;
        event.stopPropagation();
        select(indexOf(this.column), event);
      };
      // The menu opens under the header: from its button, a right-click, or the menu key (Shift+F10).
      this.menu = (event) => {
        const col = columns[indexOf(this.column)];
        if (!col) return;
        event.preventDefault();
        event.stopPropagation();
        const box = this.cell.getBoundingClientRect();
        const byPointer = event.type === 'contextmenu' && (event.clientX || event.clientY);
        opts.onColumnMenu(byPointer ? { x: event.clientX, y: event.clientY } : { x: box.left, y: box.bottom }, col.name);
      };
      if (hasMenu) {
        this.button = make('button', 'cd-head-menu');
        this.button.type = 'button';
        this.button.tabIndex = -1; // by keyboard: the menu key on the header (AG owns Tab inside the header row)
        this.button.append(icon('', [14, 14], [['', MENU_ICON]]));
        this.button.addEventListener('click', this.menu);
        this.cell.append(this.button);
        this.cell.addEventListener('contextmenu', this.menu);
      }
      this.filter = picks.button(); // the column filter (grid-filters.js), top right of the header cell
      if (this.filter) this.cell.append(this.filter);
      this.cell.append(this.fill); // on the header cell itself, so it runs along the cell's bottom edge
      this.cell.addEventListener('click', this.pickMore, true);
      this.cell.addEventListener('click', this.pick);
      this.cell.addEventListener('keydown', this.pick);
      headers.add(this);
      this.refresh(params);
    }

    getGui() {
      return this.root;
    }

    refresh(params) {
      this.column = params.column;
      this.paint();
      return true;
    }

    paint() {
      const col = columns[indexOf(this.column)];
      if (!col) return;
      const prof = profiles.get(col.name);
      const rows = profile ? profile.rows : 0;
      const bars = miniBars(prof, rows);
      const top = make('div', 'cd-head-top');
      const family = make('span', 'cd-sr', `, ${FAMILY_NAMES[col.family] || FAMILY_NAMES.other}`);
      top.append(icon('cd-type', [14, 14], [['', GLYPHS[col.family] || GLYPHS.other]]), make('span', 'cd-head-name', col.name), family);
      const on = picks.barsOf(col.name);
      const chart = icon('cd-mini', [MINI.width, MINI.height], [
        ['', bars.filter((b, i) => !b.rest && !on.has(i)).map(barPath).join('')],
        ['cd-mini-rest', bars.filter((b, i) => b.rest && !on.has(i)).map(barPath).join('')],
        ['cd-mini-on', bars.filter((b, i) => on.has(i)).map(barPath).join('')],
      ]);
      chart.setAttribute('preserveAspectRatio', 'none');   // narrowed beside the menu button, its bars stay full height (page.css)
      picks.bindBars(chart, col.name, bars, this.cell);
      picks.paintButton(this.filter, col.name, filtered.has(col.name));
      this.filled.style.width = prof && rows ? `${clamp(((rows - (prof.blank || 0)) / rows) * 100, 0, 100)}%` : '0';
      this.cell.classList.toggle('cd-picked', selected.has(col.name));
      this.root.title = describeColumn(col, prof, rows);
      if (this.button) this.button.setAttribute('aria-label', `Menu for the column ${col.name}`);
      this.root.replaceChildren(top, chart);
      fitSoon();   // a name its worked-out width cuts gets its room (fitNames)
    }

    destroy() {
      headers.delete(this);
      this.fill.remove();
      if (this.button) this.button.remove();
      if (this.filter) this.filter.remove();
      this.cell.removeEventListener('contextmenu', this.menu);
      this.cell.classList.remove('cd-picked');
      this.cell.removeEventListener('click', this.pickMore, true);
      this.cell.removeEventListener('click', this.pick);
      this.cell.removeEventListener('keydown', this.pick);
    }
  }

  function paintHeaders() {
    for (const header of headers) header.paint();
  }

  const loader = createLoader({
    fetchPage: (job, signal) => Promise.resolve(opts.fetchRows({ offset: job.offset, limit: job.limit, sort: job.sort, signal })).then((page) => {
      if (!page || !Array.isArray(page.rows)) throw new Error('Rows unreadable.');
      return page;
    }),
    viewport: () => (api ? [api.getFirstDisplayedRowIndex(), api.getLastDisplayedRowIndex()] : [0, 0]),
    // Rows never change under an open editor: the page holding them waits until typing stops.
    hold: (job) => (api.getEditingCells() || []).some((cell) => cell.rowIndex >= job.offset && cell.rowIndex < job.offset + job.limit),
    onPage(page, job) {
      known = lastRow(page, job.offset) ?? known;
      bar.hidden = true;
      markEdited(page);
      if (!typed.size) return;
      const rids = new Set(page.rows.map((row) => String(row[0])));
      for (const [key, entry] of typed) {
        if (entry.savedAt !== null && entry.savedAt < job.seq && rids.has(entry.rid)) typed.delete(key);
      }
    },
    onGiveUp(error) {
      // What the app itself said (a full disk, a case open elsewhere) is passed on in its words.
      const said = error && error.code && typeof error.message === 'string' ? error.message : '';
      barText.textContent = said ? `Rows not loaded. ${said}` : 'Rows not loaded.';
      bar.hidden = false;
    },
  });

  // A block the server would cut (a AUGER_PAGE_MAX under 200) would leave rows of the block empty: ask for no more.
  const BLOCK = Math.max(1, Math.min(BLOCK_ROWS, LIMITS.PAGE_MAX || BLOCK_ROWS));

  function lastRow(page, offset) {
    if (Number.isFinite(page.matched)) return page.matched;
    if (Number.isFinite(page.total)) return page.total;
    return page.rows.length < BLOCK ? offset + page.rows.length : undefined;
  }

  const datasource = () => ({
    getRows(params) {
      loader.want(params.startRow, BLOCK, toSort(params.sortModel, columns), {
        done: (page) => params.successCallback(page.rows, lastRow(page, params.startRow)),
        fail: () => params.failCallback(),
      });
    },
  });

  loader.want(0, BLOCK, opts.sort || []); // the first page is on its way before AG Grid has even been built
  api = window.agGrid.createGrid(view, {
    theme: gridTheme(),
    rowModelType: 'infinite',
    datasource: datasource(),
    cacheBlockSize: BLOCK,
    maxBlocksInCache: 20,
    blockLoadDebounceMillis: 80,
    maxConcurrentDatasourceRequests: 24, // every block reaches the loader, which sets order and pace
    infiniteInitialRowCount: known || 1,
    getRowId: (p) => String(p.data[0]),
    columnDefs: columnDefs(opts.sort || []),
    defaultColDef: {
      sortable: true,
      resizable: true,
      suppressMovable: true,
      suppressHeaderMenuButton: true,
      suppressHeaderFilterButton: true,
      suppressHeaderContextMenu: true,
      cellDataType: false,
      editable: canEdit ? (p) => p.data !== undefined : false,
      cellEditor: 'agTextCellEditor',
      suppressKeyboardEvent: (p) => !p.editing && (rowKey(p.event) !== null
        || (passKeys.includes(p.event.key) && !p.event.metaKey && !p.event.ctrlKey && !p.event.altKey)),
      headerComponentParams: { innerHeaderComponent: ColumnHeader },
      tooltipValueGetter: (p) => p.valueFormatted ?? p.value,
    },
    rowHeight: parseFloat(getComputedStyle(host).getPropertyValue('--row')) || 28,
    headerHeight: HEADER_HEIGHT,
    rowClassRules: { 'cd-row-loading': (p) => p.data === undefined },
    animateRows: false,
    suppressMovableColumns: true,
    suppressNoRowsOverlay: true,
    enterNavigatesVerticallyAfterEdit: true,
    suppressStartEditOnTab: true,
    stopEditingWhenCellsLoseFocus: true,
    preventDefaultOnContextMenu: typeof opts.onCellMenu === 'function',
    tooltipShowMode: 'whenTruncated',
    tooltipShowDelay: 600,
    onSortChanged(event) {
      if (event.source !== 'uiColumnSorted' && event.source !== 'api') return;
      picks.clear();
      loader.restart();
      holdCount();
      api.ensureIndexVisible(0, 'top');
      loader.want(0, BLOCK, sortNow());
      if (opts.onSortChange) opts.onSortChange(sortNow());
    },
    onColumnResized(event) {
      if (!event.finished || !event.column || (event.source !== 'uiColumnResized' && event.source !== 'autosizeColumns')) return;
      const col = columns[indexOf(event.column)];
      if (col) userWidths.set(col.name, event.column.getActualWidth());
    },
    onCellFocused() {
      const cell = handle.getSelection();
      if (cell && opts.onFocusCell) opts.onFocusCell(cell);
    },
    onCellContextMenu(event) {
      const col = columns[indexOf(event.column)];
      if (!opts.onCellMenu || !col || event.data === undefined) return;
      opts.onCellMenu(event.event, { rid: event.data[0], col: col.name, value: event.value });
    },
    onCellClicked(event) {
      if (event.column.getColId() === 'tick') tick(event.rowIndex, event.event.shiftKey);
    },
    onCellEditingStarted: hideNote,
    onCellEditingStopped: () => loader.resume(),
    onBodyScroll: hideNote,
  });
  api.setGridAriaProperty('label', 'Table rows');
  keepTyping(host, api, { editable: canEdit, passKeys });   // typed into a row still loading: kept and typed in once it is there

  function sortNow() {
    const state = api.getColumnState().filter((s) => s.sort).sort((a, b) => (a.sortIndex || 0) - (b.sortIndex || 0));
    return toSort(state, columns);
  }

  /** Start on the pages under the viewport right away; AG asks for them once its debounce has passed. */
  function warm() {
    const sort = sortNow();
    const first = Math.max(0, api.getFirstDisplayedRowIndex());
    const last = Math.max(first, api.getLastDisplayedRowIndex());
    for (let offset = first - (first % BLOCK); offset <= last; offset += BLOCK) loader.want(offset, BLOCK, sort);
  }

  /** A new cache starts at the row count the grid was created with; put back the latest one. */
  function holdCount() {
    if (known && api.getDisplayedRowCount() !== known) api.setRowCount(known, true);
  }

  function repaint() {
    api.refreshCells({ force: true });
  }

  /** Drop every cached row and fetch again; a new table also starts from its first row and column. */
  function refetch(newTable) {
    hideNote();
    untickAll();
    picks.clear();
    typed.clear();
    before.clear();
    loader.restart();
    if (newTable) known = null;
    api.setGridOption('datasource', datasource());
    if (newTable) {
      api.ensureIndexVisible(0, 'top');
      api.ensureColumnVisible('c0', 'start');
    } else {
      holdCount();
    }
    warm();
  }

  /** What a key means for whole rows: 'tick', 'delete', or null when it is not one of the row keys. */
  function rowKey(event) {
    const mod = event.metaKey || event.ctrlKey;
    if (canPickRows && event.key === ' ' && event.shiftKey && !mod) return 'tick';
    if (opts.onDeleteRows && (event.key === 'Backspace' || event.key === 'Delete') && mod) return 'delete';
    return null;
  }

  /** Tick or untick the row at this index; with `range`, every loaded row from the last tick to this one. */
  function tick(rowIndex, range) {
    const node = api.getDisplayedRowAtIndex(rowIndex);
    if (!canPickRows || !node || node.data === undefined) return;
    const on = !ticked.has(String(node.data[0]));
    const from = range && tickAnchor !== null ? tickAnchor : rowIndex;
    for (let i = Math.min(from, rowIndex); i <= Math.max(from, rowIndex); i += 1) {
      const row = api.getDisplayedRowAtIndex(i);
      if (!row || row.data === undefined) continue;
      if (on) ticked.set(String(row.data[0]), row.data[0]);
      else ticked.delete(String(row.data[0]));
    }
    tickAnchor = rowIndex;
    repaint();
    opts.onPickRows([...ticked.values()]);
  }

  function untickAll() {
    tickAnchor = null;
    if (!ticked.size) return;
    ticked.clear();
    repaint();
    opts.onPickRows([]);
  }

  function select(i, event) {
    const col = columns[i];
    if (!col) return;
    let name = col.name;
    if (event && event.shiftKey && selectAnchor !== null && columns[selectAnchor]) {
      const [from, to] = [Math.min(selectAnchor, i), Math.max(selectAnchor, i)];
      selected = new Set(columns.slice(from, to + 1).map((c) => c.name));
    } else if (event && (event.metaKey || event.ctrlKey) && event.type === 'click') {
      if (selected.delete(col.name)) name = [...selected].pop() || null;
      else selected.add(col.name);
      selectAnchor = i;
    } else {
      selected = new Set([col.name]);
      selectAnchor = i;
    }
    paintHeaders();
    repaint();
    if (opts.onSelectColumn) opts.onSelectColumn(name, columns.filter((c) => selected.has(c.name)).map((c) => c.name));
  }

  const sameText = (row, i, text) => (text === null ? '' : text) === editText(shown(row, i));

  /** Show a new value in a cell at once, until `settle` hears how sending it went. */
  function hold(row, i, text, keep = 200) {
    const key = cellKey(row[0], columns[i].name);
    if (!before.has(key)) before.set(key, row[i + 1]);
    const entry = { rid: String(row[0]), text, savedAt: null };
    typed.delete(key);
    typed.set(key, entry);
    for (const [oldKey, old] of typed) {
      if (typed.size <= keep) break;
      if (old.savedAt !== null) typed.delete(oldKey);
    }
    return { key, entry, rid: row[0], i };
  }

  /** Cells shown ahead of the server: kept once `send` succeeds, put back (with its message) when it is refused. */
  function settle(held, send) {
    const sentAt = loader.now();
    Promise.resolve().then(send).then(
      () => { for (const cell of held) cell.entry.savedAt = sentAt; }, // any page fetched after the edit was sent now replaces what was typed
      (error) => {
        const mine = held.filter((cell) => typed.get(cell.key) === cell.entry); // not typed over since, nor another table by now
        for (const cell of mine) typed.delete(cell.key);
        if (mine.length) showNote(mine[0].rid, mine[0].i, error);
      },
    );
  }

  /** valueSetter: show what was typed at once, send it, and put the old value back if it is refused. */
  function edit(row, i, input) {
    const text = isBlank(input) ? null : String(input);
    if (sameText(row, i, text)) return false;
    hideNote();
    settle([hold(row, i, text)], () => opts.onEditCell({ rid: row[0], col: columns[i].name, text, was: row[i + 1] }));
    return true;
  }

  /** Cells pasted with a cell focused fill the grid from there, rightwards and downwards. */
  function paste(at, block) {
    const order = api.getAllDisplayedColumns().map(indexOf);
    const first = order.indexOf(indexOf(at.column));
    const cells = [];
    let leftOut = 0;
    block.forEach((line, down) => {
      const node = api.getDisplayedRowAtIndex(at.rowIndex + down);
      line.forEach((value, right) => {
        const i = order[first + right];
        if (!node || node.data === undefined || i === undefined) leftOut += 1;
        else cells.push({ row: node.data, i, text: isBlank(value) ? null : String(value) });
      });
    });
    const changes = cells.filter((cell) => !sameText(cell.row, cell.i, cell.text));
    if (!changes.length && !leftOut) return;
    hideNote();
    if (cells.length === 1 && !leftOut) {
      edit(changes[0].row, changes[0].i, changes[0].text);
      repaint();
      return;
    }
    const sent = changes.map((cell) => ({ rid: cell.row[0], col: columns[cell.i].name, text: cell.text, was: cell.row[cell.i + 1] }));
    const held = changes.map((cell) => hold(cell.row, cell.i, cell.text, LIMITS.PASTE_CELLS + 200));
    settle(held, () => opts.onPasteCells(sent, { leftOut }));
    repaint();
  }

  function showNote(rid, i, error) {
    rejected = cellKey(rid, columns[i].name);
    repaint();
    const message = error && typeof error.message === 'string' && error.message ? error.message : 'Not saved.';
    noteText.replaceChildren(make('strong', '', 'Not saved. '), message, error && error.hint ? make('span', 'cd-note-hint', ` ${error.hint}`) : '');
    note.hidden = false;
    const cell = view.querySelector(`.ag-row[row-id="${CSS.escape(String(rid))}"] .ag-cell[col-id="c${i}"]`);
    const box = host.getBoundingClientRect();
    const at = cell ? cell.getBoundingClientRect() : { left: box.left + 8, top: box.bottom - 8, bottom: box.bottom - 8 };
    const above = at.top - box.top - note.offsetHeight - 4;
    note.style.left = `${clamp(at.left - box.left, 4, Math.max(4, box.width - note.offsetWidth - 4))}px`;
    note.style.top = `${above >= HEADER_HEIGHT ? above : at.bottom - box.top + 4}px`;
    clearTimeout(noteTimer);
    noteTimer = setTimeout(hideNote, 8000);
  }

  function hideNote() {
    if (rejected === null) return;
    rejected = null;
    clearTimeout(noteTimer);
    note.hidden = true;
    repaint();
  }

  const handle = {
    setColumns(next) {
      const same = (a, b) => a.name === b.name && a.type === b.type && a.family === b.family && a.role === b.role;
      if (next.length === columns.length && next.every((col, i) => same(col, columns[i]))) return;
      const sort = sortNow();
      const sameLayout = next.length === columns.length && next.every((col, i) => col.name === columns[i].name);
      const retyped = next.filter((col) => columns.some((was) => was.name === col.name && was.family !== col.family));
      columns = [...next];
      labelNumbers = columns.map((col) => isLabelNumber(col, profiles.get(col.name)));
      selected = new Set(columns.filter((col) => selected.has(col.name)).map((col) => col.name));
      selectAnchor = null;
      api.setGridOption('columnDefs', columnDefs(sort.filter((s) => columns.some((col) => col.name === s.col))));
      // a column of another type now: its width from a profile of that type, when one is already here (agent page)
      const widths = retyped.filter((col) => !userWidths.has(col.name) && hintFor(col))
        .map((col) => ({ key: `c${columns.indexOf(col)}`, newWidth: hintFor(col).width }));
      if (widths.length) api.setColumnWidths(widths);
      if (!sameLayout) refetch(false);
    },

    setProfile(next) {
      profile = next || null;
      profiles = profileIndex(profile);
      // the bars of the header charts change: picked bars go over to the new bars of the same values (agent page)
      picks.carryBars((name) => miniBars(profiles.get(name), profile ? profile.rows : 0));
      const labels = columns.map((col) => isLabelNumber(col, profiles.get(col.name)));
      const relabelled = labels.some((label, i) => label !== labelNumbers[i]);
      labelNumbers = labels;
      const hints = [];
      columns.forEach((col, i) => {
        const fresh = fits(col, profiles.get(col.name)) && !hintFor(col);
        const width = widthOf(col);
        if (fresh && !userWidths.has(col.name)) hints.push({ key: `c${i}`, newWidth: width });
      });
      if (hints.length) api.setColumnWidths(hints);
      paintHeaders();
      if (relabelled) repaint();
    },

    setEdits(edits) {
      handEdits = editKeys(edits);
      repaint();
    },

    setSort(sort) {
      const wanted = (sort || []).filter((s) => columns.some((col) => col.name === s.col));
      if (JSON.stringify(wanted) === JSON.stringify(sortNow())) return;
      api.applyColumnState({
        state: wanted.map((s, order) => ({ colId: `c${columns.findIndex((col) => col.name === s.col)}`, sort: s.dir, sortIndex: order })),
        defaultState: { sort: null },
      });
    },

    selectColumn(name, names = [name]) {
      const i = columns.findIndex((col) => col.name === name);
      const next = columns.filter((col) => names.includes(col.name)).map((col) => col.name);
      if (next.length === selected.size && next.every((n) => selected.has(n))) return;
      if (i >= 0) api.ensureColumnVisible(`c${i}`);
      selected = new Set(next);
      selectAnchor = i >= 0 ? i : null;
      paintHeaders();
      repaint();
    },

    focus() {
      const at = api.getFocusedCell();
      api.setFocusedCell(at ? at.rowIndex : Math.max(0, api.getFirstDisplayedRowIndex()), at ? at.column : 'c0');
    },

    refresh() {
      untickAll();
      picks.clearCells();   // picked bars stay: the new profile carries them over (setProfile; agent page)
      api.refreshInfiniteCache();
      loader.restart();
      warm();
    },

    reset() {
      refetch(true);
    },

    getSelection() {
      const at = api.getFocusedCell();
      const node = at ? api.getDisplayedRowAtIndex(at.rowIndex) : null;
      const i = at ? indexOf(at.column) : -1;
      if (!node || node.data === undefined || !columns[i]) return null;
      return { rid: node.data[0], col: columns[i].name, value: shown(node.data, i) };
    },

    clearRows: untickAll,

    setFiltered(names) {
      const next = new Set(names || []);
      if (next.size === filtered.size && [...next].every((name) => filtered.has(name))) return;
      filtered = next;
      paintHeaders();
    },

    clearPicks: () => picks.clear(),

    destroy() {
      clearTimeout(noteTimer);
      typed.clear(); // answers to edits still on their way find nothing to do
      picks.destroy();
      loader.restart();
      api.destroy();
      host.remove();
    },
  };

  retry.addEventListener('click', () => handle.refresh());
  note.addEventListener('click', hideNote);
  // Cmd/Ctrl+C on a focused cell copies its value (text selected inside an editor copies as usual).
  host.addEventListener('copy', (event) => {
    const cell = event.target.tagName === 'INPUT' ? null : handle.getSelection();
    if (!cell) return;
    event.clipboardData.setData('text/plain', editText(cell.value));
    event.preventDefault();
  });
  // Cmd/Ctrl+V on a focused cell of a grid that can be edited: one value goes into the cell, cells copied from a
  // spreadsheet fill the grid from there. The page's own paste (a new table) then does not run.
  host.addEventListener('paste', (event) => {
    const at = canEdit && event.target.tagName !== 'INPUT' && event.target.closest('.ag-cell') ? api.getFocusedCell() : null;
    const text = at && columns[indexOf(at.column)] && event.clipboardData ? event.clipboardData.getData('text/plain') : '';
    if (!text) return;
    const block = parseCells(text);
    const single = block.length === 1 && block[0].length === 1;
    if (!single && typeof opts.onPasteCells !== 'function') return;
    event.preventDefault();
    event.stopPropagation();
    if (block.reduce((sum, line) => sum + line.length, 0) > LIMITS.PASTE_CELLS) {
      showNote(null, indexOf(at.column), { message: `Over ${limitSaid('PASTE_CELLS', 'cells')}: too many to paste here.`, hint: 'Paste outside the rows for a new table.' });
      return;
    }
    paste(at, block);
  });
  // The menus by keyboard: Shift+F10, or the menu key where a keyboard has one, on a cell or a header. A browser
  // on a Mac sends no context-menu event for either, so the grid opens the menu itself, under the cell.
  host.addEventListener('keydown', (event) => {
    if (!(event.key === 'ContextMenu' || (event.key === 'F10' && event.shiftKey)) || event.target.tagName === 'INPUT') return;
    const cellEl = event.target.closest('.ag-cell');
    const headEl = event.target.closest('.ag-header-cell');
    const box = (cellEl || headEl || host).getBoundingClientRect();
    const cell = cellEl && opts.onCellMenu ? handle.getSelection() : null;
    const col = headEl && opts.onColumnMenu ? columns[Number((headEl.getAttribute('col-id') || '').slice(1))] : null;
    if (!cell && !col) return;
    event.preventDefault();
    if (cell) opts.onCellMenu({ clientX: box.left + 8, clientY: box.bottom }, cell);
    else opts.onColumnMenu({ x: box.left, y: box.bottom }, col.name);
  });
  // Whole rows by keyboard: Shift+Space (or Space on the tick box) ticks the focused row, Cmd/Ctrl+Backspace
  // deletes the ticked rows, or the focused one when none is ticked.
  host.addEventListener('keydown', (event) => {
    const at = event.target.tagName !== 'INPUT' && event.target.closest('.ag-cell') ? api.getFocusedCell() : null;
    if (!at) return;
    const onBox = canPickRows && event.key === ' ' && at.column.getColId() === 'tick';
    const what = onBox ? 'tick' : rowKey(event);
    if (!what) return;
    event.preventDefault();
    event.stopPropagation();
    if (what === 'tick') {
      tick(at.rowIndex, false);
      return;
    }
    const node = api.getDisplayedRowAtIndex(at.rowIndex);
    const rids = ticked.size ? [...ticked.values()] : node && node.data !== undefined ? [node.data[0]] : [];
    if (rids.length) opts.onDeleteRows(rids);
  });
  // Keys the grid has just acted on end here, so app-wide shortcuts (Esc, Delete) do not fire as well.
  host.addEventListener('keydown', (event) => {
    const inEditor = event.target.tagName === 'INPUT';
    const acted = inEditor ? event.key === 'Escape' : canEdit && (event.key === 'Delete' || event.key === 'Backspace') && !!event.target.closest('.ag-cell');
    if (acted) event.preventDefault();
  });

  return handle;
}
