// Status and feedback pieces.
//   Badge         a small status word; status kinds always carry an icon as well as a colour
//   Chip          a removable value ("status is Delivered  x") with an optional count
//   Banner        a full-width message bar ("Showing the data after step 3 of 7", lost contact)
//   ProgressLine  the 2 px line on a busy panel: after 150 ms, with "Still working" after 2 s
//   EmptyState    what to do when there is nothing here yet
//   ErrorBox      what happened / what is safe / what next, with the technical part folded away. A view's own
//                 title never hides what the server said: the error's words follow it. A refusal (4xx) has no
//                 technical part: its words are the whole story.

import { html, cx, useEffect, useState } from '../lib.js';
import { Icon } from './icon.js';

const KIND_ICON = { good: 'check', warn: 'warning', critical: 'error', info: 'info' };

export function Badge({ kind = 'neutral', icon, class: cls, children, ...rest }) {
  const mark = icon || KIND_ICON[kind];
  return html`<span class=${cx('ui-badge', `ui-badge-${kind}`, cls)} ...${rest}>
    ${mark && html`<${Icon} name=${mark} size=${12} />`}${children}
  </span>`;
}

export function Chip({ icon, count, selected = false, disabled = false, onClick, onRemove, removeLabel = 'Remove', class: cls, children, ...rest }) {
  const body = html`
    ${icon && html`<${Icon} name=${icon} size=${14} />`}
    <span class="ui-chip-label">${children}</span>
    ${count !== undefined && count !== null && html`<span class="ui-chip-count">${count}</span>`}`;
  return html`<span class=${cx('ui-chip', selected && 'is-selected', disabled && 'is-disabled', cls)} ...${rest}>
    ${onClick
      ? html`<button type="button" class="ui-chip-main" aria-pressed=${selected ? 'true' : 'false'} disabled=${disabled} onClick=${onClick}>${body}</button>`
      : html`<span class="ui-chip-main">${body}</span>`}
    ${onRemove && html`<button type="button" class="ui-chip-x" aria-label=${removeLabel} disabled=${disabled} onClick=${onRemove}>
      <${Icon} name="close" size=${12} />
    </button>`}
  </span>`;
}

export function Banner({ kind = 'info', icon, action, onDismiss, class: cls, children, ...rest }) {
  return html`<div class=${cx('ui-banner', `ui-banner-${kind}`, cls)} role=${kind === 'critical' ? 'alert' : 'status'} ...${rest}>
    <${Icon} name=${icon || KIND_ICON[kind]} />
    <div class="ui-banner-text">${children}</div>
    ${action}
    ${onDismiss && html`<button type="button" class="ui-chip-x" aria-label="Dismiss" onClick=${onDismiss}><${Icon} name="close" size=${12} /></button>`}
  </div>`;
}

export function ProgressLine({ active, delay = 150, onCancel, class: cls }) {
  const [stage, setStage] = useState(0);
  useEffect(() => {
    if (!active) { setStage(0); return undefined; }
    const line = setTimeout(() => setStage(1), delay);
    const note = setTimeout(() => setStage(2), 2000);
    return () => { clearTimeout(line); clearTimeout(note); };
  }, [active, delay]);
  if (!active || !stage) return null;
  return html`<div class=${cx('ui-progress', cls)} role="progressbar" aria-label="Working">
    <div class="ui-progress-bar"></div>
    ${stage === 2 && html`<div class="ui-progress-note">
      <span>Still working</span>
      ${onCancel && html`<button type="button" class="ui-link" onClick=${onCancel}>Cancel</button>`}
    </div>`}
  </div>`;
}

export function EmptyState({ icon, title, action, compact = false, class: cls, children }) {
  return html`<div class=${cx('ui-empty', compact && 'is-compact', cls)}>
    ${icon && html`<${Icon} name=${icon} size=${compact ? 16 : 24} />`}
    ${title && html`<div class="ui-empty-title">${title}</div>`}
    ${children && html`<div class="ui-empty-text">${children}</div>`}
    ${action && html`<div class="ui-empty-action">${action}</div>`}
  </div>`;
}

function detailsText(details, error) {
  if (details) return details instanceof Error ? details.stack || details.message : String(details);
  if (!error) return '';
  const lines = [];
  const refusal = error.status >= 400 && error.status < 500;
  if (error.code && !refusal) lines.push(`Code: ${error.code}${error.status ? ` (${error.status})` : ''}`);
  if (error.ref) lines.push(`Reference: ${error.ref}`);
  if (!error.code && error.stack) lines.push(error.stack);
  return lines.join('\n');
}

export function ErrorBox({ title, safe, next, actions, details, error, compact = false, class: cls }) {
  const said = (error && error.message) || '';
  const what = title || said || 'Something went wrong here.';
  const todo = next || (error && error.hint);
  const more = detailsText(details, error);
  return html`<div class=${cx('ui-error', compact && 'is-compact', cls)} role="alert">
    <${Icon} name="error" />
    <div class="ui-error-main">
      <div class="ui-error-title">${what}</div>
      ${said && said !== what && html`<div class="ui-error-next ui-error-said">${said}</div>`}
      ${safe && html`<div class="ui-error-safe">${safe}</div>`}
      ${todo && html`<div class="ui-error-next">${todo}</div>`}
      ${actions && html`<div class="ui-error-actions">${actions}</div>`}
      ${more && html`<details class="ui-error-details"><summary>Details</summary><pre>${more}</pre></details>`}
    </div>
  </div>`;
}
