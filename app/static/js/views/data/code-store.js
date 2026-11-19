// What the Map view keeps between renders, views and reloads, and the requests it sends.
//
// DRAFTS   code typed in a cell and not saved yet, per EDA and per language, kept in this browser (localStorage
//          auger.map.drafts.<EDA id>, and .sql after it for SQL: code-lang.js draftKeyIn; written 200 ms after
//          the last key and when the page goes away), so they survive a switch to Flow and back, a switch of the
//          language and a reload.
//   useDrafts(caseId, lang = 'pandas') -> {tableId: {cellId: {code, inputs?}}}   cellId: a step id, or 'base'
//   setDraft(caseId, tableId, cellId, draft | null, lang = 'pandas')            null drops it
//   flushDrafts()
// LANGUAGE the Map view's switch "pandas | SQL", per EDA in this browser (auger.map.lang.<EDA id>)
//   useLang(caseId) -> 'pandas' | 'sql'          setLang(caseId, lang)
// TRIAL    the rows of the last dry run (Cmd/Ctrl+Enter in a cell); the table preview shows them in place of the
//          table while they are there (code-trial.js).
//   setTrial({tableId, cellId, label, columns, rows, total, seconds}) / clearTrial() / getTrial() / useTrial(tableId)
// REQUESTS (code-actions.js has the changes; these are reads that save nothing)
//   runStep(caseId, tableId, stepId, code, lang)  POST C/nodes/{id}/code/run: the code on the rows before that step
//   runTable(caseId, inputs, code, lang)          POST C/nodes/preview, kind python (pandas) or sql: the code over
//                                                 the table's inputs (SQL names them itself)
//   codeOf(caseId, tableId, signal, lang)         GET C/nodes/{id}/code?lang=

import { api, casePath } from '../../api.js';
import { createStore, useStore } from '../../store.js';
import { putDraft, readDrafts } from './code-logic.js';
import { DEFAULT_LANG, LANGS, draftKeyIn, langKey, readLang, runBody, tableRun } from './code-lang.js';
import { LIMITS } from '../../limits.js';

const SAVE_AFTER = 200;
export const RUN_ROWS = 500;   // until the server's AUGER_CODE_RUN_ROWS_MAX is read (limits.js); that value wins

// ---- drafts -------------------------------------------------------------------------------------------------

const EMPTY = Object.fromEntries(LANGS.map(({ value }) => [value, {}]));
const drafts = createStore({ caseId: null, all: EMPTY });
let timer = 0;

function read(caseId) {
  const out = {};
  for (const { value } of LANGS) {
    try { out[value] = readDrafts(localStorage.getItem(draftKeyIn(caseId, value))); } catch { out[value] = {}; }
  }
  return out;
}

export function flushDrafts() {
  clearTimeout(timer);
  timer = 0;
  const { caseId, all } = drafts.get();
  if (!caseId) return;
  // Private mode or a full store: the drafts live until the page goes away.
  for (const { value } of LANGS) {
    const mine = all[value] || {};
    try {
      if (Object.keys(mine).length) localStorage.setItem(draftKeyIn(caseId, value), JSON.stringify(mine));
      else localStorage.removeItem(draftKeyIn(caseId, value));
    } catch { /* not kept */ }
  }
}

function ensure(caseId) {
  if (drafts.get().caseId === caseId) return;
  if (timer) flushDrafts();
  drafts.set({ caseId, all: read(caseId) });
}

export function useDrafts(caseId, lang = DEFAULT_LANG) {
  ensure(caseId);
  return useStore((s) => s.all[lang] || EMPTY[DEFAULT_LANG], drafts);
}

export function setDraft(caseId, tableId, cellId, draft, lang = DEFAULT_LANG) {
  ensure(caseId);
  drafts.set((s) => ({ all: { ...s.all, [lang]: putDraft(s.all[lang], tableId, cellId, draft) } }));
  clearTimeout(timer);
  timer = setTimeout(flushDrafts, SAVE_AFTER);
}

// ---- the language of the Map view ------------------------------------------------------------------------------

const langs = createStore({ caseId: null, lang: DEFAULT_LANG });

function ensureLang(caseId) {
  if (langs.get().caseId === caseId) return;
  let kept = null;
  try { kept = localStorage.getItem(langKey(caseId)); } catch { /* private mode: the default */ }
  langs.set({ caseId, lang: readLang(kept) });
}

export function useLang(caseId) {
  ensureLang(caseId);
  return useStore((s) => s.lang, langs);
}

export function setLang(caseId, lang) {
  const value = readLang(lang);
  langs.set({ caseId, lang: value });
  try { localStorage.setItem(langKey(caseId), value); } catch { /* kept for this page only */ }
}

if (typeof window !== 'undefined') {
  window.addEventListener('pagehide', flushDrafts);
  window.addEventListener('beforeunload', flushDrafts);
}

// ---- the rows of a dry run ----------------------------------------------------------------------------------

const trials = createStore({ trial: null });
export const setTrial = (trial) => trials.set({ trial });
export const clearTrial = () => { if (trials.get().trial) trials.set({ trial: null }); };
export const getTrial = () => trials.get().trial;
export function useTrial(tableId) {
  const trial = useStore((s) => s.trial, trials);
  return trial && trial.tableId === tableId ? trial : null;
}

// ---- reads --------------------------------------------------------------------------------------------------

const nodePath = (caseId, tableId, rest = '') => casePath(caseId, `/nodes/${encodeURIComponent(tableId)}${rest}`);

export const codeOf = (caseId, tableId, signal, lang = DEFAULT_LANG) => api.get(nodePath(caseId, tableId, '/code'), { signal, query: { lang } });

export const runStep = (caseId, tableId, stepId, code, lang = DEFAULT_LANG) => api.post(nodePath(caseId, tableId, '/code/run'), runBody(code, lang, stepId, LIMITS.CODE_RUN_ROWS_MAX || RUN_ROWS));

export function runTable(caseId, inputs, code, lang = DEFAULT_LANG) {
  const { kind, field } = tableRun(null, lang);
  return api.post(casePath(caseId, '/nodes/preview'), { kind, inputs, params: { [field]: code } }, { lane: 'preview' });
}
