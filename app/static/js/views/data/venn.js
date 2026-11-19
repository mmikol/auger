// The join type picker: a row of small buttons, each a Venn diagram of its own (two circles, the kept region
// filled; anti = the left crescent; semi = the overlap, with the right circle dashed as in anti: nothing of the
// right table comes along; cross = a grid). As-of is a pair operator, so it is a switch at the end of the row
// (a clock with an arrow back), not one of the types. No text but the formal name: as tooltip, aria-label and,
// for the chosen one, a short label after the row. Logic: venn-logic.js.
//
//   <JoinTypePicker options value onChange counts asOf onAsOf asOfLabel label />
//     options    the `how` options of the catalog [{value, label, venn?}]
//     value      the chosen `how`; onChange(how)
//     counts     {how: rows} | null: the rows each type would give, printed under its picture
//     asOf       true when a key is matched as-of; onAsOf(on) (left out: no switch); asOfLabel its name
//   <VennIcon venn />   one picture (inner, left, right, full, left_anti, left_semi, cross)
//   <AsOfIcon />
//
// Selectors: .vj-row[role=radiogroup], button.vj-btn[role=radio][data-how][data-venn][aria-checked][aria-label],
// button.vj-btn[data-asof][aria-pressed], .vj-count, .vj-name.

import { html, cx } from '../../lib.js';
import { formatCount } from '../../format.js';
import { VENN_PATHS, canAsOf, joinTypes, vennParts } from './venn-logic.js';

const GRID = [0, 1, 2].flatMap((row) => [0, 1, 2].map((col) => ({ x: 6.5 + col * 5.5, y: 1.5 + row * 5.5 })));

export function VennIcon({ venn }) {
  const parts = vennParts(venn);
  if (!parts) return null;
  const [one, two] = VENN_PATHS.circles;
  return html`<svg class="vj-icon" width="34" height="22" viewBox="0 0 28 18" aria-hidden="true" focusable="false">
    ${parts.grid
      ? GRID.map((cell, i) => html`<rect key=${i} class="vj-fill" x=${cell.x} y=${cell.y} width="4" height="4" rx="1" />`)
      : html`
        ${parts.left && html`<path class="vj-fill" d=${VENN_PATHS.left} />`}
        ${parts.lens && html`<path class="vj-fill" d=${VENN_PATHS.lens} />`}
        ${parts.right && html`<path class="vj-fill" d=${VENN_PATHS.right} />`}
        <circle class="vj-ring" cx=${one.cx} cy=${one.cy} r=${one.r} />
        <circle class=${cx('vj-ring', parts.dashed && 'is-dashed')} cx=${two.cx} cy=${two.cy} r=${two.r} />`}
  </svg>`;
}

export function AsOfIcon() {
  return html`<svg class="vj-icon" width="34" height="22" viewBox="0 0 28 18" aria-hidden="true" focusable="false">
    <circle class="vj-ring" cx="18" cy="9" r="6" />
    <path class="vj-line" d="M18 5.5V9l2.4 1.6M10 9H3M5.8 6.2 3 9l2.8 2.8" />
  </svg>`;
}

export function JoinTypePicker({ options, value, onChange, counts = null, asOf = false, onAsOf, asOfLabel = 'As-of', label = 'Join type' }) {
  const types = joinTypes(options);
  const chosen = types.find((type) => type.value === value) || null;
  const move = (event) => {
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
    if (!step || !types.length) return;
    event.preventDefault();
    const at = Math.max(0, types.findIndex((type) => type.value === value));
    const next = types[(at + step + types.length) % types.length];
    onChange(next.value);
    const row = event.currentTarget;
    requestAnimationFrame(() => { const el = row.querySelector(`[data-how="${next.value}"]`); if (el) el.focus(); });
  };
  return html`<div class="vj">
    <div class="vj-row" role="radiogroup" aria-label=${label} onKeyDown=${move}>
      ${types.map((type) => html`<button key=${type.value} type="button" role="radio" class="vj-btn" data-how=${type.value} data-venn=${type.venn}
          aria-checked=${type.value === value ? 'true' : 'false'} aria-label=${type.label} data-tip=${type.label}
          tabindex=${type.value === value || (!chosen && type === types[0]) ? 0 : -1} onClick=${() => onChange(type.value)}>
        <${VennIcon} venn=${type.venn} />
        ${counts && html`<span class="vj-count">${counts[type.value] == null ? '' : formatCount(counts[type.value])}</span>`}
      </button>`)}
    </div>
    ${onAsOf && html`<button type="button" class="vj-btn vj-asof" data-asof aria-pressed=${asOf ? 'true' : 'false'} aria-label=${asOfLabel} data-tip=${asOfLabel}
        disabled=${!canAsOf(value)} onClick=${() => onAsOf(!asOf)}>
      <${AsOfIcon} />
      ${counts && html`<span class="vj-count"></span>`}
    </button>`}
    <span class="vj-name">${chosen ? chosen.label : ''}${asOf && canAsOf(value) ? ` · ${asOfLabel}` : ''}</span>
  </div>`;
}
