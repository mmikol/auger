// The Auger mark and wordmark (owner: look). The mark is an auger bit seen from the side: the flights of a
// helix as one stroke that narrows to the point, in the accent colour, no box around it.
//   <Logo size=18 />        the mark alone (aria-hidden; the link or heading around it carries the name)
//   <Wordmark />            the mark and "Auger"
//   APP_NAME                'Auger'
//   MARK_PATH               the stroke (index.html's icon carries the same text)

import { html } from '../lib.js';

export const APP_NAME = 'Auger';
export const MARK_PATH = 'M3.5 2.6 14.5 5.4 4.8 8.6 13.2 11 6.6 13.6 9 16.6';

export function Logo({ size = 18 }) {
  return html`<svg class="au-mark" width=${size} height=${size} viewBox="0 0 18 18" aria-hidden="true" focusable="false"
      fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
    <path d=${MARK_PATH} />
  </svg>`;
}

export function Wordmark({ size = 18 }) {
  return html`<span class="row" style=${{ gap: '6px' }}><${Logo} size=${size} /><span class="au-word">${APP_NAME}</span></span>`;
}
