// Fields of the step forms that read what the user types the way the browser's locale writes it, and lists that
// reach every value of a column (H36, H37, H40, H45). The rules are pure and live in locale.js / locale-forms.js.
//
//   <NumberText value onChange label placeholder? />   a number typed into a condition: the text is kept as typed
//                     and read by panel-logic (typed / numberNote); what cannot be read one way says why under the box
//   <ListText field value onChange numeric? />          a list in one box: "a, b" or "a; b", "double quotes" keep a
//                     comma inside a value; numeric: numbers in the locale's way, sent as numbers ("2,5; 3" -> [2.5, 3])
//   <DateText value onChange family label />            a date, or a date and time with seconds for a date-time column
//   <ValuesPicker tableId at col value onChange label />  Is in / Not in: the column's values searched on the server
//                     (all of them, not only the most common), and any value typed or pasted as a list
//
// Selectors: .lc-values (the picker and its count line .lc-values-note), .ui-input-note (why a box is refused).

import { html, useEffect, useState } from '../../lib.js';
import { formatCount } from '../../format.js';
import { Field, MultiCombobox, TextField } from '../../ui/index.js';
import { joinList, printNumber, readNumbers, splitList } from '../../locale.js';
import { store } from '../../store.js';
import { numberNote } from './panel-logic.js';
import { castHints, castSpec, dateInput, dateSent, dateValue } from './locale-forms.js';
import { useValues } from './queries.js';

/** The TypeSpec a Cast type of one column to `to` starts with, by the table's own Cast type steps (locale-forms.js). */
export function castFor(tableId, col, to) {
  const { recipe } = store.get();
  const entry = recipe && recipe.nodes ? recipe.nodes[tableId] : null;
  return castSpec(to, null, castHints(entry ? entry.steps : [], col));
}

function useSettled(value, ms = 250) {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), ms);
    return () => clearTimeout(timer);
  }, [value]);
  return settled;
}

export function NumberText({ value, onChange, label, placeholder = '', ...rest }) {
  const text = value === null || value === undefined ? '' : typeof value === 'number' ? printNumber(value) : String(value);
  return html`<${TextField} size="sm" value=${text} onChange=${onChange} label=${label} placeholder=${placeholder}
    inputmode="decimal" note=${numberNote(text)} ...${rest} />`;
}

export function ListText({ field, value, onChange, numeric = false }) {
  const [text, setText] = useState(() => (Array.isArray(value) ? joinList(value) : ''));
  const read = numeric ? readNumbers(text) : null;
  const change = (next) => {
    setText(next);
    if (!numeric) onChange(splitList(next));
    else {
      const got = readNumbers(next);
      onChange(got.error ? [] : got.values);
    }
  };
  return html`<${Field} label=${field.label}>
    <${TextField} value=${text} onChange=${change} label=${field.label} placeholder=${joinList(numeric ? [5, 10, 20] : ['a', 'b', 'c'])}
      note=${read && read.error && text.trim() ? read.error : null} />
  <//>`;
}

export function DateText({ value, onChange, family, label }) {
  const input = dateInput(family);
  return html`<${TextField} size="sm" type=${input.type} step=${input.step} value=${dateValue(value, family)}
    onChange=${(text) => onChange(text ? dateSent(text, family) || text : '')} label=${label} />`;
}

export function ValuesPicker({ tableId, at, col, value, onChange, label }) {
  const [query, setQuery] = useState('');
  const settled = useSettled(query.trim());
  const found = useValues(tableId, col, { at, find: settled || null, limit: 200 });
  const data = found.data;
  const picked = Array.isArray(value) ? value : [];
  const listed = data ? data.values.map((item) => item.value).filter((item) => item !== null && item !== undefined && item !== '').map(String) : [];
  const options = [...new Set([...picked.map(String), ...listed])];
  const cut = data && data.distinct > data.values.length;
  return html`<div class="lc-values">
    <${MultiCombobox} size="sm" options=${options} value=${picked} onChange=${onChange} placeholder="Pick values" label=${label}
      onQuery=${setQuery} create emptyText=${found.loading ? 'Searching' : 'No match'}
      onPasteList=${(text) => (/[,;\n\t]/.test(text) ? splitList(text) : null)} />
    ${cut && html`<span class="lc-values-note">${formatCount(data.values.length)} of ${formatCount(data.distinct)}</span>`}
  </div>`;
}
