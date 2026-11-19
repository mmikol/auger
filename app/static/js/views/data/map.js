// The Map view: the same graph as Flow (flow-layout.js, graph.js), every node a code cell (SPEC 21, 24).
//
//   <MapView caseId tableId />   registered as views.js 'map'; rendered with key = tableId inside .dv-graph
//
//   language   the switch "pandas | SQL" in the Map bar (per EDA, in this browser; code-lang.js, code-store.js):
//              every cell of a form is written in that language (GET C/nodes/{id}/code?lang=); a cell the user
//              wrote keeps its own language and shows it as a badge ("pandas" / "SQL"). Run, Save, Reset and
//              Discard act in the cell's language; drafts are kept per language.
//   a cell     head: number, formal name (of the form it came from), the language badge (code the user wrote),
//              an unsaved mark, the rows leaving it, Discard (unsaved), Reset (back to the form it came from),
//              Save, Run; the code (code-editor.js: generated, or the user's), what it printed, and the one-line
//              error with its line marked
//   start      the table's start as a cell: a file's code is shown read only; a join, group by, pivot ... saved
//              as code becomes a Python table (PUT C/nodes/{id}/code); a Python table also picks its inputs
//   views      a chart or another view has no code: a small node, as in Flow
//   +          on every link: the add menu (add-menu.js); Python and Python table are added here, any other
//              operation opens its form in Flow
//
// Cmd/Ctrl+Enter (or Run) tries the code on the rows before that node and the table below shows the result
// (code-trial.js); Cmd/Ctrl+S (or Save) saves it: a step becomes a pandas step or a SQL step (Flow shows a
// "pandas" or "SQL" node with Reset to form). Unsaved code is kept per EDA and language in this browser
// (code-store.js): it survives Flow and back and a reload. The table below follows the selected cell.
// "Download .py" (pandas) and "Download .sql" (DuckDB): the whole pipeline as one script.
//
// Layout (layout.js): Horizontal = the graph left to right; Vertical = the cells in one column, top to bottom, as
// wide as the room (COLUMN.map.max at most), the tables read and made as rows of chips above / under their cell.
//
// Keys on a cell (not in its code): Left / Right (Vertical: Up / Down, and Right / Left across its chips) walk the cells, Enter goes into the code, Escape in the code
// comes back out, / or A adds after the selected cell, Delete removes a step.
//
// Selectors: .mp[data-lang]; li.mc[data-id=<step id> | start][data-op][data-lang] (.is-selected .is-unsaved
// .is-edited .is-broken .is-dim .is-off .is-readonly); .mc-title, .mc-edited.mc-lang[data-lang] (.is-other: not
// the switch's language), .mc-unsaved, .mc-rows, .mc-out, .mc-error; [data-act=run | save | reset | discard |
// remove-input]; .mc-inputs select (Add input); li.mc-view (a view); li.pp-end[data-id=end]; button.pp-add[data-at];
// .mp-bar .mp-lang (radios "pandas" / "SQL"), .mp-bar [data-act=script] (.py) and [data-act=script-sql] (.sql).

import { html, cx, Component, useEffect, useMemo, useRef, useState } from '../../lib.js';
import { isAbort, casePath } from '../../api.js';
import { useQuery } from '../../query.js';
import { useShortcut } from '../../shortcuts.js';
import { formatCount } from '../../format.js';
import { Button, Icon, IconButton, Segmented, Select } from '../../ui/index.js';
import { closeStepForm, getData, selectTable, setView, useData } from './state.js';
import { useCatalog, useEffects, useTable, useTables } from './queries.js';
import { removeStep, showBoard } from './actions.js';
import { boardLabel, isView, nodeIcon } from './boards.js';
import { AddMenu } from './add-menu.js';
import { flowRows, pipeline, place } from './flow-layout.js';
import { Graph, nodeBox, plusBox } from './graph.js';
import { useArrange } from './arrange.js';
import { TableNode } from './flow.js';
import { registerView } from './views.js';
import { CodeEditor } from './code-editor.js';
import { cellColumns, cellTables } from './code-columns.js';
import { CELL, cellHeight, draftOf, failure, lineCount, unsaved, visibleLines, withInputs } from './code-logic.js';
import { clearTrial, codeOf, getTrial, runStep, runTable, setDraft, setLang, setTrial, useDrafts, useLang } from './code-store.js';
import { resetStepCode, resetTableCode, savePythonTable, saveSqlTable, saveStepCode, saveTableCode } from './code-actions.js';
import { LANGS, badgeOf, cellLang, countUnsaved, saveTarget, scriptPath, stepLang, tableLang } from './code-lang.js';
import { COLUMN, chipsHeight, columnWidth, useLayout, useRoom, walkChips, withChips } from './layout.js';
import { NodeName } from './node-names.js';
import { isMetricView } from './metric-logic.js';

const SMALL = { w: 208, h: 60 };
const END = { w: 168, h: 60 };
const GAP = { gapX: 56, gapY: 28, port: 19 };
const KIND_ICONS = { source: 'file', join: 'join', append: 'stack', group: 'summarize', pivot: 'pivot', unpivot: 'unpivot', sql: 'sql', python: 'sql', branch: 'branch' };

const same = (a, b) => a === b;

/** The tables made from this one, directly or through others: they cannot be its inputs. */
function madeFrom(tables, tableId) {
  const out = new Set();
  let grew = true;
  while (grew) {
    grew = false;
    for (const t of tables) {
      if (!out.has(t.id) && (t.inputs || []).some((id) => id === tableId || out.has(id))) { out.add(t.id); grew = true; }
    }
  }
  return out;
}

/** Inputs as POST / PATCH C/nodes take them: a kept input is still read at the step it was read at. */
function withSpots(table, ids) {
  return ids.map((id) => {
    const at = table.inputs.indexOf(id);
    return at >= 0 && table.at && table.at[at] ? { table: id, at: table.at[at] } : id;
  });
}

function sizeLabel(table) {
  if (!table || table.rows == null || !table.columns) return '';
  return `${formatCount(table.rows)} × ${formatCount(table.columns.length)}`;
}

/** One Python cell. Rendered again only when its own props change (60 cells type and scroll smoothly). */
class Cell extends Component {
  shouldComponentUpdate(next) {
    const { n, ...rest } = next;
    const was = this.props;
    if (n.x !== was.n.x || n.y !== was.n.y || n.w !== was.n.w || n.h !== was.n.h) return true;
    return Object.keys(rest).some((key) => !same(rest[key], was[key]));
  }

  render({ n, id, op, lang, badge, other, index, title, icon, edited, editedFrom, code, dirty, readOnly, canReset, rows, run, error, selected, dim, off, broken, lines, inputs, inputChoices, act, tableId, name, pyHref = null, sqlHref = null }) {
    const area = (el) => { act.current.areas[id] = el; };
    const shown = run && run.error ? run.error : error;
    const printed = run && run.printed && run.printed.length ? run.printed : null;
    return html`<li class=${cx('mc fg-node', selected && 'is-selected', dirty && 'is-unsaved', edited && 'is-edited', broken && 'is-broken', dim && 'is-dim', off && 'is-off', readOnly && 'is-readonly')}
        ...${nodeBox(n)} data-op=${op} data-lang=${lang} tabIndex=${selected ? 0 : -1} aria-current=${selected ? 'true' : undefined} aria-label=${title}
        onClick=${(event) => { if (!event.target.closest('button, select, textarea')) act.current.select(id, { keep: true }); }}
        onKeyDown=${(event) => act.current.cellKey(event, id)}>
      <header class="mc-head">
        ${index !== null && html`<span class="mc-n">${index + 1}</span>`}
        <${Icon} name=${icon} size=${14} class="pb-icon" />
        ${id === 'base' ? html`<span class="mc-title" title=${title}>${title}</span>`
          : html`<${NodeName} tableId=${tableId} stepId=${id} name=${name} formal=${title} cls="mc-title" />`}
        ${badge && html`<span class=${cx('mc-edited mc-lang', other && 'is-other')} data-lang=${lang} data-tip=${editedFrom || undefined}>${badge}</span>`}
        ${dirty && html`<span class="mc-unsaved" role="status" aria-label="Unsaved" data-tip="Unsaved">●</span>`}
        <span class="mc-rows">${rows != null ? `${formatCount(rows)} rows` : ''}</span>
        <div class="mc-tools">
          ${pyHref && html`<${Button} size="sm" variant="ghost" icon="download" href=${pyHref} download="" data-act="metric-script" data-tip="Download .py">.py<//>`}
          ${sqlHref && html`<${Button} size="sm" variant="ghost" icon="download" href=${sqlHref} download="" data-act="metric-script-sql" data-tip="Download .sql">.sql<//>`}
          ${dirty && html`<${IconButton} size="sm" icon="close" label="Discard" data-act="discard" onClick=${() => act.current.discard(id)} />`}
          ${canReset && html`<${Button} size="sm" variant="ghost" data-act="reset" onClick=${() => act.current.reset(id)}>Reset<//>`}
          ${!readOnly && html`<${Button} size="sm" data-act="save" keys="mod+s" disabled=${!dirty} onClick=${() => act.current.save(id)}>Save<//>`}
          ${!readOnly && html`<${Button} size="sm" variant="primary" icon="play" data-act="run" keys="mod+enter" busy=${!!(run && run.busy)} onClick=${() => act.current.run(id)}>Run<//>`}
        </div>
      </header>
      ${inputs && html`<div class="mc-inputs" role="group" aria-label="Inputs">
        ${inputs.map((input, i) => html`<span class="mc-input" key=${`${input.id}:${i}`}>
          <${Icon} name="table" size=${12} /><span class="mc-input-name">${input.name}</span>
          <button type="button" class="mc-input-x" data-act="remove-input" aria-label=${`Remove ${input.name}`} onClick=${() => act.current.inputs(id, i, null)}>
            <${Icon} name="close" size=${10} /></button>
        </span>`)}
        ${inputChoices.length > 0 && html`<${Select} size="sm" class="mc-add-input" label="Add input" placeholder="Add input" value=${null}
          options=${inputChoices} onChange=${(value) => act.current.inputs(id, null, value)} />`}
      </div>`}
      <${CodeEditor} value=${code} lang=${lang} rows=${visibleLines(lines)} readOnly=${readOnly} errorLine=${shown ? shown.line : null}
        errorText=${shown ? shown.message : null} columns=${() => act.current.columns(id)} tables=${() => act.current.tables(id)}
        label=${`Code: ${title}`} innerRef=${area}
        onChange=${(text) => act.current.edit(id, text)} onRun=${() => act.current.run(id)} onSave=${() => act.current.save(id)}
        onEscape=${() => act.current.leave(id)} onFocus=${() => act.current.select(id, { keep: true })} />
      ${printed && html`<pre class="mc-out" aria-label="Printed">${printed.join('\n')}</pre>`}
      ${shown && html`<div class="mc-error" role="alert" title=${shown.message}><${Icon} name="error" size=${12} /><span>${shown.message}</span></div>`}
    </li>`;
  }
}

function useCode(caseId, table, lang) {
  const key = table ? JSON.stringify(['code', lang, caseId, table.id, table.hash || null, table.status || null, table.kind, table.params, table.inputs, table.at || null, table.steps]) : null;
  return useQuery(key, (signal) => codeOf(caseId, table.id, signal, lang));
}

export function MapView({ caseId, tableId }) {
  const table = useTable(tableId);
  const tables = useTables();
  const effects = useEffects(tableId).data;
  const catalog = useCatalog().data;
  const board = useData((s) => s.board);
  const form = useData((s) => s.stepForm);
  const lang = useLang(caseId);
  const pandasDrafts = useDrafts(caseId, 'pandas');
  const sqlDrafts = useDrafts(caseId, 'sql');
  const read = useCode(caseId, table, lang);
  const code = read.data;
  const [runs, setRuns] = useState({});
  const [adding, setAdding] = useState({ at: 'end', n: 0 });
  const root = useRef(null);
  const graphApi = useRef(null);
  const act = useRef({ areas: {} });
  const clicked = useRef(false);   // the selection was made inside the view: the keyboard is not moved
  // layout.js: Vertical = the cells in one column, top to bottom, like a notebook (the tables read and made as chips)
  const vertical = useLayout() === 'vertical';
  const room = useRoom(root, !!table);

  // ---- what each cell holds -----------------------------------------------------------------------------------
  const steps = table ? table.steps : [];
  const draftsIn = (cellLanguage) => (cellLanguage === 'sql' ? sqlDrafts : pandasDrafts);
  const entries = useMemo(() => {
    const out = new Map();
    if (code && code.id === tableId) {
      out.set('base', code.base);
      for (const entry of code.steps) out.set(entry.id, entry);
    }
    return out;
  }, [code, tableId]);
  const python = !!table && table.kind === 'python';
  /** The language of a cell's code: the server's word, else the cell's own (code the user wrote), else the switch. */
  const langOf = (cellId) => {
    const own = cellId === 'base' ? tableLang(table) : stepLang(steps.find((s) => s.id === cellId));
    return cellLang(entries.get(cellId), own, lang);
  };
  const draftIn = (cellId) => draftOf(draftsIn(langOf(cellId)), tableId, cellId);
  const codeOfCell = (cellId) => {
    const draft = draftIn(cellId);
    const entry = entries.get(cellId);
    return draft ? draft.code : entry ? entry.code : '';
  };

  const graph = useMemo(() => pipeline(table, tables, { draft: -1, chips: vertical }), [table, tables, vertical]);
  // the sizes: lines shown, printed lines, an error, per cell; the layout moves only when one of them changes
  const sizes = graph.nodes.map((n) => {
    if (n.type !== 'start' && n.type !== 'step') return n.type;
    if (n.type === 'step' && isView(n.step) && !isMetricView(n.step)) return 'view';   // a Metric view is a read-only cell (agent metric)
    const cellId = n.type === 'start' ? 'base' : n.id;
    const entry = entries.get(cellId);
    const run = runs[cellId];
    const printed = run && run.printed ? run.printed.length : 0;
    const error = !!((run && run.error) || (entry && entry.error) || (n.type === 'step' && table.error && table.error.step_id === n.id));
    return [visibleLines(lineCount(codeOfCell(cellId))), Math.min(printed, CELL.printed), error ? 1 : 0, n.type === 'start' && python ? 1 : 0].join(',');
  }).join(' ');
  const placed = useMemo(() => {
    const parts = sizes.split(' ');
    const byNode = new Map(graph.nodes.map((n, i) => [n.id, parts[i]]));
    const sizeOf = (n) => {
      const part = byNode.get(n.id) || '';
      if (n.type === 'input' || n.type === 'output' || part === 'view') return SMALL;
      if (n.type === 'end') return END;
      const [lines, printed, error, inputs] = part.split(',').map(Number);
      return { w: CELL.w, h: cellHeight({ lines, printed, error: !!error, inputs: !!inputs }) };
    };
    if (vertical) {
      const wide = columnWidth(room, COLUMN.map);
      return place(graph, { dir: 'down', w: wide, h: 60, gapX: 0, gapY: COLUMN.gapY, sizeOf: (n) => ({ w: wide, h: sizeOf(n).h + chipsHeight(n) }) });
    }
    return place(graph, { ...GAP, w: CELL.w, h: 60, sizeOf });
  }, [graph, sizes, vertical, room]);
  // Horizontal: where the person put the cells (arrange.js, agent drag); a cell is dragged by its head
  const { geo: shownGeo, drag, arrange } = useArrange({ tableId, view: 'map', geo: placed, on: !vertical, port: GAP.port, gapX: GAP.gapX, gapY: GAP.gapY,
    grip: '.mc-head, li.mc-view, li.fg-table, li.pp-end' });
  const counts = useMemo(() => flowRows(table, effects), [table, effects]);
  const byId = useMemo(() => new Map(tables.map((t) => [t.id, t])), [tables]);
  const blocked = useMemo(() => madeFrom(tables, tableId), [tables, tableId]);

  // ---- the selection, the forms and the dry run -------------------------------------------------------------------
  const cellOf = (nodeId) => (nodeId === 'start' ? 'base' : nodeId);
  const nodeOf = (cellId) => (cellId === 'base' ? 'start' : cellId);
  const selectedNode = board === 'start' ? 'start' : board || 'end';
  /** Select a node from inside the view: the keyboard stays where the person put it. */
  const pick = (nodeId) => {
    if (nodeId === selectedNode) return;
    clicked.current = true;
    showBoard(tableId, nodeId === 'end' ? null : nodeId);
  };

  // Drafts of steps that are no longer there (deleted in Flow, say) go: they would count as unsaved for ever.
  const stepIds = steps.map((s) => s.id).join(' ');
  useEffect(() => {
    const here = new Set(stepIds.split(' '));
    for (const { value } of LANGS) {
      const cells = draftsIn(value)[tableId] || {};
      for (const cellId of Object.keys(cells)) if (cellId !== 'base' && !here.has(cellId)) setDraft(caseId, tableId, cellId, null, value);
    }
  }, [stepIds]);

  // A form opened while Map shows (an operation picked from the add menu, Fix in the table below) is Flow's.
  const formSeen = useRef(false);
  useEffect(() => {
    if (!formSeen.current) {
      formSeen.current = true;
      if (form) closeStepForm();
      return;
    }
    if (form && !(form.quiet && form.stepId)) setView('flow');
  }, [form]);
  // the rows of a dry run belong to its cell: another selection, or leaving the view, puts the table back
  useEffect(() => {
    const trial = getTrial();
    if (trial && (trial.tableId !== tableId || nodeOf(trial.cellId) !== selectedNode)) clearTrial();
  }, [selectedNode, tableId]);
  useEffect(() => clearTrial, []);
  // The table changed (a save, Undo, a form in Flow): an old dry run says nothing about it.
  useEffect(() => { clearTrial(); }, [table && table.hash]);

  // A cell selected from elsewhere (Open in Map, a Python node just added) takes the keyboard into its code, as soon
  // as its code is there; one selected inside the view leaves the keyboard where it is.
  const wantFocus = useRef(null);
  useEffect(() => {
    wantFocus.current = clicked.current ? null : selectedNode;
    clicked.current = false;
  }, [selectedNode]);
  useEffect(() => {
    const want = wantFocus.current;
    const area = want && act.current.areas[cellOf(want)];
    if (!area || area.readOnly) return;
    wantFocus.current = null;
    requestAnimationFrame(() => { if (area.isConnected) area.focus({ preventScroll: true }); });
  });

  const live = useRef(null);
  live.current = { table, steps, entries, runs, catalog, graph, selectedNode, lang };
  const setRun = (cellId, value) => setRuns((old) => {
    const next = { ...old };
    if (value) next[cellId] = value;
    else delete next[cellId];
    return next;
  });
  const titleOf = (cellId) => {
    const { entries: known, steps: list, catalog: cat, table: t } = live.current;
    // code the user wrote from a form keeps the form's formal name; its language is the badge beside it
    if (cellId === 'base') {
      const kindOf = t.from && t.from.kind ? t.from.kind : t.kind;
      const kind = cat && cat.nodes.find((entry) => entry.kind === kindOf);
      return kind ? kind.label : (known.get('base') || {}).label || 'Start';
    }
    const step = list.find((s) => s.id === cellId);
    const was = step && step.from && cat ? cat.steps.find((entry) => entry.op === step.from.op) : null;
    return was ? was.label : step ? boardLabel(step, cat) : 'Step';
  };

  act.current = {
    areas: act.current.areas,
    select(cellId, { keep = false } = {}) {
      const nodeId = nodeOf(cellId);
      if (live.current.selectedNode === nodeId) return;
      if (keep) clicked.current = true;
      showBoard(tableId, nodeId === 'end' ? null : nodeId);
    },
    // every change of a cell is in its own language: its draft, the run, the save
    edit(cellId, text) {
      const { table: t, entries: known } = live.current;
      const entry = known.get(cellId);
      const was = draftIn(cellId);
      const inputs = was && was.inputs ? was.inputs : null;
      const clean = !!entry && text === entry.code && (!inputs || inputs.join('\n') === t.inputs.join('\n'));
      setDraft(caseId, tableId, cellId, clean ? null : { code: text, ...(inputs ? { inputs } : {}) }, langOf(cellId));
    },
    inputs(cellId, index, add) {
      const { table: t } = live.current;
      const was = draftIn(cellId);
      const now = was && was.inputs ? [...was.inputs] : [...t.inputs];
      if (add) now.push(add);
      else now.splice(index, 1);
      const text = withInputs(codeOfCell(cellId), now.length);
      const clean = text === (live.current.entries.get(cellId) || {}).code && now.join('\n') === t.inputs.join('\n');
      setDraft(caseId, tableId, cellId, clean ? null : { code: text, inputs: now }, langOf(cellId));
    },
    discard(cellId) {
      setDraft(caseId, tableId, cellId, null, langOf(cellId));
      setRun(cellId, null);
    },
    async run(cellId) {
      const { table: t } = live.current;
      if (isMetricView(live.current.steps.find((s) => s.id === cellId))) return;   // its values are the cards' (agent metric)
      const text = codeOfCell(cellId);
      const cellLanguage = langOf(cellId);
      act.current.select(cellId, { keep: true });
      setRun(cellId, { busy: true });
      try {
        let answer;
        if (cellId === 'base') {
          const draft = draftIn(cellId);
          answer = await runTable(caseId, withSpots(t, draft && draft.inputs ? draft.inputs : t.inputs), text, cellLanguage);
          if (!answer.ok) answer = { ok: false, ...failure(answer.error), printed: (answer.error && answer.error.printed) || [] };
        } else {
          answer = await runStep(caseId, tableId, cellId, text, cellLanguage);
          if (!answer.ok) answer = { ...answer, ...failure(answer) };
        }
        if (answer.ok) {
          setRun(cellId, { printed: answer.printed || [] });
          setTrial({ tableId, cellId, label: titleOf(cellId), columns: answer.columns, rows: answer.rows, total: answer.total, seconds: answer.seconds, n: Date.now() });
        } else {
          setRun(cellId, { error: { message: answer.message, line: answer.line }, printed: answer.printed || [] });
          clearTrial();
        }
      } catch (err) {
        if (isAbort(err)) { setRun(cellId, null); return; }
        const said = failure(err.data) || { message: err.message, line: null };
        setRun(cellId, { error: said, printed: (err.data && err.data.error && err.data.error.printed) || [] });
      }
    },
    async save(cellId) {
      const { table: t, entries: known } = live.current;
      const draft = draftIn(cellId);
      const entry = known.get(cellId);
      const cellLanguage = langOf(cellId);
      const how = saveTarget(cellId, t, cellLanguage);
      if (!draft || !entry || !how) return;
      setRun(cellId, { busy: true });
      try {
        if (how === 'step') await saveStepCode(tableId, cellId, draft.code, cellLanguage);
        else if (how === 'python') await savePythonTable(tableId, draft.code, draft.inputs ? withSpots(t, draft.inputs) : null);
        else if (how === 'sql') await saveSqlTable(tableId, draft.code);
        else await saveTableCode(tableId, draft.code, cellLanguage);
        setDraft(caseId, tableId, cellId, null, cellLanguage);
        setRun(cellId, null);
      } catch (err) {
        const said = failure(err.data) || { message: err.message, line: null };
        setRun(cellId, { error: said, printed: (err.data && err.data.error && err.data.error.printed) || [] });
      }
    },
    async reset(cellId) {
      for (const { value } of LANGS) setDraft(caseId, tableId, cellId, null, value);   // back to the form: no code is left
      setRun(cellId, null);
      try {
        if (cellId === 'base') await resetTableCode(tableId, lang);
        else await resetStepCode(tableId, cellId, lang);
      } catch { /* the store has said why */ }
    },
    // what a cell's editor completes (code-columns.js): the columns coming in, and for SQL the tables it reads
    columns: (cellId) => cellColumns(caseId, live.current.table, cellId),
    tables: (cellId) => cellTables(live.current.table, cellId, tables),
    leave(cellId) {
      const el = root.current && root.current.querySelector(`.fg-node[data-id="${CSS.escape(nodeOf(cellId))}"]`);
      if (el) el.focus({ preventScroll: true });
    },
    cellKey(event, cellId) {
      if (event.target.closest('textarea, input, select, button')) return;
      if (event.key === 'Enter') {
        const area = act.current.areas[cellId];
        if (area) { event.preventDefault(); area.focus(); }
      }
    },
  };

  // ---- keys on the cells ------------------------------------------------------------------------------------------
  const onCells = () => {
    const el = document.activeElement;
    return !getData().sheet && (!el || el === document.body || (!!root.current && root.current.contains(el) && !el.closest('textarea, input, select')));
  };
  const chain = graph.nodes.filter((n) => ['start', 'step', 'end'].includes(n.type)).map((n) => n.id);
  const walk = (by) => {
    const at = chain.indexOf(live.current.selectedNode);
    const next = chain[Math.min(Math.max(at + by, 0), chain.length - 1)];
    if (!next) return;
    pick(next);
    requestAnimationFrame(() => {
      const el = root.current && root.current.querySelector(`.fg-node[data-id="${CSS.escape(next)}"]`);
      if (el) el.focus({ preventScroll: true });
    });
  };
  const openAdd = (at) => setAdding((old) => ({ at: String(at), n: old.n + 1 }));
  useEffect(() => {
    if (!adding.n) return;
    const button = root.current && root.current.querySelector(`.pp-add[data-at="${adding.at}"]`);
    if (button) button.click();
  }, [adding.n]);
  const group = 'Cells';
  useShortcut(vertical ? 'up' : 'left', () => walk(-1), { label: 'Previous cell', group, when: onCells });
  useShortcut(vertical ? 'down' : 'right', () => walk(1), { label: 'Next cell', group, when: onCells });
  // layout.js: in the Vertical layout Right / Left go across to the chips of the selected cell (its tables read and made)
  const across = (by) => {
    const id = live.current.selectedNode;
    const el = root.current && root.current.querySelector(`.fg-node[data-id="${CSS.escape(id)}"]`);
    return walkChips([...root.current.querySelectorAll(`li.fv-chip-row[data-for="${CSS.escape(id)}"] .fv-chip`)], by, el);
  };
  useShortcut('right', () => across(1), { label: 'Next table', group, when: () => vertical && onCells() });
  useShortcut('left', () => across(-1), { label: 'Previous table', group, when: () => vertical && onCells() });
  useShortcut(['/', 'a'], () => {
    const at = steps.findIndex((s) => s.id === live.current.selectedNode);
    openAdd(live.current.selectedNode === 'start' && steps.length ? 0 : at < 0 || at === steps.length - 1 ? 'end' : at + 1);
  }, { label: 'Add', group, when: () => !!table && !getData().sheet && onCells() });
  useShortcut(['backspace', 'delete'], () => removeStep(tableId, live.current.selectedNode).catch(() => {}), {
    label: 'Delete node', group, when: () => onCells() && steps.some((s) => s.id === live.current.selectedNode),
  });

  if (!table) return null;

  // ---- drawing --------------------------------------------------------------------------------------------------
  const failing = table.error ? table.error.step_id : null;
  const tableNames = (ids) => ids.map((id) => ({ id, name: (byId.get(id) || { name: 'Deleted table' }).name }));
  const drawNode = (n) => {
    if (n.type === 'input' || n.type === 'output') return html`<${TableNode} key=${n.id} n=${n} table=${byId.get(n.table)} onOpen=${selectTable} />`;
    if (n.type === 'end') {
      return html`<li key="end" class=${cx('pp-end fg-node', selectedNode === 'end' && 'is-selected', graph.nodes.some((o) => o.from === 'end') && 'has-next')} ...${nodeBox(n)}
          tabIndex=${selectedNode === 'end' ? 0 : -1} aria-current=${selectedNode === 'end' ? 'true' : undefined}
          onClick=${() => pick('end')}>
        <div class="pb-head"><${Icon} name="table" size=${14} class="pb-icon" /><span class="pb-title">End</span></div>
        <div class="pb-line"><span class="pb-sum"></span><span class="pb-rows">${sizeLabel(table)}</span></div>
      </li>`;
    }
    if (n.type === 'step' && isView(n.step) && !isMetricView(n.step)) {
      const title = boardLabel(n.step, catalog);
      return html`<li key=${n.id} class=${cx('pb mc-view fg-node is-view', selectedNode === n.id && 'is-selected', n.step.enabled === false && 'is-off')} ...${nodeBox(n)}
          data-op=${`view.${n.step.params.type}`} tabIndex=${selectedNode === n.id ? 0 : -1} aria-current=${selectedNode === n.id ? 'true' : undefined}
          onClick=${() => pick(n.id)}>
        <div class="pb-head"><span class="pb-n">${n.index + 1}</span><${Icon} name=${nodeIcon(n.step)} size=${14} class="pb-icon" /><${NodeName} tableId=${tableId} stepId=${n.id} name=${n.step.name} formal=${title} />
          <div class="pb-tools"><${IconButton} size="sm" icon="external" label="Open in Flow" data-act="open-flow" tabIndex=${-1}
            onClick=${(event) => { event.stopPropagation(); clicked.current = true; showBoard(tableId, n.id); setView('flow'); }} /></div></div>
        <div class="pb-line"><span class="pb-sum"></span></div>
      </li>`;
    }
    const cellId = cellOf(n.id);
    const entry = entries.get(cellId) || null;
    const draft = draftIn(cellId);
    const run = runs[cellId] || null;
    const text = draft ? draft.code : entry ? entry.code : '';
    const own = n.type === 'start' ? tableLang(table) : stepLang(n.step);
    const named = badgeOf(entry, own, lang);
    const badge = named && named.text !== titleOf(cellId) ? named : null;   // an SQL step written from the start is named "SQL" already
    const said = { lang: langOf(cellId), badge: badge ? badge.text : null, other: !!badge && badge.other };
    let props;
    if (n.type === 'start') {
      const file = table.kind === 'source';
      const ids = draft && draft.inputs ? draft.inputs : table.inputs;
      props = {
        ...said, op: table.kind, index: null, title: titleOf('base'), icon: KIND_ICONS[table.kind] || 'table',
        edited: !!own && !!table.from, editedFrom: null,
        readOnly: file || !entry || entry.how === 'none' && !python,
        canReset: !!entry && entry.can_reset, rows: counts.start, dim: false, off: false,
        broken: !!table.error && !table.error.step_id,
        error: entry && entry.error ? failure(entry.error) : read.error && !entry ? failure(read.error.message) : null,
        inputs: python ? tableNames(ids) : null,
        inputChoices: python ? tables.filter((t) => t.id !== tableId && !blocked.has(t.id) && !ids.includes(t.id)).map((t) => ({ value: t.id, label: t.name })) : [],
        dirty: unsaved(draft, entry ? entry.code : '', python ? table.inputs : null),
      };
    } else {
      const step = n.step;
      props = {
        ...said, op: step.op, index: n.index, title: titleOf(cellId), icon: nodeIcon(step),
        edited: !!(entry ? entry.edited && entry.can_reset : step.from), editedFrom: null,
        readOnly: !entry, canReset: !!entry && entry.can_reset, rows: counts.after[step.id], dim: counts.dim.includes(step.id),
        off: step.enabled === false, broken: step.id === failing,
        error: step.id === failing && table.error ? failure(table.error.message) : entry && entry.error ? failure(entry.error) : null,
        inputs: null, inputChoices: [],
        dirty: unsaved(draft, entry ? entry.code : ''),
      };
      if (isMetricView(step)) {   // agent metric: its pandas or SQL, read only; the scripts that end on it (?at=)
        const at = `?at=${encodeURIComponent(step.id)}`;
        Object.assign(props, {
          op: 'view.metric', readOnly: true, canReset: false, edited: false, dirty: false,
          pyHref: casePath(caseId, scriptPath(tableId, 'pandas')) + at, sqlHref: `${casePath(caseId, scriptPath(tableId, 'sql'))}${at}&format=sql`,
        });
      }
    }
    return html`<${Cell} key=${n.id} n=${n} id=${cellId} code=${text} lines=${lineCount(text)} run=${run} selected=${selectedNode === n.id} act=${act}
      tableId=${tableId} name=${n.type === 'step' ? n.step.name || '' : ''} ...${props} />`;
  };
  const node = (n) => (vertical ? withChips(n, drawNode, byId) : drawNode(n));
  const plus = (edge) => {
    const at = String(edge.add);
    const attrs = { class: 'pp-add', 'data-at': at, 'aria-label': 'Add', 'data-tip': 'Add', 'data-tip-keys': '/', ...plusBox(edge) };
    if (at !== adding.at) return html`<button key=${`add:${at}`} type="button" ...${attrs} onClick=${() => openAdd(at)}><${Icon} name="plus" size=${12} /></button>`;
    return html`<${AddMenu} key=${`add:${at}`} tableId=${tableId} at=${at === 'end' ? null : Number(at)}
      trigger=${(props) => html`<button type="button" ...${attrs} ...${props}><${Icon} name="plus" size=${12} /></button>`} />`;
  };
  // the cells that show a draft in the language they are shown in (a draft of the other language waits for it)
  const cellIds = ['base', ...steps.filter((s) => !isView(s)).map((s) => s.id)];
  const unsavedCount = countUnsaved(cellIds.map((id) => ({
    draft: draftIn(id), code: (entries.get(id) || {}).code, inputs: id === 'base' && python ? table.inputs : null,
  })));

  return html`<div class="mp" ref=${root} data-lang=${lang}>
    <div class="mp-bar">
      ${unsavedCount > 0 && html`<span class="mp-unsaved" data-unsaved=${unsavedCount}>● ${formatCount(unsavedCount)} unsaved</span>`}
      <${Segmented} size="sm" class="mp-lang" label="Language" options=${LANGS} value=${lang} onChange=${(value) => setLang(caseId, value)} />
      <${Button} size="sm" icon="download" href=${casePath(caseId, scriptPath(tableId, 'pandas'))} download="" data-act="script">Download .py<//>
      <${Button} size="sm" icon="download" href=${casePath(caseId, scriptPath(tableId, 'sql'))} download="" data-act="script-sql">Download .sql<//>
    </div>
    <${Graph} geo=${shownGeo} node=${node} plus=${plus} reveal=${selectedNode} home="end" label="Cells" class="mp-graph" apiRef=${graphApi}
      dir=${vertical ? 'down' : 'right'} fitLeast=${vertical ? 1 : undefined} follow=${!vertical} drag=${drag} arrange=${arrange} onBackground=${() => pick('end')} />
  </div>`;
}

registerView('map', { label: 'Map', View: MapView });
