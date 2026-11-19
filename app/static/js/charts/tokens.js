// Chart colour tokens.
//
// Contract: every colour a chart draws comes from a `tokens` object of the shape of LIGHT below.
// On screen it is read from the CSS custom properties of css/tokens.css with readTokens(), so
// re-theming a chart is "read again, build the option again". Slides and exports always use the
// constants: LIGHT mirrors the light block of css/tokens.css value for value (a unit test keeps
// the two in step) and SLIDE is LIGHT on the white slide background.
// The helpers at the bottom derive the few colours that are not tokens themselves (heatmap
// steps, the ink that sits inside a fill) from tokens only; they are pure and DOM-free.

export const LIGHT = Object.freeze({
  dark: false,
  font: 'system-ui, -apple-system, "Segoe UI", sans-serif',
  page: '#f9f9f7',
  surface: '#fcfcfb',
  surface2: '#f0efec',
  ink: '#0b0b0b',
  ink2: '#52514e',
  muted: '#898781',
  line: '#e1e0d9',
  axis: '#c3c2b7',
  accent: '#067a84',
  deemph: '#c3c2b7',
  series: Object.freeze(['#068b96', '#eb6834', '#1baf7a', '#eda100', '#e87ba4', '#008300', '#6250d6', '#e34948']),
  seq: Object.freeze(['#c4f0f5', '#a5e5ec', '#82d9e3', '#60ccd7', '#38bdcb', '#08aebc', '#0d9ca8', '#068b96',
    '#067a84', '#016972', '#025961', '#004a51', '#033c41']),
  divNeg: '#e34948',
  divMid: '#f0efec',
  divPos: '#068b96',
});

/** LIGHT on the white background of slides and exported images. */
export const SLIDE = Object.freeze({ ...LIGHT, page: '#ffffff', surface: '#ffffff' });

/** The two inks allowed inside a coloured fill, the same in both themes. */
export const INK_ON_FILL = Object.freeze({ light: '#ffffff', dark: '#0b0b0b' });

const SIMPLE = {
  page: '--page', surface: '--surface', surface2: '--surface-2', ink: '--ink', ink2: '--ink-2', muted: '--muted',
  line: '--line', axis: '--axis', accent: '--accent', deemph: '--deemph',
  divNeg: '--div-neg', divMid: '--div-mid', divPos: '--div-pos', font: '--font',
};

/** Read the chart tokens that apply to `el` (default: the page) from the CSS custom properties. */
export function readTokens(el = document.documentElement) {
  const css = getComputedStyle(el);
  const get = (name, fallback) => css.getPropertyValue(name).trim() || fallback;
  const t = {};
  for (const key of Object.keys(SIMPLE)) t[key] = get(SIMPLE[key], LIGHT[key]);
  t.series = LIGHT.series.map((fallback, i) => get(`--series-${i + 1}`, fallback));
  t.seq = LIGHT.seq.map((fallback, i) => get(`--seq-${100 + i * 50}`, fallback));
  t.dark = luminance(t.surface) < 0.2;
  return t;
}

/** Call `onChange` whenever the theme changes (the app's switch or the OS). Returns a function that stops watching. */
export function watchTheme(onChange) {
  const switched = new MutationObserver(onChange);
  switched.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
  const os = matchMedia('(prefers-color-scheme: dark)');
  os.addEventListener('change', onChange);
  return () => {
    switched.disconnect();
    os.removeEventListener('change', onChange);
  };
}

const channels = (hex) => {
  const h = hex.replace('#', '');
  const full = h.length === 3 ? [...h].map((c) => c + c).join('') : h;
  return [0, 2, 4].map((i) => parseInt(full.slice(i, i + 2), 16));
};
const linear = (c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);

/** WCAG relative luminance of a hex colour, 0 (black) to 1 (white). */
export function luminance(hex) {
  const [r, g, b] = channels(hex).map((c) => linear(c / 255));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

/** The colour `t` of the way from hex `a` to hex `b` (0 = a, 1 = b). */
export function mix(a, b, t) {
  const ca = channels(a), cb = channels(b);
  return '#' + ca.map((v, i) => Math.round(v + (cb[i] - v) * t).toString(16).padStart(2, '0')).join('');
}

// APCA 0.0.98G lightness contrast of `text` on `fill`; the sign tells which of the two is lighter.
const apcaY = (hex) => {
  const [r, g, b] = channels(hex).map((c) => (c / 255) ** 2.4);
  const y = 0.2126729 * r + 0.7151522 * g + 0.072175 * b;
  return y >= 0.022 ? y : y + (0.022 - y) ** 1.414;
};
function apca(text, fill) {
  const t = apcaY(text), f = apcaY(fill);
  if (Math.abs(f - t) < 0.0005) return 0;
  const c = 1.14 * (f > t ? f ** 0.56 - t ** 0.57 : f ** 0.65 - t ** 0.62);
  return Math.abs(c) < 0.1 ? 0 : (c - Math.sign(c) * 0.027) * 100;
}

/** White or near-black, whichever reads better as text inside `fill`. */
export function inkOn(fill) {
  return Math.abs(apca(INK_ON_FILL.light, fill)) >= Math.abs(apca(INK_ON_FILL.dark, fill))
    ? INK_ON_FILL.light : INK_ON_FILL.dark;
}

/** The one-hue ramp for magnitudes, `n` steps from "little" to "a lot". Little is the step nearest the surface. */
export function sequentialSteps(tokens, n = 7) {
  const last = tokens.seq.length - 1;
  const steps = Array.from({ length: n }, (_, i) => tokens.seq[Math.round((i * last) / (n - 1))]);
  return tokens.dark ? steps.reverse() : steps;
}

/** The two-hue ramp around a neutral midpoint: `arm` steps below, the midpoint, `arm` steps above. */
export function divergingSteps(tokens, arm = 3) {
  const side = (pole) => Array.from({ length: arm }, (_, i) => mix(tokens.divMid, pole, (i + 1) / arm));
  return [...side(tokens.divNeg).reverse(), tokens.divMid, ...side(tokens.divPos)];
}
