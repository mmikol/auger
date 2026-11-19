// The Auger shell: boot, hash router, top bar (case, undo / redo, theme, keys), status bar (when the case was
// last saved), the lost-contact banner, the window-wide drop target, global shortcuts and the ? list, and one
// error boundary around the view.
//
// Two places, each a module with a default-exported component, imported the first time it is opened:
//     #/                      views/home.js         the list of cases
//     #/c/<case>[/t/<table>]  views/data/index.js   the workspace of a case
// It is rendered as <View route=${route} caseId=${caseId} /> inside .app-view once the case's state is in the
// store, and it fills that box. A view that throws is replaced by an ErrorBox; the rest of the shell lives on.
//
// Exports: boot(el), App, TopBar, StatusBar, toggleTheme. The page boots itself when it has <div id="app">,
// so demo pages can import the pieces without starting the app.

import './storage-names.js';  // first: keys kept under the old name (crossdock.*) move to auger.* before anything reads them
import { html, render, Component, isTyping, useEffect, useRef, useState } from './lib.js';
import { api, ApiError, casePath, isAbort } from './api.js';
import { actions, navigate, store, syncRoute, useStore } from './store.js';
import { clearQueries } from './query.js';
import { formatTime, formatWhen } from './format.js';
import { listShortcuts, register } from './shortcuts.js';
import { closePalette, openPalette, Palette, registerProvider } from './palette.js';
import { APP_NAME, Logo } from './ui/brand.js';
import { LIMITS, loadLimits } from './limits.js';
import { deleteEdas, duplicateEdas } from './eda-actions.js';
import {
  Banner, Button, Dialog, ErrorBox, Icon, IconButton, Kbd, Menu, MenuItem, MenuSeparator, ProgressLine, TextField, toast,
} from './ui/index.js';

const MODULES = { home: './views/home.js', data: './views/data/index.js' };
const THEME_KEY = 'auger.theme';

// ---- theme ------------------------------------------------------------------------------------------------

const osTheme = () => (window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
const shownTheme = () => {
  const forced = document.documentElement.dataset.theme;
  return forced === 'dark' || forced === 'light' ? forced : osTheme();
};

/** Switch between light and dark. Picking what the system already shows goes back to following the system. */
export function toggleTheme() {
  const next = shownTheme() === 'dark' ? 'light' : 'dark';
  try {
    if (next === osTheme()) {
      delete document.documentElement.dataset.theme;
      localStorage.removeItem(THEME_KEY);
    } else {
      document.documentElement.dataset.theme = next;
      localStorage.setItem(THEME_KEY, next);
    }
  } catch { /* storage is blocked: the choice still holds for this page */ }
  store.set({ theme: next });
}

// ---- top bar ----------------------------------------------------------------------------------------------

function CaseMenu({ current }) {
  const [name, setName] = useState(null);
  if (!current) return null;
  if (name !== null) {
    const save = (next) => {
      setName(null);
      const clean = next.trim();
      if (clean && clean !== current.name) actions.renameCase(clean).catch(() => {});
    };
    return html`<${TextField} class="app-case-edit" value=${name} onChange=${setName} onCommit=${save} onCancel=${() => setName(null)}
      autoFocus selectOnFocus label="EDA name" maxlength=${LIMITS.NAME_EDA_CHARS} />`;
  }
  return html`<${Menu} label="EDA" trigger=${(p) => html`<${Button} variant="ghost" class="app-case" iconRight="chevron-down" ...${p}>${current.name}<//>`}>
    <${MenuItem} icon="edit" onSelect=${() => setName(current.name)}>Rename<//>
    <${MenuItem} icon="copy" data-act="eda-duplicate"
      onSelect=${() => duplicateEdas([current]).then((made) => { if (made && made[0]) navigate({ view: 'data', caseId: made[0].id }); })}>Duplicate<//>
    <${MenuItem} icon="download" onSelect=${() => api.download(casePath(current.id, '/export.zip'))}>Export as zip<//>
    <${MenuSeparator} />
    <${MenuItem} icon="home" href="#/">EDAs<//>
    <${MenuSeparator} />
    <${MenuItem} icon="trash" danger data-act="eda-delete"
      onSelect=${() => deleteEdas([current]).then((done) => { if (done) navigate('#/'); })}>Delete<//>
  <//>`;
}

export function TopBar({ onHelp }) {
  const route = useStore((s) => s.route);
  const current = useStore((s) => s.case);
  const history = useStore((s) => s.history);
  const theme = useStore((s) => s.theme);
  return html`<header class="app-top">
    <a class="app-brand" href="#/" aria-label="EDAs" data-tip="EDAs"><${Logo} /></a>
    ${route.caseId ? html`<${CaseMenu} current=${current} />` : html`<span class="app-brand-name">${APP_NAME}</span>`}
    <span class="grow"></span>
    ${route.caseId && html`<div class="app-top-group">
      <${IconButton} class="app-undo" icon="undo" keys="mod+z" disabled=${!history.can_undo} onClick=${actions.undo}
        label=${history.can_undo ? `Undo: ${history.undo_label}` : 'Undo'} />
      <${IconButton} class="app-redo" icon="redo" keys="shift+mod+z" disabled=${!history.can_redo} onClick=${actions.redo}
        label=${history.can_redo ? `Redo: ${history.redo_label}` : 'Redo'} />
    </div>`}
    <div class="app-top-group">
      <${IconButton} class="app-theme" icon=${theme === 'dark' ? 'sun' : 'moon'} label=${theme === 'dark' ? 'Light theme' : 'Dark theme'} onClick=${toggleTheme} />
      <${IconButton} class="app-help" icon="help" label="Keys" keys="?" onClick=${onHelp} />
    </div>
  </header>`;
}

// ---- status bar: when the case was last saved; a word said by an action shows for a few seconds --------------

export function StatusBar() {
  const status = useStore((s) => s.status);
  const saved = useStore((s) => s.saved);
  const current = useStore((s) => s.case);
  const [fresh, setFresh] = useState(false);
  useEffect(() => {
    if (!status.text) return undefined;
    setFresh(true);
    const fade = setTimeout(() => setFresh(false), 8000);
    return () => clearTimeout(fade);
  }, [status]);
  const savedText = saved ? `Saved ${formatTime(saved)}` : current ? `Saved ${formatWhen(current.updated)}` : '';
  return html`<footer class="app-status">
    <div class="app-status-line" role="status" aria-live="polite">${fresh ? status.text : ''}</div>
    <div class="app-saved">${savedText}</div>
  </footer>`;
}

function LostContact() {
  const conn = useStore((s) => s.conn);
  if (!conn.lost) return null;
  return html`<${Banner} kind="warn">
    Lost contact. ${conn.lastOk ? `Saved ${formatTime(conn.lastOk)}. ` : ''}<code>docker start auger</code>
  <//>`;
}

// ---- the view, lazily loaded, inside an error boundary -----------------------------------------------------

const loaded = {};

class ViewBoundary extends Component {
  constructor(props) {
    super(props);
    this.state = { error: null };
  }

  componentDidCatch(error) {
    this.setState({ error });
  }

  render({ children }, { error }) {
    if (!error) return children;
    return html`<div class="app-view app-view-center">
      <${ErrorBox} title="Something went wrong." details=${error} safe="Your work is safe."
        actions=${html`<${Button} variant="primary" onClick=${() => this.setState({ error: null })}>Open again<//><${Button} href="#/">EDAs<//>`} />
    </div>`;
  }
}

function ViewHost({ route }) {
  const caseId = useStore((s) => s.caseId);
  const recipe = useStore((s) => s.recipe);
  const loadError = useStore((s) => s.loadError);
  const name = route.view;
  const [attempt, setAttempt] = useState(0);
  const [failed, setFailed] = useState(null);
  const [, redraw] = useState(0);

  useEffect(() => {
    if (loaded[name]) return undefined;
    let live = true;
    setFailed(null);
    import(`${MODULES[name]}${attempt ? `?retry=${attempt}` : ''}`).then(
      (module) => { loaded[name] = module.default; if (live) redraw((n) => n + 1); },
      (error) => { if (live) setFailed({ name, error }); },
    );
    return () => { live = false; };
  }, [name, attempt]);

  if (route.caseId && loadError) {
    return html`<div class="app-view app-view-center">
      <${ErrorBox} error=${loadError} title="This EDA could not be opened." safe="Nothing was changed."
        actions=${html`<${Button} variant="primary" href="#/">EDAs<//>
          <${Button} onClick=${() => { actions.closeCase(); actions.openCase(route.caseId); }}>Try again<//>`} />
    </div>`;
  }
  if (failed && failed.name === name) {
    return html`<div class="app-view app-view-center">
      <${ErrorBox} title="The page could not be loaded." safe="Your work is safe." details=${failed.error}
        actions=${html`<${Button} variant="primary" onClick=${() => setAttempt(attempt + 1)}>Try again<//>`} />
    </div>`;
  }
  const View = loaded[name];
  const ready = View && (!route.caseId || (caseId === route.caseId && recipe));
  return html`<${ViewBoundary} key=${`${name}:${route.caseId || ''}`}>
    <div class="app-view">${ready && html`<${View} route=${route} caseId=${route.caseId} />`}</div>
  <//>`;
}

// ---- drop anywhere, paste anywhere ------------------------------------------------------------------------

function DropTarget({ onFiles, onPaste, inCase }) {
  const ref = useRef(null);
  useEffect(() => {
    let depth = 0;
    const carriesFiles = (event) => !!event.dataTransfer && [...event.dataTransfer.types].includes('Files');
    const show = (on) => {
      const isOpen = ref.current.matches(':popover-open');
      if (on && !isOpen) ref.current.showPopover();
      else if (!on && isOpen) ref.current.hidePopover();
    };
    const enter = (event) => { if (carriesFiles(event)) { event.preventDefault(); depth += 1; show(true); } };
    const over = (event) => { if (carriesFiles(event)) { event.preventDefault(); event.dataTransfer.dropEffect = 'copy'; } };
    const leave = (event) => { if (carriesFiles(event)) { depth = Math.max(0, depth - 1); if (!depth) show(false); } };
    const drop = (event) => {
      if (!carriesFiles(event)) return;
      event.preventDefault();
      depth = 0;
      show(false);
      if (event.dataTransfer.files.length) onFiles([...event.dataTransfer.files]);
    };
    const paste = (event) => {
      if (isTyping(event) || !event.clipboardData || document.querySelector('dialog:modal')) return;
      if (event.clipboardData.files.length) {
        event.preventDefault();
        onFiles([...event.clipboardData.files]);
        return;
      }
      const text = event.clipboardData.getData('text/plain');
      if (!text.trim()) return;
      event.preventDefault();
      if (/[\t\n]/.test(text.trim())) onPaste(text);
    };
    const listeners = { dragenter: enter, dragover: over, dragleave: leave, drop, paste };
    Object.entries(listeners).forEach(([type, fn]) => window.addEventListener(type, fn));
    return () => Object.entries(listeners).forEach(([type, fn]) => window.removeEventListener(type, fn));
  }, [onFiles, onPaste]);
  return html`<div ref=${ref} class="app-drop" popover="manual" aria-hidden="true">
    <${Icon} name="upload" size=${24} />
    <div class="app-drop-title">${inCase ? 'Add tables' : 'New EDA'}</div>
  </div>`;
}

// ---- the ? list -------------------------------------------------------------------------------------------

function CheatSheet({ open, onClose }) {
  const groups = new Map();
  if (open) for (const item of listShortcuts()) groups.set(item.group, [...(groups.get(item.group) || []), item]);
  return html`<${Dialog} open=${open} onClose=${onClose} title="Keys" size="lg">
    <div class="keys-grid">
      ${[...groups].map(([group, items]) => html`<section key=${group} class="keys-group">
        <h3 class="section-title">${group}</h3>
        ${items.map((item) => html`<div key=${item.label} class="keys-row"><span>${item.label}</span><${Kbd} keys=${item.keys} /></div>`)}
      </section>`)}
    </div>
  <//>`;
}

// ---- wiring that lives as long as the app -----------------------------------------------------------------

function watchContact() {
  let poll = null;
  let lastOk = null;
  const off = api.onContact((ok) => {
    const { lost } = store.get().conn;
    if (ok) lastOk = Date.now();
    if (ok && lost) {
      clearInterval(poll);
      store.set({ conn: { lost: false, lastOk } });
      actions.flushDocs();
      const { caseId } = store.get();
      if (caseId) api.get(casePath(caseId, '/state'), { query: { wait: 0 } }).then(actions.applyState, () => {});
    } else if (!ok && !lost) {
      store.set({ conn: { lost: true, lastOk } });
      poll = setInterval(() => api.get('/api/health').catch(() => {}), 5000);
    }
  });
  return () => { off(); clearInterval(poll); };
}

function registerShortcuts(openHelp) {
  const inCase = () => !!store.get().route.caseId;
  const offs = [
    register('mod+k', () => {
      if (document.querySelector('dialog.palette[open]')) closePalette();
      else if (document.querySelector('dialog:modal')) return false;
      else openPalette();
      return true;
    }, { label: 'Search actions', inDialogs: true }),
    register('mod+z', () => { actions.undo(); }, { label: 'Undo', when: inCase, whileTyping: false }),
    register(['shift+mod+z', 'mod+y'], () => { actions.redo(); }, { label: 'Redo', when: inCase, whileTyping: false }),
    register('mod+s', () => {
      const { saved } = store.get();
      actions.say(saved ? `Saved ${formatTime(saved)}` : 'Saved');
    }, { inDialogs: true }),
    register('?', openHelp, { label: 'Keys' }),
  ];
  return () => offs.forEach((off) => off());
}

function shellActions(openHelp) {
  const s = store.get();
  const { caseId } = s.route;
  const list = [
    { id: 'theme', group: 'do', icon: s.theme === 'dark' ? 'sun' : 'moon', title: s.theme === 'dark' ? 'Light theme' : 'Dark theme', synonyms: ['dark mode', 'light mode'], run: toggleTheme },
    { id: 'keys', group: 'do', icon: 'keyboard', title: 'Keys', keys: '?', synonyms: ['help', 'shortcuts', 'hotkeys'], run: openHelp },
    { id: 'cases', group: 'goto', icon: 'home', title: 'EDAs', synonyms: ['home', 'back', 'eda list', 'analyses'], run: () => navigate('#/') },
  ];
  if (!caseId) return list;
  list.push({ id: 'export', group: 'do', icon: 'download', title: 'Export as zip', synonyms: ['backup', 'save', 'download'], run: () => api.download(casePath(caseId, '/export.zip')) });
  if (s.history.can_undo) list.push({ id: 'undo', group: 'do', icon: 'undo', title: `Undo: ${s.history.undo_label}`, keys: 'mod+z', run: actions.undo });
  if (s.history.can_redo) list.push({ id: 'redo', group: 'do', icon: 'redo', title: `Redo: ${s.history.redo_label}`, keys: 'shift+mod+z', run: actions.redo });
  return list;
}

/** A failed request nobody handled still gets said out loud, once. */
function onUnhandled(event) {
  const err = event.reason;
  if (!err || isAbort(err)) return;
  if (err instanceof ApiError && !err.shown && err.code !== 'network') toast(err.message, { kind: 'error', hint: err.hint });
  else if (!(err instanceof ApiError)) actions.say('Something went wrong');
}

export function App() {
  const route = useStore((s) => s.route);
  const current = useStore((s) => s.case);
  const busy = useStore((s) => s.busy);
  const [help, setHelp] = useState(false);

  useEffect(() => {
    const openHelp = () => setHelp(true);
    const os = window.matchMedia('(prefers-color-scheme: dark)');
    const onScheme = () => store.set({ theme: shownTheme() });
    // Hidden: save what was typed. Shown again: pick up what another window changed meanwhile, now and once
    // more when that window's own last save (sent as it was hidden) has had time to land.
    let again = null;
    const onHide = () => {
      clearTimeout(again);
      if (document.visibilityState === 'hidden') {
        actions.flushDocs();
      } else {
        actions.catchUp();
        again = setTimeout(actions.catchUp, 700);
      }
    };
    const onLeave = () => actions.flushDocs({ keepalive: true });
    onScheme();
    os.addEventListener('change', onScheme);
    window.addEventListener('hashchange', syncRoute);
    window.addEventListener('popstate', syncRoute);
    document.addEventListener('visibilitychange', onHide);
    window.addEventListener('pagehide', onLeave);
    window.addEventListener('unhandledrejection', onUnhandled);
    const offs = [watchContact(), registerShortcuts(openHelp), registerProvider({ id: 'shell', actions: () => shellActions(openHelp) })];
    return () => {
      os.removeEventListener('change', onScheme);
      window.removeEventListener('hashchange', syncRoute);
      window.removeEventListener('popstate', syncRoute);
      document.removeEventListener('visibilitychange', onHide);
      clearTimeout(again);
      window.removeEventListener('pagehide', onLeave);
      window.removeEventListener('unhandledrejection', onUnhandled);
      offs.forEach((off) => off());
    };
  }, []);

  useEffect(() => {
    clearQueries();
    if (route.caseId) actions.openCase(route.caseId);
    else actions.closeCase();
  }, [route.caseId]);

  useEffect(() => {
    document.title = route.caseId && current ? `${current.name} - ${APP_NAME}` : APP_NAME;
  }, [route.caseId, current && current.name]);

  return html`<div class="app">
    <${TopBar} onHelp=${() => setHelp(true)} />
    <${LostContact} />
    <main class="app-main">
      <${ProgressLine} active=${busy > 0} delay=${250} />
      <${ViewHost} route=${route} />
    </main>
    <${StatusBar} />
    <${DropTarget} inCase=${!!route.caseId} onFiles=${addFiles} onPaste=${pasteTable} />
    <${Palette} />
    <${CheatSheet} open=${help} onClose=${() => setHelp(false)} />
  </div>`;
}

const addFiles = (files) => actions.addFiles(files).catch(() => {});
const pasteTable = (text) => actions.pasteTable(text).catch(() => {});

export function boot(el) {
  loadLimits(() => api.get('/api/settings'));  // the server's limits (js/limits.js); its defaults until they arrive
  syncRoute();
  store.set({ theme: shownTheme() });
  render(html`<${App} />`, el);
}

const root = typeof document !== 'undefined' ? document.getElementById('app') : null;
if (root) boot(root);
