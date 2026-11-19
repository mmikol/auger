// The bottom dock of the workspace, under Flow and Map in either layout: two tabs, Table and Code. Owner: dock.
//
//   <Dock caseId tableId />   rendered by index.js with key = tableId inside section.dv-preview (its height is the
//                             frame's pane: dragged, kept in this browser)
//
// Tabs   "Table | Code" start the head of either tab (kit Tabs); the choice is kept in this browser (dock-store.js,
//        auger.data.dock). The Table tab stays drawn while Code shows: its rows, scroll, picks and chips wait.
//        Escape on the tabs gives the keyboard back to the graph.
// Table  preview.js: the rows leaving the selected node; the rows of a run ("Run · <name>", code-trial.js).
// Code   the selected node's code in the whole dock (code-editor.js, the Map cell's editor, keys and colouring):
//          a code node (a pandas or SQL step, a Python or SQL table): editable in its own language, with its badge
//          a form node (a step, or a table made by a form): its generated code in the language of the switch
//                   "pandas | SQL" (the Map's, one per EDA: code-store.js useLang; also in this head); saved, it
//                   becomes a code node exactly as in Map (code-actions.js, the same routes); Reset brings the form
//          a file's start: its read, read only            End: the table's whole code, read only
//          a view: no code
//        Drafts are the Map's (code-store.js, per EDA and language): a draft typed here shows in the Map cell and
//        back. Head: tabs, the node's icon and name, the language badge, the unsaved mark, the rows leaving it, the
//        switch, Discard, Reset, Save, Run. Run (Cmd/Ctrl+Enter) tries the code and shows its rows in the Table tab
//        (switched to); Save is Cmd/Ctrl+S; Escape gives the keyboard back to the graph. Under the code: what it
//        printed and the one-line error, its line marked.
//
// Selectors: .dk-tabs [role=tab] (Table / Code); .dk-pane[data-tab=table | code]; .dk-code[data-show=code | form | file
// | view | end][data-id=<step id> | start | end][data-lang]; .dk-head .dk-title, .dk-lang (badge, .is-other),
// .dk-switch (radios "pandas" / "SQL"), .dk-unsaved, .dk-rows, .dk-readonly, [data-act=discard | reset | save | run];
// .dk-code .ce (the editor) .ce-input; .dk-out (printed), .dk-error.

import { html, cx, useEffect, useMemo, useRef, useState } from '../../lib.js';
import { isAbort } from '../../api.js';
import { useQuery } from '../../query.js';
import { registerProvider } from '../../palette.js';
import { formatCount } from '../../format.js';
import { Button, EmptyState, Icon, IconButton, Segmented, Tabs } from '../../ui/index.js';
import { closeStepForm, getData, useData } from './state.js';
import { useCatalog, useEffects, useTable, useTables } from './queries.js';
import { boardLabel, isView, nodeIcon } from './boards.js';
import { flowRows } from './flow-layout.js';
import { tableIcon } from './node-words.js';
import { Preview } from './preview.js';
import { CodeEditor } from './code-editor.js';
import { cellColumns, cellTables } from './code-columns.js';
import { draftOf, failure, unsaved } from './code-logic.js';
import { clearTrial, codeOf, getTrial, runStep, runTable, setDraft, setLang, setTrial, useDrafts, useLang, useTrial } from './code-store.js';
import { resetStepCode, resetTableCode, savePythonTable, saveSqlTable, saveStepCode, saveTableCode } from './code-actions.js';
import { LANGS, badgeOf, cellLang, saveTarget, stepLang, tableLang } from './code-lang.js';
import { TABS, codeShown, editDraft, stepName, titleOf, trialStale, withSpots } from './dock-logic.js';
import { dockEvent, focusGraph, getDockTab, openCode, setDockTab, useCodeFocus, useDockTab } from './dock-store.js';

let focused = 0;   // the last request to put the keyboard into the dock's code that was carried out

/** The same read as the Map view's (map.js useCode): one request, one answer, for both. */
function useCode(caseId, table, lang) {
  const key = table ? JSON.stringify(['code', lang, caseId, table.id, table.hash || null, table.status || null, table.kind, table.params, table.inputs, table.at || null, table.steps]) : null;
  return useQuery(key, (signal) => codeOf(caseId, table.id, signal, lang));
}

const escapeToGraph = (event) => {
  if (event.key !== 'Escape' || event.defaultPrevented) return;
  event.preventDefault();
  event.stopPropagation();
  focusGraph();
};

function DockTabs({ tab }) {
  return html`<span class="dk-tabs-wrap" onKeyDown=${escapeToGraph}>
    <${Tabs} class="dk-tabs" label="Dock" tabs=${TABS} value=${tab} onChange=${setDockTab} />
  </span>`;
}

function CodePane({ caseId, tableId, lead }) {
  const table = useTable(tableId);
  const tables = useTables();
  const catalog = useCatalog().data;
  const effects = useEffects(tableId).data;
  const board = useData((s) => s.board);
  const lang = useLang(caseId);
  const pandasDrafts = useDrafts(caseId, 'pandas');
  const sqlDrafts = useDrafts(caseId, 'sql');
  const read = useCode(caseId, table, lang);
  const ask = useCodeFocus();
  const counts = useMemo(() => flowRows(table, effects), [table, effects]);
  const [runs, setRuns] = useState({});   // per cell, as a Map cell keeps it: {busy} | {printed} | {error, printed}
  const area = useRef(null);
  const live = useRef(null);

  const shown = codeShown(table, board);
  const cellId = shown.cell;
  const runKey = `${tableId} ${cellId}`;
  const run = runs[runKey] || null;
  const setRun = (key, value) => setRuns((old) => {
    const next = { ...old };
    if (value) next[key] = value;
    else delete next[key];
    return next;
  });

  const code = read.data && read.data.id === tableId ? read.data : null;
  const step = table && board && board !== 'start' ? table.steps.find((s) => s.id === board) || null : null;
  const entry = !code || !cellId ? null : cellId === 'base' ? code.base : code.steps.find((e) => e.id === cellId) || null;
  const own = cellId === 'base' ? tableLang(table) : stepLang(step);
  const language = shown.show === 'end' ? lang : cellLang(entry, own, lang);
  const draft = cellId && shown.show !== 'view' ? draftOf(language === 'sql' ? sqlDrafts : pandasDrafts, tableId, cellId) : null;
  const python = !!table && table.kind === 'python' && cellId === 'base';
  const loaded = shown.show === 'end' ? !!code : shown.show === 'view' || !!entry;
  const readOnly = shown.show !== 'code' && shown.show !== 'form' || !entry || (cellId === 'base' && entry.how === 'none' && !python);
  const text = shown.show === 'end' ? (code ? code.script || '' : '') : draft ? draft.code : entry ? entry.code : '';
  live.current = { table, entry, draft, cellId, language, text, python, runKey };

  // Open code (and the like) asked for the keyboard in the code: given once the code is there, if it can be typed in.
  useEffect(() => {
    if (ask <= focused || !loaded) return;
    focused = ask;
    if (readOnly || shown.show === 'view') return;
    requestAnimationFrame(() => { if (area.current && area.current.isConnected) area.current.focus({ preventScroll: true }); });
  });

  if (!table) return null;

  // the person's own name for the node (agent drag's step.name), with the formal name small beside it, as on the node
  const formal = shown.show === 'view' ? boardLabel(step, catalog) : titleOf(table, board, catalog, false);
  const title = shown.show === 'view' ? stepName(step) || formal : titleOf(table, board, catalog);
  const icon = shown.show === 'end' ? 'table' : cellId === 'base' ? tableIcon(table) : step ? nodeIcon(step) : 'code';
  const rows = shown.show === 'end' ? table.rows : cellId === 'base' ? counts.start : step ? counts.after[step.id] : null;
  const written = entry ? badgeOf(entry, own, lang) : own ? badgeOf(null, own, lang) : null;
  const badge = written && written.text !== formal ? written : null;   // no badge that repeats the name (an SQL step is "SQL")
  const dirty = !readOnly && unsaved(draft, entry ? entry.code : '', python ? table.inputs : null);
  const failing = step && table.error && table.error.step_id === step.id ? failure(table.error.message) : null;
  const baseFailing = cellId === 'base' && table.error && !table.error.step_id ? failure(table.error.message) : null;
  const error = run && run.error ? run.error : failing || baseFailing || (entry && entry.error ? failure(entry.error)
    : read.error && !code ? failure(read.error.message) : null);
  const printed = run && run.printed && run.printed.length ? run.printed : null;
  const canReset = !!entry && !!entry.can_reset;

  // ---- the same changes as a Map cell's (map.js act), on the selected node ------------------------------------
  const edit = (next) => {
    const now = live.current;
    if (!now.cellId || readOnly) return;
    setDraft(caseId, tableId, now.cellId, editDraft(now.entry, now.draft, next, now.table.inputs), now.language);
  };
  const discard = () => {
    setDraft(caseId, tableId, cellId, null, language);
    setRun(runKey, null);
  };
  const tryIt = async () => {
    const now = live.current;
    if (!now.cellId || readOnly) return;
    const key = now.runKey;
    setRun(key, { busy: true });
    try {
      let answer;
      if (now.cellId === 'base') {
        const ids = now.draft && now.draft.inputs ? now.draft.inputs : now.table.inputs;
        answer = await runTable(caseId, withSpots(now.table, ids), now.text, now.language);
        if (!answer.ok) answer = { ok: false, ...failure(answer.error), printed: (answer.error && answer.error.printed) || [] };
      } else {
        answer = await runStep(caseId, tableId, now.cellId, now.text, now.language);
        if (!answer.ok) answer = { ...answer, ...failure(answer) };
      }
      if (answer.ok) {
        setRun(key, { printed: answer.printed || [] });
        setTrial({ tableId, cellId: now.cellId, label: title, columns: answer.columns, rows: answer.rows, total: answer.total, seconds: answer.seconds, n: Date.now() });
        dockEvent('ran');   // the rows show in the Table tab
      } else {
        setRun(key, { error: { message: answer.message, line: answer.line }, printed: answer.printed || [] });
        clearTrial();
      }
    } catch (err) {
      if (isAbort(err)) { setRun(key, null); return; }
      setRun(key, { error: failure(err.data) || { message: err.message, line: null }, printed: (err.data && err.data.error && err.data.error.printed) || [] });
    }
  };
  const save = async () => {
    const now = live.current;
    const how = saveTarget(now.cellId, now.table, now.language);
    if (!now.draft || !now.entry || !how || readOnly) return;
    const key = now.runKey;
    setRun(key, { busy: true });
    try {
      if (how === 'step') await saveStepCode(tableId, now.cellId, now.draft.code, now.language);
      else if (how === 'python') await savePythonTable(tableId, now.draft.code, now.draft.inputs ? withSpots(now.table, now.draft.inputs) : null);
      else if (how === 'sql') await saveSqlTable(tableId, now.draft.code);
      else await saveTableCode(tableId, now.draft.code, now.language);
      setDraft(caseId, tableId, now.cellId, null, now.language);
      setRun(key, null);
      const open = getData().stepForm;   // Flow's form of a step that is code now has nothing to edit
      if (open && open.stepId === now.cellId) closeStepForm();
    } catch (err) {
      setRun(key, { error: failure(err.data) || { message: err.message, line: null }, printed: (err.data && err.data.error && err.data.error.printed) || [] });
    }
  };
  const reset = async () => {
    const id = cellId;
    for (const { value } of LANGS) setDraft(caseId, tableId, id, null, value);   // back to the form: no code is left
    setRun(runKey, null);
    try {
      if (id === 'base') await resetTableCode(tableId, lang);
      else await resetStepCode(tableId, id, lang);
    } catch { /* the store has said why */ }
  };

  const nodeId = shown.show === 'end' ? 'end' : cellId === 'base' ? 'start' : cellId;
  return html`<div class="dk-code" data-show=${shown.show} data-id=${nodeId} data-lang=${language} onKeyDown=${escapeToGraph}>
    <div class="dk-head">
      ${lead}
      <span class="dk-node">
        <${Icon} name=${icon} size=${14} class="dk-icon" />
        <span class="dk-title" title=${title}>${title}</span>
        ${title !== formal && html`<span class="dk-formal">${formal}</span>`}
        ${badge && html`<span class=${cx('dk-lang', badge.other && 'is-other')} data-lang=${badge.lang}>${badge.text}</span>`}
        ${dirty && html`<span class="dk-unsaved" role="status" aria-label="Unsaved" data-tip="Unsaved">●</span>`}
      </span>
      ${rows != null && html`<span class="dk-rows">${formatCount(rows)} rows</span>`}
      <div class="dk-fill"></div>
      ${shown.show !== 'view' && readOnly && loaded && html`<span class="dk-readonly">Read only</span>`}
      ${shown.show !== 'view' && html`<${Segmented} size="sm" class="dk-switch" label="Language" options=${LANGS} value=${lang} onChange=${(value) => setLang(caseId, value)} />`}
      ${dirty && html`<${IconButton} size="sm" icon="close" label="Discard" data-act="discard" onClick=${discard} />`}
      ${canReset && html`<${Button} size="sm" variant="ghost" data-act="reset" onClick=${reset}>Reset<//>`}
      ${!readOnly && html`<${Button} size="sm" data-act="save" keys="mod+s" disabled=${!dirty} onClick=${save}>Save<//>`}
      ${!readOnly && html`<${Button} size="sm" variant="primary" icon="play" data-act="run" keys="mod+enter" busy=${!!(run && run.busy)} onClick=${tryIt}>Run<//>`}
    </div>
    <div class="dk-body">
      ${shown.show === 'view'
        ? html`<${EmptyState} icon="code" title="No code" compact />`
        : html`<${CodeEditor} fill minimap="optional" value=${text} lang=${language} readOnly=${readOnly} errorLine=${error ? error.line : null}
            errorText=${error ? error.message : null} columns=${() => cellColumns(caseId, live.current.table, live.current.cellId)}
            tables=${() => cellTables(live.current.table, live.current.cellId, tables)}
            label=${`Code: ${title}`} innerRef=${area} onChange=${edit} onRun=${tryIt} onSave=${save} onEscape=${focusGraph} />`}
    </div>
    ${printed && html`<pre class="dk-out" aria-label="Printed">${printed.join('\n')}</pre>`}
    ${error && shown.show !== 'view' && html`<div class="dk-error" role="alert" title=${error.message}><${Icon} name="error" size=${12} /><span>${error.message}</span></div>`}
  </div>`;
}

export function Dock({ caseId, tableId }) {
  const tab = useDockTab();
  const table = useTable(tableId);
  const board = useData((s) => s.board);

  // the rows of a run belong to its node: another selection, or a change of the table, puts the table's rows back
  useEffect(() => { if (trialStale(getTrial(), tableId, board)) clearTrial(); }, [board, tableId]);
  // a run's rows, from this tab or from a Map cell, show in the Table tab: it comes forward with them
  const trial = useTrial(tableId);
  const lastTrial = useRef(trial ? trial.n : null);
  useEffect(() => {
    if (!trial || trial.n === lastTrial.current) return;
    lastTrial.current = trial.n;
    dockEvent('ran');
  }, [trial && trial.n]);
  const hash = table ? table.hash : null;
  const firstHash = useRef(true);
  useEffect(() => {
    if (firstHash.current) { firstHash.current = false; return; }
    clearTrial();
  }, [hash]);

  // the palette: the other tab
  useEffect(() => registerProvider({
    id: 'data.dock',
    actions: () => {
      const code = getDockTab() === 'code';
      return [{
        id: code ? 'dock.table' : 'dock.code', group: 'do', icon: code ? 'table' : 'code', title: code ? 'Show table' : 'Open code',
        synonyms: code ? ['rows', 'preview'] : ['code tab', 'pandas', 'sql', 'python'],
        run: () => (code ? setDockTab('table') : openCode(null, null)),
      }];
    },
  }), []);

  const lead = html`<${DockTabs} tab=${tab} />`;
  return html`
    <div class="dk-pane" data-tab="table" role="tabpanel" aria-label="Table" hidden=${tab !== 'table'}>
      <${Preview} tableId=${tableId} lead=${lead} />
    </div>
    ${tab === 'code' && html`<div class="dk-pane" data-tab="code" role="tabpanel" aria-label="Code">
      <${CodePane} caseId=${caseId} tableId=${tableId} lead=${lead} />
    </div>`}`;
}
