// The formula box: a box to type a formula in, with what can go into it one click away.
//
//   <FormulaBox value onChange columns label placeholder plain onSubmit />     plain: a column's button puts its bare
//       name in the box · Functions (the searchable list of GET C/functions: type to narrow, Down / Up walk, Enter
//       takes the first; a pick lands at the caret with its arguments, the first one selected) · Values (the named
//       values of the case, only when there are any: values.js) · one button per column
//   <FormulaLine value onChange columns label placeholder plain onSubmit innerRef />   the box alone, without its bar
//       Both are one-line code editors (code-editor.js `single`, Monaco; agent editor): DuckDB's colours, the
//       columns, the catalog's functions and DuckDB's own completed while typing and explained on hover, Enter
//       submits (onSubmit, else the form the box is in), Shift+Enter starts a second line.
//   <FunctionList onPick(entry) close() />     the list alone
//   useFunctions()                             GET C/functions: {groups, functions}, asked again when a saved
//                                              formula changes
//
// Selectors: .fx (the box with its bar), .ce.is-single[data-label] (the box), [data-act="functions"], .fx-pop,
// .fx-item[data-fn][data-group], .fx-words, .fx-example, .fx-result, .dp-expr-col (a column).

import { html, useLayoutEffect, useRef, useState } from '../../lib.js';
import { api, casePath } from '../../api.js';
import { useQuery } from '../../query.js';
import { useStore } from '../../store.js';
import { Button, Popover, TextField } from '../../ui/index.js';
import { CodeEditor } from './code-editor.js';
import { findFunctions, groupFunctions, insertInto, valueRef } from './tools-logic.js';
import { ValuePick } from './values.js';
import { formulaHint } from './locale-forms.js';

export function useFunctions() {
  const caseId = useStore((s) => s.caseId);
  const saved = useStore((s) => (s.recipe && s.recipe.functions) || null);
  return useQuery(caseId ? ['functions', caseId, saved] : null, (signal) => api.get(casePath(caseId, '/functions'), { signal }));
}

export function FunctionList({ onPick, close }) {
  const read = useFunctions();
  const [text, setText] = useState('');
  const data = read.data;
  const typed = text.trim() !== '';
  const found = data ? findFunctions(data.functions, text) : [];
  const pick = (entry) => { close(); onPick(entry); };
  const keyDown = (event) => {
    const root = event.currentTarget;
    const list = [...root.querySelectorAll('.fx-item')];
    const now = list.indexOf(document.activeElement);
    // The list lives inside a form: its keys stay its own (Enter does not apply the step, Escape closes only the list).
    event.stopPropagation();
    if (event.key === 'Escape') close();
    else if (event.key === 'ArrowDown' && list.length) list[Math.min(now + 1, list.length - 1)].focus();
    else if (event.key === 'ArrowUp' && now >= 0) (now === 0 ? root.querySelector('input') : list[now - 1]).focus();
    else if (event.key === 'Enter' && now < 0) { if (typed && found.length) pick(found[0]); } else return;
    event.preventDefault();
  };
  const item = (entry, i) => html`<button type="button" class="fx-item" key=${`${entry.group} ${entry.name} ${i}`} data-fn=${entry.name} data-group=${entry.group}
      onClick=${() => pick(entry)}>
    <span class="fx-words">${entry.words}</span>
    <code class="fx-example">${entry.example}</code>
    ${(entry.result !== null && entry.result !== undefined ? entry.result : entry.expr) && html`<span class="fx-result">
      ${entry.result !== null && entry.result !== undefined ? `→ ${entry.result}` : `= ${entry.expr}`}</span>`}
  </button>`;
  return html`<div class="fx-body" onKeyDown=${keyDown}>
    <${TextField} size="sm" icon="search" value=${text} onChange=${setText} placeholder="Search" label="Search functions" />
    <div class="fx-list" role="group" aria-label="Functions">
      ${typed
        ? found.map(item)
        : data && groupFunctions(data.groups, data.functions).map(([group, entries]) => html`<div class="fx-group" key=${group} data-group=${group} role="group" aria-label=${group}>
            <div class="ui-menu-label">${group}</div>
            ${entries.map(item)}
          </div>`)}
      ${typed && data && !found.length && html`<div class="dv-ops-none">No match</div>`}
      ${read.error && html`<div class="dv-ops-none" role="alert">${read.error.message}</div>`}
    </div>
  </div>`;
}

/** One line of formula: a code editor that completes the columns and the functions (the catalog's and DuckDB's). */
export function FormulaLine({ value, onChange, columns = [], label, placeholder = null, plain = false, onSubmit, innerRef }) {
  const read = useFunctions();
  const functions = read.data ? read.data.functions : null;
  return html`<${CodeEditor} single lang="formula" value=${value || ''} onChange=${onChange} label=${label} innerRef=${innerRef}
    placeholder=${placeholder === null ? formulaHint(columns) : placeholder} onSubmit=${onSubmit}
    columns=${plain ? () => columns.map((column) => ({ ...column, plain: true })) : columns} formulas=${() => functions || []} />`;
}

export function FormulaBox({ value, onChange, columns = [], label, placeholder = null, plain = false, onSubmit }) {
  const box = useRef(null);
  const pending = useRef(null);   // {from, to}: what to select once the new text is in the box
  const listOpen = useRef(false);
  const text = value || '';

  const settle = () => {
    const el = box.current;
    const next = pending.current;
    if (!next || !el || listOpen.current) return;
    pending.current = null;
    el.focus();
    el.setSelectionRange(next.from, next.to);
  };
  // After something was put in, the typing goes on where it landed.
  useLayoutEffect(settle);

  const put = (insert, args) => {
    const el = box.current;
    const next = insertInto(text, el ? el.selectionStart : text.length, el ? el.selectionEnd : text.length, insert, args);
    pending.current = { from: next.from, to: next.to };
    onChange(next.text);
  };
  const opened = (open) => {
    listOpen.current = open;
    if (!open) settle();
  };

  return html`<div class="fx">
    <${FormulaLine} innerRef=${box} value=${text} onChange=${onChange} label=${label} placeholder=${placeholder} columns=${columns} plain=${plain} onSubmit=${onSubmit} />
    <div class="fx-bar">
      <${Popover} label="Functions" class="fx-pop" onOpenChange=${opened}
          trigger=${(props) => html`<${Button} size="sm" variant="ghost" icon="search" data-act="functions" ...${props}>Functions<//>`}>
        ${({ close }) => html`<${FunctionList} close=${close} onPick=${(entry) => put(entry.insert, entry.args)} />`}
      <//>
      <${ValuePick} onPick=${(name) => put(valueRef(name))} onOpenChange=${opened} />
    </div>
    ${columns.length > 0 && html`<div class="dp-expr-cols" role="group" aria-label="Columns">
      ${columns.map((column) => html`<button type="button" key=${column.name} class="dp-expr-col" title="Insert"
        onMouseDown=${(event) => event.preventDefault()} onClick=${() => put(plain ? column.name : `"${column.name.replace(/"/g, '""')}"`)}>${column.name}</button>`)}
    </div>`}
  </div>`;
}
