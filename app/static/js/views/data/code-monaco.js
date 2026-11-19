// Monaco, the editor of VS Code (MIT; app/static/vendor/monaco, version and source in docs/ARCHITECTURE.md), for the
// code editors of the page (code-editor.js). Loaded on first use from this app only (its AMD build: vs/loader.js,
// then vs/editor/editor.main); nothing comes from the internet. Owner: editor.
//
//   loadMonaco() -> Promise<monaco | null>   once per page; null when its files cannot be loaded (a missing file,
//                                            a script error, or no answer within LOAD_SECONDS): every editor then
//                                            stays the textarea editor (code-plain.js) and says data-engine="plain"
//   monacoNow()                              the loaded Monaco, or null (not yet, or never)
//   LANG_ID                                  {pandas, sql, formula} -> the Monaco language of each kind of editor
//   bindModel(model, context) / unbindModel(model)
//       context {lang, columns: [] | () => [] | Promise, formulas: () => [], tables: () => []}: what the completion
//       and the hover of that model offer besides the language's own words
//   overflowNode(host)                       where the editor's widgets (suggestions, hovers) are drawn: the page,
//                                            or the dialog / popover the editor is in (they are on the top layer)
//   whenVisible(el, onShow, onHide) -> off   one IntersectionObserver for every editor of the page
//   queueMount(fn) -> cancel                 editors are made while the page is idle (requestIdleCallback), so that
//                                            a view of 200 cells opens at once, a click or a key is answered first,
//                                            and the cells become editors as they come into sight
//   editorFont()                             {fontFamily, fontSize, lineHeight}: the app's --mono, 12.5 / 18 px
//
// Set up once, when Monaco is there: the languages auger-pandas, auger-sql, auger-formula (code-grammar.js, with
// the words of GET /api/editor/words), their brackets, comments, auto-closing and indent rules (Python: one stop
// more after a line ending in ":", one less after return / pass / raise / break / continue; SQL: after "("),
// completion and hover (code-complete.js), and the theme "auger" made from the app's colours (code-theme.js),
// made again when the app's theme changes.

import { api } from '../../api.js';
import { store } from '../../store.js';
import { completions, hoverFor, quotedAt } from './code-complete.js';
import { pythonGrammar, sqlGrammar } from './code-grammar.js';
import { TOKEN_VARS, monacoTheme } from './code-theme.js';

export const LANG_ID = { pandas: 'auger-pandas', sql: 'auger-sql', formula: 'auger-formula' };
const LOAD_SECONDS = 20;
const IDLE_FIRST_MS = 30;   // queueMount: editors are made in a pause of at least this much (no frame being drawn:
                            // nobody scrolls, clicks or types), so that what a person does is answered first ...
const IDLE_SLICE_MS = 8;    // ... another one while the pause has more than this left ...
const IDLE_WAIT_MS = 1500;  // ... and one at the latest after this much time, however busy the page is

let loading = null;
let monaco = null;
let words = null;
const contexts = new Map();   // model uri -> context

export const monacoNow = () => monaco;

/** The words of the libraries (Python, pandas, DuckDB); null when the server cannot say (colours stay, words go). */
function loadWords() {
  return api.get('/api/editor/words').catch(() => null);
}

function loadScripts() {
  return new Promise((resolve) => {
    if (window.monaco && window.monaco.editor) { resolve(window.monaco); return; }
    const base = new URL('vendor/monaco/vs', document.baseURI).href;
    let settled = false;
    const done = (m) => { if (!settled) { settled = true; clearTimeout(timer); resolve(m || null); } };
    const timer = setTimeout(() => done(null), LOAD_SECONDS * 1000);
    const start = () => {
      const req = window.require;
      if (!req || typeof req.config !== 'function') { done(null); return; }
      req.config({ paths: { vs: base } });
      req(['vs/editor/editor.main'], () => done(window.monaco), () => done(null));
    };
    const script = document.createElement('script');
    script.src = `${base}/loader.js`;
    script.onload = start;
    script.onerror = () => done(null);
    document.head.appendChild(script);
  });
}

export function loadMonaco() {
  if (!loading) {
    loading = Promise.all([loadScripts(), loadWords()]).then(([m, w]) => {
      if (!m) return null;
      words = w;
      try {
        setUp(m);
      } catch {
        return null;   // a Monaco that cannot be set up is no Monaco: the textarea editor stays
      }
      monaco = m;
      return m;
    });
  }
  return loading;
}

export function bindModel(model, context) { contexts.set(model.uri.toString(), context); }
export function unbindModel(model) { contexts.delete(model.uri.toString()); }

export function editorFont() {
  const mono = getComputedStyle(document.documentElement).getPropertyValue('--mono').trim();
  return { fontFamily: mono || 'monospace', fontSize: 12.5, lineHeight: 18 };
}

// ---- where the widgets go -----------------------------------------------------------------------------------

export function overflowNode(host) {
  const top = (host && host.closest('dialog, [popover]')) || document.body;
  let node = null;
  for (const child of top.children) if (child.classList.contains('ce-overflow')) node = child;
  if (!node) {
    node = document.createElement('div');
    node.className = 'monaco-editor ce-overflow';
    top.appendChild(node);
  }
  return node;
}

// ---- in sight, and made while the page is idle -------------------------------------------------------------

let observer = null;
const watched = new Map();   // element -> {onShow, onHide}

export function whenVisible(el, onShow, onHide) {
  if (typeof IntersectionObserver === 'undefined') { onShow(); return () => {}; }
  if (!observer) {
    observer = new IntersectionObserver((entries) => {
      for (const entry of entries) {
        const said = watched.get(entry.target);
        if (!said) continue;
        if (entry.isIntersecting) said.onShow();
        else said.onHide();
      }
    }, { rootMargin: '160px' });
  }
  watched.set(el, { onShow, onHide });
  observer.observe(el);
  return () => { watched.delete(el); if (observer) observer.unobserve(el); };
}

const queue = [];
let waiting = 0;
let since = 0;   // when the oldest editor still to be made was asked for
const idle = typeof requestIdleCallback === 'function'
  ? (fn) => requestIdleCallback(fn, { timeout: IDLE_WAIT_MS })
  : (fn) => setTimeout(() => fn({ timeRemaining: () => IDLE_FIRST_MS, didTimeout: false }), 50);

/** Editors are made while the page is idle: a click, a key or a scroll is answered first. */
function drain(deadline) {
  waiting = 0;
  const late = deadline.didTimeout || performance.now() - since > IDLE_WAIT_MS;
  if (!late && deadline.timeRemaining() < IDLE_FIRST_MS) {
    waiting = idle(drain);   // a frame is coming: wait for a real pause
    return;
  }
  let made = 0;
  while (queue.length && (made === 0 || deadline.timeRemaining() > IDLE_SLICE_MS)) {
    const job = queue.shift();
    made += 1;
    try { job(); } catch (err) { setTimeout(() => { throw err; }); }   // said as the page's error; the other editors are still made
  }
  since = performance.now();
  if (queue.length) waiting = idle(drain);
}

export function queueMount(fn) {
  if (!queue.length) since = performance.now();
  queue.push(fn);
  if (!waiting) waiting = idle(drain);
  return () => { const at = queue.indexOf(fn); if (at >= 0) queue.splice(at, 1); };
}

// ---- set up once --------------------------------------------------------------------------------------------

function readVars() {
  const style = getComputedStyle(document.documentElement);
  const out = {};
  for (const [key, name] of Object.entries(TOKEN_VARS)) out[key] = style.getPropertyValue(name).trim();
  return out;
}

function applyTheme(m) {
  m.editor.defineTheme('auger', monacoTheme(readVars(), store.get().theme === 'dark'));
  m.editor.setTheme('auger');
}

function languageConfig(m, lang) {
  const pairs = [
    { open: '(', close: ')' }, { open: '[', close: ']' }, { open: '{', close: '}' },
    { open: '"', close: '"', notIn: ['string'] }, { open: "'", close: "'", notIn: ['string', 'comment'] },
  ];
  const brackets = [['(', ')'], ['[', ']'], ['{', '}']];
  const surround = [{ open: '(', close: ')' }, { open: '[', close: ']' }, { open: '{', close: '}' }, { open: '"', close: '"' }, { open: "'", close: "'" }];
  if (lang === 'pandas') {
    const { IndentAction } = m.languages;
    return {
      comments: { lineComment: '#' },
      brackets, autoClosingPairs: pairs, surroundingPairs: surround,
      wordPattern: /(-?\d*\.\d\w*)|([^`~!@#%^&*()\-=+[{\]}\\|;:'",.<>/?\s]+)/g,
      onEnterRules: [
        { beforeText: /^\s*[^#]*:\s*(#.*)?$/, action: { indentAction: IndentAction.Indent } },
        { beforeText: /^\s*(?:return|pass|raise|break|continue)\b.*$/, action: { indentAction: IndentAction.Outdent } },
      ],
      indentationRules: {
        increaseIndentPattern: /^\s*[^#]*:\s*(#.*)?$/,
        decreaseIndentPattern: /^\s*(?:else|elif\b.*|except\b.*|finally|case\b.*)\s*:\s*(#.*)?$/,
      },
      folding: { offSide: true },
    };
  }
  return {
    comments: { lineComment: '--', blockComment: ['/*', '*/'] },
    brackets, autoClosingPairs: pairs, surroundingPairs: surround,
    wordPattern: /(-?\d*\.\d\w*)|([^`~!@#%^&*()\-=+[{\]}\\|;:'",.<>/?\s]+)/g,
  };
}

async function columnsOf(context) {
  if (!context || !context.columns) return [];
  try {
    const got = typeof context.columns === 'function' ? await context.columns() : context.columns;
    return Array.isArray(got) ? got : [];
  } catch {
    return [];
  }
}

function completionProvider(m, lang) {
  const K = m.languages.CompletionItemKind;
  const KIND = { column: K.Field, function: K.Function, method: K.Method, property: K.Property, keyword: K.Keyword, formula: K.Function, table: K.Struct, value: K.Variable };
  return {
    triggerCharacters: lang === 'pandas' ? ['.', '"', "'"] : ['"'],
    async provideCompletionItems(model, position) {
      const context = contexts.get(model.uri.toString()) || {};
      const line = model.getLineContent(position.lineNumber);
      const before = line.slice(0, position.column - 1);
      const after = line.slice(position.column - 1);
      const columns = await columnsOf(context);
      const items = completions({
        lang, before, columns, words,
        formulas: context.formulas ? context.formulas() || [] : [], tables: context.tables ? context.tables() || [] : [],
      });
      const word = model.getWordUntilPosition(position);
      return {
        suggestions: items.map((item) => {
          let startColumn = word.startColumn, endColumn = position.column;
          if (item.from !== undefined) {
            startColumn = item.from + 1;
            if (after[0] && after[0] === item.insert[item.insert.length - 1]) endColumn += 1;   // the quote auto-closing put there
          }
          return {
            label: item.description ? { label: item.label, description: item.description } : item.label,
            kind: KIND[item.kind] ?? K.Text,
            insertText: item.insert,
            insertTextRules: item.snippet ? m.languages.CompletionItemInsertTextRule.InsertAsSnippet : undefined,
            filterText: item.filter,
            detail: item.detail,
            documentation: item.doc || undefined,
            sortText: `${item.sort}${item.label}`,
            range: { startLineNumber: position.lineNumber, startColumn, endLineNumber: position.lineNumber, endColumn },
          };
        }),
      };
    },
  };
}

const escapeMarkdown = (text) => String(text).replace(/[\\`*_{}[\]()#+\-.!|<>]/g, (c) => `\\${c}`);

function hoverProvider(lang) {
  return {
    async provideHover(model, position) {
      const context = contexts.get(model.uri.toString()) || {};
      const line = model.getLineContent(position.lineNumber);
      const quoted = quotedAt(line, position.column - 1, lang);
      const word = quoted ? null : model.getWordAtPosition(position);
      const name = quoted ? quoted.text : word ? word.word : '';
      if (!name) return null;
      const said = hoverFor({ word: name, lang, columns: await columnsOf(context), words, formulas: context.formulas ? context.formulas() || [] : [] });
      if (!said) return null;
      const range = quoted
        ? { startLineNumber: position.lineNumber, startColumn: quoted.start + 1, endLineNumber: position.lineNumber, endColumn: quoted.end + 1 }
        : { startLineNumber: position.lineNumber, startColumn: word.startColumn, endLineNumber: position.lineNumber, endColumn: word.endColumn };
      return { range, contents: [{ value: `\`${said.title.replace(/`/g, "'")}\`` }, ...said.lines.map((text) => ({ value: escapeMarkdown(text) }))] };
    },
  };
}

function setUp(m) {
  for (const [lang, id] of Object.entries(LANG_ID)) {
    m.languages.register({ id, aliases: [lang] });
    m.languages.setMonarchTokensProvider(id, lang === 'pandas' ? pythonGrammar(words) : sqlGrammar(words, { formula: lang === 'formula' }));
    m.languages.setLanguageConfiguration(id, languageConfig(m, lang));
    m.languages.registerCompletionItemProvider(id, completionProvider(m, lang));
    m.languages.registerHoverProvider(id, hoverProvider(lang));
  }
  applyTheme(m);
  let shown = store.get().theme;
  store.subscribe((state) => {
    if (state.theme === shown) return;
    shown = state.theme;
    requestAnimationFrame(() => applyTheme(m));   // the page's colours are in place by the next frame
  });
}
