// The code editor of every place code is shown or typed (owner: editor): Map cells (pandas and SQL), the bottom
// dock's Code tab, the SQL sheet, read-only generated code, and the formula boxes of the forms. It is Monaco, the
// editor of VS Code (code-monaco.js), behind the props the cells always had, so callers barely change.
//
//   <CodeEditor value onChange lang rows fill single errorLine errorText readOnly label placeholder minimap
//               columns formulas tables lazy onRun onSave onSubmit onEscape onFocus innerRef />
//     value / onChange(text)   the code (controlled: a value changed elsewhere - a draft typed in the dock, Discard,
//                              Save - is put into the editor as an edit, so its caret and undo stay)
//     lang                     'pandas' (Python), 'sql' (DuckDB) or 'formula' (a DuckDB expression with {values})
//     rows                     the lines shown before it scrolls (code-logic.js visibleLines); fill: as tall as its
//                              box (the dock's Code tab, the SQL sheet; class is-fill)
//     single                   a formula box: no line numbers, one line high and growing to SINGLE.maxLines (code-
//                              plain.js), Enter submits (onSubmit, else the form it is in), Shift+Enter starts a line,
//                              Tab moves on
//     errorLine / errorText    the line (1-based) the last run's error points at and its message: the line is marked
//                              (class ce-mark, in the numbers ce-gmark), underlined, the message shows on hover
//     readOnly                 generated code that cannot be typed in (Tab moves on)
//     minimap                  'optional': the editor's context menu and F1 offer "Minimap", kept per browser
//                              (auger.editor.minimap); cells have none
//     columns                  the input table's columns [{name, type | family}] or () => that (or a Promise):
//                              completed (Ctrl+Space, and while typing) and explained on hover, quoted for the language
//     formulas / tables        () => the catalog of formula functions (GET C/functions) / table names (SQL)
//     lazy                     'view' (a cell: made when it comes into sight, given back when out of it a while),
//                              'focus' (a formula box: made when it is clicked or focused), 'now' (fill: at once).
//                              Before that, and while Monaco loads, the code shows as coloured text (ce-static).
//     onRun(text)  Cmd/Ctrl+Enter     onSave(text)  Cmd/Ctrl+S     onEscape()  Escape (no widget open); without
//                              onEscape, Escape does what it does where the editor stands (the form or the dialog closes)
//     autoFocus                the keyboard goes in as soon as the editor is made
//     innerRef                 receives {focus(opts), readOnly, isConnected, value, selectionStart, selectionEnd,
//                              setSelectionRange(from, to)}: what map.js / dock.js / functions.js used of the textarea
//
// VS Code's keys work as there: Cmd/Ctrl+F find (and replace), Cmd/Ctrl+/ comment, Alt+Up / Down move lines,
// Shift+Alt+Down copy lines, Alt+click and Cmd/Ctrl+D more cursors, Ctrl+Space suggestions, folding, F1.
// When Monaco cannot be loaded every editor is the textarea editor of code-plain.js (data-engine="plain").
//
// Selectors: .ce[data-lang][data-engine=static | monaco | plain][data-label][data-error-line] (.is-live .is-single
// .is-fill .is-readonly .has-error); .ce-input (what takes the keyboard: the coloured text before Monaco, Monaco's
// textarea once it is made, the textarea of the plain editor); .ce-static, .ce-box (Monaco's); .ce-mark.
// For tests and tools: the .ce element carries ceApi {value(), set(text), focus(), live(), editor(), selection(),
// select(from, to)} (offsets in the text).

import { html, cx, Component } from '../../lib.js';
import { store } from '../../store.js';
import { CELL, lineCount } from './code-logic.js';
import { highlightIn } from './code-lang.js';
import { PlainEditor, SINGLE, singleHeight } from './code-plain.js';
import { LANG_ID, bindModel, editorFont, loadMonaco, monacoNow, overflowNode, queueMount, unbindModel, whenVisible } from './code-monaco.js';

export { SINGLE, singleHeight };

const HIDE_AFTER_MS = 4000;   // a cell out of sight this long gives its editor back (the text, undo and marks stay)
const MINIMAP_KEY = 'auger.editor.minimap';
let plain = false;            // Monaco could not be loaded: every editor is the textarea editor (code-plain.js)

const langOf = (props) => (props.lang === 'sql' || props.lang === 'formula' ? props.lang : 'pandas');
const lazyOf = (props) => props.lazy || (props.fill ? 'now' : props.single ? 'focus' : 'view');

function assign(ref, value) {
  if (typeof ref === 'function') ref(value);
  else if (ref && typeof ref === 'object') ref.current = value;
}

function minimapWanted() {
  try { return localStorage.getItem(MINIMAP_KEY) === 'on'; } catch { return false; }
}

const escapeMarkdown = (text) => String(text).replace(/[\\`*_{}[\]()#+\-.!|<>]/g, (c) => `\\${c}`);

export class CodeEditor extends Component {
  constructor(props) {
    super(props);
    this.state = { live: false, plain, coloured: null };
    this.host = null;
    this.box = null;
    this.editor = null;
    this.model = null;
    this.view = [];          // what belongs to the editor (disposed with it)
    this.marks = null;
    this.applying = false;
    this.caret = null;       // {from, to}: a selection asked for before the editor was there
    this.at = null;          // where a click on the coloured text was: the caret goes there
    const self = this;
    this.handle = {
      focus: (opts) => self.focus(opts),
      get readOnly() { return !!self.props.readOnly; },
      get isConnected() { return !!self.host && self.host.isConnected; },
      get value() { return self.text(); },
      get selectionStart() { return self.selection()[0]; },
      get selectionEnd() { return self.selection()[1]; },
      setSelectionRange: (from, to) => self.select(from, to),
    };
    this.setHost = (el) => {
      this.host = el;
      if (el) {
        el.ceApi = {
          value: () => this.text(), set: (text) => this.setText(text), focus: () => this.focus(), live: () => !!this.editor,
          editor: () => this.editor, selection: () => this.selection(), select: (from, to) => this.select(from, to),
        };
      }
    };
    this.setBox = (el) => { this.box = el; };
    this.wake = (event) => {
      if (event.type === 'mousedown') {
        if (event.button !== 0) return;
        event.preventDefault();   // the click's own focus would land on the coloured text, which Monaco replaces now
        this.at = { x: event.clientX, y: event.clientY };
      }
      this.focus();
    };
    this.wheel = (event) => {
      // Ctrl/Cmd + wheel (and a pinch) zooms the canvas the editor sits on, not the code
      if (!(event.ctrlKey || event.metaKey) || !this.host || !this.host.parentElement) return;
      event.stopPropagation();
      const copy = new WheelEvent('wheel', event);
      this.host.parentElement.dispatchEvent(copy);
      if (copy.defaultPrevented) event.preventDefault();
    };
  }

  // ---- what it holds --------------------------------------------------------------------------------------------

  text() {
    return this.model ? this.model.getValue() : String(this.props.value ?? '');
  }

  selection() {
    if (this.editor && this.model) {
      const s = this.editor.getSelection();
      return s ? [this.model.getOffsetAt(s.getStartPosition()), this.model.getOffsetAt(s.getEndPosition())] : [0, 0];
    }
    if (this.caret) return [this.caret.from, this.caret.to];
    const end = this.text().length;
    return [end, end];
  }

  select(from, to = from) {
    this.caret = { from, to };
    if (!this.editor || !this.model) return;
    const m = monacoNow();
    const a = this.model.getPositionAt(from), b = this.model.getPositionAt(to);
    this.editor.setSelection(new m.Selection(a.lineNumber, a.column, b.lineNumber, b.column));
    this.caret = null;
  }

  /** Put a text in as one edit (it can be undone), the way a paste would; a formula box or cell not made yet is made. */
  async setText(text) {
    const m = await loadMonaco();
    if (!m || this.gone) {
      if (this.props.onChange) this.props.onChange(String(text));
      return this.text();
    }
    this.mount();
    if (!this.model) return this.text();
    this.editor.executeEdits('set', [{ range: this.model.getFullModelRange(), text: String(text) }]);
    this.editor.pushUndoStop();
    return this.text();
  }

  editorContext() {
    const self = this;
    const call = (what) => (typeof what === 'function' ? what() : what || []);
    return {
      get lang() { return langOf(self.props); },
      columns: () => call(self.props.columns),
      formulas: () => call(self.props.formulas),
      tables: () => call(self.props.tables),
    };
  }

  // ---- Monaco, when it is wanted --------------------------------------------------------------------------------

  componentDidMount() {
    if (this.state.plain) return;   // the textarea editor's own ref is innerRef's
    assign(this.props.innerRef, this.handle);
    if (this.props.autoFocus) this.wanted = true;
    if (this.host) this.host.addEventListener('wheel', this.wheel, { capture: true, passive: false });
    loadMonaco().then((m) => {
      if (this.gone) return;
      if (!m) {
        plain = true;
        this.setState({ plain: true });
        return;
      }
      const lazy = lazyOf(this.props);
      if (lazy === 'now' || this.wanted) this.mount();
      else if (lazy === 'view') this.offWatch = whenVisible(this.host, () => this.shown(), () => this.hidden());
      if (this.wanted) this.focusNow();
      if (lazy === 'focus') {
        // Monaco's colours change with the theme, a frame after it (code-monaco.js): coloured again after that
        let theme = store.get().theme;
        this.offTheme = store.subscribe((state) => {
          if (state.theme === theme) return;
          theme = state.theme;
          requestAnimationFrame(() => requestAnimationFrame(() => { if (!this.gone) this.colour(); }));
        });
      }
      this.colour();
    });
  }

  shown() {
    clearTimeout(this.hideTimer);
    if (!this.editor && !this.queued) this.queued = queueMount(() => { this.queued = null; this.mount(); });
  }

  hidden() {
    if (this.queued) { this.queued(); this.queued = null; }
    if (!this.editor) return;
    clearTimeout(this.hideTimer);
    this.hideTimer = setTimeout(() => {
      if (!this.editor || this.gone || this.editor.hasTextFocus() || (this.host && this.host.contains(document.activeElement))) return;
      this.dropView();
      this.setState({ live: false });
    }, HIDE_AFTER_MS);
  }

  focus(opts) {
    this.wanted = true;
    if (plain || this.state.plain) return;
    const m = monacoNow();
    if (!m) return;   // loadMonaco's answer mounts and focuses it
    this.mount();
    this.focusNow(opts);
  }

  focusNow() {
    const ed = this.editor;
    this.wanted = false;
    if (!ed) return;
    if (this.at) {
      const target = ed.getTargetAtClientPoint(this.at.x, this.at.y);
      if (target && target.position) ed.setPosition(target.position);
      this.at = null;
    } else if (this.caret) {
      this.select(this.caret.from, this.caret.to);
    }
    ed.focus();
  }

  makeModel(m) {
    if (this.model) return;
    this.model = m.editor.createModel(String(this.props.value ?? ''), LANG_ID[langOf(this.props)]);
    this.model.updateOptions({ tabSize: 4, insertSpaces: true });
    bindModel(this.model, this.editorContext());
    this.modelChange = this.model.onDidChangeContent(() => {
      if (this.applying) return;
      if (this.props.onChange) this.props.onChange(this.model.getValue());
    });
    this.mark(m);
  }

  options() {
    const p = this.props;
    const single = !!p.single;
    const top = !!(this.host && this.host.closest('dialog, [popover]'));
    // On the canvas (Map cells) the canvas zooms by a CSS scale: the widgets stay inside the editor and zoom with
    // it (the cell comes to the front while it has the keyboard). Anywhere else they are drawn over the page.
    const onCanvas = !!(this.host && this.host.closest('.fg-world'));
    return {
      ...editorFont(),
      theme: 'auger',
      readOnly: !!p.readOnly,
      ariaLabel: p.label || 'Code',
      placeholder: p.placeholder || undefined,
      automaticLayout: true,
      editContext: false,
      scrollBeyondLastLine: false,
      minimap: { enabled: p.minimap === 'optional' && minimapWanted(), renderCharacters: false, scale: 1 },
      lineNumbers: single ? 'off' : 'on',
      lineNumbersMinChars: 3,
      lineDecorationsWidth: single ? 0 : 10,
      glyphMargin: false,
      folding: !single,
      showFoldingControls: 'mouseover',
      renderLineHighlight: single ? 'none' : 'line',
      renderLineHighlightOnlyWhenFocus: true,
      overviewRulerLanes: 0,
      overviewRulerBorder: false,
      hideCursorInOverviewRuler: true,
      scrollbar: { alwaysConsumeMouseWheel: false, useShadows: false, verticalScrollbarSize: 8, horizontalScrollbarSize: 8, vertical: single ? 'hidden' : 'auto' },
      padding: single ? { top: SINGLE.pad / 2, bottom: SINGLE.pad / 2 } : { top: CELL.pad / 2, bottom: CELL.pad / 2 },
      tabSize: 4,
      insertSpaces: true,
      detectIndentation: false,
      tabFocusMode: single || !!p.readOnly,
      autoIndent: 'full',
      autoClosingBrackets: 'languageDefined',
      autoClosingQuotes: 'languageDefined',
      matchBrackets: 'always',
      bracketPairColorization: { enabled: false },
      guides: { indentation: !single, bracketPairs: false },
      quickSuggestions: { other: true, comments: false, strings: true },
      suggestOnTriggerCharacters: true,
      wordBasedSuggestions: 'off',
      suggest: { showWords: false, showStatusBar: false, preview: false },
      hover: { delay: 350 },
      fixedOverflowWidgets: !onCanvas,
      ...(onCanvas ? {} : { overflowWidgetsDomNode: overflowNode(this.host) }),
      contextmenu: !top,
      stickyScroll: { enabled: false },
      unicodeHighlight: { ambiguousCharacters: false, invisibleCharacters: false, nonBasicASCII: false },
      links: false,
      lightbulb: { enabled: 'off' },
      codeLens: false,
      wordWrap: 'off',
      roundedSelection: false,
      cursorBlinking: 'smooth',
      fontLigatures: false,
      multiCursorModifier: 'alt',
      find: { addExtraSpaceOnTop: false, seedSearchStringFromSelection: 'selection' },
      ...(single ? { scrollBeyondLastColumn: 0, occurrencesHighlight: 'off', selectionHighlight: false } : {}),
    };
  }

  mount() {
    const m = monacoNow();
    if (!m || this.editor || this.gone || !this.box || this.state.plain) return;
    this.makeModel(m);
    const ed = m.editor.create(this.box, { model: this.model, ...this.options() });
    this.editor = ed;
    this.view = [
      ed.onDidFocusEditorText(() => { if (this.props.onFocus) this.props.onFocus(); }),
      ed.onKeyDown((event) => this.key(m, event)),
    ];
    if (this.props.minimap === 'optional') {
      this.view.push(ed.addAction({
        id: 'auger.minimap', label: 'Minimap', contextMenuGroupId: 'navigation', contextMenuOrder: 9,
        run: () => {
          const on = !minimapWanted();
          try { localStorage.setItem(MINIMAP_KEY, on ? 'on' : 'off'); } catch { /* kept for this editor only */ }
          ed.updateOptions({ minimap: { enabled: on } });
        },
      }));
    }
    this.marks = ed.createDecorationsCollection([]);
    this.mark(m);
    measureGutter(ed);
    if (!this.state.live) this.setState({ live: true });
  }

  dropView() {
    for (const part of this.view) part.dispose();
    this.view = [];
    if (this.marks) { this.marks.clear(); this.marks = null; }
    if (this.editor) { this.editor.dispose(); this.editor = null; }
  }

  /** Is one of the editor's own widgets open (suggestions, find, hints, a snippet's stops)? Escape and Enter are theirs. */
  widgetOpen() {
    const ed = this.editor;
    if (!ed) return false;
    const snippet = ed.getContribution('snippetController2');
    if (snippet && typeof snippet.isInSnippet === 'function' && snippet.isInSnippet()) return true;
    const node = ed.getDomNode();
    const overflow = overflowNode(this.host);
    const open = (root, selector) => !!root && [...root.querySelectorAll(selector)].some((el) => el.offsetParent !== null || el.getClientRects().length > 0);
    return open(overflow, '.suggest-widget.visible, .parameter-hints-widget.visible') || open(node, '.find-widget.visible, .suggest-widget.visible');
  }

  key(m, event) {
    const p = this.props;
    const KC = m.KeyCode;
    const mod = event.metaKey || event.ctrlKey;
    const stop = () => { event.preventDefault(); event.stopPropagation(); };
    if (event.keyCode === KC.Enter && mod && !event.altKey) {
      stop();
      if (p.single && !p.onRun) this.submit();
      else if (p.onRun) p.onRun(this.text());
    } else if (event.keyCode === KC.KeyS && mod && !event.altKey && !event.shiftKey) {
      stop();
      if (p.onSave && !p.readOnly) p.onSave(this.text());
    } else if (event.keyCode === KC.Enter && p.single && !mod && !event.shiftKey && !event.altKey && !this.widgetOpen()) {
      stop();
      this.submit();
    } else if (event.keyCode === KC.Escape && !this.widgetOpen() && this.editor.getSelections().length <= 1) {
      if (p.onEscape) {
        stop();
        p.onEscape();
      } else if (this.editor.getSelection().isEmpty()) {
        stop();
        this.escapeOut();
      }
    }
  }

  /** Escape with nothing of the editor's own open: what Escape does where the editor stands (a form closes, a
   *  dialog closes), as for a text field. Monaco keeps Escape for itself; it is passed on as the page's. */
  escapeOut() {
    const host = this.host;
    if (!host) return;
    const again = new KeyboardEvent('keydown', { key: 'Escape', code: 'Escape', bubbles: true, cancelable: true, composed: true });
    host.dispatchEvent(again);
    if (again.defaultPrevented) return;
    const dialog = host.closest('dialog');
    if (!dialog || !dialog.open) return;
    const cancel = new Event('cancel', { cancelable: true });
    dialog.dispatchEvent(cancel);
    if (!cancel.defaultPrevented) dialog.close();
  }

  submit() {
    const p = this.props;
    if (p.onSubmit) { p.onSubmit(this.text()); return; }
    const form = this.host && this.host.closest('form');
    if (form && typeof form.requestSubmit === 'function') form.requestSubmit();
  }

  /** The last error: the line marked and underlined, its message on hover. */
  mark(m) {
    const model = this.model;
    if (!model) return;
    const p = this.props;
    const count = model.getLineCount();
    const line = Number.isInteger(p.errorLine) && p.errorLine >= 1 && p.errorLine <= count ? p.errorLine : null;
    const message = p.errorText ? String(p.errorText) : '';
    m.editor.setModelMarkers(model, 'auger', line ? [{
      severity: m.MarkerSeverity.Error, message: message || 'Error',
      startLineNumber: line, startColumn: model.getLineFirstNonWhitespaceColumn(line) || 1, endLineNumber: line, endColumn: model.getLineMaxColumn(line),
    }] : []);
    if (this.marks) {
      this.marks.set(line ? [{
        range: new m.Range(line, 1, line, 1),
        options: { isWholeLine: true, className: 'ce-mark', linesDecorationsClassName: 'ce-gmark', ...(message ? { hoverMessage: { value: escapeMarkdown(message) } } : {}) },
      }] : []);
    }
  }

  /** A formula box not made yet shows its text in Monaco's own colours, so that nothing changes when it is made. */
  colour() {
    const m = monacoNow();
    if (!m || this.editor || lazyOf(this.props) !== 'focus') return;
    const text = String(this.props.value ?? '');
    const key = `${store.get().theme}\n${langOf(this.props)}\n${text}`;
    if (this.colourKey === key) return;
    this.colourKey = key;
    m.editor.colorize(text, LANG_ID[langOf(this.props)], { tabSize: 4 }).then((coloured) => {
      if (!this.gone && this.colourKey === key) this.setState({ coloured: { key, html: coloured } });
    }, () => {});
  }

  componentDidUpdate(prev) {
    const p = this.props;
    if (this.state.plain) return;
    if (p.innerRef !== prev.innerRef) { assign(prev.innerRef, null); assign(p.innerRef, this.handle); }
    const m = monacoNow();
    if (!m) return;
    if (this.model) {
      const text = String(p.value ?? '');
      if (text !== this.model.getValue()) this.replace(m, text);
      if (langOf(p) !== langOf(prev)) m.editor.setModelLanguage(this.model, LANG_ID[langOf(p)]);
      if (p.errorLine !== prev.errorLine || p.errorText !== prev.errorText || p.value !== prev.value) this.mark(m);
    }
    if (this.editor && (p.readOnly !== prev.readOnly || p.label !== prev.label || p.placeholder !== prev.placeholder)) {
      this.editor.updateOptions({ readOnly: !!p.readOnly, ariaLabel: p.label || 'Code', placeholder: p.placeholder || undefined, tabFocusMode: !!p.single || !!p.readOnly });
    }
    if (!this.editor) this.colour();
    else if (this.state.live) {
      // the element that takes the keyboard is .ce-input: the coloured text before Monaco, Monaco's textarea after
      const input = this.editor.getDomNode() && this.editor.getDomNode().querySelector('textarea');
      if (input && !input.classList.contains('ce-input')) input.classList.add('ce-input');
    }
  }

  /** A value changed elsewhere: only what differs is replaced, as one edit, so this editor's caret stays put. */
  replace(m, text) {
    const model = this.model;
    const old = model.getValue();
    let a = 0;
    while (a < old.length && a < text.length && old.charCodeAt(a) === text.charCodeAt(a)) a += 1;
    let b = 0;
    while (b < old.length - a && b < text.length - a && old.charCodeAt(old.length - 1 - b) === text.charCodeAt(text.length - 1 - b)) b += 1;
    const range = m.Range.fromPositions(model.getPositionAt(a), model.getPositionAt(old.length - b));
    this.applying = true;
    try {
      model.pushEditOperations(this.editor ? this.editor.getSelections() : [], [{ range, text: text.slice(a, text.length - b) }], () => null);
    } finally {
      this.applying = false;
    }
  }

  componentWillUnmount() {
    this.gone = true;
    clearTimeout(this.hideTimer);
    if (this.offWatch) this.offWatch();
    if (this.offTheme) this.offTheme();
    if (this.queued) this.queued();
    if (this.host) this.host.removeEventListener('wheel', this.wheel, { capture: true });
    this.dropView();
    if (this.modelChange) this.modelChange.dispose();
    if (this.model) {
      unbindModel(this.model);
      const m = monacoNow();
      if (m) m.editor.setModelMarkers(this.model, 'auger', []);
      this.model.dispose();
      this.model = null;
    }
    assign(this.props.innerRef, null);
  }

  // ---- drawing --------------------------------------------------------------------------------------------------

  render(p, s) {
    if (s.plain) {
      return html`<${PlainEditor} value=${p.value} onChange=${p.onChange} lang=${p.lang} rows=${p.rows} fill=${p.fill} single=${p.single}
        errorLine=${p.errorLine} readOnly=${p.readOnly} label=${p.label} placeholder=${p.placeholder} onRun=${p.onRun} onSave=${p.onSave}
        onSubmit=${p.onSubmit || (p.single ? submitFocusedForm : undefined)} onEscape=${p.onEscape} onFocus=${p.onFocus} innerRef=${p.innerRef} />`;
    }
    const lang = langOf(p);
    const single = !!p.single;
    const text = String(p.value ?? '');
    const count = lineCount(text);
    const mark = Number.isInteger(p.errorLine) && p.errorLine >= 1 && p.errorLine <= count ? p.errorLine : null;
    const rows = p.rows || CELL.minLines;
    const height = p.fill ? undefined : { height: `${single ? singleHeight(count) : rows * CELL.line + CELL.pad}px` };
    return html`<div ref=${this.setHost} class=${cx('ce', p.readOnly && 'is-readonly', mark && 'has-error', p.fill && 'is-fill', single && 'is-single', s.live && 'is-live')}
        data-lang=${lang} data-engine=${s.live ? 'monaco' : 'static'} data-label=${p.label || 'Code'} data-error-line=${mark || undefined} style=${height}>
      <div class="ce-box" ref=${this.setBox}></div>
      ${!s.live && this.drawStatic(p, s, { lang, single, text, count, mark })}
    </div>`;
  }

  drawStatic(p, s, { lang, single, text, count, mark }) {
    const top = (line) => `${(single ? SINGLE.pad : CELL.pad) / 2 + (line - 1) * CELL.line}px`;
    const coloured = s.coloured && s.coloured.key === `${store.get().theme}\n${lang}\n${text}` ? s.coloured.html : `${highlightIn(text, lang === 'formula' ? 'sql' : lang)}\n`;
    const lines = single ? '' : Array.from({ length: count }, (_, i) => i + 1).join('\n');
    return html`<div class="ce-static ce-input" tabIndex="0" role="textbox" aria-label=${p.label || 'Code'} aria-multiline=${single ? 'false' : 'true'}
        aria-readonly=${p.readOnly ? 'true' : undefined} aria-invalid=${mark ? 'true' : undefined} onFocus=${this.wake} onMouseDown=${this.wake}>
      ${!single && html`<div class="ce-gutter" aria-hidden="true"><div class="ce-numbers">
        ${mark && html`<div class="ce-gmark" style=${{ top: top(mark) }}></div>`}
        <pre class="ce-lines">${lines}</pre>
      </div></div>`}
      <div class="ce-body" aria-hidden="true">
        <div class="ce-layer">
          ${mark && html`<div class="ce-mark" data-line=${mark} style=${{ top: top(mark) }}></div>`}
          <pre class="ce-hl" dangerouslySetInnerHTML=${{ __html: coloured }}></pre>
        </div>
        ${!text && p.placeholder && html`<span class="ce-placeholder">${p.placeholder}</span>`}
      </div>
    </div>`;
  }
}

/** The plain editor's Enter in a formula box: the form the keyboard is in is applied. */
function submitFocusedForm() {
  const form = document.activeElement && document.activeElement.closest('form');
  if (form && typeof form.requestSubmit === 'function') form.requestSubmit();
}

let measured = false;
/** The coloured text before Monaco starts where Monaco's text will start: its gutter, measured once. */
function measureGutter(ed) {
  if (measured) return;
  const info = ed.getLayoutInfo();
  if (!info || !info.contentLeft || ed.getRawOptions().lineNumbers === 'off') return;
  measured = true;
  document.documentElement.style.setProperty('--ce-gutter', `${Math.round(info.decorationsLeft)}px`);
  document.documentElement.style.setProperty('--ce-text', `${Math.round(info.contentLeft - info.decorationsLeft)}px`);
}
