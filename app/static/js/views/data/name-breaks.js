// Where a long name may go on to the next line (agent page): after a mark that joins its words (_ - . / \ : + and
// the like: any punctuation or symbol of any script) and between a small letter and a capital (camelCase), never
// inside a word. Pure; tests tests/verification/js/data-name-breaks.test.mjs.
//
//   nameParts(name) -> [piece, ...]   the name cut at each such place; joined, the pieces are the name
//   <BreakableName name />            the name with a <wbr> at each place (the list of tables, chips); a word longer
//                                     than its line is still cut by the CSS (overflow-wrap: break-word)

import { html } from '../../lib.js';

const JOIN = /[\p{P}\p{S}]/u;          // a mark between two words: the break goes after it (and after a run of them)
const SMALL = /\p{Ll}/u;
const CAPITAL = /\p{Lu}/u;

export function nameParts(name) {
  const text = String(name ?? '');
  const chars = [...text];
  const parts = [];
  let piece = '';
  chars.forEach((ch, i) => {
    const next = chars[i + 1];
    piece += ch;
    if (next === undefined) return;
    const afterMark = JOIN.test(ch) && !JOIN.test(next) && !/\s/u.test(next);
    const camel = SMALL.test(ch) && CAPITAL.test(next);
    if (afterMark || camel) {
      parts.push(piece);
      piece = '';
    }
  });
  if (piece) parts.push(piece);
  return parts.length ? parts : [''];
}

export function BreakableName({ name }) {
  return nameParts(name).map((part, i) => (i ? html`<wbr />${part}` : part));
}
