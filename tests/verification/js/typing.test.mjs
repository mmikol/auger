// lib.isTyping (agent finish2, wave 16; .build/defects-metric.md 2): a key pressed where the person is typing never
// reaches the page's shortcuts. A code or formula box shows its text as a focusable textbox (role="textbox") until its
// editor has started; a key typed into it then ("b") must not make a Branch. A read-only textbox takes no typing.
import { test } from 'node:test';
import assert from 'node:assert/strict';

import { isTyping } from '../../../app/static/js/lib.js';

/** A stand-in for a DOM element: its tag, its attributes, and closest() over itself and its parents. */
function element(tagName, attributes = {}, parent = null, editable = false) {
  const el = {
    tagName, parent, isContentEditable: editable,
    getAttribute: (name) => (name in attributes ? attributes[name] : null),
    matches(selector) { return selector.split(',').some((one) => matchOne(el, one.trim())); },
    closest(selector) { for (let at = el; at; at = at.parent) if (at.matches(selector)) return at; return null; },
  };
  return el;
}

// the selectors isTyping may ask about: a class, [attr="v"], :not([attr="v"]), joined
function matchOne(el, selector) {
  const parts = selector.match(/\.[\w-]+|\[[^\]]+\]|:not\(\[[^\]]+\]\)/g) || [];
  if (!parts.length || parts.join('') !== selector) return false;
  return parts.every((part) => {
    if (part.startsWith('.')) return (el.getAttribute('class') || '').split(' ').includes(part.slice(1));
    const negate = part.startsWith(':not(');
    const [, name, value] = part.match(/\[([\w-]+)(?:="([^"]*)")?\]/);
    const has = value === undefined ? el.getAttribute(name) !== null : el.getAttribute(name) === value;
    return negate ? !has : has;
  });
}

const key = (target) => ({ target });

test('inputs, text areas, selects and editable text are typing; a plain element is not', () => {
  assert.equal(isTyping(key(element('INPUT'))), true);
  assert.equal(isTyping(key(element('TEXTAREA'))), true);
  assert.equal(isTyping(key(element('SELECT'))), true);
  assert.equal(isTyping(key(element('DIV', {}, null, true))), true);
  assert.equal(isTyping(key(element('DIV', { class: 'fg-node' }))), false);
  assert.equal(isTyping(key(null)), false);
});

test('a code box that shows its text before its editor starts is typing, and so is anything inside it', () => {
  const box = element('DIV', { class: 'ce-static ce-input', role: 'textbox', tabindex: '0' });
  assert.equal(isTyping(key(box)), true);
  assert.equal(isTyping(key(element('PRE', { class: 'ce-hl' }, element('DIV', { class: 'ce-body' }, box)))), true);
});

test('a read-only textbox (generated code shown, not edited) leaves the keys to the page', () => {
  const shown = element('DIV', { class: 'ce-static ce-input', role: 'textbox', 'aria-readonly': 'true' });
  assert.equal(isTyping(key(shown)), false);
});

test('a cell being edited in the table is typing', () => {
  const cell = element('DIV', { class: 'ag-cell ag-cell-inline-editing' });
  assert.equal(isTyping(key(element('SPAN', {}, cell))), true);
});
