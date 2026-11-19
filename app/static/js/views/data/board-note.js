// The Note display board (SPEC 19, view type "text"): a few lines of the user's own text in the path.
// Spec: {text}. The text is saved as it is typed (boards.js: onChange); a folded note shows its first line.
//
// Selectors: .bd-note-board, textarea.bn-text.

import { html } from '../../lib.js';
import { registerBoard } from './boards.js';
import { useSpec } from './board-parts.js';
import { noteSummary } from './tools-logic.js';

const fill = (spec) => ({ text: typeof spec.text === 'string' ? spec.text : '' });

function NoteBody({ spec: saved, height, onChange }) {
  const [spec, change] = useSpec(saved, onChange, fill);
  return html`<section class="bd bd-note-board" aria-label="Note" style=${{ height: `${height}px` }}>
    <textarea class="bn-text" aria-label="Note" placeholder="Note" value=${spec.text} spellcheck="true"
      onInput=${(event) => change({ text: event.target.value })}></textarea>
  </section>`;
}

registerBoard('text', {
  label: 'Note',
  icon: 'notes',
  height: 88,
  minHeight: 60,
  start: () => ({ text: '' }),
  summary: (params) => noteSummary(params.spec && params.spec.text),
  Body: NoteBody,
});
