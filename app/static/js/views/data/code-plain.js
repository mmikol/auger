// The code editor used only when Monaco cannot be loaded (code-editor.js says data-engine="plain"): a textarea over
// its own colouring (code-logic.js), with line numbers. No library: the text is the textarea's, so the browser's
// caret, selection, undo and clipboard work as they do in any text field. (Until 2026-11-18 this was the editor of
// every cell; Monaco took its place.)
//
//   <PlainEditor value onChange lang rows fill single errorLine readOnly label placeholder onRun onSave onSubmit
//                onEscape onFocus innerRef />
//     value / onChange(text)   the code (controlled)
//     lang                     'pandas' (Python's colouring and Enter), 'sql' or 'formula' (SQL's: code-lang.js)
//     rows                     the lines shown before it scrolls (code-logic.js visibleLines)
//     fill                     as tall as its box instead (the bottom dock's Code tab, dock.js; class is-fill)
//     single                   a formula box: no line numbers, Enter calls onSubmit (Shift+Enter starts a line)
//     errorLine                the line (1-based) the last error points at: marked in the text and the numbers
//     onRun(text)              Cmd/Ctrl+Enter          onSave(text)   Cmd/Ctrl+S
//     onEscape()               Escape: the keyboard leaves the text
//
// Keys inside: Tab / Shift+Tab indent and outdent (the lines selected, or at the caret), Enter keeps the indent
// (Python: one stop more after ":", one less after return; SQL: one more after "("), Cmd/Ctrl+Enter runs, Cmd/Ctrl+S saves, Escape leaves. A read
// only editor lets Tab move on. A wheel that the text can scroll with stays in the text.
//
// Selectors: .ce[data-lang][data-engine=plain], .ce-input (the textarea), .ce-hl (the colouring), .ce-gutter,
// .ce-mark[data-line].

import { html, cx, useMemo, useRef } from '../../lib.js';
import { CELL, applyEdit, indent, lineCount, outdent } from './code-logic.js';
import { DEFAULT_LANG, highlightIn, newlineIn } from './code-lang.js';

const mod = (event) => event.metaKey || event.ctrlKey;

/** A formula box: one line high, growing with its lines up to SINGLE.maxLines, then it scrolls. */
export const SINGLE = { pad: 10, maxLines: 6 };
export const singleHeight = (lines) => Math.min(Math.max(lines, 1), SINGLE.maxLines) * CELL.line + SINGLE.pad;

/** Put an edit into the textarea the way typing would, so that the browser's own undo takes it back. */
function put(area, edit, onChange) {
  const want = applyEdit(area.value, edit);
  area.setSelectionRange(edit.from, edit.to);
  let done = false;
  try {
    done = edit.insert === '' && edit.from === edit.to ? true : document.execCommand('insertText', false, edit.insert);
  } catch {
    done = false;
  }
  if (!done || area.value !== want) {
    area.value = want;
    onChange(want);
  }
  area.setSelectionRange(edit.start, edit.end);
}

export function PlainEditor({ value, onChange, lang = DEFAULT_LANG, rows = CELL.minLines, fill = false, single = false, errorLine = null, readOnly = false, label = 'Code', placeholder = '', onRun, onSave, onSubmit, onEscape, onFocus, innerRef }) {
  const layer = useRef(null);
  const numbers = useRef(null);
  const colourLang = lang === 'formula' ? 'sql' : lang;
  const coloured = useMemo(() => highlightIn(value, colourLang), [value, colourLang]);
  const count = lineCount(value);
  const lines = useMemo(() => Array.from({ length: count }, (_, i) => i + 1).join('\n'), [count]);

  const scrolled = (event) => {
    const { scrollLeft: x, scrollTop: y } = event.currentTarget;
    if (layer.current) layer.current.style.transform = `translate(${-x}px, ${-y}px)`;
    if (numbers.current) numbers.current.style.transform = `translateY(${-y}px)`;
  };
  const keyDown = (event) => {
    const area = event.currentTarget;
    const change = (text) => onChange && onChange(text);
    if (event.key === 'Tab' && !mod(event) && !event.altKey) {
      if (readOnly) return;
      event.preventDefault();
      event.stopPropagation();
      put(area, (event.shiftKey ? outdent : indent)(area.value, area.selectionStart, area.selectionEnd), change);
    } else if (event.key === 'Enter' && single && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      event.stopPropagation();
      if (onSubmit) onSubmit(area.value);
    } else if (event.key === 'Enter' && mod(event)) {
      event.preventDefault();
      event.stopPropagation();
      if (onRun) onRun(area.value);
    } else if (event.key.toLowerCase() === 's' && mod(event) && !event.altKey && !event.shiftKey) {
      event.preventDefault();
      event.stopPropagation();
      if (onSave && !readOnly) onSave(area.value);
    } else if (event.key === 'Enter' && !event.shiftKey && !event.altKey && !event.isComposing && !readOnly) {
      event.preventDefault();
      event.stopPropagation();
      put(area, newlineIn(area.value, area.selectionStart, area.selectionEnd, colourLang), change);
    } else if (event.key === 'Escape' && onEscape) {
      event.preventDefault();
      event.stopPropagation();
      if (onEscape) onEscape();
    }
  };
  // The canvas pans with the wheel; while the text itself can scroll that way, the wheel is the text's.
  const wheel = (event) => {
    if (event.ctrlKey || event.metaKey) return;
    const a = event.currentTarget;
    const down = event.deltaY > 0 ? a.scrollTop + a.clientHeight < a.scrollHeight - 1 : event.deltaY < 0 && a.scrollTop > 0;
    const across = event.deltaX > 0 ? a.scrollLeft + a.clientWidth < a.scrollWidth - 1 : event.deltaX < 0 && a.scrollLeft > 0;
    if (down || across) event.stopPropagation();
  };

  const mark = Number.isInteger(errorLine) && errorLine >= 1 && errorLine <= count ? errorLine : null;
  const top = (line) => `${CELL.pad / 2 + (line - 1) * CELL.line}px`;
  const height = { height: `${single ? singleHeight(count) : rows * CELL.line + CELL.pad}px` };
  return html`<div class=${cx('ce', readOnly && 'is-readonly', mark && 'has-error', fill && 'is-fill', single && 'is-single')} data-lang=${lang}
      data-engine="plain" data-label=${label} data-error-line=${mark || undefined} style=${fill ? undefined : height}>
    ${!single && html`<div class="ce-gutter" aria-hidden="true">
      <div class="ce-numbers" ref=${numbers}>
        ${mark && html`<div class="ce-gmark" style=${{ top: top(mark) }}></div>`}
        <pre class="ce-lines">${lines}</pre>
      </div>
    </div>`}
    <div class="ce-body">
      <div class="ce-layer" ref=${layer} aria-hidden="true">
        ${mark && html`<div class="ce-mark" data-line=${mark} style=${{ top: top(mark) }}></div>`}
        <pre class="ce-hl" dangerouslySetInnerHTML=${{ __html: `${coloured}\n` }}></pre>
      </div>
      <textarea class="ce-input" ref=${innerRef} value=${value} readOnly=${readOnly} aria-label=${label} spellcheck=${false}
        autocomplete="off" autocapitalize="off" autocorrect="off" wrap="off" data-gramm="false" placeholder=${placeholder || undefined}
        rows=${single ? Math.max(1, count) : undefined}
        aria-invalid=${mark ? 'true' : undefined}
        onInput=${(event) => onChange && onChange(event.currentTarget.value)} onKeyDown=${keyDown} onScroll=${scrolled}
        onWheel=${wheel} onFocus=${onFocus}></textarea>
    </div>
  </div>`;
}
