// The currency of each number column, for the table below and the charts (agent infer; G13 of .build/generality-blind.md).
// The import writes "currency" into a column's Cast type spec when the signs its cells carry name one currency
// (app/infer.py: the sign or code as the column writes it most, "$", "€", "kr", "CHF"); a column whose cells name
// two or more stays text. No DOM, no requests (tests/verification/js/money-columns.test.mjs).
//
//   withCurrency(columns, steps)   the columns, each number column whose type names a currency with `currency` set
//       (locale-forms.js columnCurrency: the column's own field, else its latest Cast type spec); the same array when
//       none does. grid.js displayText places the sign the locale's way.

import { columnCurrency } from './locale-forms.js';

const NUMBERS = ['int', 'decimal'];

export function withCurrency(columns, steps) {
  if (!Array.isArray(columns) || !Array.isArray(steps) || !steps.length) return columns;
  let changed = false;
  const out = columns.map((column) => {
    if (!column || !NUMBERS.includes(column.family) || column.currency) return column;
    const currency = columnCurrency(steps, columns, column.name);
    if (!currency) return column;
    changed = true;
    return { ...column, currency };
  });
  return changed ? out : columns;
}
