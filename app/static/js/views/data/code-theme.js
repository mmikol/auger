// The code editors' theme, made from the app's own colours (css/tokens.css, css/map.css, css/map-lang.css), as
// pure functions: no DOM, no Monaco, so they run under `node --test` (tests/verification/js/data-code-complete.test.mjs).
// code-monaco.js reads the CSS variables of the page and hands them to monacoTheme; a change of the app's theme
// (light / dark, chosen or the system's) makes the theme again.
//
//   TOKEN_VARS                    the CSS variables the editors read: {name in the theme: '--css-variable'}
//   toHex(css) -> '#rrggbb' | '#rrggbbaa' | null      #rgb, #rrggbb, #rrggbbaa, rgb(), rgba() (Monaco takes hex only)
//   monacoTheme(vars, dark) -> {base, inherit, rules, colors}     vars: {name: css value} as TOKEN_VARS names them
//   TOKENS                        the token types the editors' grammars write (code-monaco.js): keyword, string,
//                                 comment, number, name (a "quoted name" of SQL), value ({a named value})

export const TOKEN_VARS = {
  bg: '--code-bg', ink: '--ink', ink2: '--ink-2', muted: '--muted', line: '--line', lineStrong: '--line-strong',
  surface: '--surface', surface2: '--surface-2', accent: '--accent', accentSoft: '--accent-soft', focus: '--focus',
  select: '--code-select', critical: '--critical', criticalSoft: '--critical-soft', warn: '--warn',
  keyword: '--tk-k', string: '--tk-s', comment: '--tk-c', number: '--tk-n', name: '--tk-q',
};

export const TOKENS = ['keyword', 'string', 'comment', 'number', 'name', 'value'];

const two = (n) => Math.max(0, Math.min(255, Math.round(n))).toString(16).padStart(2, '0');

export function toHex(css) {
  const text = String(css ?? '').trim().toLowerCase();
  let m = /^#([0-9a-f]{3,4})$/.exec(text);
  if (m) return `#${[...m[1]].map((c) => c + c).join('')}`;
  m = /^#([0-9a-f]{6}|[0-9a-f]{8})$/.exec(text);
  if (m) return `#${m[1]}`;
  m = /^rgba?\(\s*([\d.]+)[\s,]+([\d.]+)[\s,]+([\d.]+)(?:\s*[,/]\s*([\d.]+%?))?\s*\)$/.exec(text);
  if (!m) return null;
  const rgb = `#${two(Number(m[1]))}${two(Number(m[2]))}${two(Number(m[3]))}`;
  if (m[4] === undefined) return rgb;
  const alpha = m[4].endsWith('%') ? Number(m[4].slice(0, -1)) / 100 : Number(m[4]);
  return alpha >= 1 ? rgb : `${rgb}${two(alpha * 255)}`;
}

/** A colour with an opacity: '#rrggbb' + 'aa' (a colour that has one already keeps it). */
function fade(hex, alpha) {
  if (!hex) return null;
  return hex.length === 9 ? hex : `${hex}${two(alpha * 255)}`;
}

export function monacoTheme(vars, dark) {
  const c = {};
  for (const key of Object.keys(TOKEN_VARS)) c[key] = toHex(vars[key]);
  const ink = c.ink || (dark ? '#f0efec' : '#0b0b0b');
  const bare = (hex) => (hex ? hex.slice(1, 7) : undefined);
  const rules = [
    { token: '', foreground: bare(ink) },
    { token: 'keyword', foreground: bare(c.keyword) },
    { token: 'string', foreground: bare(c.string) },
    { token: 'comment', foreground: bare(c.comment), fontStyle: 'italic' },
    { token: 'number', foreground: bare(c.number) },
    { token: 'name', foreground: bare(c.name) },
    { token: 'value', foreground: bare(c.name) },
    { token: 'delimiter', foreground: bare(ink) },
    { token: 'operator', foreground: bare(ink) },
  ].filter((rule) => rule.foreground);
  const colors = {
    'editor.background': c.bg,
    'editor.foreground': ink,
    'editorLineNumber.foreground': c.muted,
    'editorLineNumber.activeForeground': c.ink2,
    'editorCursor.foreground': ink,
    'editor.selectionBackground': c.select,
    'editor.inactiveSelectionBackground': fade(c.select && c.select.slice(0, 7), 0.12),
    'editor.selectionHighlightBackground': fade(c.select && c.select.slice(0, 7), 0.14),
    'editor.wordHighlightBackground': fade(c.select && c.select.slice(0, 7), 0.12),
    'editor.findMatchBackground': fade(c.warn, 0.45),
    'editor.findMatchHighlightBackground': fade(c.warn, 0.25),
    'editor.lineHighlightBackground': fade(c.ink && c.ink.slice(0, 7), dark ? 0.06 : 0.04),
    'editor.lineHighlightBorder': '#00000000',
    'editorIndentGuide.background1': c.line,
    'editorIndentGuide.activeBackground1': c.lineStrong,
    'editorBracketMatch.background': fade(c.accent, 0.16),
    'editorBracketMatch.border': c.accent,
    'editorWhitespace.foreground': c.line,
    'editorGutter.background': c.bg,
    'editorError.foreground': c.critical,
    'editorWarning.foreground': c.warn,
    'editorWidget.background': c.surface,
    'editorWidget.foreground': ink,
    'editorWidget.border': c.lineStrong,
    'editorSuggestWidget.background': c.surface,
    'editorSuggestWidget.border': c.lineStrong,
    'editorSuggestWidget.foreground': ink,
    'editorSuggestWidget.selectedBackground': c.accentSoft,
    'editorSuggestWidget.selectedForeground': ink,
    'editorSuggestWidget.highlightForeground': c.accent,
    'editorSuggestWidget.focusHighlightForeground': c.accent,
    'editorHoverWidget.background': c.surface,
    'editorHoverWidget.border': c.lineStrong,
    'editorHoverWidget.foreground': ink,
    'editorOverviewRuler.border': '#00000000',
    'focusBorder': c.focus,
    'input.background': c.surface,
    'input.foreground': ink,
    'input.border': c.lineStrong,
    'inputOption.activeBorder': c.accent,
    'inputOption.activeBackground': c.accentSoft,
    'list.hoverBackground': c.surface2,
    'list.activeSelectionBackground': c.accentSoft,
    'list.activeSelectionForeground': ink,
    'list.highlightForeground': c.accent,
    'scrollbarSlider.background': fade(c.muted, 0.28),
    'scrollbarSlider.hoverBackground': fade(c.muted, 0.42),
    'scrollbarSlider.activeBackground': fade(c.muted, 0.55),
    'widget.shadow': dark ? '#00000080' : '#0000001f',
    'editorStickyScroll.background': c.bg,
    'minimap.background': c.bg,
  };
  for (const key of Object.keys(colors)) if (!colors[key]) delete colors[key];
  return { base: dark ? 'vs-dark' : 'vs', inherit: true, rules, colors };
}
