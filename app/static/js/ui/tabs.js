// Tabs and the segmented control. Both are one tab stop: Left / Right (and Home / End) move between the
// choices and select at once, as the ARIA patterns for tabs and radio groups describe.
//   Tabs       the strip only; the owner renders the panel (role="tabpanel") for the chosen id
//   Segmented  a compact either/or switch: "Rows | Columns", "60 | 90 | 120"

import { html, cx } from '../lib.js';
import { Icon } from './icon.js';
import { Kbd } from './button.js';

/** Arrow-key movement over the enabled choices of a strip; calls choose(index) with the new one. */
function rove(event, count, current, isDisabled, choose) {
  const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[event.key];
  let next = null;
  if (step) {
    for (let i = 1; i <= count && next === null; i++) {
      const at = (current + step * i + count * i) % count;
      if (!isDisabled(at)) next = at;
    }
  } else if (event.key === 'Home' || event.key === 'End') {
    const order = [...Array(count).keys()];
    if (event.key === 'End') order.reverse();
    next = order.find((i) => !isDisabled(i));
  }
  if (next === null || next === undefined) return;
  event.preventDefault();
  event.stopPropagation();
  choose(next);
  const strip = event.currentTarget;
  queueMicrotask(() => { const el = strip.children[next]; if (el) el.focus(); });
}

export function Tabs({ tabs = [], value, onChange, label, class: cls, ...rest }) {
  const current = Math.max(0, tabs.findIndex((tab) => tab.id === value));
  const choose = (index) => { if (onChange && tabs[index].id !== value) onChange(tabs[index].id); };
  return html`<div class=${cx('ui-tabs', cls)} role="tablist" aria-label=${label}
    onKeyDown=${(event) => rove(event, tabs.length, current, (i) => tabs[i].disabled, choose)} ...${rest}>
    ${tabs.map((tab, i) => html`<button key=${tab.id} type="button" role="tab" class="ui-tab" aria-selected=${i === current ? 'true' : 'false'}
        tabIndex=${i === current ? 0 : -1} disabled=${tab.disabled} onClick=${() => choose(i)}>
      ${tab.icon && html`<${Icon} name=${tab.icon} />`}
      <span>${tab.label}</span>
      ${tab.count !== undefined && tab.count !== null && html`<span class="ui-tab-count">${tab.count}</span>`}
      ${tab.keys && html`<${Kbd} keys=${tab.keys} aria-hidden="true" />`}
    </button>`)}
  </div>`;
}

export function Segmented({ options = [], value, onChange, size = 'md', label, class: cls, ...rest }) {
  const current = options.findIndex((option) => Object.is(option.value, value));
  const choose = (index) => { if (onChange && index !== current) onChange(options[index].value); };
  return html`<div class=${cx('ui-seg', `ui-size-${size}`, cls)} role="radiogroup" aria-label=${label}
    onKeyDown=${(event) => rove(event, options.length, Math.max(0, current), (i) => options[i].disabled, choose)} ...${rest}>
    ${options.map((option, i) => html`<button key=${String(option.value)} type="button" role="radio" class="ui-seg-item"
        aria-checked=${i === current ? 'true' : 'false'} tabIndex=${i === current || (current < 0 && i === 0) ? 0 : -1}
        disabled=${option.disabled} data-tip=${option.tip} aria-label=${option.label === undefined ? option.tip : undefined} onClick=${() => choose(i)}>
      ${option.icon && html`<${Icon} name=${option.icon} />`}
      ${option.label !== undefined && html`<span>${option.label}</span>`}
    </button>`)}
  </div>`;
}
