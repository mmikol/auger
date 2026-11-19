// The icon set: inline SVG on a 16 x 16 grid, stroke 1.5, round joins, currentColor.
//   <Icon name="join" />                     decorative (aria-hidden)
//   <Icon name="warning" label="Warning" />  meaningful (role="img")
//   <Icon name="star" fill />                solid
//   <TypeGlyph family="date" />              the glyph that stands for a column's kind of value
// Each icon is one path string; ICON_NAMES lists them (the kit page draws them all).

import { html, cx } from '../lib.js';
import { familyName } from '../format.js';

const circle = (cx_, cy, r) => `M${cx_ - r} ${cy}a${r} ${r} 0 1 0 ${2 * r} 0a${r} ${r} 0 1 0 ${-2 * r} 0z`;
const rect = (x, y, w, h, r) => `M${x + r} ${y}h${w - 2 * r}a${r} ${r} 0 0 1 ${r} ${r}v${h - 2 * r}a${r} ${r} 0 0 1 ${-r} ${r}`
  + `h${2 * r - w}a${r} ${r} 0 0 1 ${-r} ${-r}v${2 * r - h}a${r} ${r} 0 0 1 ${r} ${-r}z`;
const dots = (...points) => points.map(([x, y]) => circle(x, y, 0.6)).join('');

const RING = circle(8, 8, 5.75);
const TABLE = `${rect(2.25, 2.75, 11.5, 10.5, 1.5)}M2.25 6.25h11.5`;
const EYE = `M1.75 8S4 3.75 8 3.75 14.25 8 14.25 8 12 12.25 8 12.25 1.75 8 1.75 8z${circle(8, 8, 1.75)}`;
const HASH = 'M6 2.75 4.75 13.25M11.25 2.75 10 13.25M3 6h10.5M2.5 10H13';

const ICONS = {
  // tables and the things done to them
  table: `${TABLE}M6.25 6.25v7`,
  file: 'M4 1.75h5l3 3v9.5H4zM9 1.75v3h3',
  join: circle(6, 8, 3.75) + circle(10, 8, 3.75),
  stack: 'M8 2.25 13.75 5 8 7.75 2.25 5zM2.25 8 8 10.75 13.75 8M2.25 11 8 13.75 13.75 11',
  summarize: 'M11.75 3.25h-7.5L8.5 8l-4.25 4.75h7.5',
  pivot: `${TABLE}M6.25 2.75v10.5`,
  unpivot: 'M2.75 3.25v9.5M5.5 3.25v9.5M7.75 6l2 2-2 2M11.75 5.25h2M11.75 8h2M11.75 10.75h2',
  sql: 'M2.75 4.5 6.25 8l-3.5 3.5M8 12h5.25',
  code: 'M5.25 4.25 1.75 8l3.5 3.75M10.75 4.25 14.25 8l-3.5 3.75M9.25 2.75l-2.5 10.5',   // the bottom dock's Open code (dock.js)
  filter: 'M2.25 3.25h11.5L9.5 8.5v4.25l-3-1.5V8.5z',
  branch: `M5 2.25v11.5M5 10.5c0-3.5 6-2.75 6-5.75${circle(11, 3.25, 1.5)}`,   // Branch: a table that goes on from a node (agent page)
  sort: 'M4.75 13V3M2.25 5.5l2.5-2.5 2.5 2.5M11.25 3v10M8.75 10.5l2.5 2.5 2.5-2.5',
  rows: 'M2.5 4h11M2.5 8h11M2.5 12h11',
  columns: 'M4 2.5v11M8 2.5v11M12 2.5v11',
  'flow-across': `${rect(1.75, 5, 4.5, 6, 1)}M6.25 8h3.5${rect(9.75, 5, 4.5, 6, 1)}`,
  'flow-down': `${rect(3, 1.75, 10, 4.5, 1)}M8 6.25v3.5${rect(3, 9.75, 10, 4.5, 1)}`,
  arrange: `${rect(1.25, 2, 4, 3.5, 1)}${rect(10.75, 2, 4, 3.5, 1)}${rect(6, 10.5, 4, 3.5, 1)}M5.25 3.75h5.5M3.25 5.5v3h9.5v-3M8 8.5v2`,   // Auto arrange (agent drag)
  swap: 'M2.5 5.25h11M11 2.75l2.5 2.5-2.5 2.5M13.5 10.75h-11M5 8.25l-2.5 2.5 2.5 2.5',
  compare: 'M2 13.25h12M3.25 13.25V6.5h3v6.75M9.75 13.25V2.75h3v10.5',
  // actions
  pin: 'M5.5 2.25h5M6.5 2.25v3.5L4.5 8.5v1.25h7V8.5l-2-2.75v-3.5M8 9.75v4.5',
  star: 'M8 2.4l1.53 3.9 4.18.25-3.24 2.65 1.06 4.05L8 11l-3.53 2.25 1.06-4.05-3.24-2.65 4.18-.25z',
  undo: 'M5.5 3.75 2.75 6.5 5.5 9.25M2.75 6.5h6.5a3.25 3.25 0 0 1 0 6.5H6.5',
  redo: 'M10.5 3.75l2.75 2.75-2.75 2.75M13.25 6.5h-6.5a3.25 3.25 0 0 0 0 6.5H9.5',
  search: `${circle(7, 7, 4.25)}M10.25 10.25l3.25 3.25`,
  plus: 'M8 3v10M3 8h10',
  minus: 'M3 8h10',
  close: 'M4 4l8 8M12 4l-8 8',
  check: 'M3 8.5l3.25 3.25L13 4.75',
  edit: 'M11 2.75 13.25 5l-7.5 7.5-3 .75.75-3zM9.5 4.25l2.25 2.25',
  trash: 'M2.75 4.25h10.5M6.25 4.25v-1.5h3.5v1.5M4.25 4.25l.5 9h6.5l.5-9M6.75 7v3.5M9.25 7v3.5',
  copy: `${rect(5.5, 5.5, 8, 8, 1.5)}M10.5 5.5V4A1.5 1.5 0 0 0 9 2.5H4A1.5 1.5 0 0 0 2.5 4v5A1.5 1.5 0 0 0 4 10.5h1.5`,
  download: 'M8 2.5v8M5 7.5l3 3 3-3M2.75 13.25h10.5',
  upload: 'M8 10.5v-8M5 5.5l3-3 3 3M2.75 13.25h10.5',
  refresh: 'M13.25 8a5.25 5.25 0 0 1-9.4 3.2M2.75 8a5.25 5.25 0 0 1 9.4-3.2M12.5 2.25V5H9.75M3.5 13.75V11h2.75',
  play: 'M5 3.25v9.5L12.5 8z',
  pause: 'M5.5 3.5v9M10.5 3.5v9',
  expand: 'M9.5 2.75h3.75V6.5M13.25 2.75 9 7M6.5 13.25H2.75V9.5M2.75 13.25 7 9',
  collapse: 'M12.75 6.5H9.5V3.25M9.5 6.5l3.75-3.75M3.25 9.5H6.5v3.25M6.5 9.5l-3.75 3.75',
  link: 'M6.75 9.25a2.5 2.5 0 0 0 3.5 0l2.25-2.25A2.5 2.5 0 0 0 9 3.5l-.75.75M9.25 6.75a2.5 2.5 0 0 0-3.5 0L3.5 9A2.5 2.5 0 0 0 7 12.5l.75-.75',
  external: 'M9.5 2.75h3.75V6.5M13.25 2.75 7.5 8.5M11.5 9.5v2.75a1 1 0 0 1-1 1H3.75a1 1 0 0 1-1-1V5.5a1 1 0 0 1 1-1H6.5',
  enter: 'M12.75 3.5v5h-9.5M6 5.75 3.25 8.5 6 11.25',
  settings: `M2.5 4.75h5.75M11.25 4.75h2.25M2.5 11.25h2.25M7.75 11.25h5.75${circle(9.75, 4.75, 1.5)}${circle(6.25, 11.25, 1.5)}`,
  gear: `${circle(8, 8, 4.25)}${circle(8, 8, 1.5)}M8 3.75L8 1.75M11.01 4.99L12.42 3.58M12.25 8L14.25 8M11.01 11.01L12.42 12.42M8 12.25L8 14.25M4.99 11.01L3.58 12.42M3.75 8L1.75 8M4.99 4.99L3.58 3.58`,
  more: dots([3.5, 8], [8, 8], [12.5, 8]),
  drag: dots([6, 4], [10, 4], [6, 8], [10, 8], [6, 12], [10, 12]),
  eye: EYE,
  'eye-off': `${EYE}M2.75 2.75l10.5 10.5`,
  // places
  home: 'M2.5 7.25 8 2.5l5.5 4.75M4 6.25v7h8v-7M6.75 13.25v-3.5h2.5v3.5',
  notes: `${rect(3, 2.25, 10, 11.5, 1.5)}M5.75 5.75h4.5M5.75 8h4.5M5.75 10.25h2.5`,
  clock: `${RING}M8 4.75V8l2.25 1.5`,
  explore: `${RING}M10.5 5.5 9 9l-3.5 1.5L7 7z`,
  deck: `${rect(2.25, 2.75, 11.5, 8, 1.5)}M8 10.75v2.5M5.5 13.25h5`,
  keyboard: `${rect(1.75, 4, 12.5, 8, 1.5)}M4.5 6.75v.01M7 6.75v.01M9.5 6.75v.01M12 6.75v.01M5.5 9.5h5`,
  sun: `${circle(8, 8, 2.75)}M8 1.5V3M8 13v1.5M1.5 8H3M13 8h1.5M3.4 3.4l1.05 1.05M11.55 11.55l1.05 1.05M3.4 12.6l1.05-1.05M11.55 4.45l1.05-1.05`,
  moon: 'M13.25 9.5A5.75 5.75 0 1 1 6.5 2.75a4.5 4.5 0 0 0 6.75 6.75z',
  // status
  warning: 'M8 2.5 14 13H2zM8 6.5v3M8 11.25v.01',
  error: `${RING}M8 5v3.5M8 10.75v.01`,
  info: `${RING}M8 7.25v3.5M8 5.25v.01`,
  help: `${RING}M6.4 6.4a1.7 1.7 0 1 1 2.5 1.5c-.6.3-.9.7-.9 1.3M8 11v.01`,
  bolt: 'M9 1.75 3.5 9H8l-1 5.25L12.5 7H8z',
  // arrows
  'chevron-down': 'M4 6l4 4 4-4',
  'chevron-up': 'M4 10l4-4 4 4',
  'chevron-left': 'M10 4 6 8l4 4',
  'chevron-right': 'M6 4l4 4-4 4',
  'arrow-up': 'M8 13V3M4 7l4-4 4 4',
  'arrow-down': 'M8 3v10M4 9l4 4 4-4',
  'arrow-left': 'M13 8H3M7 4 3 8l4 4',
  'arrow-right': 'M3 8h10M9 4l4 4-4 4',
  // kinds of value
  text: 'M3.5 4.25v-1h9v1M8 3.25v9.5M6.25 12.75h3.5',
  hash: HASH,
  calendar: `${rect(2.5, 3.25, 11, 10.25, 1.5)}M2.5 6.5h11M5.5 2v2.5M10.5 2v2.5`,
  // chart types (SPEC 9)
  'chart-bar': 'M2.75 2.5v11M2.75 4.75h7.5M2.75 8h10.5M2.75 11.25h5',
  'chart-column': 'M2.5 13.25h11M4.75 13.25V8.5M8 13.25v-10M11.25 13.25V6.25',
  'chart-line': 'M2.5 13.25h11M2.75 10.25 6 6.5l2.75 2.5 4.5-5.5',
  'chart-stacked': 'M2.5 13.25h11M3.75 13.25v-7h3v7M3.75 9.75h3M9.25 13.25v-10h3v10M9.25 7.75h3',
  'chart-heatmap': `${rect(2.5, 2.5, 11, 11, 1)}M6.17 2.5v11M9.83 2.5v11M2.5 6.17h11M2.5 9.83h11`,
  'chart-waterfall': 'M3.25 13.25V2.75M6.5 2.75v3.5M9.75 6.25v3.5M13 13.25v-3.5',
  'chart-bridge': 'M3.25 13.25V6M6.5 6V3.25M9.75 3.25V8M13 13.25V8',
  'chart-dumbbell': `${circle(4, 5, 1.4)}${circle(12, 5, 1.4)}M5.4 5h5.2${circle(5.5, 11, 1.4)}${circle(10.5, 11, 1.4)}M6.9 11h2.2`,
  'chart-hist': 'M2 13.25h12M3 13.25V10h2.5V6.5H8V4h2.5v4.5H13v4.75',
  'chart-scatter': `M2.75 2.5v10.75H13.5${dots([6, 9.5], [8.5, 6.5], [11, 8.5], [11.75, 4.5])}`,
  'chart-table': `${TABLE}M6.25 6.25v7`,
  'chart-number': HASH,
};

export const ICON_NAMES = Object.keys(ICONS);

export function Icon({ name, size = 16, fill = false, label, class: cls, ...rest }) {
  const d = ICONS[name] || ICONS.help;
  const naming = label ? { role: 'img', 'aria-label': label } : { 'aria-hidden': 'true' };
  return html`<svg class=${cx('ui-icon', cls)} width=${size} height=${size} viewBox="0 0 16 16" fill=${fill ? 'currentColor' : 'none'}
    stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" focusable="false" ...${naming} ...${rest}>
    <path d=${d} />
  </svg>`;
}

const GLYPHS = {
  text: { text: 'Aa' }, int: { text: '12' }, decimal: { text: '1.5' },
  bool: { icon: 'check' }, date: { icon: 'calendar' }, datetime: { icon: 'clock' }, other: { text: '?' },
};

export function TypeGlyph({ family, class: cls, ...rest }) {
  const glyph = GLYPHS[family] || GLYPHS.other;
  return html`<span class=${cx('ui-type', cls)} role="img" aria-label=${familyName(family)} data-tip=${familyName(family)} ...${rest}>
    ${glyph.icon ? html`<${Icon} name=${glyph.icon} size=${13} />` : glyph.text}
  </span>`;
}
